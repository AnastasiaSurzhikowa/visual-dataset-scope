"""Сходство в пространстве эмбеддингов и предложения для ручной проверки."""

from collections import Counter
from hashlib import sha256
import json
from uuid import UUID

import numpy as np
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.models import AnalysisItem, AnalysisRun, ImageRecord
from backend.app.schemas import ImageRead
from backend.app.storage import ImageStorage


def load_analysis(session: Session, dataset, run_id: UUID | None = None):
    query = select(AnalysisRun).where(
        AnalysisRun.dataset_id == dataset.id,
        AnalysisRun.status == "completed",
        AnalysisRun.data_revision == dataset.data_revision,
    )
    if run_id is not None:
        query = query.where(AnalysisRun.id == run_id)
    run = session.scalar(query.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()).limit(1))
    if run is None or not run.embeddings_key:
        raise HTTPException(409, "Сначала завершите анализ актуального состава изображений.")
    rows = session.execute(
        select(AnalysisItem.embedding_index, ImageRecord)
        .join(ImageRecord, ImageRecord.id == AnalysisItem.image_id)
        .where(AnalysisItem.run_id == run.id, ImageRecord.dataset_id == dataset.id)
        .order_by(AnalysisItem.embedding_index)
    ).all()
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    try:
        matrix = np.load(storage.path_for(run.embeddings_key), allow_pickle=False)
        if matrix.ndim != 2 or matrix.shape[0] != len(rows) or not np.isfinite(matrix).all():
            raise ValueError("Invalid embeddings")
        if [row[0] for row in rows] != list(range(len(rows))):
            raise ValueError("Invalid embedding indexes")
        matrix = np.asarray(matrix, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        matrix = matrix / np.maximum(norms, np.finfo(np.float32).eps)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(409, "Результат анализа недоступен. Выполните анализ повторно.") from exc
    return run, [row[1] for row in rows], matrix


def image_json(image):
    return ImageRead.model_validate(image).model_dump(mode="json")


def neighbors(images, matrix, index, top_k, min_similarity=-1.0, active_only=False):
    scores = np.clip(matrix @ matrix[index], -1, 1)
    order = np.argsort(-scores, kind="stable")
    result = []
    for other in order:
        other = int(other)
        if other == index or (active_only and images[other].excluded_from_export):
            continue
        if float(scores[other]) < min_similarity:
            break
        result.append({"image": image_json(images[other]), "similarity": float(scores[other])})
        if len(result) >= top_k:
            break
    return result


def similar_pairs(run, images, matrix, threshold, offset, limit):
    # Построчный поиск не создаёт квадратную матрицу сходства всего датасета.
    found = []
    seen_count = 0
    for index, image in enumerate(images):
        if image.excluded_from_export:
            continue
        scores = np.clip(matrix[index + 1:] @ matrix[index], -1, 1)
        for relative in np.flatnonzero(scores >= threshold):
            other_index = index + 1 + int(relative)
            other = images[other_index]
            if other.excluded_from_export or image.sha256 == other.sha256:
                continue
            if seen_count >= offset:
                pair_ids = sorted([str(image.id), str(other.id)])
                found.append({
                    "issue_key": f"similar:{run.id}:{pair_ids[0]}:{pair_ids[1]}",
                    "left": image_json(image), "right": image_json(other),
                    "similarity": float(scores[relative]),
                })
                if len(found) > limit:
                    return {"items": found[:limit], "has_more": True}
            seen_count += 1
    return {"items": found, "has_more": False}


def label_candidates(run, images, matrix, top_k, min_similarity, agreement, min_votes, offset, limit):
    results = []
    count = 0
    for index, image in enumerate(images):
        if image.label is None or image.excluded_from_export:
            continue
        scores = np.clip(matrix @ matrix[index], -1, 1)
        evidence = []
        hashes = set()
        for other_index in np.argsort(-scores, kind="stable"):
            other_index = int(other_index)
            if float(scores[other_index]) < min_similarity:
                break
            other = images[other_index]
            if other_index == index or other.label is None or other.excluded_from_export or other.sha256 in hashes:
                continue
            hashes.add(other.sha256)
            evidence.append({"image": image_json(other), "similarity": float(scores[other_index])})
            if len(evidence) >= top_k:
                break
        if len(evidence) < min_votes:
            continue
        votes = Counter(item["image"]["label"] for item in evidence)
        ranked = votes.most_common()
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            continue
        suggested, votes_count = ranked[0]
        confidence = votes_count / len(evidence)
        if suggested == image.label or votes_count < min_votes or confidence < agreement:
            continue
        if count >= offset:
            proposal_revision = sha256(json.dumps(
                [suggested, top_k, min_similarity, agreement, min_votes], ensure_ascii=False,
            ).encode("utf-8")).hexdigest()[:12]
            results.append({
                "issue_key": f"label:{run.id}:{image.id}:{proposal_revision}",
                "image": image_json(image), "suggested_label": suggested,
                "agreement": confidence, "votes": votes_count, "neighbors": evidence,
            })
            if len(results) > limit:
                return {"items": results[:limit], "has_more": True}
        count += 1
    return {"items": results, "has_more": False}
