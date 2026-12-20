"""User-facing settings, stored as one JSON document in the settings table."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from romarr.models import Setting

SETTINGS_KEY = "app"


class AfterImport(StrEnum):
    LEAVE = "leave"
    MOVE = "move"
    DELETE = "delete"


class ImportFolder(BaseModel):
    path: str = Field(min_length=1)
    # What happens to a file once everything in it is in the library.
    after: AfterImport = AfterImport.LEAVE
    move_to: str | None = None  # for "move"; default: <path>/imported
    # What happens to a file in which nothing matches a game. Files that failed or couldn't
    # be read always stay.
    unmatched: AfterImport = AfterImport.LEAVE
    unmatched_to: str | None = None  # for "move"; default: <path>/unmatched


class AppSettings(BaseModel):
    # Ignore keys from older versions instead of failing to load.
    model_config = ConfigDict(extra="ignore")

    worker_concurrency: int = Field(
        default=2, ge=1, le=16, description="How many background jobs run at the same time."
    )
    import_folders: list[ImportFolder] = Field(
        default_factory=lambda: [ImportFolder(path="/import")],
        description="Folders checked for new files to import.",
    )
    import_scan_minutes: int = Field(default=1, ge=1, le=1440)
    region_priority: list[str] = Field(
        default_factory=lambda: ["USA", "World", "Europe", "Japan"],
        description="1G1R: preferred regions, best first.",
    )
    language_priority: list[str] = Field(
        default_factory=lambda: ["En"], description="1G1R: preferred languages, best first."
    )
    recycle_bin_days: int = Field(
        default=7, ge=0, le=365, description="Deleted files are kept this long. 0 keeps them."
    )
    verify_interval_days: int = Field(
        default=90, ge=0, le=3650,
        description="Files not checked for this long are due a bitrot check. 0: never.",
    )  # fmt: skip
    verify_every_minutes: int = Field(
        default=5, ge=1, le=1440,
        description="One due file is checked this often (a slow trickle, not bursts).",
    )  # fmt: skip
    cover_art_online: bool = Field(
        default=False,
        description="Fetch cover art from thumbnails.libretro.com (needs internet).",
    )
    cover_art_folder: str | None = Field(
        default=None,
        description="A local copy of the libretro-thumbnails repositories, used first.",
    )
    backup_keep: int = Field(
        default=7, ge=0, le=365, description="Daily database backups to keep. 0: no backups."
    )


async def load_settings(session: AsyncSession) -> AppSettings:
    row = await session.get(Setting, SETTINGS_KEY)
    return AppSettings.model_validate(row.value if row else {})


async def save_settings(session: AsyncSession, settings: AppSettings) -> AppSettings:
    await session.merge(Setting(key=SETTINGS_KEY, value=settings.model_dump()))
    await session.commit()
    return settings
