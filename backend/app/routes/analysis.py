"""Создание запусков анализа и просмотр их состояния"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from backend.app.models import AnalysisItem, AnalysisRun, ImageRecord
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.schemas import (
    AnalysisMapPointRead,
    AnalysisMapRead,
    AnalysisRunCreate,
    AnalysisRunRead,
)


router = APIRouter(
    prefix="/api/datasets/{dataset_id}/analysis-runs",
    tags=["Анализ"],
)


@router.post(
    "",
    response_model=AnalysisRunRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Поставить анализ в очередь",
)
def create_analysis_run(
    dataset_id: UUID,
    payload: AnalysisRunCreate,
    session: SessionDep,
) -> AnalysisRun:
    """Создать задачу с параметрами и редакциями датасета."""
    dataset = get_dataset_or_404(
        session,
        dataset_id,
        lock=True,
    )

    active_run_id = session.scalar(
        select(AnalysisRun.id)
        .where(
            AnalysisRun.dataset_id == dataset_id,
            AnalysisRun.status.in_(["pending", "running"]),
        )
        .limit(1)
    )

    if active_run_id is not None:
        raise HTTPException(
            status_code=409,
            detail="У датасета уже есть ожидающий или выполняющийся анализ.",
        )

    image_count = session.scalar(
        select(func.count(ImageRecord.id))
        .where(ImageRecord.dataset_id == dataset_id)
    )

    if image_count < 2:
        raise HTTPException(
            status_code=400,
            detail="Для анализа и построения карты нужны минимум два изображения.",
        )

    run = AnalysisRun(
        dataset_id=dataset.id,
        status="pending",
        data_revision=dataset.data_revision,
        labels_revision=dataset.labels_revision,
        model_name="mobilenet_v3_small",
        weights_name="MobileNet_V3_Small_Weights.IMAGENET1K_V1",
        config={
            "batch_size": payload.batch_size,
            "device": "cpu",
            "preprocessing": {
                "exif_transpose": True,
                "color_mode": "RGB",
                "transform": "weights.transforms",
            },
            "normalize_embeddings": True,
            "projection": {
                "method": "PCA",
                "n_components": 2,
                "svd_solver": "full",
            },
        },
        metrics={},
    )

    session.add(run)
    session.commit()
    session.refresh(run)

    return run


@router.get(
    "",
    response_model=list[AnalysisRunRead],
    summary="Получить список запусков анализа",
)
def list_analysis_runs(
    dataset_id: UUID,
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[AnalysisRun]:
    """Показать запуски, начиная с последних созданных."""
    get_dataset_or_404(session, dataset_id)

    statement = (
        select(AnalysisRun)
        .where(AnalysisRun.dataset_id == dataset_id)
        .order_by(
            AnalysisRun.created_at.desc(),
            AnalysisRun.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )

    return list(session.scalars(statement))


@router.get(
    "/{run_id}",
    response_model=AnalysisRunRead,
    summary="Получить состояние запуска анализа",
)
def read_analysis_run(
    dataset_id: UUID,
    run_id: UUID,
    session: SessionDep,
) -> AnalysisRun:
    """Получить запуск, принадлежащий указанному датасету."""
    get_dataset_or_404(session, dataset_id)

    run = session.scalar(
        select(AnalysisRun).where(
            AnalysisRun.id == run_id,
            AnalysisRun.dataset_id == dataset_id,
        )
    )

    if run is None:
        raise HTTPException(
            status_code=404,
            detail="Запуск анализа не найден.",
        )

    return run

@router.get(
    "/{run_id}/map",
    response_model=AnalysisMapRead,
    summary="Получить точки карты PCA",
)
def read_analysis_map(
    dataset_id: UUID,
    run_id: UUID,
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
    label: Annotated[str | None, Query(min_length=1)] = None,
    unlabeled_only: bool = False,
) -> AnalysisMapRead:
    """Получить координаты и актуальные метки изображений."""
    if label is not None and unlabeled_only:
        raise HTTPException(
            status_code=400,
            detail=(
                "Укажите либо конкретную метку, "
                "либо фильтр изображений без метки."
            ),
        )

    # Согласуем проверку редакций и чтение точек с изменениями датасета.
    dataset = get_dataset_or_404(
        session,
        dataset_id,
        lock=True,
    )

    run = session.scalar(
        select(AnalysisRun).where(
            AnalysisRun.id == run_id,
            AnalysisRun.dataset_id == dataset_id,
        )
    )

    if run is None:
        raise HTTPException(
            status_code=404,
            detail="Запуск анализа не найден.",
        )

    if run.status != "completed":
        raise HTTPException(
            status_code=409,
            detail="Карта доступна после успешного завершения анализа.",
        )

    if run.data_revision != dataset.data_revision:
        raise HTTPException(
            status_code=409,
            detail=(
                "Состав изображений изменился после анализа. "
                "Выполните анализ повторно."
            ),
        )

    conditions = [
        AnalysisItem.run_id == run_id,
        ImageRecord.dataset_id == dataset_id,
    ]

    if label is not None:
        conditions.append(ImageRecord.label == label)

    if unlabeled_only:
        conditions.append(ImageRecord.label.is_(None))

    total_points = session.scalar(
        select(func.count())
        .select_from(AnalysisItem)
        .join(
            ImageRecord,
            AnalysisItem.image_id == ImageRecord.id,
        )
        .where(*conditions)
    )

    statement = (
        select(
            AnalysisItem.image_id,
            AnalysisItem.pca_x,
            AnalysisItem.pca_y,
            AnalysisItem.label_snapshot,
            ImageRecord.relative_path,
            ImageRecord.label.label("current_label"),
            ImageRecord.excluded_from_export,
        )
        .select_from(AnalysisItem)
        .join(
            ImageRecord,
            AnalysisItem.image_id == ImageRecord.id,
        )
        .where(*conditions)
        .order_by(AnalysisItem.embedding_index)
        .offset(offset)
        .limit(limit)
    )

    rows = session.execute(statement).all()

    points = [
        AnalysisMapPointRead(
            image_id=row.image_id,
            relative_path=row.relative_path,
            label=row.current_label,
            label_snapshot=row.label_snapshot,
            x=row.pca_x,
            y=row.pca_y,
            content_url=(
                f"/api/datasets/{dataset_id}"
                f"/images/{row.image_id}/content"
            ),
            excluded_from_export=row.excluded_from_export,
        )
        for row in rows
    ]

    return AnalysisMapRead(
        dataset_id=dataset_id,
        run_id=run_id,
        labels_changed_since_run=(
            dataset.labels_revision != run.labels_revision
        ),
        total_points=total_points,
        offset=offset,
        limit=limit,
        points=points,
    )