"""Application (operator) logging on stderr. Not a source of experimental measurements."""

import json
import logging

from v2v_experiment_manager.config.models import LoggingConfig
from v2v_experiment_manager.utils.time import format_utc, utc_now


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


def configure_logging(config: LoggingConfig) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(
        JsonFormatter() if config.format == "json" else logging.Formatter("%(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(config.level)
    # Revision checks run on most commands; only migration *changes* are worth reporting.
    logging.getLogger("alembic.runtime.migration").setLevel(max(logging.WARNING, root.level))
