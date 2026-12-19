"""Схемы входных и выходных данных API"""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


DatasetName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
    ),
]


class DatasetWrite(BaseModel):
    """Данные для создания или редактирования датасета."""

    model_config = ConfigDict(extra="forbid")

    name: DatasetName = Field(
        description="Название датасета.",
    )
    description: str = Field(
        default="",
        description="Описание датасета.",
    )


class DatasetRead(BaseModel):
    """Сохранённый датасет."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str
    data_revision: int
    labels_revision: int
    created_at: datetime
    updated_at: datetime


class ImageRead(BaseModel):
    """Характеристики изображения без внутреннего пути хранилища."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    relative_path: str
    label: str | None
    sha256: str
    width: int
    height: int
    size_bytes: int
    excluded_from_export: bool
    created_at: datetime


class ImportErrorRead(BaseModel):
    filename: str
    code: str
    message: str


class ImageImportRead(BaseModel):
    dataset_id: UUID
    data_revision: int
    uploaded_count: int
    rejected_count: int
    images: list[ImageRead]
    errors: list[ImportErrorRead]

class LabelImportErrorRead(BaseModel):
    """Ошибка отдельной строки CSV."""

    row: int
    filename: str
    code: str
    message: str


class LabelImportRead(BaseModel):
    """Результат загрузки меток."""

    dataset_id: UUID
    labels_revision: int
    total_rows: int
    updated_count: int
    unchanged_count: int
    rejected_count: int
    errors: list[LabelImportErrorRead]

class ClassCountRead(BaseModel):
    """Количество изображений с одной меткой."""

    label: str | None
    count: int


class DatasetStatsRead(BaseModel):
    """Сводная статистика датасета."""

    dataset_id: UUID
    total_images: int
    labeled_images: int
    unlabeled_images: int
    classes_count: int
    total_size_bytes: int
    class_distribution: list[ClassCountRead]

class ExactDuplicateGroupRead(BaseModel):
    """Группа файлов с одинаковым содержимым."""

    sha256: str
    images: list[ImageRead]


class ExactDuplicatesRead(BaseModel):
    """Результат поиска точных дубликатов."""

    dataset_id: UUID
    groups_count: int
    images_in_groups: int
    extra_copies_count: int
    groups: list[ExactDuplicateGroupRead]

class AnalysisRunCreate(BaseModel):
    """Параметры нового запуска анализа."""

    model_config = ConfigDict(extra="forbid")

    batch_size: int = Field(
        default=8,
        ge=1,
        le=64,
        description="Количество изображений, обрабатываемых одновременно.",
    )


class AnalysisRunRead(BaseModel):
    """Состояние и параметры запуска анализа."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    dataset_id: UUID
    status: Literal["pending", "running", "completed", "failed"]
    data_revision: int
    labels_revision: int
    model_name: str
    weights_name: str
    config: dict[str, Any]
    metrics: dict[str, Any]
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

class AnalysisMapPointRead(BaseModel):
    """Точка изображения на карте PCA."""

    image_id: UUID
    relative_path: str
    label: str | None
    label_snapshot: str | None
    x: float
    y: float
    content_url: str
    excluded_from_export: bool


class AnalysisMapRead(BaseModel):
    """Страница точек карты завершённого анализа."""

    dataset_id: UUID
    run_id: UUID
    labels_changed_since_run: bool
    total_points: int
    offset: int
    limit: int
    points: list[AnalysisMapPointRead]


class ImagePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    excluded_from_export: bool | None = None


class BulkImagePatch(ImagePatch):
    image_ids: list[UUID] = Field(min_length=1, max_length=1000)


class ReviewWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_key: str = Field(pattern=r"^(exact|similar|label):[a-zA-Z0-9:_-]{1,190}$")
    decision: Literal["accepted", "dismissed"]
    expected_data_revision: int = Field(ge=0)
    expected_labels_revision: int = Field(ge=0)


class DuplicateResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keep_image_id: UUID
