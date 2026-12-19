"""Экспорт согласованного снимка датасета в ZIP."""

import csv
import io
import json
from pathlib import Path
import tempfile
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import select
from starlette.background import BackgroundTask

from backend.app.config import settings
from backend.app.models import ImageRecord, ReviewDecision
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.storage import ImageStorage, normalize_image_name

router = APIRouter(prefix="/api/datasets/{dataset_id}", tags=["Экспорт"])


def csv_bytes(rows):
    stream = io.StringIO(newline="")
    csv.writer(stream).writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


@router.get("/export", summary="Скачать ZIP с изображениями и актуальной разметкой")
def export_dataset(dataset_id: UUID, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    images = list(session.scalars(select(ImageRecord).where(
        ImageRecord.dataset_id == dataset_id,
    ).order_by(ImageRecord.relative_path)))
    included = [image for image in images if not image.excluded_from_export]
    if not included:
        raise HTTPException(400, "В датасете нет изображений, включённых в экспорт.")
    reviews = list(session.scalars(select(ReviewDecision).where(ReviewDecision.dataset_id == dataset_id)))
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    with tempfile.NamedTemporaryFile(prefix="vds-export-", suffix=".zip", delete=False) as temporary:
        path = Path(temporary.name)
    try:
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            for image in included:
                original = storage.path_for(image.storage_key)
                if not original.is_file():
                    raise HTTPException(409, f"Файл недоступен: {image.relative_path}. Экспорт отменён.")
                filename = normalize_image_name(image.relative_path)
                archive.write(original, f"images/{filename}")
            archive.writestr("labels.csv", csv_bytes([
                ["filename", "label"], *[[image.relative_path, image.label or ""] for image in included],
            ]))
            archive.writestr("excluded.csv", csv_bytes([
                ["filename", "label"],
                *[[image.relative_path, image.label or ""] for image in images if image.excluded_from_export],
            ]))
            archive.writestr("manifest.json", json.dumps({
                "dataset_id": str(dataset.id), "name": dataset.name, "description": dataset.description,
                "data_revision": dataset.data_revision, "labels_revision": dataset.labels_revision,
                "exported_count": len(included), "excluded_count": len(images) - len(included),
                "images": [{"id": str(image.id), "filename": image.relative_path, "sha256": image.sha256,
                            "label": image.label} for image in included],
                "reviews": [{"issue_key": review.issue_key, "decision": review.decision,
                             "data_revision": review.data_revision, "labels_revision": review.labels_revision,
                             "updated_at": review.updated_at.isoformat()} for review in reviews],
            }, ensure_ascii=False, indent=2))
        # После формирования архива блокировка датасета больше не требуется.
        session.commit()
        return FileResponse(path, media_type="application/zip", filename=f"dataset-{dataset_id}.zip",
                            background=BackgroundTask(path.unlink, missing_ok=True))
    except Exception:
        path.unlink(missing_ok=True)
        raise
