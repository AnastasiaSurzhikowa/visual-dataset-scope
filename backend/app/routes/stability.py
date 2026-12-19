"""Запуски, результаты и экспорт карты устойчивости."""

import csv
import io
import json
from pathlib import Path
import tempfile
from typing import Annotated
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import APIRouter, HTTPException, Query, UploadFile, File
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from starlette.background import BackgroundTask

from backend.app.config import settings, PROJECT_ROOT
from backend.app.models import AnalysisItem, AnalysisRun, ImageRecord, StabilityRun
from backend.app.routes.datasets import SessionDep, get_dataset_or_404
from backend.app.stability_core import perturb_image, transform_config
from backend.app.stability_metrics import parse_split_csv, align_split, split_summary
from backend.app.storage import ImageStorage

router = APIRouter(prefix="/api/datasets/{dataset_id}/stability-runs", tags=["Карта устойчивости"])


class StabilityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_run_id: UUID | None = None
    transform: str = Field(pattern=r"^(brightness|grayscale|blur|jpeg)$")
    severity: int = Field(default=2, ge=1, le=3)
    top_k: int = Field(default=8, ge=1, le=50)
    batch_size: int = Field(default=8, ge=1, le=64)
    include_excluded: bool = False
    classification_rows: list[dict[str, str]] | None = Field(default=None, min_length=2, max_length=5000)
    reuse_run_id: UUID | None = None


def run_json(run):
    # История и опрос прогресса не пересылают полные матрицы каждого эксперимента.
    metrics = {key: value for key, value in run.metrics.items() if key not in ("class_neighborhood", "per_class", "classifier", "geometry")}
    if run.metrics.get("geometry"):
        metrics["geometry"] = {key: value for key, value in run.metrics["geometry"].items() if key != "sample_image_ids"}
    if run.metrics.get("classifier"):
        c = run.metrics["classifier"]
        metrics["classifier"] = {"split_sha256": c["split_sha256"], "balanced_accuracy_delta": c["balanced_accuracy_delta"],
                                 "before": {k: c["before"][k] for k in ("accuracy", "macro_f1", "balanced_accuracy")},
                                 "after": {k: c["after"][k] for k in ("accuracy", "macro_f1", "balanced_accuracy")}}
    return {"id": run.id, "dataset_id": run.dataset_id, "source_run_id": run.source_run_id,
            "status": run.status, "data_revision": run.data_revision, "labels_revision": run.labels_revision,
            "config": {key: value for key, value in run.config.items() if key not in ("image_ids", "classification_rows")},
            "progress": run.progress, "stage": run.stage, "metrics": metrics,
            "error_message": run.error_message, "created_at": run.created_at,
            "started_at": run.started_at, "finished_at": run.finished_at}


def get_run(session, dataset_id, run_id):
    dataset = get_dataset_or_404(session, dataset_id)
    run = session.scalar(select(StabilityRun).where(StabilityRun.id == run_id, StabilityRun.dataset_id == dataset_id))
    if run is None:
        raise HTTPException(404, "Эксперимент не найден.")
    return dataset, run


def report_path(run):
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    return storage.path_for(run.result_key)


def load_report(run):
    if run.status != "completed" or not run.result_key:
        raise HTTPException(409, "Результат появится после завершения эксперимента.")
    try:
        data = json.loads(report_path(run).read_text(encoding="utf-8"))
        if data["run_id"] != str(run.id) or data["dataset_id"] != str(run.dataset_id):
            raise ValueError("Несовпадение результата.")
        return data
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(409, "Файл результата недоступен. Создайте новый эксперимент.") from exc


def content_url(dataset_id, image_id):
    return f"/api/datasets/{dataset_id}/images/{image_id}/content"


def preview_url(dataset_id, run_id, image_id):
    return f"/api/datasets/{dataset_id}/stability-runs/{run_id}/images/{image_id}/preview"


def csv_data(rows):
    output = io.StringIO(newline="")
    # Экранируем текстовые ячейки, которые таблицы могут принять за формулы.
    csv.writer(output).writerows([["'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v for v in row] for row in rows])
    return output.getvalue().encode("utf-8-sig")


@router.post("/classifier-split", summary="Прочитать CSV проверенных меток и разбиения")
def upload_classifier_split(dataset_id: UUID, session: SessionDep, file: UploadFile = File(...)):
    get_dataset_or_404(session, dataset_id)
    try:
        rows = parse_split_csv(file.file.read(5 * 1024 * 1024 + 1))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        file.file.close()
    return {"rows": rows, "summary": split_summary(rows)}


@router.get("/classifier-demo", summary="Использовать проверочное разбиение демонстрационных цветов")
def demo_classifier_split(dataset_id: UUID, session: SessionDep):
    get_dataset_or_404(session, dataset_id)
    try:
        manifest = json.loads((PROJECT_ROOT / "data/demo-flowers/demo-manifest.json").read_text(encoding="utf-8-sig"))
        if manifest["dataset_id"] != str(dataset_id):
            raise HTTPException(409, "Готовое разбиение предназначено только для исходного демонстрационного датасета цветов. Для своей коллекции загрузите CSV.")
        rows = parse_split_csv((PROJECT_ROOT / "examples/stability-demo-split.csv").read_bytes())
    except (OSError, ValueError, KeyError) as exc:
        raise HTTPException(409, "Демонстрационное разбиение недоступно. Загрузите свой CSV.") from exc
    images = [{"relative_path": image.relative_path, "sha256": image.sha256} for image in session.scalars(select(ImageRecord).where(ImageRecord.dataset_id == dataset_id))]
    try:
        align_split(rows, images)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"rows": rows, "summary": split_summary(rows)}


@router.post("", status_code=202, summary="Запустить эксперимент устойчивости")
def create_run(dataset_id: UUID, payload: StabilityCreate, session: SessionDep):
    dataset = get_dataset_or_404(session, dataset_id, lock=True)
    active = session.scalar(select(StabilityRun.id).where(StabilityRun.dataset_id == dataset_id, StabilityRun.status.in_(["pending", "running"])).limit(1))
    if active:
        raise HTTPException(409, "У датасета уже выполняется эксперимент устойчивости.")
    conditions = [AnalysisRun.dataset_id == dataset_id, AnalysisRun.status == "completed", AnalysisRun.data_revision == dataset.data_revision]
    if payload.source_run_id:
        conditions.append(AnalysisRun.id == payload.source_run_id)
    source = session.scalar(select(AnalysisRun).where(*conditions).order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc()).limit(1))
    if source is None or not source.embeddings_key:
        raise HTTPException(409, "Сначала завершите обычный анализ текущего состава изображений.")
    image_query = select(ImageRecord.id).join(AnalysisItem, AnalysisItem.image_id == ImageRecord.id).where(AnalysisItem.run_id == source.id, ImageRecord.dataset_id == dataset_id)
    if not payload.include_excluded:
        image_query = image_query.where(ImageRecord.excluded_from_export.is_(False))
    ids = list(session.scalars(image_query.order_by(AnalysisItem.embedding_index).limit(5001)))
    if len(ids) < 2:
        raise HTTPException(400, "Нужны минимум два участвующих изображения.")
    if len(ids) > 5000:
        raise HTTPException(400, "Точное сравнение соседей поддерживает до 5000 изображений за эксперимент.")
    classification = None
    if payload.classification_rows is not None:
        images = [{"relative_path": image.relative_path, "sha256": image.sha256} for image in session.scalars(select(ImageRecord).where(ImageRecord.id.in_(ids), ImageRecord.dataset_id == dataset_id))]
        try:
            classification = align_split(payload.classification_rows, images)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if payload.reuse_run_id:
        reusable = session.scalar(select(StabilityRun).where(StabilityRun.id == payload.reuse_run_id, StabilityRun.dataset_id == dataset_id, StabilityRun.status == "completed"))
        if reusable is None or not reusable.result_key or reusable.data_revision != dataset.data_revision or reusable.source_run_id != source.id:
            raise HTTPException(409, "Исходный эксперимент недоступен для повторного расчёта метрик.")
        if reusable.config["image_ids"] != [str(value) for value in ids] or reusable.config["transform"] != transform_config(payload.transform, payload.severity):
            raise HTTPException(409, "Изменились состав изображений или воздействие. Создайте новый эксперимент.")
    run = StabilityRun(dataset_id=dataset_id, source_run_id=source.id, status="pending", stage="pending", progress=0,
                       data_revision=dataset.data_revision, labels_revision=dataset.labels_revision,
                       config={"transform": transform_config(payload.transform, payload.severity), "top_k": payload.top_k,
                               "batch_size": payload.batch_size, "include_excluded": payload.include_excluded,
                               "image_ids": [str(value) for value in ids],
                               "classification_rows": classification, "classifier": split_summary(classification) if classification else {"enabled": False},
                               "reuse_run_id": str(payload.reuse_run_id) if payload.reuse_run_id else None}, metrics={})
    session.add(run); session.commit(); session.refresh(run)
    return run_json(run)


@router.get("", summary="История экспериментов устойчивости")
def list_runs(dataset_id: UUID, session: SessionDep, limit: Annotated[int, Query(ge=1, le=100)] = 100):
    get_dataset_or_404(session, dataset_id)
    rows = session.scalars(select(StabilityRun).where(StabilityRun.dataset_id == dataset_id)
                           .order_by(StabilityRun.created_at.desc(), StabilityRun.id.desc()).limit(limit))
    return [run_json(run) for run in rows]


@router.get("/summary.csv", summary="Скачать сводку экспериментов CSV")
def summary_csv(dataset_id: UUID, session: SessionDep):
    get_dataset_or_404(session, dataset_id)
    runs = session.scalars(select(StabilityRun).where(StabilityRun.dataset_id == dataset_id, StabilityRun.status == "completed").order_by(StabilityRun.created_at))
    rows = [["run_id", "source_run_id", "data_revision", "labels_revision", "transform", "severity", "value", "top_k", "count", "neighbor_retention", "embedding_cosine", "class_agreement_before", "class_agreement_after", "seconds", "neighbor_retention_p10", "trustworthiness_before", "trustworthiness_after", "silhouette_before", "silhouette_after", "balanced_accuracy_before", "balanced_accuracy_after", "classifier_split_sha256"]]
    for run in runs:
        t, m = run.config["transform"], run.metrics
        rows.append([str(run.id), str(run.source_run_id), run.data_revision, run.labels_revision, t["kind"], t["severity"], t["value"], run.config["top_k"], m.get("processed_count"), m.get("neighbor_retention"), m.get("embedding_cosine"), m.get("class_agreement_before"), m.get("class_agreement_after"), m.get("total_seconds"), m.get("neighbor_retention_p10"), m.get("geometry", {}).get("before", {}).get("trustworthiness"), m.get("geometry", {}).get("after", {}).get("trustworthiness"), m.get("geometry", {}).get("before", {}).get("silhouette"), m.get("geometry", {}).get("after", {}).get("silhouette"), m.get("classifier", {}).get("before", {}).get("balanced_accuracy"), m.get("classifier", {}).get("after", {}).get("balanced_accuracy"), m.get("classifier", {}).get("split_sha256")])
    return Response(csv_data(rows), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="stability-summary.csv"'})


@router.get("/{run_id}", summary="Состояние эксперимента устойчивости")
def read_run(dataset_id: UUID, run_id: UUID, session: SessionDep):
    _, run = get_run(session, dataset_id, run_id)
    return run_json(run)


@router.get("/{run_id}/result", summary="Общая проекция и метрики каждого изображения")
def read_result(dataset_id: UUID, run_id: UUID, session: SessionDep):
    dataset, run = get_run(session, dataset_id, run_id)
    result = load_report(run)
    current_ids = set(str(value) for value in session.scalars(select(ImageRecord.id).where(ImageRecord.dataset_id == dataset_id,
                     *([] if run.config["include_excluded"] else [ImageRecord.excluded_from_export.is_(False)]))))
    points = [{key: value for key, value in point.items() if key not in ("neighbors_before", "neighbors_after")} for point in result["points"]]
    for point in points:
        point["content_url"] = content_url(dataset_id, point["image_id"])
        point["preview_url"] = preview_url(dataset_id, run_id, point["image_id"])
    return {"run": run_json(run), "metrics": result["metrics"], "transform": result["transform"], "points": points,
            "projection": result["projection"], "data_changed_since_run": dataset.data_revision != run.data_revision,
            "labels_changed_since_run": dataset.labels_revision != run.labels_revision,
            "selection_changed_since_run": current_ids != set(result["image_ids"])}


@router.get("/{run_id}/images/{image_id}/neighbors", summary="Соседи изображения до и после воздействия")
def image_neighbors(dataset_id: UUID, run_id: UUID, image_id: UUID, session: SessionDep):
    _, run = get_run(session, dataset_id, run_id)
    report = load_report(run)
    point = next((p for p in report["points"] if p["image_id"] == str(image_id)), None)
    if point is None:
        raise HTTPException(404, "Изображение не входит в эксперимент.")
    def expand(items):
        result = []
        for neighbor in items:
            other = report["points"][neighbor["index"]]
            result.append({"image_id": other["image_id"], "relative_path": other["relative_path"], "sha256": other["sha256"], "label": other["label_snapshot"],
                           "similarity": neighbor["similarity"], "content_url": content_url(dataset_id, other["image_id"]),
                           "preview_url": preview_url(dataset_id, run_id, other["image_id"])})
        return result
    return {"before": expand(point["neighbors_before"]), "after": expand(point["neighbors_after"])}


@router.get("/{run_id}/images/{image_id}/preview", summary="Предпросмотр применённого воздействия")
def image_preview(dataset_id: UUID, run_id: UUID, image_id: UUID, session: SessionDep):
    from PIL import Image, ImageOps
    _, run = get_run(session, dataset_id, run_id)
    if run.status != "completed":
        raise HTTPException(409, "Предпросмотр доступен после завершения эксперимента.")
    if str(image_id) not in run.config["image_ids"]:
        raise HTTPException(404, "Изображение не входит в эксперимент.")
    image = session.scalar(select(ImageRecord).where(ImageRecord.id == image_id, ImageRecord.dataset_id == dataset_id))
    if image is None:
        raise HTTPException(404, "Исходное изображение недоступно.")
    storage = ImageStorage(settings.storage_path, settings.max_image_bytes, settings.max_image_pixels)
    try:
        with Image.open(storage.path_for(image.storage_key), formats=["JPEG", "PNG"]) as original:
            if original.width * original.height > settings.max_image_pixels:
                raise ValueError("Слишком большое изображение.")
            with ImageOps.exif_transpose(original).convert("RGB") as prepared:
                with perturb_image(prepared, run.config["transform"]) as transformed:
                    transformed.thumbnail((960, 960))
                    buffer = io.BytesIO()
                    # PNG не вносит дополнительное JPEG-искажение в предпросмотр.
                    transformed.save(buffer, format="PNG")
        return Response(buffer.getvalue(), media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(409, "Не удалось подготовить предпросмотр.") from exc


@router.get("/{run_id}/report.json", summary="Скачать полный отчёт эксперимента JSON")
def download_report(dataset_id: UUID, run_id: UUID, session: SessionDep):
    _, run = get_run(session, dataset_id, run_id)
    load_report(run)
    return FileResponse(report_path(run), media_type="application/json", filename=f"stability-{run_id}.json")


@router.get("/{run_id}/export", summary="Скачать эксперимент: JSON, CSV и признаки NPY")
def export_run(dataset_id: UUID, run_id: UUID, session: SessionDep):
    _, run = get_run(session, dataset_id, run_id)
    report = load_report(run)
    directory = report_path(run).parent
    columns = ["image_id", "relative_path", "label_snapshot", "sha256", "neighbor_retention", "embedding_cosine", "cosine_distance", "class_agreement_before", "class_agreement_after", "x", "y", "after_x", "after_y"]
    with tempfile.NamedTemporaryFile(prefix="vds-stability-", suffix=".zip", delete=False) as file:
        path = Path(file.name)
    try:
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
            archive.write(directory / "report.json", "report.json")
            archive.write(directory / "before.npy", "before.npy")
            archive.write(directory / "after.npy", "after.npy")
            archive.writestr("images.csv", csv_data([columns] + [[point.get(key) for key in columns] for point in report["points"]]))
            neighborhood = report["metrics"].get("class_neighborhood")
            if neighborhood:
                before_edges = {(e["row"], e["col"]): e["count"] for e in neighborhood["before"]["counts"]}
                after_edges = {(e["row"], e["col"]): e["count"] for e in neighborhood["after"]["counts"]}
                matrix_rows = [["query_class", "neighbor_class", "before_count", "after_count", "before_share", "after_share"]]
                for i, j in sorted(set(before_edges) | set(after_edges)):
                    b, a = before_edges.get((i, j), 0), after_edges.get((i, j), 0)
                    bt, at = neighborhood["before"]["row_totals"][i], neighborhood["after"]["row_totals"][i]
                    matrix_rows.append([neighborhood["classes"][i], neighborhood["classes"][j], b, a, b / bt if bt else None, a / at if at else None])
                archive.writestr("class-neighborhood.csv", csv_data(matrix_rows))
            classifier = report["metrics"].get("classifier")
            if classifier:
                archive.writestr("classifier.json", json.dumps(classifier, ensure_ascii=False, indent=2))
                archive.writestr("class-recall.csv", csv_data([["class", "test_support", "recall_before", "recall_after", "delta"]] + [[r["label"], r["support"], r["recall_before"], r["recall_after"], r["recall_delta"]] for r in classifier["per_class"]]))
                for name in ("before", "after"):
                    archive.writestr("confusion-" + name + ".csv", csv_data([["true_class / predicted_class"] + classifier["classes"]] + [[label] + row for label, row in zip(classifier["classes"], classifier[name]["confusion_matrix"])]))
            if run.config.get("classification_rows"):
                fields = ["filename", "true_label", "split", "source_group"]
                archive.writestr("classifier-split.csv", csv_data([fields] + [[row[key] for key in fields] for row in run.config["classification_rows"]]))
            archive.writestr("README.txt", "NPY rows match report.json points and images.csv. PCA fitted on before only. Neighbor metrics use full embeddings. Labels are snapshots, not independently verified ground truth.\n")
        return FileResponse(path, media_type="application/zip", filename=f"stability-{run_id}.zip", background=BackgroundTask(path.unlink, missing_ok=True))
    except Exception:
        path.unlink(missing_ok=True)
        raise

