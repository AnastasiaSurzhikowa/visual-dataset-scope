"""Первый прототип визуального исследования датасета изображений"""
import hashlib
import argparse
import csv
import time
from html import escape
from pathlib import Path

import numpy as np
import plotly.graph_objects as go
import torch
from PIL import Image, ImageOps, UnidentifiedImageError
from sklearn.decomposition import PCA
from sklearn.neighbors import NearestNeighbors
from torchvision.models import (
    MobileNet_V3_Small_Weights,
    mobilenet_v3_small,
)


def extract_embeddings(paths, model, transform, batch_size):
    """Прочитать изображения пакетами и получить нормированные признаки"""
    valid_paths = []
    embedding_batches = []

    for start in range(0, len(paths), batch_size):
        batch_images = []
        batch_paths = []

        for path in paths[start : start + batch_size]:
            try:
                with Image.open(path) as image:
                    image = ImageOps.exif_transpose(image).convert("RGB")
                    batch_images.append(transform(image))
                batch_paths.append(path)
            except (
                UnidentifiedImageError,
                OSError,
                Image.DecompressionBombError,
            ) as error:
                print(f"Пропущен файл {path.name}: {error}")

        if batch_images:
            batch = torch.stack(batch_images)

            with torch.inference_mode():
                features = model(batch)
                features = torch.nn.functional.normalize(
                    features, p=2, dim=1
                )

            embedding_batches.append(features.cpu().numpy())
            valid_paths.extend(batch_paths)

        checked = min(start + batch_size, len(paths))
        print(f"Проверено файлов: {checked}/{len(paths)}")

    if len(valid_paths) < 2:
        raise SystemExit(
            "Для анализа нужны минимум два читаемых изображения."
        )

    embeddings = np.concatenate(embedding_batches, axis=0)
    return valid_paths, embeddings


def save_exact_duplicates(paths, input_dir, output_dir):
    """Найти одинаковые файлы по SHA-256 и сохранить группы копий."""
    groups = {}

    for path in paths:
        with path.open("rb") as file:
            checksum = hashlib.file_digest(file, "sha256").hexdigest()

        filename = path.relative_to(input_dir).as_posix()
        groups.setdefault(checksum, []).append(filename)

    group_count = 0
    extra_copies = 0

    with (output_dir / "duplicates.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(["group_id", "filename", "sha256", "group_size"])

        for checksum, filenames in groups.items():
            if len(filenames) < 2:
                continue

            group_count += 1
            extra_copies += len(filenames) - 1

            for filename in filenames:
                writer.writerow(
                    [group_count, filename, checksum, len(filenames)]
                )

    print(f"Групп точных дубликатов: {group_count}")
    print(f"Дополнительных копий в группах: {extra_copies}")

def main():
    parser = argparse.ArgumentParser(
        description="Извлечение признаков, поиск сходства и карта изображений."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        required=True,
        help="Папка с изображениями.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("outputs/prototype"),
        help="Папка для результатов.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=8,
        help="Количество изображений в одном пакете.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=3,
        help="Количество похожих примеров для каждого изображения.",
    )
    args = parser.parse_args()

    if args.batch_size < 1 or args.top_k < 1:
        parser.error("--batch-size и --top-k должны быть положительными.")

    input_dir = args.input_dir.resolve()
    if not input_dir.is_dir():
        parser.error(f"Папка с изображениями отсутствует: {input_dir}")

    extensions = {".jpg", ".jpeg", ".png"}
    paths = sorted(
        path
        for path in input_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in extensions
    )
    if len(paths) < 2:
        parser.error("В папке должны находиться минимум два изображения.")

    print(f"Найдено изображений: {len(paths)}")

    # Веса сохраняются внутри проекта в папке, исключённой из Git
    project_dir = Path(__file__).resolve().parents[1]
    torch.hub.set_dir(str(project_dir / "models" / "torch"))

    print("Загрузка предобученной MobileNetV3 Small...")
    weights = MobileNet_V3_Small_Weights.IMAGENET1K_V1
    model = mobilenet_v3_small(weights=weights)

    # Вместо выходного классификатора получаем признаки изображения
    model.classifier = torch.nn.Identity()
    model.eval()
    transform = weights.transforms()

    started = time.perf_counter()
    valid_paths, embeddings = extract_embeddings(
        paths, model, transform, args.batch_size
    )
    embedding_seconds = time.perf_counter() - started

    names = [
        path.relative_to(input_dir).as_posix()
        for path in valid_paths
    ]

    # Проекция используется для визуального просмотра
    coordinates = PCA(
        n_components=2,
        svd_solver="full",
    ).fit_transform(embeddings)

    # Сходство рассчитывается в исходном пространстве признаков
    top_k = min(args.top_k, len(valid_paths) - 1)
    search = NearestNeighbors(
        n_neighbors=top_k + 1,
        metric="cosine",
        algorithm="brute",
    )
    search.fit(embeddings)
    distances, indices = search.kneighbors(embeddings)

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    np.save(output_dir / "embeddings.npy", embeddings)
    save_exact_duplicates(valid_paths, input_dir, output_dir)

    # Номер строки связывает изображение с его эмбеддингом
    with (output_dir / "images.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(["index", "filename", "pca_x", "pca_y"])
        for index, name in enumerate(names):
            writer.writerow(
                [index, name, *coordinates[index].tolist()]
            )

    with (output_dir / "neighbors.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as file:
        writer = csv.writer(file)
        writer.writerow(
            ["filename", "neighbor", "rank", "cosine_similarity"]
        )

        for query_index, name in enumerate(names):
            neighbors = [
                (int(index), float(distance))
                for index, distance in zip(
                    indices[query_index], distances[query_index]
                )
                if index != query_index
            ][:top_k]

            for rank, (neighbor_index, distance) in enumerate(
                neighbors, start=1
            ):
                similarity = float(np.clip(1.0 - distance, -1.0, 1.0))
                writer.writerow(
                    [
                        name,
                        names[neighbor_index],
                        rank,
                        round(similarity, 6),
                    ]
                )

    figure = go.Figure(
        go.Scattergl(
            x=coordinates[:, 0].tolist(),
            y=coordinates[:, 1].tolist(),
            mode="markers",
            text=[escape(name) for name in names],
            hovertemplate="%{text}<extra></extra>",
            marker={"size": 10, "color": "#2563eb", "opacity": 0.8},
        )
    )
    figure.update_layout(
        title="Карта сходства изображений — MobileNetV3 Small и PCA",
        xaxis_title="Первая главная компонента",
        yaxis_title="Вторая главная компонента",
        template="plotly_white",
        dragmode="lasso",
    )
    figure.write_html(
        str(output_dir / "map.html"),
        include_plotlyjs=True,
        config={"displaylogo": False, "responsive": True},
    )

    print(f"\nУспешно обработано: {len(valid_paths)}")
    print(f"Размерность эмбеддинга: {embeddings.shape[1]}")
    print(f"Извлечение признаков: {embedding_seconds:.2f} с")
    print(f"Результаты сохранены: {output_dir}")


if __name__ == "__main__":
    main()