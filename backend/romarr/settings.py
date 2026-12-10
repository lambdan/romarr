"""User-facing settings, stored as one JSON document in the settings table."""

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import Setting

SETTINGS_KEY = "app"


class AppSettings(BaseModel):
    # Ignore keys from older versions instead of failing to load.
    model_config = ConfigDict(extra="ignore")

    worker_concurrency: int = Field(
        default=2, ge=1, le=16, description="How many background jobs run at the same time."
    )


async def load_settings(session: AsyncSession) -> AppSettings:
    row = await session.get(Setting, SETTINGS_KEY)
    return AppSettings.model_validate(row.value if row else {})


async def save_settings(session: AsyncSession, settings: AppSettings) -> AppSettings:
    await session.merge(Setting(key=SETTINGS_KEY, value=settings.model_dump()))
    await session.commit()
    return settings
