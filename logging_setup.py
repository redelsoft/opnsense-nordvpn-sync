"""Logging: console + size-based rotating log file (.log, .log.1 ... .log.N)."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from typing import Optional

LOG_FORMAT = "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    log_file: Optional[str],
    file_level: str = "INFO",
    console_level: str = "INFO",
    max_bytes: int = 100 * 1024 * 1024,
    backup_count: int = 9,
) -> logging.Logger:
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG)  # handlers decide what is emitted
    formatter = logging.Formatter(LOG_FORMAT, DATE_FORMAT)

    console = logging.StreamHandler(sys.stdout)
    console.setLevel(console_level)
    console.setFormatter(formatter)
    root.addHandler(console)

    if log_file:
        directory = os.path.dirname(os.path.abspath(log_file))
        try:
            os.makedirs(directory, exist_ok=True)
            # maxBytes=100MB, backupCount=9 -> file.log + file.log.1 .. file.log.9 (10 files)
            file_handler = RotatingFileHandler(
                log_file, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
            )
        except OSError as exc:
            root.error(
                "Cannot open log file %s (%s). Check that the directory is mounted and "
                "writable by the container user (uid %s). Continuing with console logging only.",
                log_file, exc, os.getuid(),
            )
        else:
            file_handler.setLevel(file_level)
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)

    return logging.getLogger("sync")
