"""Polling Gmail por e-mails de transcrição Fathom.

Usado pelo cron 3x/dia. Vasculha caixa do superbrainpericia.adm@gmail.com
buscando notificações de reuniões da Fathom, extrai recording_id (se houver)
ou metadados, e despacha para o pipeline de classificação/ação.
"""
from __future__ import annotations

import base64
import re
from datetime import datetime, timezone
from email import message_from_bytes
from typing import Optional

from . import config, fathom_client, idempotency
from .actions import handle as run_action
from .classifier import classify
from .fathom_client import FathomMeeting
from .google_auth import gmail_service
from .logger import get_logger, log_event

log = get_logger("gmail_poller")

RECORDING_ID_RX = re.compile(r"fathom\.video/(?:share|calls)/([A-Za-z0-9_-]{6,})")
TITLE_RX = re.compile(r"(?:Notes?|Recap|Resumo|Transcript)[:\s\-]+(.+?)(?:\n|$)", re.IGNORECASE)


def _decode_part(part) -> str:
    payload = part.get_payload(decode=True)
    if not payload:
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _msg_to_text(msg) -> str:
    if msg.is_multipart():
        chunks = []
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype in ("text/plain", "text/html"):
                chunks.append(_decode_part(part))
        return "\n".join(chunks)
    return _decode_part(msg)


def _extract_recording_id(text: str) -> Optional[str]:
    m = RECORDING_ID_RX.search(text or "")
    return m.group(1) if m else None


def _extract_title(headers: dict, body_text: str) -> str:
    subj = headers.get("Subject") or ""
    subj = re.sub(r"^\[?(Fathom|Notes?|Recap)\]?[:\s\-]+", "", subj, flags=re.IGNORECASE).strip()
    if subj:
        return subj
    m = TITLE_RX.search(body_text)
    if m:
        return m.group(1).strip()[:200]
    return "(sem título)"


def fetch_recent_messages(service, query: str = config.GMAIL_QUERY, max_results: int = 50):
    """Lista mensagens recentes que batem o query Gmail."""
    try:
        resp = service.users().messages().list(
            userId="me", q=query, maxResults=max_results,
        ).execute()
    except Exception as e:
        log.error("Falha listando Gmail: %s", e)
        return []
    return resp.get("messages", []) or []


def fetch_message_full(service, msg_id: str):
    try:
        resp = service.users().messages().get(
            userId="me", id=msg_id, format="raw",
        ).execute()
    except Exception as e:
        log.error("Falha ao buscar mensagem %s: %s", msg_id, e)
        return None
    raw = base64.urlsafe_b64decode(resp["raw"].encode("ascii"))
    return message_from_bytes(raw)


def _meeting_from_email(headers: dict, body_text: str) -> FathomMeeting:
    title = _extract_title(headers, body_text)
    rid = _extract_recording_id(body_text) or _extract_recording_id(headers.get("Subject", ""))
    started = headers.get("Date")
    return FathomMeeting(
        recording_id=rid,
        title=title,
        started_at=started,
        duration_min=None,
        participants=[],
        transcript=None,
        summary=body_text[:5000] if body_text else None,
        raw={"source": "gmail", "subject": headers.get("Subject", "")},
    )


def process_one(service, msg_meta) -> Optional[dict]:
    msg = fetch_message_full(service, msg_meta["id"])
    if msg is None:
        return None

    headers = {k: v for k, v in msg.items()}
    body_text = _msg_to_text(msg)

    meeting = _meeting_from_email(headers, body_text)

    # Se temos recording_id, enriquecemos com a API Fathom
    if meeting.recording_id:
        full = fathom_client.get_meeting(meeting.recording_id)
        if full:
            meeting = full

    meeting_id = idempotency.make_id(
        meeting.recording_id, meeting.title, meeting.started_at,
    )
    if idempotency.already_processed(meeting_id):
        log.info("Já processada, pulando: %s (%s)", meeting.title, meeting_id)
        return {"id": meeting_id, "skipped": True}

    cls = classify(meeting)
    res = run_action(meeting, cls)

    idempotency.mark_processed(
        meeting_id=meeting_id,
        ramo=cls.ramo,
        titulo=meeting.title,
        source="gmail",
    )
    log_event(
        "processed",
        source="gmail",
        meeting_id=meeting_id,
        ramo=cls.ramo,
        confidence=cls.confidence,
        success=res.success,
        error=res.error,
        title=meeting.title,
    )
    return {"id": meeting_id, "ramo": cls.ramo, "success": res.success}


def run_once() -> dict:
    """Faz um ciclo de polling. Retorna estatísticas resumidas."""
    log.info("Iniciando ciclo Gmail polling.")
    started = datetime.now(timezone.utc)
    try:
        service = gmail_service()
    except Exception as e:
        log.error("Falha autenticando Gmail: %s", e)
        return {"error": str(e), "processed": 0}

    msgs = fetch_recent_messages(service)
    log.info("Mensagens candidatas: %d", len(msgs))

    out = {"started": started.isoformat(), "candidates": len(msgs),
           "processed": 0, "skipped": 0, "errors": 0, "by_ramo": {}}
    for m in msgs:
        try:
            r = process_one(service, m)
        except Exception as e:
            log.exception("Erro processando msg %s: %s", m.get("id"), e)
            out["errors"] += 1
            continue
        if not r:
            out["errors"] += 1
            continue
        if r.get("skipped"):
            out["skipped"] += 1
        else:
            out["processed"] += 1
            ramo = r.get("ramo", "?")
            out["by_ramo"][ramo] = out["by_ramo"].get(ramo, 0) + 1

    log.info("Ciclo Gmail concluído: %s", out)
    log_event("gmail_cycle", **out)
    return out
