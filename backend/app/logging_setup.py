import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from app.config import BASE_DIR

LOG_DIR = BASE_DIR / "logs"
LOG_FILE = LOG_DIR / "backend.log"


class _FlushTee:
    """Forwards writes to original stream (safe on Windows cp1252) and a file logger with immediate flush."""

    _is_tee = True

    def __init__(self, orig_stream, logger: logging.Logger, level: int):
        self._orig = orig_stream
        self._logger = logger
        self._level = level
        self._buf = ""

    def write(self, data: str):
        if not data:
            return 0
        try:
            self._orig.write(data)
            self._orig.flush()
        except UnicodeEncodeError:
            enc = getattr(self._orig, "encoding", None) or "utf-8"
            self._orig.write(data.encode(enc, errors="replace").decode(enc, errors="replace"))
            self._orig.flush()
        except Exception:
            pass

        self._buf += data
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            stripped = line.rstrip("\r")
            if stripped:
                self._logger.log(self._level, stripped)
        return len(data)

    def flush(self):
        try:
            self._orig.flush()
        except Exception:
            pass

    def isatty(self):
        return bool(getattr(self._orig, "isatty", lambda: False)())

    def fileno(self):
        return self._orig.fileno()


def configure_backend_logging() -> Path:
    """Configures persistent rotating file logging + immediate console flushing."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = Path(os.getenv("BACKEND_LOG_FILE") or LOG_FILE)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    already_file = any(
        isinstance(h, RotatingFileHandler) and Path(getattr(h, "baseFilename", "")) == log_path.resolve()
        for h in root.handlers
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    if not already_file:
        file_handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)

        for uv_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            uv_logger = logging.getLogger(uv_name)
            if not uv_logger.propagate and not any(isinstance(h, RotatingFileHandler) for h in uv_logger.handlers):
                uv_logger.addHandler(file_handler)

    # Dedicated logger for print() teeing so it writes cleanly to backend.log without duplicating stdout
    tee_logger = logging.getLogger("backend.stdout")
    tee_logger.propagate = False
    tee_logger.setLevel(logging.INFO)
    if not tee_logger.handlers:
        tee_handler = RotatingFileHandler(
            log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        tee_handler.setFormatter(formatter)
        tee_logger.addHandler(tee_handler)

    if not getattr(sys.stdout, "_is_tee", False):
        sys.stdout = _FlushTee(sys.stdout, tee_logger, logging.INFO)
    if not getattr(sys.stderr, "_is_tee", False):
        sys.stderr = _FlushTee(sys.stderr, tee_logger, logging.ERROR)

    return log_path
