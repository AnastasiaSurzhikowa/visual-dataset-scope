"""Фоновая обработка экспериментов устойчивости без изменения исходников."""

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import UUID
import platform
import time

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.exc import InterfaceError, OperationalError

from backend.app.config import settings
from backend.app.database import SessionLocal
from backend.app.models import AnalysisItem, AnalysisRun, Dataset, ImageRecord, StabilityRun
from backend.app.storage import ImageStorage


def output_path(run):
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    return storage.path_for(f"{run.dataset_id}/stability/{run.id}/report.json")


def mark_stability_failed(run_id, message):
    with SessionLocal.begin() as session:
        run = session.get(StabilityRun, run_id)
        if run is None or run.status == "completed":
            return
        run.status, run.stage, run.error_message = "failed", "failed", message
        run.finished_at = datetime.now(timezone.utc)
        run.result_key = None
        directory = output_path(run).parent
    for name in ("report.json", "report.json.part", "before.npy", "before.npy.part", "after.npy", "after.npy.part"):
        try:
            (directory / name).unlink(missing_ok=True)
        except OSError:
            pass


def recover_stability_runs():
    with SessionLocal() as session:
        ids = list(session.scalars(select(StabilityRun.id).where(StabilityRun.status == "running")))
    for run_id in ids:
        mark_stability_failed(run_id, "Эксперимент был прерван. Создайте новый запуск.")


def claim_stability_run():
    with SessionLocal.begin() as session:
        run = session.scalar(select(StabilityRun).where(StabilityRun.status == "pending")
                             .order_by(StabilityRun.created_at, StabilityRun.id).with_for_update(skip_locked=True).limit(1))
        if run is None:
            return None
        run.status, run.stage, run.progress = "running", "loading", 1
        run.started_at = datetime.now(timezone.utc)
        return run.id


def process_stability_run(run_id, guard):
    # Torch импортируется только в исполнителе, а не при открытии API.
    from PIL import Image, ImageOps
    import torch
    import torchvision
    import sklearn
    import PIL
    from backend.app.analysis_engine import AnalysisError, get_encoder
    from backend.app.stability_core import compare_embeddings, normalized, perturb_image
    from backend.app.stability_metrics import evaluate_classifier

    started = time.perf_counter()
    try:
        with SessionLocal.begin() as session:
            run = session.get(StabilityRun, run_id)
            if run is None or run.status != "running":
                return
            dataset = session.scalar(select(Dataset).where(Dataset.id == run.dataset_id).with_for_update())
            source = session.get(AnalysisRun, run.source_run_id)
            if dataset is None or dataset.data_revision != run.data_revision or dataset.labels_revision != run.labels_revision:
                raise AnalysisError("Датасет изменился после постановки эксперимента в очередь. Создайте новый запуск.")
            if source is None or source.dataset_id != run.dataset_id or source.status != "completed" or not source.embeddings_key or source.data_revision != run.data_revision:
                raise AnalysisError("Исходный анализ недоступен. Сначала выполните обычный анализ датасета.")
            if source.model_name != "mobilenet_v3_small" or source.weights_name != "MobileNet_V3_Small_Weights.IMAGENET1K_V1":
                raise AnalysisError("Версия исходной модели не поддерживается для сравнения.")
            rows = session.execute(select(AnalysisItem.embedding_index, ImageRecord).join(ImageRecord, ImageRecord.id == AnalysisItem.image_id)
                                   .where(AnalysisItem.run_id == source.id, ImageRecord.dataset_id == run.dataset_id)
                                   .order_by(AnalysisItem.embedding_index)).all()
            ids = set(run.config["image_ids"])
            chosen = [(index, image) for index, image in rows if str(image.id) in ids]
            if len(chosen) != len(ids):
                raise AnalysisError("Снимок изображений больше не доступен.")
            if [index for index, _ in rows] != list(range(len(rows))):
                raise AnalysisError("Нарушен порядок исходных эмбеддингов.")
            storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
            all_features = np.load(storage.path_for(source.embeddings_key), allow_pickle=False)
            if all_features.ndim != 2 or len(all_features) != len(rows):
                raise AnalysisError("Исходные признаки не соответствуют изображениям.")
            before = normalized(all_features[[index for index, _ in chosen]])
            images = [{"image_id": str(image.id), "relative_path": image.relative_path, "storage_key": image.storage_key,
                       "sha256": image.sha256, "label_snapshot": image.label, "excluded_snapshot": image.excluded_from_export} for _, image in chosen]
            source_info = {"id": str(source.id), "model_name": source.model_name, "weights_name": source.weights_name,
                           "preprocessing": source.config.get("preprocessing", {})}

        def checkpoint(done, total, stage):
            guard.scalar(text("SELECT 1")); guard.commit()
            if stage == "embeddings":
                value = 5 + int(60 * done / total)
            elif stage == "neighbors":
                value = 65 + int(22 * done / total)
            else:
                value = {"metrics": 88, "classifier": 95}.get(stage, 96)
            with SessionLocal.begin() as session:
                current = session.get(StabilityRun, run_id)
                if current is None or current.status != "running":
                    raise AnalysisError("Эксперимент отменён: датасет или задача удалены.")
                current.progress, current.stage = value, stage

        if run.config.get("reuse_run_id"):
            with SessionLocal() as session:
                reusable = session.get(StabilityRun, UUID(run.config["reuse_run_id"]))
                if reusable is None or reusable.dataset_id != run.dataset_id or reusable.status != "completed" or not reusable.result_key:
                    raise AnalysisError("Исходный эксперимент для пересчёта недоступен.")
                reference_path = storage.path_for(reusable.result_key)
                reference = json.loads(reference_path.read_text(encoding="utf-8"))
                if reference["image_ids"] != [image["image_id"] for image in images] or reference["transform"] != run.config["transform"]:
                    raise AnalysisError("Снимок эксперимента для пересчёта не совпадает.")
                original_copy = np.load(reference_path.parent / "before.npy", allow_pickle=False)
                if original_copy.shape != before.shape or not np.allclose(original_copy, before, atol=1e-6):
                    raise AnalysisError("Исходные признаки изменились. Выполните новый эксперимент.")
                after = normalized(np.load(reference_path.parent / "after.npy", allow_pickle=False))
                model_seconds, embedding_seconds = 0.0, 0.0
                checkpoint(1, 1, "embeddings")
        else:
            encoder_started = time.perf_counter()
            model, preprocess = get_encoder()
            model_seconds = time.perf_counter() - encoder_started
            embedding_started = time.perf_counter()
            batches = []
            batch_size = run.config["batch_size"]
            for start in range(0, len(images), batch_size):
                tensors = []
                for image in images[start:start + batch_size]:
                    try:
                        with Image.open(storage.path_for(image["storage_key"]), formats=["JPEG", "PNG"]) as original:
                            if original.width * original.height > settings.max_image_pixels:
                                raise AnalysisError("Изображение превышает допустимый размер.")
                            with ImageOps.exif_transpose(original).convert("RGB") as prepared:
                                with perturb_image(prepared, run.config["transform"]) as changed:
                                    tensors.append(preprocess(changed))
                    except (OSError, ValueError, Image.DecompressionBombError) as exc:
                        raise AnalysisError(f"Не удалось преобразовать изображение: {image['relative_path']}") from exc
                with torch.inference_mode():
                    features = torch.nn.functional.normalize(model(torch.stack(tensors)), p=2, dim=1)
                batches.append(features.cpu().numpy())
                checkpoint(min(start + batch_size, len(images)), len(images), "embeddings")
            after = normalized(np.concatenate(batches, axis=0))
            embedding_seconds = time.perf_counter() - embedding_started
        # В публичный отчёт не включаются внутренние пути файлов.
        public_images = [{key: value for key, value in image.items() if key != "storage_key"} for image in images]
        result = compare_embeddings(before, after, public_images, run.config["top_k"], checkpoint)
        if run.config.get("classification_rows"):
            checkpoint(0, 1, "classifier")
            classification_started = time.perf_counter()
            result["metrics"]["classifier"] = evaluate_classifier(before, after, public_images, run.config["classification_rows"])
            result["metrics"]["classifier_seconds"] = round(time.perf_counter() - classification_started, 6)
        result.update({"schema_version": 2, "run_id": str(run.id), "dataset_id": str(run.dataset_id),
                       "data_revision": run.data_revision, "labels_revision": run.labels_revision,
                       "created_at": run.created_at.isoformat(), "source_analysis": source_info,
                       "transform": run.config["transform"], "include_excluded": run.config["include_excluded"], "reused_experiment_id": run.config.get("reuse_run_id"),
                       "image_ids": [image["image_id"] for image in images],
                       "environment": {"python": platform.python_version(), "platform": platform.platform(), "device": "cpu",
                                       "torch": torch.__version__, "torchvision": torchvision.__version__, "numpy": np.__version__, "pillow": PIL.__version__, "sklearn": sklearn.__version__, "cpu_threads": torch.get_num_threads()},
                       "method": {"similarity": "cosine_on_normalized_embeddings", "neighbors": "within_each_collection",
                                  "exact_duplicates": "one_vote_per_sha256_group; own_group_excluded", "tie_break": "source_embedding_order"}})
        result["metrics"].update({"model_load_seconds": round(model_seconds, 6), "embedding_seconds": round(embedding_seconds, 6),
                                  "total_seconds": round(time.perf_counter() - started, 6), "embeddings_reused": bool(run.config.get("reuse_run_id"))})
        guard.scalar(text("SELECT 1")); guard.commit()
        with SessionLocal.begin() as session:
            dataset = session.scalar(select(Dataset).where(Dataset.id == run.dataset_id).with_for_update())
            current = session.get(StabilityRun, run_id)
            if dataset is None or current is None or current.status != "running":
                return
            if dataset.data_revision != run.data_revision:
                raise AnalysisError("Состав изображений изменился во время эксперимента. Создайте новый запуск.")
            result["metrics"]["labels_changed_during_run"] = dataset.labels_revision != run.labels_revision
            path = output_path(run)
            path.parent.mkdir(parents=True, exist_ok=True)
            for name, matrix in (("before.npy", before), ("after.npy", after)):
                target = path.parent / name
                temporary = target.with_suffix(target.suffix + ".part")
                with temporary.open("wb") as file:
                    np.save(file, matrix, allow_pickle=False)
                temporary.replace(target)
            temporary = path.with_suffix(".json.part")
            temporary.write_text(json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8")
            temporary.replace(path)
            current.result_key = path.relative_to(settings.storage_path).as_posix()
            current.metrics = result["metrics"]
            current.status, current.stage, current.progress = "completed", "completed", 100
            current.error_message = None
            current.finished_at = datetime.now(timezone.utc)
    except (OperationalError, InterfaceError):
        raise
    except KeyboardInterrupt:
        mark_stability_failed(run_id, "Эксперимент остановлен пользователем.")
        raise
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("Ошибка эксперимента устойчивости %s", run_id)
        mark_stability_failed(run_id, str(exc) if isinstance(exc, (AnalysisError, ValueError)) else "Не удалось выполнить эксперимент. Подробности в журнале обработчика.")
