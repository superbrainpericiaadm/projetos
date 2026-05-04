"""Logger humano-legível + JSONL append-only para P37."""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config


def _setup_root_logger() -> logging.Logger:
    logger = logging.getLogger("p37")
    if logger.handlers:
        return logger
    level = getattr(logging, config.LOG_LEVEL, logging.INFO)
    logger.setLevel(level)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)

    log_file = config.LOG_DIR / "p37.log"
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    return logger


log = _setup_root_logger()


def get_logger(name: str) -> logging.Logger:
    """Retorna logger filho do logger raiz `p37`."""
    return logging.getLogger(f"p37.{name}")


def log_event(event: str, **payload: Any) -> None:
    """Append linha JSONL no log estruturado.

    Nunca loga credenciais; quem chama é responsável por sanitizar.
    """
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **payload,
    }
    try:
        with open(config.JSONL_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as e:  # disco cheio, perm, etc — não derruba o serviço
        log.error("Falha ao escrever JSONL: %s", e)
