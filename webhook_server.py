#!/usr/bin/env python3
"""Webhook FastAPI para receber eventos do Fathom em tempo real.

Endpoint:  POST /webhook/fathom
Header:    X-Fathom-Signature  (HMAC-SHA256 do body com webhook_secret)

Resposta 200 com {"status": "ok"} sempre que o payload é aceito.
Erros de assinatura → 401. Erros internos → 500.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import config, fathom_client, idempotency  # noqa: E402
from src.actions import handle as run_action  # noqa: E402
from src.classifier import classify  # noqa: E402
from src.logger import get_logger, log_event  # noqa: E402

log = get_logger("webhook")

app = FastAPI(title="P37 Triagem Webhook", version="1.0.0")


def _load_webhook_secret() -> str:
    with open(config.FATHOM_TOKEN_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    secret = data.get("webhook_secret")
    if not secret:
        raise RuntimeError("webhook_secret ausente em credentials/fathom/token.json")
    return secret


_WEBHOOK_SECRET = _load_webhook_secret()


def _verify_signature(body: bytes, signature_header: Optional[str]) -> bool:
    """Valida HMAC-SHA256. Aceita header com prefixo 'sha256=' ou hex puro."""
    if not signature_header:
        return False
    expected = hmac.new(
        _WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()

    received = signature_header.strip()
    if received.lower().startswith("sha256="):
        received = received.split("=", 1)[1].strip()

    return hmac.compare_digest(expected.lower(), received.lower())


@app.get("/health")
def health():
    return {"status": "ok", "service": "p37-triagem", "version": "1.0.0"}


@app.post("/webhook/fathom")
async def fathom_webhook(
    request: Request,
    x_fathom_signature: Optional[str] = Header(default=None, convert_underscores=True),
    x_signature: Optional[str] = Header(default=None, convert_underscores=True),
):
    body = await request.body()
    sig_header = x_fathom_signature or x_signature
    if not _verify_signature(body, sig_header):
        log.warning("Webhook recusado: assinatura inválida.")
        raise HTTPException(status_code=401, detail="Invalid signature")

    try:
        payload = json.loads(body.decode("utf-8"))
    except json.JSONDecodeError as e:
        log.error("Payload JSON inválido: %s", e)
        raise HTTPException(status_code=400, detail="Invalid JSON")

    log.info("Webhook recebido: event=%s", payload.get("event") or payload.get("type"))
    log_event(
        "webhook_received",
        fathom_event=payload.get("event"),
        fathom_type=payload.get("type"),
    )

    # Extrai recording_id do payload (formato variável)
    rec = (payload.get("recording")
           or payload.get("data")
           or payload.get("meeting")
           or payload)
    recording_id = (
        rec.get("id") if isinstance(rec, dict) else None
    ) or payload.get("recording_id")

    if not recording_id:
        log.warning("Webhook sem recording_id: %s", str(payload)[:200])
        return JSONResponse({"status": "ignored", "reason": "no recording_id"})

    # Idempotência inicial baseada só no rid
    meeting_id = idempotency.make_id(str(recording_id), "(pendente)", None)
    if idempotency.already_processed(meeting_id):
        log.info("Webhook duplicado, ignorando: rid=%s", recording_id)
        return {"status": "ok", "duplicate": True}

    # Busca dados completos pela API Fathom
    meeting = fathom_client.get_meeting(str(recording_id))
    if not meeting:
        log.error("Não foi possível buscar reunião %s na API Fathom.", recording_id)
        # Não joga 500 para não dar retry infinito; loga e marca processada.
        idempotency.mark_processed(meeting_id, "ERR", "(não obtida)", "webhook")
        return JSONResponse({"status": "error", "reason": "fetch_failed"}, status_code=200)

    # Recalcula meeting_id agora que temos título e data corretos
    meeting_id = idempotency.make_id(meeting.recording_id, meeting.title, meeting.started_at)
    if idempotency.already_processed(meeting_id):
        return {"status": "ok", "duplicate": True}

    try:
        cls = classify(meeting)
        res = run_action(meeting, cls)
    except Exception as e:
        log.exception("Erro no pipeline webhook: %s", e)
        return JSONResponse({"status": "error", "reason": str(e)}, status_code=500)

    idempotency.mark_processed(meeting_id, cls.ramo, meeting.title, "webhook")
    log_event(
        "processed",
        source="webhook",
        meeting_id=meeting_id,
        ramo=cls.ramo,
        confidence=cls.confidence,
        success=res.success,
        error=res.error,
        title=meeting.title,
    )

    return {
        "status": "ok",
        "meeting_id": meeting_id,
        "ramo": cls.ramo,
        "success": res.success,
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "webhook_server:app",
        host="0.0.0.0",
        port=config.WEBHOOK_PORT,
        log_level=config.LOG_LEVEL.lower(),
    )
