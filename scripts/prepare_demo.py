"""Подготовка воспроизводимой демонстрационной коллекции TF Flowers."""

import argparse
import csv
import io
import itertools
import json
from pathlib import Path, PurePosixPath
import random
import shutil
import tarfile
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageEnhance, ImageOps


CLASSES = ("daisy", "dandelion", "roses", "sunflowers", "tulips")
SOURCE_URL = "https://storage.googleapis.com/download.tensorflow.org/example_images/flower_photos.tgz"


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        csv.writer(file).writerows(rows)


def prepare(archive_path, destination, per_class, dataset_id):
    # Отдельная новая папка предотвращает смешивание с предыдущим набором.
    destination.mkdir(parents=True, exist_ok=False)
    image_dir = destination / "images"
    image_dir.mkdir()
    rng = random.Random(42)
    rows = []
    exact_pairs = []
    near_pairs = []
    wrong_labels = []
    groups = []
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        for class_index, label in enumerate(CLASSES):
            candidates = sorted([
                member for member in members if member.isfile()
                and len(PurePosixPath(member.name).parts) == 3
                and PurePosixPath(member.name).parts[-2] == label
                and member.name.lower().endswith((".jpg", ".jpeg"))
            ], key=lambda member: member.name)
            if len(candidates) < per_class:
                raise ValueError(f"В классе {label} недостаточно изображений.")
            for index, member in enumerate(rng.sample(candidates, per_class), start=1):
                name = f"{label}_{index:03d}.jpg"
                content = archive.extractfile(member).read()
                with Image.open(io.BytesIO(content)) as source:
                    with ImageOps.exif_transpose(source).convert("RGB") as prepared:
                        prepared.thumbnail((640, 640), Image.Resampling.LANCZOS)
                        prepared.save(image_dir / name, "JPEG", quality=95)
                shown_label = CLASSES[(class_index + 1) % len(CLASSES)] if index == 1 else label
                rows.append({"filename": name, "true_label": label, "provided_label": shown_label,
                             "kind": "wrong_label" if index == 1 else "original", "source": member.name})
                if index != 1:
                    continue
                wrong_labels.append(name)
                duplicate = f"{label}_001_copy.jpg"
                shutil.copyfile(image_dir / name, image_dir / duplicate)
                exact_pairs.append([name, duplicate])
                rows.append({"filename": duplicate, "true_label": label, "provided_label": label,
                             "kind": "exact_duplicate", "source": member.name})
                relatives = [name, duplicate]
                with Image.open(image_dir / name) as original:
                    for variant, brightness in enumerate((0.96, 0.98, 1.02, 1.04, 1.0), start=1):
                        augmented_name = f"{label}_001_similar_{variant}.jpg"
                        with ImageEnhance.Brightness(original).enhance(brightness) as adjusted:
                            with ImageEnhance.Contrast(adjusted).enhance(1.0 + variant * 0.004) as adjusted_contrast:
                                adjusted_contrast.save(image_dir / augmented_name, "JPEG", quality=91)
                        relatives.append(augmented_name)
                        rows.append({"filename": augmented_name, "true_label": label, "provided_label": label,
                                     "kind": "synthetic_similar", "source": member.name})
                near_pairs.extend([list(pair) for pair in itertools.combinations(relatives, 2)
                                   if set(pair) != {name, duplicate}])
                groups.append({"class": label, "original": name, "duplicate": duplicate,
                               "provided_label": shown_label, "correct_label": label, "related_images": relatives})
        license_member = next((member for member in members if member.isfile() and PurePosixPath(member.name).name == "LICENSE.txt"), None)
        if license_member:
            (destination / "SOURCE_LICENSE.txt").write_bytes(archive.extractfile(license_member).read())
    for folder, suffix in ((False, ""), (True, "-folder")):
        prefix = "images/" if folder else ""
        write_csv(destination / f"labels{suffix}.csv", [["filename", "label"],
                  *[[prefix + row["filename"], row["provided_label"]] for row in rows]])
        write_csv(destination / f"labels-clean{suffix}.csv", [["filename", "label"],
                  *[[prefix + row["filename"], row["true_label"]] for row in rows]])
    write_csv(destination / "answer-key.csv", [["filename", "true_label", "provided_label", "kind", "source"],
              *[[row[key] for key in ("filename", "true_label", "provided_label", "kind", "source")] for row in rows]])
    manifest = {
        "name": "TF Flowers demonstration", "dataset_id": dataset_id, "source_url": SOURCE_URL,
        "seed": 42, "source_images": per_class * 5, "total_images": len(rows),
        "exact_duplicate_groups": 5, "extra_copies": 5, "synthetic_similar_images": 25,
        "intentionally_wrong_labels": len(wrong_labels), "groups": groups,
        "note": "Дополнительные копии, варианты и ошибки созданы искусственно для демонстрации; это не оценка качества исходного TF Flowers.",
    }
    (destination / "demo-manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, pairs in (("exact", exact_pairs), ("similar", near_pairs)):
        (destination / f"reference-{name}.json").write_text(json.dumps({
            "duplicate_pairs": pairs, "label_errors": wrong_labels,
            "note": "Перечислены внесённые проблемы. Естественные похожие пары исходного набора здесь не размечены.",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    corrections = "\n".join(f"| {group['original']} | {group['provided_label']} | {group['correct_label']} |" for group in groups)
    url = f"http://127.0.0.1:8000/#/datasets/{dataset_id}/overview" if dataset_id else "http://127.0.0.1:8000/"
    guide = f'''# Демонстрация Visual Dataset Scope

Открыть коллекцию: {url}

## Состав набора

- {per_class * 5} фотографий TF Flowers: по {per_class} на каждый из пяти классов.
- 5 точных копий: по одной для первого изображения каждого класса.
- 25 искусственно созданных похожих вариантов: небольшое изменение яркости, контраста и JPEG-сжатия.
- 5 намеренно неверных меток у исходных изображений с номером 001.
- Всего {len(rows)} изображений. После исключения пяти лишних точных копий останется {len(rows) - 5}.

Исходный архив не изменён. Демонстрационные фотографии уменьшены до 640 пикселей
по длинной стороне. Дополнительные варианты и ошибки внесены специально.
Полнота обнаружения остальных естественных проблем этого набора не размечена.

## Если импорт ещё не выполнен

1. Создайте датасет «Цветы · демонстрация».
2. Нажмите «Выбрать папку» и выберите только подпапку images.
3. Импортируйте labels-folder.csv. Он содержит пути images/имя.jpg.
4. Если вместо папки загружали отдельные файлы, используйте labels.csv.
5. Запустите анализ. Веб-сервер и обработчик должны быть запущены командой python -m backend.

## Сценарий показа на 5–7 минут

1. **Обзор:** покажите {len(rows)} изображений, 5 классов и распределение по 56 изображений
   на класс при стандартном per_class=50. Объясните, что метки импортированы из CSV.
2. **Галерея:** включите фильтр roses, откройте фотографию и её похожие изображения.
3. **Карта:** покажите масштабирование, фильтр класса и выбор группы лассо.
   Сходство считается по признакам; двумерная карта нужна для визуального исследования.
4. **Контроль качества → подозрительные метки:** покажите предложения и исправьте один
   из случаев в таблице ниже. Система предлагает исправление, окончательное решение
   принимает пользователь. Доступность конкретного предложения зависит от текущих порогов.
5. **Точные дубликаты:** найдите пару original/copy и нажмите «Оставить эту копию».
   Остальные копии исключаются из экспорта и остаются доступны в галерее.
6. **Визуально похожие:** покажите варианты similar, подтвердите или отклоните предложение.
7. **Экспорт:** скачайте ZIP с изображениями, labels.csv и manifest.json.

## Известные неверные метки

| Файл | Загруженная метка | Правильная метка |
| --- | --- | --- |
{corrections}

Для выбранной папкой коллекции перед именами в приложении будет images/.
Для поиска известной проблемы достаточно ввести _001 в галерее.

## Возврат к демонстрации

labels-clean-folder.csv исправляет все намеренные ошибки для варианта загрузки папкой.
labels-folder.csv снова вносит исходные ошибки. Для загрузки отдельными файлами
используются варианты без -folder. Чтобы вернуть исключённые файлы, выберите их
в галерее и нажмите «Вернуть в экспорт». Решения проверки сохраняются в БД;
для полностью чистого повторного показа создайте отдельный новый датасет.

## Источник

https://www.tensorflow.org/tutorials/load_data/images
{SOURCE_URL}
Лицензия изображений и атрибуция исходных фотографий сохранены в SOURCE_LICENSE.txt.
'''
    (destination / "DEMO.md").write_text(guide, encoding="utf-8")
    zip_path = destination.parent / f"{destination.name}.zip"
    if zip_path.exists():
        raise FileExistsError(f"Архив уже существует: {zip_path}")
    with ZipFile(zip_path, "x", compression=ZIP_DEFLATED) as output:
        for file in sorted(destination.rglob("*")):
            if file.is_file():
                output.write(file, file.relative_to(destination).as_posix())
    print(json.dumps({"directory": str(destination.resolve()), "archive": str(zip_path.resolve()),
                      "images": len(rows), "wrong_labels": wrong_labels}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/demo-flowers"))
    parser.add_argument("--per-class", type=int, default=50)
    parser.add_argument("--dataset-id", default="")
    args = parser.parse_args()
    if not 2 <= args.per_class <= 100:
        parser.error("--per-class должен быть от 2 до 100.")
    prepare(args.archive, args.output, args.per_class, args.dataset_id)


if __name__ == "__main__":
    main()
