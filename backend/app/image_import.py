"""Транзакционный импорт проверенных изображений."""

from collections.abc import Sequence
import logging
from typing import BinaryIO, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models import Dataset, ImageRecord
from backend.app.schemas import ImageImportRead, ImageRead, ImportErrorRead
from backend.app.storage import ImageStorage, ImageValidationError, normalize_image_name


logger = logging.getLogger(__name__)


class IncomingFile(Protocol):
    filename: str | None
    file: BinaryIO


def import_images(
    session: Session,
    dataset: Dataset,
    files: Sequence[IncomingFile],
    storage: ImageStorage,
) -> ImageImportRead:
    """Сохранить пакет; при сбое БД удалить созданные файлы.

    Вызывающая сторона блокирует строку датасета до завершения транзакции.
    Ошибка отдельного файла включается в отчёт и не отменяет корректные файлы.
    """
    images = []
    errors = []
    stored_keys = []
    # Проверяем только имена текущего пакета, не загружаем весь датасет в память.
    names = set()
    try:
        for upload in files:
            original_name = upload.filename or ""
            try:
                filename = normalize_image_name(original_name)
                existing = session.scalar(
                    select(ImageRecord.id).where(
                        ImageRecord.dataset_id == dataset.id,
                        ImageRecord.relative_path == filename,
                    )
                )
                if filename in names or existing is not None:
                    raise ImageValidationError(
                        "duplicate_filename", "Файл с таким именем уже есть в датасете или пакете.",
                    )
                stored = storage.save(dataset.id, filename, upload.file)
            except ImageValidationError as exc:
                errors.append(ImportErrorRead(filename=original_name, code=exc.code, message=str(exc)))
                continue

            stored_keys.append(stored.storage_key)
            names.add(filename)
            record = ImageRecord(
                id=stored.id, dataset_id=dataset.id, relative_path=filename,
                storage_key=stored.storage_key, sha256=stored.sha256,
                width=stored.width, height=stored.height, size_bytes=stored.size_bytes,
            )
            session.add(record)
            images.append(record)

        if images:
            dataset.data_revision += 1
        session.flush()
        # Формируем ответ до commit: ошибка сериализации также откатит импорт.
        report = ImageImportRead(
            dataset_id=dataset.id, data_revision=dataset.data_revision,
            uploaded_count=len(images), rejected_count=len(errors),
            images=[ImageRead.model_validate(image) for image in images], errors=errors,
        )
        session.commit()
        return report
    except Exception:
        session.rollback()
        for key in stored_keys:
            try:
                storage.remove(key)
            except OSError:
                logger.exception("Не удалось удалить файл после отката импорта: %s", key)
        raise
