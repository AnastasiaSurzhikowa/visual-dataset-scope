"""Маршруты управления датасетами"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database import get_session
from backend.app.config import settings
from backend.app.models import Dataset, ImageRecord
from backend.app.schemas import (
    ClassCountRead,
    DatasetRead,
    DatasetStatsRead,
    DatasetWrite,
)
from backend.app.storage import ImageStorage


router = APIRouter(
    prefix="/api/datasets",
    tags=["Датасеты"],
)

SessionDep = Annotated[Session, Depends(get_session)]


def get_dataset_or_404(
    session: Session,
    dataset_id: UUID,
    *,
    lock: bool = False,
) -> Dataset:
    """Найти датасет или сообщить об отсутствии записи."""
    if lock:
        dataset = session.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    else:
        dataset = session.get(Dataset, dataset_id)

    if dataset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Датасет не найден.",
        )

    return dataset


@router.post(
    "",
    response_model=DatasetRead,
    status_code=status.HTTP_201_CREATED,
    summary="Создать датасет",
)
def create_dataset(
    payload: DatasetWrite,
    session: SessionDep,
) -> Dataset:
    """Сохранить новый датасет."""
    dataset = Dataset(**payload.model_dump())

    session.add(dataset)
    session.commit()
    session.refresh(dataset)

    return dataset


@router.get(
    "",
    response_model=list[DatasetRead],
    summary="Получить список датасетов",
)
def list_datasets(
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    q: Annotated[str, Query(max_length=200)] = "",
) -> list[Dataset]:
    """Получить страницу датасетов, начиная с последних созданных."""
    statement = (
        select(Dataset)
        .where(Dataset.name.icontains(q, autoescape=True))
        .order_by(Dataset.created_at.desc(), Dataset.id.desc())
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement).all())


@router.get(
    "/{dataset_id}",
    response_model=DatasetRead,
    summary="Получить датасет",
)
def read_dataset(
    dataset_id: UUID,
    session: SessionDep,
) -> Dataset:
    """Получить датасет по идентификатору."""
    return get_dataset_or_404(session, dataset_id)


@router.put(
    "/{dataset_id}",
    response_model=DatasetRead,
    summary="Изменить название и описание датасета",
)
def update_dataset(
    dataset_id: UUID,
    payload: DatasetWrite,
    session: SessionDep,
) -> Dataset:
    """Заменить название и описание датасета."""
    dataset = get_dataset_or_404(session, dataset_id)

    dataset.name = payload.name
    dataset.description = payload.description

    session.commit()
    session.refresh(dataset)

    return dataset


@router.delete(
    "/{dataset_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Удалить датасет",
)
def delete_dataset(
    dataset_id: UUID,
    session: SessionDep,
) -> Response:
    """Удалить запись о датасете."""
    dataset = session.scalar(select(Dataset).where(Dataset.id == dataset_id).with_for_update())
    if dataset is not None:
        session.delete(dataset)
        session.commit()

    # Сначала БД, затем файлы. Повторный DELETE убирает файлы и после сбоя очистки.
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    try:
        storage.remove_dataset(dataset_id)
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail="Запись удалена, но очистка файлов не завершена. Повторите DELETE с тем же id.",
        ) from exc
    if dataset is None:
        raise HTTPException(status_code=404, detail="Датасет не найден.")

    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.get(
    "/{dataset_id}/stats",
    response_model=DatasetStatsRead,
    summary="Получить статистику датасета",
)
def read_dataset_stats(
    dataset_id: UUID,
    session: SessionDep,
) -> DatasetStatsRead:
    """Посчитать статистику по сохранённым изображениям."""
    get_dataset_or_404(session, dataset_id)

    statement = (
        select(
            ImageRecord.label,
            func.count(ImageRecord.id).label("image_count"),
            func.sum(ImageRecord.size_bytes).label("total_bytes"),
        )
        .where(ImageRecord.dataset_id == dataset_id)
        .group_by(ImageRecord.label)
        .order_by(
            func.count(ImageRecord.id).desc(),
            ImageRecord.label.asc().nulls_last(),
        )
    )

    rows = session.execute(statement).all()

    total_images = sum(row.image_count for row in rows)

    unlabeled_images = sum(
        row.image_count
        for row in rows
        if row.label is None
    )

    classes_count = sum(
        1
        for row in rows
        if row.label is not None
    )

    total_size_bytes = sum(
        int(row.total_bytes or 0)
        for row in rows
    )

    distribution = [
        ClassCountRead(
            label=row.label,
            count=row.image_count,
        )
        for row in rows
    ]

    return DatasetStatsRead(
        dataset_id=dataset_id,
        total_images=total_images,
        labeled_images=total_images - unlabeled_images,
        unlabeled_images=unlabeled_images,
        classes_count=classes_count,
        total_size_bytes=total_size_bytes,
        class_distribution=distribution,
    )
