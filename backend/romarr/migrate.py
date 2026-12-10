import logging
import time

from alembic import command
from alembic.config import Config as AlembicConfig

from romarr.config import get_config

log = logging.getLogger(__name__)


def alembic_config(database_url: str | None = None) -> AlembicConfig:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", "romarr:migrations")
    # configparser treats % specially
    url = database_url or get_config().database_url
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def migrate(database_url: str | None = None, wait_seconds: float = 60) -> None:
    """Upgrade the database to the latest schema, waiting for Postgres to come up."""
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            command.upgrade(alembic_config(database_url), "head")
            return
        except (OSError, ConnectionError) as exc:
            if time.monotonic() > deadline:
                raise
            log.warning("Database not reachable yet (%s), retrying", exc)
            time.sleep(2)
