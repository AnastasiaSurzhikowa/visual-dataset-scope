"""Дополнительные метрики карты и проверяемый протокол классификации."""

from collections import Counter
import csv
import hashlib
import io
import json
import warnings

import numpy as np

CSV_FIELDS = ("filename", "true_label", "split", "source_group")
GEOMETRY_SAMPLE_LIMIT = 1000


def normalize_split(rows):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 5000:
        raise ValueError("CSV должен содержать от 2 до 5000 строк.")
    clean = []
    names = set()
    groups = {"train": set(), "test": set()}
    for number, row in enumerate(rows, 2):
        if not isinstance(row, dict) or any(not isinstance(row.get(key), str) or not row[key].strip() for key in CSV_FIELDS):
            raise ValueError(f"Строка {number}: нужны filename,true_label,split,source_group.")
        value = {key: row[key].strip() for key in CSV_FIELDS}
        if any(len(value[key]) > (200 if key == 'true_label' else 1000) for key in CSV_FIELDS):
            raise ValueError(f"Строка {number}: слишком длинное значение.")
        if value['filename'] in names:
            raise ValueError(f"Повторное имя файла: {value['filename']}.")
        if value['split'] not in groups:
            raise ValueError(f"Строка {number}: split принимает train или test.")
        names.add(value['filename']); groups[value['split']].add(value['source_group']); clean.append(value)
    if not groups['train'] or not groups['test']:
        raise ValueError("Нужны непустые части train и test.")
    if groups['train'] & groups['test']:
        raise ValueError("source_group пересекаются между train и test. Копии и производные исходника должны быть в одной части.")
    if len({row['true_label'] for row in clean if row['split'] == 'train'}) < 2:
        raise ValueError("В train нужны минимум два класса.")
    if len({row["true_label"] for row in clean}) > 100:
        raise ValueError("Оценка классификатора поддерживает до 100 классов за эксперимент.")
    return clean


def parse_split_csv(data):
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("CSV превышает 5 МБ.")
    try:
        reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')), strict=True)
        if not set(CSV_FIELDS).issubset(reader.fieldnames or []):
            raise ValueError("Нужны колонки filename,true_label,split,source_group (UTF-8).")
        rows = []
        for row in reader:
            if len(rows) >= 5000:
                raise ValueError("Допускается не более 5000 строк.")
            rows.append(row)
        return normalize_split(rows)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("Не удалось прочитать CSV в UTF-8.") from exc


def split_summary(rows):
    canonical = sorted(rows, key=lambda row: row['filename'])
    return {"enabled": True, "train_count": sum(row['split'] == 'train' for row in rows),
            "test_count": sum(row['split'] == 'test' for row in rows),
            "source_group_count": len({row['source_group'] for row in rows}),
            "split_sha256": hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode()).hexdigest()}


def align_split(rows, images):
    rows = normalize_split(rows)
    lookup = {row['filename']: row for row in rows}
    names = [image['relative_path'] for image in images]
    if len(set(names)) != len(names) or set(lookup) != set(names):
        missing = len(set(names) - set(lookup)); extra = len(set(lookup) - set(names))
        raise ValueError(f"CSV должен точно соответствовать участвующим изображениям: отсутствуют {missing}, лишние {extra}. Проверьте включение исключённых файлов.")
    aligned = [lookup[name] for name in names]
    hashes = {split: {image['sha256'] for image, row in zip(images, aligned) if row['split'] == split} for split in ('train', 'test')}
    if hashes['train'] & hashes['test']:
        raise ValueError("Точные SHA-256-копии пересекают train/test.")
    return aligned


def evaluate_classifier(before, after, images, rows):
    """Один классификатор на original train; одинаковый holdout до/после."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score
    from sklearn.exceptions import ConvergenceWarning
    aligned = align_split(rows, images)
    before, after = np.asarray(before), np.asarray(after)
    if before.ndim != 2 or before.shape != after.shape or len(before) != len(images) or not np.isfinite(before).all() or not np.isfinite(after).all():
        raise ValueError("Матрицы признаков не соответствуют разметке.")
    train = np.array([i for i, row in enumerate(aligned) if row['split'] == 'train'])
    test = np.array([i for i, row in enumerate(aligned) if row['split'] == 'test'])
    labels = np.array([row['true_label'] for row in aligned])
    classes = sorted(set(labels.tolist()))
    classifier = LogisticRegression(max_iter=1000, random_state=42, C=1.0)
    with warnings.catch_warnings(record=True) as captured:
        warnings.simplefilter('always', ConvergenceWarning)
        classifier.fit(before[train], labels[train])
    result = {**split_summary(aligned), "classes": classes,
              "protocol": "Classifier fitted once on original train; same clean holdout before/after; no refit on transformed images.",
              "classifier": {"name": "LogisticRegression", "max_iter": 1000, "random_state": 42, "C": 1.0},
              "warnings": ["Классификатор достиг ограничения итераций; оценку нужно интерпретировать с учётом сходимости."] if any(issubclass(w.category, ConvergenceWarning) for w in captured) else [],
              "balanced_accuracy_scope": "mean_recall_over_classes_present_in_test"}
    for name, matrix in (("before", before), ("after", after)):
        prediction = classifier.predict(matrix[test])
        confusion = confusion_matrix(labels[test], prediction, labels=classes)
        support = confusion.sum(axis=1)
        recall = [float(confusion[i, i] / count) if count else None for i, count in enumerate(support)]
        normalized = [[float(v / support[i]) if support[i] else 0.0 for v in row] for i, row in enumerate(confusion)]
        result[name] = {"accuracy": float(accuracy_score(labels[test], prediction)),
                        "balanced_accuracy": float(balanced_accuracy_score(labels[test], prediction)),
                        "macro_f1": float(f1_score(labels[test], prediction, labels=classes, average='macro', zero_division=0)),
                        "confusion_matrix": confusion.tolist(), "confusion_matrix_normalized": normalized,
                        "per_class": [{"label": label, "support": int(support[i]), "recall": recall[i]} for i, label in enumerate(classes)]}
    for name in ('accuracy', 'balanced_accuracy', 'macro_f1'):
        result[name + '_delta'] = result['after'][name] - result['before'][name]
    result['per_class'] = [{"label": label, "support": a['support'], "recall_before": a['recall'], "recall_after": b['recall'],
                            "recall_delta": b['recall'] - a['recall'] if a['recall'] is not None else None}
                           for label, a, b in zip(classes, result['before']['per_class'], result['after']['per_class'])]
    # Выгружаем идентификаторы holdout, чтобы матрицы можно было воспроизвести.
    result['test_image_ids'] = [images[i]['image_id'] for i in test]
    return result


def geometry_metrics(before, after, before_xy, after_xy, images, top_k):
    from sklearn.manifold import trustworthiness
    from sklearn.metrics import silhouette_score
    unique = []; seen = set()
    labels_by_hash = {}
    for image in images:
        labels_by_hash.setdefault(image["sha256"], set()).add(image.get("label_snapshot"))
    conflicts = sum(len({v for v in values if v is not None}) > 1 for values in labels_by_hash.values())
    for i, image in enumerate(images):
        if image['sha256'] not in seen:
            unique.append(i); seen.add(image['sha256'])
    if len(unique) > GEOMETRY_SAMPLE_LIMIT:
        selected = np.random.default_rng(42).choice(unique, GEOMETRY_SAMPLE_LIMIT, replace=False)
        selected.sort()
    else:
        selected = np.asarray(unique, dtype=int)
    n = len(selected); k = min(top_k, (n - 1) // 2)
    output = {"sample_count": n, "unique_content_count": len(unique), "sampled": n < len(unique), "seed": 42,
              "sample_image_ids": [images[i]['image_id'] for i in selected], "trustworthiness_k": k if k >= 1 else None,
              "distance_metric": "cosine", "projection_distance_metric": "euclidean",
              "label_source": "dataset_label_snapshot", "conflicting_sha256_label_groups": conflicts, "before": {}, "after": {}}
    known = np.array([i for i in selected if images[i].get('label_snapshot') is not None], dtype=int)
    labels = [images[i]['label_snapshot'] for i in known]
    valid_silhouette = len(known) >= 3 and 2 <= len(set(labels)) <= len(known) - 1
    output['silhouette_sample_count'] = len(known)
    for name, matrix, xy in (('before', before, before_xy), ('after', after, after_xy)):
        values = {"trustworthiness": None, "silhouette": None, "notes": []}
        if n >= 3 and k >= 1:
            values['trustworthiness'] = float(trustworthiness(matrix[selected], xy[selected], n_neighbors=k, metric='cosine'))
        else:
            values['notes'].append('Trustworthiness требует минимум три уникальных изображения.')
        if conflicts:
            values["notes"].append("У точных копий найдены разные метки; для геометрии выбран первый представитель каждой SHA-256-группы.")
        if valid_silhouette:
            values['silhouette'] = float(silhouette_score(matrix[known], labels, metric='cosine'))
        else:
            values['notes'].append('Silhouette требует минимум два класса и меньше классов, чем размеченных изображений в выборке.')
        if n and np.array_equal(matrix[selected], np.broadcast_to(matrix[selected][0], matrix[selected].shape)):
            values['notes'].append('Признаки всех выбранных изображений совпадают; ранги соседей неоднозначны.')
        output[name] = values
    output['trustworthiness_delta'] = output['after']['trustworthiness'] - output['before']['trustworthiness'] if output['before']['trustworthiness'] is not None else None
    output['silhouette_delta'] = output['after']['silhouette'] - output['before']['silhouette'] if output['before']['silhouette'] is not None else None
    return output


def class_neighborhood_matrix(points):
    """Направленные связи классов, не матрица ошибок классификатора. Разреженное хранение."""
    classes = sorted({p['label_snapshot'] for p in points if p['label_snapshot'] is not None})
    indexes = {label: i for i, label in enumerate(classes)}
    result = {"classes": classes, "normalization": "row", "query_weighting": "per_image",
              "class_counts": [sum(p['label_snapshot'] == label for p in points) for label in classes]}
    for state in ('before', 'after'):
        counts = Counter(); totals = [0] * len(classes); queries = [0] * len(classes)
        for point in points:
            label = point['label_snapshot']
            if label is None:
                continue
            source = indexes[label]; queries[source] += 1
            for neighbor in point['neighbors_' + state]:
                target_label = points[neighbor['index']]['label_snapshot']
                if target_label is not None:
                    counts[source, indexes[target_label]] += 1; totals[source] += 1
        result[state] = {"counts": [{"row": i, "col": j, "count": count} for (i, j), count in sorted(counts.items())],
                         "row_totals": totals, "query_counts": queries, "labeled_edges": sum(totals)}
    return result

