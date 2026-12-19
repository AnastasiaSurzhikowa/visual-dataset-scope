"""Загрузка, список и просмотр изображений датасета."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, Response
from fastapi.responses import FileResponse
from sqlalchemy import select, func

from backend.app.config import settings
from backend.app.image_import import import_images
from backend.app.models import ImageRecord
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.schemas import ImageImportRead, ImageRead
from backend.app.storage import ImageStorage


router = APIRouter(prefix="/api/datasets/{dataset_id}/images", tags=["Изображения"])


def get_storage() -> ImageStorage:
    return ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)


@router.post(
    "", response_model=ImageImportRead, summary="Загрузить изображения",
    description=(
        "Пакет до 100 файлов JPEG/PNG. Для каждого файла возвращается результат. "
        "Успешные файлы сохраняются даже при ошибках остальных. "
        "Повторные имена отклоняются, одинаковое содержимое под разными именами разрешено."
    ),
)
def upload_images(
    dataset_id: UUID,
    files: Annotated[list[UploadFile], File(description="Изображения JPEG/PNG", min_length=1, max_length=100)],
    session: SessionDep,
) -> ImageImportRead:
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    try:
        return import_images(session, dataset, files, get_storage())
    except OSError as exc:
        raise HTTPException(503, "Не удалось сохранить файлы в хранилище. Импорт отменён.") from exc


@router.get("", response_model=list[ImageRead], summary="Получить список изображений")
def list_images(
    dataset_id: UUID,
    session: SessionDep,
    response: Response,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[str, Query(max_length=200)] = "",
    label: Annotated[str | None, Query(min_length=1)] = None,
    unlabeled_only: bool = False,
    excluded: bool | None = None,
) -> list[ImageRecord]:
    get_dataset_or_404(session, dataset_id)
    if label is not None and unlabeled_only:
        raise HTTPException(400, "Выберите класс или изображения без метки.")
    conditions = [ImageRecord.dataset_id == dataset_id, ImageRecord.relative_path.icontains(q, autoescape=True)]
    if label is not None:
        conditions.append(ImageRecord.label == label)
    if unlabeled_only:
        conditions.append(ImageRecord.label.is_(None))
    if excluded is not None:
        conditions.append(ImageRecord.excluded_from_export == excluded)
    response.headers["X-Total-Count"] = str(session.scalar(select(func.count(ImageRecord.id)).where(*conditions)))
    statement = (
        select(ImageRecord).where(*conditions)
        .order_by(ImageRecord.created_at, ImageRecord.id).offset(offset).limit(limit)
    )
    return list(session.scalars(statement))


@router.get("/{image_id}/content", response_class=FileResponse, summary="Просмотреть изображение")
def read_image_content(dataset_id: UUID, image_id: UUID, session: SessionDep) -> FileResponse:
    image = session.scalar(select(ImageRecord).where(
        ImageRecord.id == image_id, ImageRecord.dataset_id == dataset_id,
    ))
    if image is None:
        raise HTTPException(404, "Изображение не найдено.")
    path = get_storage().path_for(image.storage_key)
    if not path.is_file():
        raise HTTPException(404, "Файл изображения отсутствует в хранилище.")
    return FileResponse(
        path, media_type="image/png" if path.suffix == ".png" else "image/jpeg",
        filename=str(image.id) + path.suffix, content_disposition_type="inline",
    )
