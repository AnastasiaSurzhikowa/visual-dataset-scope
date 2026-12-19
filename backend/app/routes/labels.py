"""Загрузка меток изображений из CSV"""

import csv
from io import StringIO
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, UploadFile
from sqlalchemy import select

from backend.app.models import ImageRecord
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.schemas import LabelImportErrorRead, LabelImportRead
from backend.app.storage import (
    ImageValidationError,
    normalize_image_name,
)


router = APIRouter(
    prefix="/api/datasets/{dataset_id}/labels",
    tags=["Метки"],
)

MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_CSV_ROWS = 10_000


def parse_labels_csv(
    file: UploadFile,
) -> tuple[
    list[tuple[int, str, str]],
    list[LabelImportErrorRead],
    int,
]:
    """Проверить CSV до изменения базы данных."""
    if not (file.filename or "").lower().endswith(".csv"):
        raise HTTPException(400, "Нужен файл с расширением .csv.")

    content = file.file.read(MAX_CSV_BYTES + 1)

    if len(content) > MAX_CSV_BYTES:
        raise HTTPException(413, "Размер CSV превышает 5 МиБ.")

    try:
        # utf-8-sig поддерживает обычный UTF-8 и UTF-8 с BOM.
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            400,
            "CSV должен быть сохранён в кодировке UTF-8.",
        ) from exc

    records = []
    errors = []
    seen = set()
    total_rows = 0

    try:
        reader = csv.reader(StringIO(text, newline=""), strict=True)
        header = [value.strip() for value in next(reader, [])]

        if len(header) != 2 or set(header) != {"filename", "label"}:
            raise HTTPException(
                400,
                "CSV должен содержать две колонки: filename,label. "
                "Разделитель — запятая.",
            )

        filename_index = header.index("filename")
        label_index = header.index("label")

        for values in reader:
            # Пропускаем полностью пустые строки.
            if not values:
                continue

            total_rows += 1
            row_number = reader.line_num

            if total_rows > MAX_CSV_ROWS:
                raise HTTPException(
                    413,
                    "CSV содержит больше 10 000 строк данных.",
                )

            if len(values) != 2:
                errors.append(
                    LabelImportErrorRead(
                        row=row_number,
                        filename="",
                        code="invalid_row",
                        message="В строке должно быть ровно два значения.",
                    )
                )
                continue

            original_name = values[filename_index]
            label = values[label_index].strip()

            try:
                filename = normalize_image_name(original_name)
            except ImageValidationError as exc:
                errors.append(
                    LabelImportErrorRead(
                        row=row_number,
                        filename=original_name,
                        code=exc.code,
                        message=str(exc),
                    )
                )
                continue

            if not label or "\x00" in label:
                errors.append(
                    LabelImportErrorRead(
                        row=row_number,
                        filename=filename,
                        code="invalid_label",
                        message=(
                            "Метка должна быть непустой "
                            "и не содержать нулевой символ."
                        ),
                    )
                )
                continue

            if filename in seen:
                errors.append(
                    LabelImportErrorRead(
                        row=row_number,
                        filename=filename,
                        code="duplicate_filename",
                        message="Имя изображения повторяется в CSV.",
                    )
                )
                continue

            seen.add(filename)
            records.append((row_number, filename, label))

    except csv.Error as exc:
        raise HTTPException(
            400,
            "Не удалось разобрать CSV. Проверьте разделители и кавычки.",
        ) from exc

    if total_rows == 0:
        raise HTTPException(400, "CSV не содержит строк данных.")

    return records, errors, total_rows


@router.post(
    "/import",
    response_model=LabelImportRead,
    summary="Загрузить метки из CSV",
    description=(
        "CSV в UTF-8 с колонками filename,label и разделителем-запятой. "
        "Существующие метки заменяются значениями из CSV. "
        "Ошибки отдельных строк включаются в отчёт."
    ),
)
def upload_labels(
    dataset_id: UUID,
    file: Annotated[UploadFile, File(description="CSV с метками")],
    session: SessionDep,
) -> LabelImportRead:
    records, errors, total_rows = parse_labels_csv(file)

    dataset = get_dataset_or_404(
        session,
        dataset_id,
        lock=True,
    )

    try:
        filenames = [filename for _, filename, _ in records]

        statement = select(ImageRecord).where(
            ImageRecord.dataset_id == dataset_id,
            ImageRecord.relative_path.in_(filenames),
        )

        images = {
            image.relative_path: image
            for image in session.scalars(statement)
        }

        updated_count = 0
        unchanged_count = 0

        for row_number, filename, label in records:
            image = images.get(filename)

            if image is None:
                errors.append(
                    LabelImportErrorRead(
                        row=row_number,
                        filename=filename,
                        code="image_not_found",
                        message="Изображение отсутствует в этом датасете.",
                    )
                )
                continue

            if image.label == label:
                unchanged_count += 1
                continue

            image.label = label
            updated_count += 1

        # Редакция увеличивается один раз за пакет,
        # только если хотя бы одна метка изменилась.
        if updated_count > 0:
            dataset.labels_revision += 1

        session.flush()

        report = LabelImportRead(
            dataset_id=dataset.id,
            labels_revision=dataset.labels_revision,
            total_rows=total_rows,
            updated_count=updated_count,
            unchanged_count=unchanged_count,
            rejected_count=len(errors),
            errors=sorted(errors, key=lambda error: error.row),
        )

        session.commit()
        return report

    except Exception:
        session.rollback()
        raise