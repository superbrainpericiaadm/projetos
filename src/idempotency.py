"""Controle de idempotência via SQLite.

Garante que cada reunião (recording_id ou hash) seja processada uma única vez.
"""
from __future__ import annotations

import hashlib
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator, Optional

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS processed (
    id           TEXT PRIMARY KEY,
    ramo         TEXT NOT NULL,
    titulo       TEXT,
    source       TEXT,            -- 'webhook' | 'gmail'
    processed_at TEXT NOT NULL,
    extra        TEXT             -- JSON livre
);
CREATE INDEX IF NOT EXISTS idx_processed_at ON processed(processed_at);
CREATE INDEX IF NOT EXISTS idx_ramo ON processed(ramo);
"""


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(config.PROCESSED_DB)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with _conn() as c:
        c.executescript(_SCHEMA)
        c.commit()


def make_id(recording_id: Optional[str], titulo: str, dt_iso: Optional[str]) -> str:
    """Retorna ID estável para uma reunião.

    Se houver recording_id do Fathom, usa direto (mais confiável).
    Caso contrário, hash de (titulo + data) para evitar duplicação ao bater Gmail.
    """
    if recording_id:
        return f"fathom:{recording_id}"
    base = f"{titulo}|{dt_iso or ''}"
    h = hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]
    return f"hash:{h}"


def already_processed(meeting_id: str) -> bool:
    init_db()
    with _conn() as c:
        row = c.execute(
            "SELECT 1 FROM processed WHERE id = ? LIMIT 1", (meeting_id,)
        ).fetchone()
        return row is not None


def mark_processed(
    meeting_id: str,
    ramo: str,
    titulo: str,
    source: str,
    extra: Optional[str] = None,
) -> None:
    init_db()
    ts = datetime.now(timezone.utc).isoformat()
    with _conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO processed (id, ramo, titulo, source, processed_at, extra) "
            "VALUES (?,?,?,?,?,?)",
            (meeting_id, ramo, titulo, source, ts, extra),
        )
        c.commit()


def stats_today() -> dict:
    """Retorna contagem por ramo no dia corrente (UTC)."""
    init_db()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out = {"A": 0, "B": 0, "C": 0, "D": 0, "total": 0}
    with _conn() as c:
        rows = c.execute(
            "SELECT ramo, COUNT(*) AS n FROM processed "
            "WHERE substr(processed_at,1,10) = ? GROUP BY ramo",
            (today,),
        ).fetchall()
    for r in rows:
        ramo = r["ramo"]
        if ramo in out:
            out[ramo] = r["n"]
        out["total"] += r["n"]
    return out
