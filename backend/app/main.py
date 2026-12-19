"""Серверная часть Visual Dataset Scope"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import FileResponse, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from functools import lru_cache
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.database import engine
from backend.app.routes.datasets import router as datasets_router
from backend.app.routes.images import router as images_router
from backend.app.routes.labels import router as labels_router
from backend.app.routes.quality import router as quality_router
from backend.app.routes.analysis import router as analysis_router
from backend.app.routes.exploration import router as exploration_router
from backend.app.routes.export import router as export_router
from backend.app.routes.stability import router as stability_router
from backend.app.config import PROJECT_ROOT, settings

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title="Visual Dataset Scope",
    description=(
        "API визуального исследования и контроля качества "
        "датасетов изображений."
    ),
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(datasets_router)
app.include_router(images_router)
app.include_router(labels_router)
app.include_router(quality_router)
app.include_router(analysis_router)
app.include_router(exploration_router)
app.include_router(export_router)
app.include_router(stability_router)


@app.exception_handler(SQLAlchemyError)
async def database_error(request, exc):
    import logging
    logging.getLogger(__name__).exception("Ошибка доступа к базе данных", exc_info=exc)
    return JSONResponse(status_code=503, content={
        "detail": "База данных недоступна или её схема требует обновления. Перезапустите приложение командой python -m backend.",
    })

FRONTEND = PROJECT_ROOT / "frontend"


@app.get("/api/cloud/config", tags=["Облачный профиль"])
def cloud_config():
    """Публичная конфигурация без паролей и серверных ключей."""
    url = settings.supabase_url.strip().rstrip("/")
    key = settings.supabase_publishable_key.strip()
    enabled = url.startswith("https://") and url.endswith(".supabase.co") and key.startswith("sb_publishable_")
    return JSONResponse(
        {"enabled": enabled, "url": url if enabled else "", "publishableKey": key if enabled else ""},
        headers={"Cache-Control": "no-store"},
    )


@lru_cache(maxsize=1)
def plotly_javascript():
    from plotly.offline import get_plotlyjs
    return get_plotlyjs()


@app.get("/assets/plotly.min.js", include_in_schema=False)
def serve_plotly():
    return Response(plotly_javascript(), media_type="text/javascript", headers={"Cache-Control": "public, max-age=86400"})


app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")


@app.get("/", include_in_schema=False)
def frontend():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})

@app.get(
    "/api/health",
    tags=["Состояние"],
    summary="Проверить доступность приложения",
)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/api/health/db",
    tags=["Состояние"],
    summary="Проверить подключение к PostgreSQL",
)
def database_health() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            result = connection.execute(
                text(
                    "SELECT current_database() AS database, "
                    "current_user AS username"
                )
            ).mappings().one()
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Подключение к базе данных недоступно.",
        ) from None

    return {
        "status": "ok",
        "database": result["database"],
        "user": result["username"],
    }
