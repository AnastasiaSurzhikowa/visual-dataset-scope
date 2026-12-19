"""Управляемые воздействия и метрики устойчивости эмбеддингов."""

import io
import time

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from sklearn.decomposition import PCA
from backend.app.stability_metrics import geometry_metrics, class_neighborhood_matrix

TRANSFORMS = {
    "brightness": {"name": "Затемнение", "values": [0.8, 0.55, 0.3], "unit": "brightness_factor"},
    "grayscale": {"name": "Удаление цвета", "values": [0.35, 0.7, 1.0], "unit": "grayscale_mix"},
    "blur": {"name": "Размытие", "values": [0.005, 0.012, 0.025], "unit": "radius_fraction_of_short_side"},
    "jpeg": {"name": "Сжатие JPEG", "values": [60, 30, 10], "unit": "jpeg_quality"},
}


def transform_config(kind, severity):
    if kind not in TRANSFORMS or severity not in (1, 2, 3):
        raise ValueError("Неизвестное воздействие или степень (1–3).")
    spec = TRANSFORMS[kind]
    return {"kind": kind, "name": spec["name"], "severity": severity,
            "value": spec["values"][severity - 1], "unit": spec["unit"], "version": 1}


def perturb_image(image, spec):
    """Новая RGB-копия. Используется одинаково при анализе и предпросмотре."""
    kind, value = spec["kind"], spec["value"]
    if kind == "brightness":
        return ImageEnhance.Brightness(image).enhance(float(value))
    if kind == "grayscale":
        with ImageOps.grayscale(image).convert("RGB") as gray:
            return Image.blend(image, gray, float(value))
    if kind == "blur":
        return image.filter(ImageFilter.GaussianBlur(radius=float(value) * min(image.size)))
    if kind == "jpeg":
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=int(value), subsampling=2, optimize=False)
        buffer.seek(0)
        with Image.open(buffer) as compressed:
            return compressed.convert("RGB")
    raise ValueError("Неизвестное воздействие.")


def normalized(matrix):
    matrix = np.asarray(matrix, dtype=np.float32)
    if matrix.ndim != 2 or not np.isfinite(matrix).all():
        raise ValueError("Некорректная матрица признаков.")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    if np.any(norms <= np.finfo(np.float32).eps):
        raise ValueError("Обнаружены нулевые эмбеддинги: сравнение не определено.")
    return matrix / norms


def neighbor_indices(matrix, index, hashes, k):
    """Не учитывать себя, свои точные копии и повторные голоса одной SHA-группы."""
    scores = np.clip(matrix @ matrix[index], -1, 1)
    seen = {hashes[index]}
    result = []
    for other in np.argsort(-scores, kind="stable"):
        other = int(other)
        if hashes[other] in seen:
            continue
        seen.add(hashes[other])
        result.append({"index": other, "similarity": float(scores[other])})
        if len(result) >= k:
            break
    return result


def _average(values):
    values = [v for v in values if v is not None]
    return float(np.mean(values)) if values else None


def compare_embeddings(before, after, images, top_k, progress=None):
    """Сопоставить строки по одному порядку; PCA обучается только на before."""
    before, after = normalized(before), normalized(after)
    if before.shape != after.shape or len(images) != len(before) or len(before) < 2:
        raise ValueError("Для сравнения нужны одинаковые матрицы минимум двух изображений.")
    started = time.perf_counter()
    hashes = [item["sha256"] for item in images]
    labels = [item.get("label_snapshot") for item in images]
    if np.array_equal(before, np.broadcast_to(before[0], before.shape)):
        raise ValueError("Исходные признаки одинаковы у всех изображений: карта устойчивости не определена.")
    projection = PCA(n_components=2, svd_solver="full").fit(before)
    original_xy, changed_xy = projection.transform(before), projection.transform(after)
    similarity = np.clip(np.sum(before * after, axis=1), -1, 1)
    points = []
    for index, image in enumerate(images):
        original = neighbor_indices(before, index, hashes, top_k)
        changed = neighbor_indices(after, index, hashes, top_k)
        original_ids = {hashes[row["index"]] for row in original}
        changed_ids = {hashes[row["index"]] for row in changed}
        retained = len(original_ids & changed_ids) / len(original_ids) if original_ids else None
        def agreement(items):
            known = [row for row in items if labels[row["index"]] is not None]
            return sum(labels[row["index"]] == labels[index] for row in known) / len(known) if known and labels[index] is not None else None
        points.append({**image, "x": float(original_xy[index, 0]), "y": float(original_xy[index, 1]),
                       "after_x": float(changed_xy[index, 0]), "after_y": float(changed_xy[index, 1]),
                       "embedding_cosine": float(similarity[index]), "cosine_distance": float(1 - similarity[index]),
                       "projection_shift": float(np.linalg.norm(changed_xy[index] - original_xy[index])),
                       "neighbor_count": len(original), "neighbor_retention": retained,
                       "class_agreement_before": agreement(original), "class_agreement_after": agreement(changed),
                       "neighbors_before": original, "neighbors_after": changed})
        if progress and ((index + 1) % 25 == 0 or index + 1 == len(images)):
            progress(index + 1, len(images), "neighbors")
    classes = []
    for label in sorted(set(labels), key=lambda value: (value is None, value or "")):
        subset = [p for p in points if p["label_snapshot"] == label]
        classes.append({"label": label, "count": len(subset),
                        "neighbor_retention": _average([p["neighbor_retention"] for p in subset]),
                        "neighbor_retention_p10": float(np.percentile([p["neighbor_retention"] for p in subset if p["neighbor_retention"] is not None], 10, method="linear")) if any(p["neighbor_retention"] is not None for p in subset) else None,
                        "embedding_cosine": _average([p["embedding_cosine"] for p in subset]),
                        "class_agreement_before": _average([p["class_agreement_before"] for p in subset]),
                        "class_agreement_after": _average([p["class_agreement_after"] for p in subset])})
    retention = [p["neighbor_retention"] for p in points]
    if progress:
        progress(0, 1, "metrics")
    geometry = geometry_metrics(before, after, original_xy, changed_xy, images, top_k)
    neighborhood = class_neighborhood_matrix(points)
    metrics = {"processed_count": len(images), "embedding_dimension": before.shape[1], "top_k": top_k,
               "neighbor_retention": _average(retention),
               "neighbor_retention_p10": float(np.percentile([v for v in retention if v is not None], 10, method="linear")) if any(v is not None for v in retention) else None,
               "geometry": geometry, "class_neighborhood": neighborhood, "metrics_version": 2,
               "neighbor_retention_median": float(np.median([v for v in retention if v is not None])) if any(v is not None for v in retention) else None,
               "embedding_cosine": float(np.mean(similarity)), "cosine_distance": float(np.mean(1 - similarity)),
               "class_agreement_before": _average([p["class_agreement_before"] for p in points]),
               "class_agreement_after": _average([p["class_agreement_after"] for p in points]),
               "unique_content_count": len(set(hashes)),
               "trivial_neighborhood": len(set(hashes)) - 1 <= top_k,
               "projection_explained_variance": float(np.sum(projection.explained_variance_ratio_)),
               "comparison_seconds": round(time.perf_counter() - started, 6), "per_class": classes}
    return {"metrics": metrics, "points": points,
            "projection": {"method": "PCA", "fitted_on": "original_embeddings_only", "components": projection.components_.tolist(),
                           "mean": projection.mean_.tolist(), "explained_variance_ratio": projection.explained_variance_ratio_.tolist()}}

