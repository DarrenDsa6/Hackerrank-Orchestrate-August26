"""Standard logging configuration shared across the application."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

LOG_FORMAT: Final[str] = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"

LOG_LEVELS: Final[dict[str, int]] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _build_console_handler() -> logging.Handler:
    """Create a stream handler that writes formatted records to stdout."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    return handler


def _build_file_handler(log_file: Path) -> logging.Handler:
    """Create a rotating file handler so logs persist without growing unbounded."""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    return handler


def setup_logging(level: str | int = "INFO", log_file: Path | None = None) -> None:
    """Configure the root logger once with a console and an optional rotating file handler."""
    root_logger = logging.getLogger()
    if root_logger.handlers:
        return

    resolved_level: int = LOG_LEVELS.get(level, level) if isinstance(level, str) else level
    root_logger.setLevel(resolved_level)
    root_logger.addHandler(_build_console_handler())
    if log_file is not None:
        root_logger.addHandler(_build_file_handler(log_file))


def get_logger(name: str) -> logging.Logger:
    """Return a named module logger ready for use after setup_logging."""
    return logging.getLogger(name)
