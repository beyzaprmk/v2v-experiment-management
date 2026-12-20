"""Application (operator) logging on stderr and optionally to the configured Manager log directory.

Not a source of experimental measurements.
"""

import json
import logging
from pathlib import Path

from config.models import LoggingConfig
from utils.time import format_utc, utc_now

MANAGER_LOG_FILE = "manager.log"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        document = {
            "wall_time": format_utc(utc_now()),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            document["exception"] = self.formatException(record.exc_info)
        return json.dumps(document, ensure_ascii=False)


def configure_logging(config: LoggingConfig, *, log_dir: Path | None = None) -> None:
    formatter: logging.Formatter = (
        JsonFormatter() if config.format == "json" else logging.Formatter("%(levelname)s %(name)s: %(message)s")
    )
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    handlers: list[logging.Handler] = [stream_handler]

    if log_dir is not None:
        try:
            if log_dir.is_dir():
                file_handler = logging.FileHandler(log_dir / MANAGER_LOG_FILE, encoding="utf-8")
                file_handler.setFormatter(formatter)
                handlers.append(file_handler)
        except OSError:
            pass

    root = logging.getLogger()
    for existing in list(root.handlers):
        if isinstance(existing, logging.FileHandler):
            existing.close()
    root.handlers[:] = handlers
    root.setLevel(config.level)
    # Revision checks run on most commands; only migration *changes* are worth reporting.
    logging.getLogger("alembic.runtime.migration").setLevel(max(logging.WARNING, root.level))
