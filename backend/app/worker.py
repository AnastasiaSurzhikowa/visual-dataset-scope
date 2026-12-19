"""Исполнитель очереди анализа изображений"""

import argparse
from datetime import datetime, timezone
import logging
from pathlib import Path
import time

import numpy as np
from sqlalchemy import delete, select, text
from sqlalchemy.exc import InterfaceError, OperationalError

from backend.app.analysis_engine import (
    AnalysisError,
    AnalysisImage,
    run_image_analysis,
)
from backend.app.config import settings
from backend.app.database import SessionLocal, engine
from backend.app.models import (
    AnalysisItem,
    AnalysisRun,
    Dataset,
    ImageRecord,
)
from backend.app.stability_jobs import claim_stability_run, process_stability_run, recover_stability_runs
from backend.app.storage import ImageStorage


logger = logging.getLogger(__name__)

# Блокировка PostgreSQL разрешает работать одному исполнителю.
WORKER_LOCK_KEY = 0x56445301

storage = ImageStorage(
    settings.storage_path,
    settings.max_image_bytes,
    settings.max_image_pixels,
)


def utc_now():
    return datetime.now(timezone.utc)


def embeddings_path(run: AnalysisRun) -> Path:
    return storage.path_for(
        f"{run.dataset_id}/analysis/{run.id}/embeddings.npy"
    )


def clean_output(path: Path) -> None:
    """Удалить только файлы результата указанного запуска."""
    try:
        path.unlink(missing_ok=True)
        path.with_suffix(".part").unlink(missing_ok=True)

        try:
            path.parent.rmdir()
        except OSError:
            # Каталог отсутствует или содержит другие файлы.
            pass
    except OSError:
        logger.exception(
            "Не удалось очистить результат: %s",
            path,
        )


def mark_failed(run_id, message: str) -> None:
    """Зафиксировать ошибку и убрать незавершённый результат."""
    with SessionLocal.begin() as session:
        run = session.get(AnalysisRun, run_id)

        if run is None or run.status == "completed":
            return

        path = embeddings_path(run)

        run.status = "failed"
        run.error_message = message
        run.finished_at = utc_now()
        run.embeddings_key = None

        session.execute(
            delete(AnalysisItem).where(
                AnalysisItem.run_id == run_id
            )
        )

    clean_output(path)


def recover_interrupted_runs() -> None:
    """Закрыть задачи, прерванные прошлым исполнителем."""
    with SessionLocal() as session:
        run_ids = list(
            session.scalars(
                select(AnalysisRun.id).where(
                    AnalysisRun.status == "running"
                )
            )
        )

    for run_id in run_ids:
        mark_failed(
            run_id,
            "Обработка была прервана. Создайте новый запуск анализа.",
        )
        logger.warning(
            "Прерванный запуск отмечен как failed: %s",
            run_id,
        )


def claim_next_run():
    """Взять первую ожидающую задачу."""
    with SessionLocal.begin() as session:
        run = session.scalar(
            select(AnalysisRun)
            .where(AnalysisRun.status == "pending")
            .order_by(
                AnalysisRun.created_at,
                AnalysisRun.id,
            )
            .with_for_update(skip_locked=True)
            .limit(1)
        )

        if run is None:
            return None

        run.status = "running"
        run.started_at = utc_now()
        run.finished_at = None
        run.error_message = None

        return run.id


def load_inputs(run_id):
    """Получить согласованный снимок изображений и меток."""
    with SessionLocal.begin() as session:
        run = session.get(AnalysisRun, run_id)

        if run is None or run.status != "running":
            return None, []

        dataset = session.scalar(
            select(Dataset)
            .where(Dataset.id == run.dataset_id)
            .with_for_update()
        )

        if dataset is None:
            return None, []

        if (
            dataset.data_revision != run.data_revision
            or dataset.labels_revision != run.labels_revision
        ):
            raise AnalysisError(
                "Датасет изменился после создания задачи. "
                "Создайте новый запуск анализа."
            )

        if (
            run.model_name != "mobilenet_v3_small"
            or run.weights_name
            != "MobileNet_V3_Small_Weights.IMAGENET1K_V1"
        ):
            raise AnalysisError(
                "Указанная модель или версия весов не поддерживается."
            )

        records = session.scalars(
            select(ImageRecord)
            .where(ImageRecord.dataset_id == dataset.id)
            .order_by(ImageRecord.id)
        )

        images = [
            AnalysisImage(
                id=image.id,
                relative_path=image.relative_path,
                storage_key=image.storage_key,
                label=image.label,
            )
            for image in records
        ]

        return run, images


def save_result(run, images, result, guard) -> bool:
    """Сохранить массив, координаты и состояние задачи."""
    # Проверяем соединение, удерживающее блокировку исполнителя.
    guard.scalar(text("SELECT 1"))
    guard.commit()

    with SessionLocal.begin() as session:
        dataset = session.scalar(
            select(Dataset)
            .where(Dataset.id == run.dataset_id)
            .with_for_update()
        )

        current_run = session.get(AnalysisRun, run.id)

        if (
            dataset is None
            or current_run is None
            or current_run.status != "running"
        ):
            return False

        if dataset.data_revision != run.data_revision:
            raise AnalysisError(
                "Состав изображений изменился во время обработки. "
                "Создайте новый запуск анализа."
            )

        path = embeddings_path(run)
        temporary = path.with_suffix(".part")
        path.parent.mkdir(parents=True, exist_ok=True)

        with temporary.open("wb") as file:
            np.save(
                file,
                result.embeddings,
                allow_pickle=False,
            )

        temporary.replace(path)

        session.add_all(
            [
                AnalysisItem(
                    run_id=run.id,
                    image_id=image.id,
                    embedding_index=index,
                    pca_x=float(result.coordinates[index, 0]),
                    pca_y=float(result.coordinates[index, 1]),
                    label_snapshot=image.label,
                )
                for index, image in enumerate(images)
            ]
        )

        current_run.embeddings_key = path.relative_to(
            settings.storage_path
        ).as_posix()

        current_run.metrics = {
            **result.metrics,
            "labels_changed_during_run": (
                dataset.labels_revision != run.labels_revision
            ),
        }
        current_run.status = "completed"
        current_run.error_message = None
        current_run.finished_at = utc_now()

    return True


def process_run(run_id, guard) -> None:
    logger.info("Начат анализ: %s", run_id)

    try:
        run, images = load_inputs(run_id)

        if run is None:
            logger.info("Запуск больше не доступен: %s", run_id)
            return

        result = run_image_analysis(
            images,
            batch_size=run.config["batch_size"],
        )

        if save_result(run, images, result, guard):
            logger.info(
                "Анализ завершён: %s; изображений: %s",
                run_id,
                len(images),
            )
        else:
            logger.info(
                "Сохранение отменено: запуск или датасет удалён: %s",
                run_id,
            )

    except KeyboardInterrupt:
        try:
            mark_failed(
                run_id,
                "Обработка остановлена пользователем.",
            )
        except (OperationalError, InterfaceError):
            logger.warning(
                "Не удалось записать остановку задачи: "
                "база данных недоступна."
            )
        raise

    except (OperationalError, InterfaceError):
        # Передаём потерю соединения в цикл переподключения.
        raise

    except Exception as exc:
        logger.exception("Ошибка анализа: %s", run_id)

        message = (
            str(exc)
            if isinstance(exc, AnalysisError)
            else "Ошибка выполнения анализа. "
            "Подробности находятся в журнале обработчика."
        )

        mark_failed(run_id, message)


def main():
    parser = argparse.ArgumentParser(
        description="Обработка очереди анализа изображений."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Обработать одну ожидающую задачу и завершиться.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        while True:
            try:
                with engine.connect() as guard:
                    acquired = guard.scalar(
                        text("SELECT pg_try_advisory_lock(:key)"),
                        {"key": WORKER_LOCK_KEY},
                    )
                    guard.commit()

                    if not acquired:
                        logger.error(
                            "Другой исполнитель уже работает."
                        )
                        return

                    try:
                        recover_interrupted_runs()
                        recover_stability_runs()

                        logger.info(
                            "Обработчик запущен. Ожидание задач..."
                        )

                        while True:
                            guard.scalar(text("SELECT 1"))
                            guard.commit()

                            run_id = claim_next_run()

                            if run_id is None:
                                stability_id = claim_stability_run()
                                if stability_id is not None:
                                    process_stability_run(stability_id, guard)
                                    if args.once:
                                        return
                                    continue
                                if args.once:
                                    logger.info(
                                        "Ожидающих задач нет."
                                    )
                                    return

                                time.sleep(2)
                                continue

                            process_run(run_id, guard)

                            if args.once:
                                return

                    finally:
                        try:
                            guard.execute(
                                text(
                                    "SELECT pg_advisory_unlock(:key)"
                                ),
                                {"key": WORKER_LOCK_KEY},
                            )
                            guard.commit()
                        except Exception:
                            guard.invalidate()

            except (OperationalError, InterfaceError) as exc:
                logger.warning(
                    "Связь с PostgreSQL потеряна. "
                    "Повторное подключение через 3 секунды."
                )

                engine.dispose()

                if args.once:
                    raise SystemExit(1) from exc

                time.sleep(3)

    except KeyboardInterrupt:
        logger.info("Обработчик остановлен.")

    finally:
        engine.dispose()


if __name__ == "__main__":
    main()