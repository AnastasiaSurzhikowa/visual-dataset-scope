"""Маршруты контроля качества датасета"""

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import func, select

from backend.app.models import ImageRecord
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.schemas import (
    ExactDuplicateGroupRead,
    ExactDuplicatesRead,
    ImageRead,
)


router = APIRouter(
    prefix="/api/datasets/{dataset_id}/quality",
    tags=["Контроль качества"],
)


@router.get(
    "/exact-duplicates",
    response_model=ExactDuplicatesRead,
    summary="Найти точные дубликаты",
)
def read_exact_duplicates(
    dataset_id: UUID,
    session: SessionDep,
) -> ExactDuplicatesRead:
    """Объединить одинаковые файлы по сохранённому SHA-256."""
    get_dataset_or_404(session, dataset_id)

    # Находим хеши, встречающиеся в этом датасете несколько раз
    duplicate_hashes = (
        select(ImageRecord.sha256)
        .where(ImageRecord.dataset_id == dataset_id)
        .group_by(ImageRecord.sha256)
        .having(func.count(ImageRecord.id) > 1)
    )

    # Получаем изображения только из найденных групп
    statement = (
        select(ImageRecord)
        .where(
            ImageRecord.dataset_id == dataset_id,
            ImageRecord.sha256.in_(duplicate_hashes),
        )
        .order_by(
            ImageRecord.sha256,
            ImageRecord.relative_path,
            ImageRecord.id,
        )
    )

    grouped: dict[str, list[ImageRead]] = {}

    for image in session.scalars(statement):
        grouped.setdefault(image.sha256, []).append(
            ImageRead.model_validate(image)
        )

    groups = [
        ExactDuplicateGroupRead(
            sha256=hash_value,
            images=images,
        )
        for hash_value, images in grouped.items()
    ]

    images_in_groups = sum(
        len(group.images)
        for group in groups
    )

    return ExactDuplicatesRead(
        dataset_id=dataset_id,
        groups_count=len(groups),
        images_in_groups=images_in_groups,
        extra_copies_count=images_in_groups - len(groups),
        groups=groups,
    )