"""Настройки серверной части"""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    db_host: str = "localhost"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "visual_dataset_scope"
    db_user: str = "vds_app"
    db_password: SecretStr = Field(min_length=1)

    storage_root: Path = PROJECT_ROOT / "storage"
    max_image_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    max_image_pixels: int = Field(default=25_000_000, ge=1)

    # Только публичные параметры Supabase. Серверный secret/service_role не нужен.
    supabase_url: str = ""
    supabase_publishable_key: str = ""

    @property
    def storage_path(self) -> Path:
        """Разрешить относительный путь от корня проекта."""
        if self.storage_root.is_absolute():
            return self.storage_root.resolve()
        return (PROJECT_ROOT / self.storage_root).resolve()


settings = Settings()
