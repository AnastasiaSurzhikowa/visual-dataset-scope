"""Оценка готовых результатов; скрипт не запускается вместе с приложением."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score


def issue_set(items, pairs=False):
    if not pairs:
        return {str(item) for item in items}
    result = set()
    for pair in items:
        if not isinstance(pair, list) or len(pair) != 2 or pair[0] == pair[1]:
            raise ValueError("Каждая пара должна содержать два разных имени файла.")
        result.add(tuple(sorted(map(str, pair))))
    return result


def metrics(expected, predicted):
    tp = len(expected & predicted)
    fp = len(predicted - expected)
    fn = len(expected - predicted)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "exact_match": expected == predicted,
    }


def classifier_metrics(embeddings_path, labels_path):
    features = np.load(embeddings_path, allow_pickle=False)
    with labels_path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    required = {"filename", "true_label", "observed_label", "corrected_label", "split", "source_group"}
    if not rows or not required.issubset(rows[0]):
        raise ValueError("CSV должен содержать filename,true_label,observed_label,corrected_label,split,source_group.")
    if features.ndim != 2 or len(features) != len(rows) or not np.isfinite(features).all():
        raise ValueError("Строки CSV должны соответствовать строкам конечной матрицы эмбеддингов.")
    if len({row["filename"] for row in rows}) != len(rows):
        raise ValueError("Имена файлов в CSV должны быть уникальными.")
    if any(row["split"] not in {"train", "test"} or not all(row[key].strip() for key in required) for row in rows):
        raise ValueError("Поля CSV обязательны; split принимает train или test.")
    train = np.array([i for i, row in enumerate(rows) if row["split"] == "train"], dtype=int)
    test = np.array([i for i, row in enumerate(rows) if row["split"] == "test"], dtype=int)
    if not len(train) or not len(test):
        raise ValueError("Нужны независимые train и test.")
    if {rows[i]["source_group"] for i in train} & {rows[i]["source_group"] for i in test}:
        raise ValueError("Группы исходных данных пересекаются между train и test.")
    result = {}
    target = [rows[i]["true_label"] for i in test]
    for name, column in (("before", "observed_label"), ("after", "corrected_label")):
        labels = [rows[i][column] for i in train]
        if len(set(labels)) < 2:
            raise ValueError("Для классификатора нужны минимум два класса в train.")
        classifier = LogisticRegression(max_iter=1000, random_state=42)
        classifier.fit(features[train], labels)
        prediction = classifier.predict(features[test])
        result[name] = {"accuracy": float(accuracy_score(target, prediction)),
                        "macro_f1": float(f1_score(target, prediction, average="macro", zero_division=0))}
    result["accuracy_delta"] = result["after"]["accuracy"] - result["before"]["accuracy"]
    result["macro_f1_delta"] = result["after"]["macro_f1"] - result["before"]["macro_f1"]
    result["train_count"], result["test_count"] = len(train), len(test)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--predictions", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("outputs/evaluation/metrics.json"))
    parser.add_argument("--embeddings", type=Path)
    parser.add_argument("--labels-csv", type=Path)
    args = parser.parse_args()
    if bool(args.embeddings) != bool(args.labels_csv):
        parser.error("--embeddings и --labels-csv используются вместе.")
    reference = json.loads(args.reference.read_text(encoding="utf-8-sig"))
    predictions = json.loads(args.predictions.read_text(encoding="utf-8-sig"))
    result = {}
    for key, pairs in (("duplicate_pairs", True), ("label_errors", False)):
        if key not in reference or key not in predictions:
            raise ValueError(f"Оба JSON должны содержать {key}.")
        result[key] = metrics(issue_set(reference[key], pairs), issue_set(predictions[key], pairs))
    if args.embeddings:
        result["classifier"] = classifier_metrics(args.embeddings, args.labels_csv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Метрики сохранены: {args.output}")


if __name__ == "__main__":
    main()
