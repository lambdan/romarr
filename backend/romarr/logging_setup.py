import logging
from logging.handlers import RotatingFileHandler

from romarr.config import get_config

LOG_FILE_NAME = "romarr.log"


def setup_logging() -> None:
    """Log to stdout, and to /config/logs/romarr.log when the folder is writable."""
    config = get_config()
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(config.log_level.upper())
    for handler in list(root.handlers):
        root.removeHandler(handler)

    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.addHandler(stream)

    try:
        config.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            config.log_dir / LOG_FILE_NAME, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
        )
    except OSError as exc:
        root.warning("Logging to file is disabled: %s", exc)
        return
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
