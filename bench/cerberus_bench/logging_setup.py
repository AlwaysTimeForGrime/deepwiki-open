"""loguru configuration for the CLI and runners."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from loguru import logger


class InterceptHandler(logging.Handler):
    """Route stdlib logging into loguru."""

    # pyrefly: ignore[missing-override-decorator]
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        frame, depth = logging.currentframe(), 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def setup_logging(
    *,
    verbosity: int = 0,
    quiet: bool = False,
    log_file: Path | None = None,
    log_json: bool = False,
    debug: bool = False,
) -> None:
    logger.remove()
    if quiet:
        level = "ERROR"
    elif verbosity >= 3:
        level = "TRACE"
    elif debug or verbosity >= 2:
        level = "DEBUG"
    elif verbosity == 1:
        level = "INFO"
    else:
        level = os.environ.get("DEEPWIKI_BENCH_LOG_LEVEL", "WARNING").upper()

    logger.add(
        sys.stderr,
        level=level,
        serialize=log_json,
        enqueue=False,
        backtrace=debug,
        diagnose=False,
    )
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        logger.add(
            log_file,
            level="DEBUG" if debug else level,
            serialize=log_json,
            rotation="20 MB",
            retention=5,
            enqueue=False,
            backtrace=False,
            diagnose=False,
        )

    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
    for name in ("uvicorn", "httpx", "openai", "voyageai", "urllib3"):
        logging.getLogger(name).handlers = [InterceptHandler()]
        logging.getLogger(name).propagate = False


def add_run_log(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return logger.add(
        path,
        level="DEBUG",
        serialize=False,
        enqueue=False,
        backtrace=False,
        diagnose=False,
    )


def remove_run_log(handler_id: int) -> None:
    try:
        logger.remove(handler_id)
    except ValueError:
        pass


def redact(text: str) -> str:
    """Best-effort redaction for messages that may contain credentials."""
    for marker in ("sk-", "pa-", "Bearer "):
        if marker in text:
            return text.split(marker)[0] + marker + "[redacted]"
    return text
