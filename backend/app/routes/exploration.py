"""Редактирование, сходство, предложения по качеству и решения пользователя."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select

from backend.app.models import ImageRecord, ReviewDecision
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.schemas import BulkImagePatch, DuplicateResolve, ImagePatch, ImageRead, ReviewWrite
from backend.app.similarity import image_json, label_candidates, load_analysis, neighbors, similar_pairs

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["Исследование"])


def apply_patch(dataset, images, payload):
    fields = payload.model_fields_set & {"label", "excluded_from_export"}
    if not fields:
        raise HTTPException(400, "Укажите метку или состояние исключения.")
    if "label" in fields and payload.label is not None and "\x00" in payload.label:
        raise HTTPException(422, "Метка содержит недопустимый символ.")
    if "excluded_from_export" in fields and payload.excluded_from_export is None:
        raise HTTPException(422, "Состояние исключения должно быть true или false.")
    labels_changed = False
    for image in images:
        if "label" in fields and image.label != payload.label:
            image.label = payload.label
            labels_changed = True
        if "excluded_from_export" in fields:
            image.excluded_from_export = payload.excluded_from_export
    if labels_changed:
        dataset.labels_revision += 1


@router.patch("/images/bulk", summary="Изменить метки или исключение группы изображений")
def update_images(dataset_id: UUID, payload: BulkImagePatch, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    image_ids = set(payload.image_ids)
    images = list(session.scalars(select(ImageRecord).where(
        ImageRecord.dataset_id == dataset_id, ImageRecord.id.in_(image_ids),
    )))
    if len(images) != len(image_ids):
        raise HTTPException(404, "Часть изображений отсутствует в датасете.")
    apply_patch(dataset, images, payload)
    session.commit()
    return {"updated_count": len(images), "labels_revision": dataset.labels_revision}


@router.patch("/images/{image_id}", response_model=ImageRead, summary="Изменить метку или исключение изображения")
def update_image(dataset_id: UUID, image_id: UUID, payload: ImagePatch, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    image = session.scalar(select(ImageRecord).where(
        ImageRecord.id == image_id, ImageRecord.dataset_id == dataset_id,
    ))
    if image is None:
        raise HTTPException(404, "Изображение не найдено.")
    apply_patch(dataset, [image], payload)
    session.commit()
    return image


@router.get("/images/{image_id}", response_model=ImageRead, summary="Получить карточку изображения")
def read_image(dataset_id: UUID, image_id: UUID, session: SessionDep):
    get_dataset_or_404(session, dataset_id)
    image = session.scalar(select(ImageRecord).where(
        ImageRecord.id == image_id, ImageRecord.dataset_id == dataset_id,
    ))
    if image is None:
        raise HTTPException(404, "Изображение не найдено.")
    return image


@router.get("/similarity/{image_id}", summary="Найти похожие изображения по эмбеддингам")
def read_neighbors(
    dataset_id: UUID, image_id: UUID, session: SessionDep,
    run_id: UUID | None = None, top_k: Annotated[int, Query(ge=1, le=50)] = 8,
):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    run, images, matrix = load_analysis(session, dataset, run_id)
    index = next((i for i, image in enumerate(images) if image.id == image_id), None)
    if index is None:
        raise HTTPException(404, "Изображение отсутствует в этом анализе.")
    return {"run_id": run.id, "image": image_json(images[index]), "neighbors": neighbors(images, matrix, index, top_k)}


@router.get("/quality/similar-pairs", summary="Предложить пары визуально похожих изображений")
def read_similar_pairs(
    dataset_id: UUID, session: SessionDep, run_id: UUID | None = None,
    threshold: Annotated[float, Query(ge=0, le=1)] = 0.95,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    run, images, matrix = load_analysis(session, dataset, run_id)
    return {"run_id": run.id, "threshold": threshold, **similar_pairs(run, images, matrix, threshold, offset, limit)}


@router.get("/quality/label-candidates", summary="Предложить изображения для проверки меток")
def read_label_candidates(
    dataset_id: UUID, session: SessionDep, run_id: UUID | None = None,
    top_k: Annotated[int, Query(ge=2, le=30)] = 5,
    min_similarity: Annotated[float, Query(ge=0, le=1)] = 0.5,
    agreement: Annotated[float, Query(gt=0.5, le=1)] = 0.8,
    min_votes: Annotated[int, Query(ge=2, le=30)] = 2,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    if min_votes > top_k:
        raise HTTPException(422, "Минимум голосов не может превышать число соседей.")
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    run, images, matrix = load_analysis(session, dataset, run_id)
    return {"run_id": run.id, **label_candidates(
        run, images, matrix, top_k, min_similarity, agreement, min_votes, offset, limit,
    )}


@router.get("/reviews", summary="Получить актуальные решения по предложениям системы")
def read_reviews(dataset_id: UUID, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id)
    reviews = session.scalars(select(ReviewDecision).where(
        ReviewDecision.dataset_id == dataset_id,
        ReviewDecision.data_revision == dataset.data_revision,
    ))
    return {
        "data_revision": dataset.data_revision, "labels_revision": dataset.labels_revision,
        "decisions": {row.issue_key: row.decision for row in reviews
                      if not row.issue_key.startswith("label:") or row.labels_revision == dataset.labels_revision},
    }


@router.put("/reviews", summary="Подтвердить или отклонить предложение системы")
def save_review(dataset_id: UUID, payload: ReviewWrite, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    if (payload.expected_data_revision != dataset.data_revision
            or payload.expected_labels_revision != dataset.labels_revision):
        raise HTTPException(409, "Датасет изменился. Обновите предложения перед сохранением решения.")
    review = session.get(ReviewDecision, (dataset_id, payload.issue_key))
    if review is None:
        review = ReviewDecision(dataset_id=dataset_id, issue_key=payload.issue_key)
        session.add(review)
    review.decision = payload.decision
    review.data_revision = dataset.data_revision
    review.labels_revision = dataset.labels_revision
    session.commit()
    return {"issue_key": review.issue_key, "decision": review.decision}


@router.post("/quality/exact-duplicates/{sha256}/resolve", summary="Оставить одну копию из группы точных дубликатов")
def resolve_duplicates(dataset_id: UUID, sha256: str, payload: DuplicateResolve, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    images = list(session.scalars(select(ImageRecord).where(
        ImageRecord.dataset_id == dataset_id, ImageRecord.sha256 == sha256,
    )))
    if len(images) < 2 or payload.keep_image_id not in {image.id for image in images}:
        raise HTTPException(404, "Группа дубликатов или выбранная копия не найдена.")
    for image in images:
        image.excluded_from_export = image.id != payload.keep_image_id
    key = f"exact:{sha256}"
    review = session.get(ReviewDecision, (dataset_id, key))
    if review is None:
        review = ReviewDecision(dataset_id=dataset_id, issue_key=key)
        session.add(review)
    review.decision = "accepted"
    review.data_revision = dataset.data_revision
    review.labels_revision = dataset.labels_revision
    session.commit()
    return {"kept_image_id": payload.keep_image_id, "excluded_count": len(images) - 1}
