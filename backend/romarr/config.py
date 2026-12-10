"""Process configuration, read from ROMARR_* environment variables.

User-facing settings live in the database (see romarr.settings), not here.
"""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ROMARR_")

    database_url: str = "postgresql+asyncpg://romarr:romarr@localhost:5432/romarr"
    config_dir: Path = Path("/config")
    static_dir: Path | None = None
    host: str = "0.0.0.0"
    port: int = 6464
    log_level: str = "INFO"

    @property
    def log_dir(self) -> Path:
        return self.config_dir / "logs"


@lru_cache
def get_config() -> Config:
    return Config()
