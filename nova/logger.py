"""
Logger. Default: human-readable console output with colour.
Set LOG_FORMAT=json to switch to structured JSON for production / shipping logs.
"""
import logging
import os

import structlog

from nova.config import settings

_LOG_FORMAT = os.environ.get("LOG_FORMAT", "console").lower()


def _configure() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    logging.basicConfig(format="%(message)s", level=level)

    if _LOG_FORMAT == "json":
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True, pad_event=25)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.TimeStamper(fmt="%H:%M:%S"),
            structlog.stdlib.add_log_level,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
    )


_configure()
log = structlog.get_logger()
