"""Logging configuration — dual handler: console + rotating file."""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def setup_logging(
    log_level: str = "INFO",
    log_dir: Path = Path("logs"),
    log_max_bytes: int = 10_485_760,
    log_backup_count: int = 5,
) -> None:
    """Configure root logger with console and rotating file handlers."""
    log_dir.mkdir(parents=True, exist_ok=True)

    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    formatter = logging.Formatter(fmt)

    root = logging.getLogger()
    root.setLevel(getattr(logging, log_level, logging.INFO))

    # Console handler
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    # Rotating file handler
    file_handler = RotatingFileHandler(
        log_dir / "cctv.log",
        maxBytes=log_max_bytes,
        backupCount=log_backup_count,
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
