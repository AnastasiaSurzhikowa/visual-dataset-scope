"""Проверка изображений и файловое хранилище."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path, PurePosixPath
import shutil
from struct import error as StructError
import warnings
from typing import BinaryIO
from uuid import UUID, uuid4

from PIL import Image, UnidentifiedImageError


class ImageValidationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def normalize_image_name(filename: str) -> str:
    """Сохранить относительное имя, исключив выход за корень коллекции."""
    normalized = filename.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not normalized
        or any(part in {"", ".", ".."} for part in parts)
        or ":" in normalized
        or any(ord(char) < 32 for char in normalized)
    ):
        raise ImageValidationError("invalid_filename", "Недопустимый относительный путь файла.")
    return PurePosixPath(normalized).as_posix()


@dataclass(frozen=True)
class StoredImage:
    id: UUID
    storage_key: str
    sha256: str
    width: int
    height: int
    size_bytes: int


class ImageStorage:
    def __init__(self, root: Path, max_bytes: int, max_pixels: int):
        self.root = root.resolve()
        self.max_bytes = max_bytes
        self.max_pixels = max_pixels

    def path_for(self, storage_key: str) -> Path:
        path = (self.root / storage_key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("Путь файла находится вне хранилища.")
        return path

    def save(self, dataset_id: UUID, filename: str, source: BinaryIO) -> StoredImage:
        """Скопировать файл порциями и проверить содержимое до публикации."""
        filename = normalize_image_name(filename)
        suffix = PurePosixPath(filename).suffix.lower()
        expected_format = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG"}.get(suffix)
        if expected_format is None:
            raise ImageValidationError("unsupported_format", "Поддерживаются только JPEG и PNG.")

        image_id = uuid4()
        storage_key = f"{dataset_id}/{image_id}{suffix}"
        destination = self.path_for(storage_key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_suffix(destination.suffix + ".part")
        digest = sha256()
        size = 0
        try:
            source.seek(0)
            with temporary.open("xb") as output:
                while chunk := source.read(min(1024 * 1024, self.max_bytes - size + 1)):
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise ImageValidationError(
                            "file_too_large", f"Размер файла превышает {self.max_bytes} байт.",
                        )
                    digest.update(chunk)
                    output.write(chunk)

            if not size:
                raise ImageValidationError("empty_file", "Файл пуст.")

            width, height = self._validate(temporary, expected_format)
            temporary.replace(destination)
            return StoredImage(image_id, storage_key, digest.hexdigest(), width, height, size)
        finally:
            temporary.unlink(missing_ok=True)

    def _validate(self, path: Path, expected_format: str) -> tuple[int, int]:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path, formats=["JPEG", "PNG"]) as image:
                    if image.format != expected_format:
                        raise ImageValidationError(
                            "format_mismatch", "Содержимое файла не соответствует расширению.",
                        )
                    width, height = image.size
                    if width * height > self.max_pixels:
                        raise ImageValidationError(
                            "too_many_pixels", f"Изображение превышает {self.max_pixels} пикселей.",
                        )
                    if getattr(image, "n_frames", 1) != 1:
                        raise ImageValidationError(
                            "animated_image", "Анимированные изображения не поддерживаются.",
                        )
                    image.verify()
                # verify проверяет структуру, load — декодирование пикселей.
                with Image.open(path, formats=["JPEG", "PNG"]) as image:
                    image.load()
            return width, height
        except ImageValidationError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ImageValidationError("too_many_pixels", "Изображение слишком велико.") from exc
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError, EOFError, StructError) as exc:
            raise ImageValidationError("invalid_image", "Файл повреждён или не является изображением JPEG/PNG.") from exc

    def remove(self, storage_key: str) -> None:
        self.path_for(storage_key).unlink(missing_ok=True)

    def remove_dataset(self, dataset_id: UUID) -> None:
        directory = self.path_for(str(dataset_id))
        try:
            shutil.rmtree(directory)
        except FileNotFoundError:
            pass
