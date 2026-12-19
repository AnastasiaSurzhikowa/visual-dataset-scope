"""Модели локальной базы данных"""

from datetime import datetime
from typing import Any
from uuid import UUID
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy import (
    Double,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Общая база моделей SQLAlchemy."""


class Dataset(Base):
    """Датасет изображений."""

    __tablename__ = "datasets"

    __table_args__ = (
        CheckConstraint(
            "name ~ '[^[:space:]]'",
            name="ck_datasets_name_not_blank",
        ),
        CheckConstraint(
            "data_revision >= 0",
            name="ck_datasets_data_revision_nonnegative",
        ),
        CheckConstraint(
            "labels_revision >= 0",
            name="ck_datasets_labels_revision_nonnegative",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("''"),
    )
    data_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    labels_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


class ImageRecord(Base):
    """Метаданные успешно загруженного изображения."""

    __tablename__ = "images"
    __table_args__ = (
        UniqueConstraint("dataset_id", "relative_path", name="uq_images_dataset_path"),
        UniqueConstraint("storage_key", name="uq_images_storage_key"),
        CheckConstraint("width > 0", name="ck_images_width_positive"),
        CheckConstraint("height > 0", name="ck_images_height_positive"),
        CheckConstraint("size_bytes > 0", name="ck_images_size_positive"),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    dataset_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str | None] = mapped_column(Text, nullable=True)
    sha256: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    excluded_from_export: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(),
    )

class AnalysisRun(Base):
    """Отдельный запуск анализа изображений датасета"""

    __tablename__ = "analysis_runs"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed')",
            name="ck_analysis_runs_status",
        ),
        CheckConstraint(
            "data_revision >= 0",
            name="ck_analysis_runs_data_revision_nonnegative",
        ),
        CheckConstraint(
            "labels_revision >= 0",
            name="ck_analysis_runs_labels_revision_nonnegative",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    dataset_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("datasets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'pending'"),
        index=True,
    )

    data_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    labels_revision: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )

    model_name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    weights_name: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    embeddings_key: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    metrics: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

class AnalysisItem(Base):
    """Результат анализа одного изображения."""

    __tablename__ = "analysis_items"

    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "embedding_index",
            name="uq_analysis_items_run_embedding_index",
        ),
        CheckConstraint(
            "embedding_index >= 0",
            name="ck_analysis_items_embedding_index_nonnegative",
        ),
    )

    run_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("analysis_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )

    image_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("images.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )

    embedding_index: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    pca_x: Mapped[float] = mapped_column(
        Double,
        nullable=False,
    )

    pca_y: Mapped[float] = mapped_column(
        Double,
        nullable=False,
    )

    label_snapshot: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )


class ReviewDecision(Base):
    """Решение пользователя по предложению системы в конкретной редакции."""

    __tablename__ = "review_decisions"
    __table_args__ = (
        CheckConstraint("decision IN ('accepted', 'dismissed')", name="ck_review_decision"),
    )

    dataset_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True,
    )
    issue_key: Mapped[str] = mapped_column(Text, primary_key=True)
    decision: Mapped[str] = mapped_column(Text, nullable=False)
    data_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    labels_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now(),
    )


class StabilityRun(Base):
    """Отдельный эксперимент с неизменяемым снимком исходных изображений."""
    __tablename__ = "stability_runs"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'running', 'completed', 'failed')", name="ck_stability_runs_status"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="ck_stability_runs_progress"),
    )
    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    dataset_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    source_run_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("analysis_runs.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"), index=True)
    data_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    labels_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    progress: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    stage: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    result_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
