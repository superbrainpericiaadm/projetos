"""Resumo diário (envia e-mail às 20h BRT via cron)."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Iterator

from . import config, idempotency
from .actions import _send_email
from .logger import get_logger, log_event

log = get_logger("summarizer")


def _today_brt_str() -> str:
    return datetime.now(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y")


def _today_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _read_jsonl(date_iso: str) -> Iterator[dict]:
    if not config.JSONL_LOG.exists():
        return
    with open(config.JSONL_LOG, "r", encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (rec.get("ts") or "").startswith(date_iso):
                yield rec


def _estimate_cost(date_iso: str) -> tuple[int, int, float]:
    tin = tout = 0
    for rec in _read_jsonl(date_iso):
        ev = rec.get("event")
        if ev in ("processed", "action_completed"):
            tin += int(rec.get("tokens_in") or 0)
            tout += int(rec.get("tokens_out") or 0)
    cost_usd = (
        tin / 1_000_000 * config.HAIKU_PRICE_INPUT_PER_MTOK
        + tout / 1_000_000 * config.HAIKU_PRICE_OUTPUT_PER_MTOK
    )
    cost_brl = cost_usd * config.USD_BRL
    return tin, tout, cost_brl


def _list_errors_today(date_iso: str) -> list[str]:
    erros = []
    for rec in _read_jsonl(date_iso):
        if rec.get("event") == "action_completed" and not rec.get("success"):
            erros.append(
                f"- {rec.get('meeting_title','?')} (ramo {rec.get('ramo','?')}): "
                f"{rec.get('error') or rec.get('detail') or 'erro desconhecido'}"
            )
        elif rec.get("event") == "processed" and rec.get("error"):
            erros.append(
                f"- {rec.get('title','?')} (ramo {rec.get('ramo','?')}): {rec['error']}"
            )
    return erros


def build_summary() -> tuple[str, str]:
    stats = idempotency.stats_today()
    date_iso = _today_iso()
    tin, tout, cost_brl = _estimate_cost(date_iso)
    erros = _list_errors_today(date_iso)

    subject = f"[P37] Resumo de triagem — {_today_brt_str()}"

    body_lines = [
        f"Processadas hoje: {stats['total']} reuniões",
        f"- Tática: {stats['A']}",
        f"- Anamnese: {stats['B']}",
        f"- Outras-cliente: {stats['C']}",
        f"- Ignoradas: {stats['D']}",
        "",
        f"Erros: {len(erros)}",
    ]
    if erros:
        body_lines.append("")
        body_lines.extend(erros)

    body_lines.append("")
    body_lines.append(
        f"Custo estimado do dia: R$ {cost_brl:.2f} "
        f"({tin} tokens in, {tout} tokens out, Haiku 4.5)"
    )
    body_lines.append("")
    body_lines.append("-- P37 Triagem")

    body = "\n".join(body_lines)
    return subject, body


def send_daily_digest() -> bool:
    stats = idempotency.stats_today()
    if stats["total"] == 0:
        log_event("daily_digest_skipped", reason="nothing_processed_today")
        return True
    subject, body = build_summary()
    ok = _send_email(config.DAILY_DIGEST_TO, subject, body)
    log_event("daily_digest_sent", to=config.DAILY_DIGEST_TO, ok=ok)
    return ok


if __name__ == "__main__":
    s, b = build_summary()
    print(s)
    print()
    print(b)
