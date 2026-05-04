#!/usr/bin/env python3
"""Entry point para execução via cron (3x/dia).

Modos:
  python3 cron_job.py            -> executa Gmail polling
  python3 cron_job.py --digest   -> envia resumo diário (20h)
  python3 cron_job.py --fathom   -> faz polling direto na Fathom API (since 1d)
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone

# Permite rodar como script standalone
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import gmail_poller, summarizer  # noqa: E402
from src import fathom_client, idempotency  # noqa: E402
from src.classifier import classify  # noqa: E402
from src.actions import handle as run_action  # noqa: E402
from src.logger import get_logger, log_event  # noqa: E402

log = get_logger("cron")


def _fathom_polling(hours_back: int = 24) -> dict:
    """Busca reuniões recentes diretamente na API Fathom."""
    since = (datetime.now(timezone.utc) - timedelta(hours=hours_back)).isoformat()
    log.info("Fathom polling desde %s", since)
    meetings = fathom_client.list_meetings(since_iso=since, limit=50)
    log.info("Fathom retornou %d reuniões", len(meetings))

    out = {"candidates": len(meetings), "processed": 0,
           "skipped": 0, "errors": 0, "by_ramo": {}}
    for m in meetings:
        # Garante transcrição completa
        if m.recording_id and not m.transcript:
            full = fathom_client.get_meeting(m.recording_id)
            if full:
                m = full
        meeting_id = idempotency.make_id(m.recording_id, m.title, m.started_at)
        if idempotency.already_processed(meeting_id):
            out["skipped"] += 1
            continue
        try:
            cls = classify(m)
            res = run_action(m, cls)
            idempotency.mark_processed(meeting_id, cls.ramo, m.title, "fathom-cron")
            out["processed"] += 1
            out["by_ramo"][cls.ramo] = out["by_ramo"].get(cls.ramo, 0) + 1
            log_event("processed", source="fathom-cron",
                      meeting_id=meeting_id, ramo=cls.ramo,
                      success=res.success, error=res.error, title=m.title)
        except Exception as e:
            log.exception("Erro processando %s: %s", m.recording_id, e)
            out["errors"] += 1
    log.info("Fathom polling fim: %s", out)
    log_event("fathom_cycle", **out)
    return out


def main():
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group()
    g.add_argument("--digest", action="store_true", help="envia resumo diário e sai")
    g.add_argument("--fathom", action="store_true", help="polling direto na Fathom API")
    args = p.parse_args()

    if args.digest:
        ok = summarizer.send_daily_digest()
        sys.exit(0 if ok else 1)

    if args.fathom:
        _fathom_polling()
        sys.exit(0)

    # Default: Gmail
    gmail_poller.run_once()
    sys.exit(0)


if __name__ == "__main__":
    main()
