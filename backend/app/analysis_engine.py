"""Получение эмбеддингов изображений и координат PCA"""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
import time
from uuid import UUID

import numpy as np
from PIL import Image, ImageOps
from sklearn.decomposition import PCA
import torch
from torchvision.models import (
    MobileNet_V3_Small_Weights,
    mobilenet_v3_small,
)

from backend.app.config import PROJECT_ROOT, settings
from backend.app.storage import ImageStorage


class AnalysisError(RuntimeError):
    """Ошибка входных данных или обработки изображений."""


@dataclass(frozen=True)
class AnalysisImage:
    """Снимок данных изображения перед обработкой."""

    id: UUID
    relative_path: str
    storage_key: str
    label: str | None


@dataclass
class AnalysisOutput:
    """Результат вычислений в порядке входных изображений."""

    embeddings: np.ndarray
    coordinates: np.ndarray
    metrics: dict[str, int | float]


@lru_cache(maxsize=1)
def get_encoder():
    """Загрузить модель один раз на процесс обработчика."""
    torch.hub.set_dir(str(PROJECT_ROOT / "models" / "torch"))

    weights = MobileNet_V3_Small_Weights.IMAGENET1K_V1
    model = mobilenet_v3_small(weights=weights)

    # Получаем признаки вместо предсказаний классов ImageNet.
    model.classifier = torch.nn.Identity()
    model.eval()

    return model, weights.transforms()


def run_image_analysis(
    images: Sequence[AnalysisImage],
    batch_size: int = 8,
) -> AnalysisOutput:
    """Получить нормированные признаки и двумерную проекцию."""
    if len(images) < 2:
        raise AnalysisError(
            "Для анализа нужны минимум два изображения."
        )

    if not 1 <= batch_size <= 64:
        raise AnalysisError(
            "Размер пакета должен быть от 1 до 64."
        )

    total_started = time.perf_counter()

    model, transform = get_encoder()
    model_load_seconds = time.perf_counter() - total_started

    storage = ImageStorage(
        settings.storage_path,
        settings.max_image_bytes,
        settings.max_image_pixels,
    )

    embedding_started = time.perf_counter()
    embedding_batches = []

    for start in range(0, len(images), batch_size):
        tensors = []

        for image in images[start : start + batch_size]:
            path = storage.path_for(image.storage_key)

            try:
                with Image.open(
                    path,
                    formats=["JPEG", "PNG"],
                ) as source:
                    if (
                        source.width * source.height
                        > settings.max_image_pixels
                    ):
                        raise AnalysisError(
                            f"Изображение слишком велико: "
                            f"{image.relative_path}"
                        )

                    with ImageOps.exif_transpose(source).convert(
                        "RGB"
                    ) as prepared:
                        tensors.append(transform(prepared))

            except AnalysisError:
                raise
            except (
                OSError,
                ValueError,
                SyntaxError,
                Image.DecompressionBombError,
            ) as exc:
                raise AnalysisError(
                    f"Не удалось прочитать изображение: "
                    f"{image.relative_path}"
                ) from exc

        batch = torch.stack(tensors)

        with torch.inference_mode():
            features = model(batch)
            features = torch.nn.functional.normalize(
                features,
                p=2,
                dim=1,
            )

        embedding_batches.append(
            features.cpu().numpy()
        )

    embeddings = np.concatenate(
        embedding_batches,
        axis=0,
    ).astype(np.float32, copy=False)

    if not np.isfinite(embeddings).all():
        raise AnalysisError(
            "Модель вернула некорректные числовые значения."
        )

    embedding_seconds = (
        time.perf_counter() - embedding_started
    )

    projection_started = time.perf_counter()

    identical_embeddings = np.array_equal(
        embeddings,
        np.broadcast_to(
            embeddings[0],
            embeddings.shape,
        ),
    )

    if identical_embeddings:
        # Полностью одинаковые признаки располагаем в одной точке.
        coordinates = np.zeros(
            (len(images), 2),
            dtype=np.float32,
        )
    else:
        coordinates = PCA(
            n_components=2,
            svd_solver="full",
        ).fit_transform(embeddings)

    if not np.isfinite(coordinates).all():
        raise AnalysisError(
            "Не удалось получить корректные координаты карты."
        )

    projection_seconds = (
        time.perf_counter() - projection_started
    )

    return AnalysisOutput(
        embeddings=embeddings,
        coordinates=coordinates,
        metrics={
            "processed_count": len(images),
            "embedding_dimension": embeddings.shape[1],
            "model_load_seconds": round(model_load_seconds, 6),
            "embedding_seconds": round(embedding_seconds, 6),
            "projection_seconds": round(projection_seconds, 6),
            "total_seconds": round(
                time.perf_counter() - total_started,
                6,
            ),
        },
    )