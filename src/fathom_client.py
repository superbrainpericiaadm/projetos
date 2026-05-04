"""Cliente HTTP para Fathom API.

Carrega API key de credentials/fathom/token.json e expõe métodos
para listar gravações recentes e baixar transcrição completa.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

import httpx

from . import config
from .logger import get_logger

log = get_logger("fathom")
_lock = threading.Lock()
_token_cache: Optional[dict] = None


@dataclass
class FathomMeeting:
    """Representação normalizada de uma reunião retornada pelo Fathom."""
    recording_id: Optional[str]
    title: str
    started_at: Optional[str] = None
    duration_min: Optional[float] = None
    participants: list[dict] = field(default_factory=list)
    transcript: Optional[str] = None
    summary: Optional[str] = None
    raw: dict = field(default_factory=dict)

    @property
    def participant_emails(self) -> set[str]:
        out = set()
        for p in self.participants:
            email = (p.get("email") or "").strip().lower()
            if email:
                out.add(email)
        return out


def _load_token() -> dict:
    global _token_cache
    with _lock:
        if _token_cache is None:
            with open(config.FATHOM_TOKEN_PATH, "r", encoding="utf-8") as f:
                _token_cache = json.load(f)
        return _token_cache


def _client() -> httpx.Client:
    tok = _load_token()
    base = tok.get("base_url") or config.FATHOM_DEFAULT_BASE_URL
    headers = {
        "X-Api-Key": tok["api_key"],
        "Accept": "application/json",
    }
    return httpx.Client(base_url=base, headers=headers, timeout=config.FATHOM_TIMEOUT)


def _normalize(raw: dict) -> FathomMeeting:
    """Mapeia payload do Fathom para FathomMeeting.

    A API tem variações de schema; este normalizador é tolerante.
    """
    rid = (
        raw.get("recording_id")
        or raw.get("id")
        or raw.get("uuid")
        or (raw.get("recording") or {}).get("id")
    )
    title = (
        raw.get("title")
        or raw.get("meeting_title")
        or (raw.get("meeting") or {}).get("title")
        or "(sem título)"
    )
    started = (
        raw.get("started_at")
        or raw.get("scheduled_start_time")
        or raw.get("recording_start_time")
        or (raw.get("meeting") or {}).get("scheduled_start_time")
    )
    duration = raw.get("duration_minutes") or raw.get("duration") or None

    participants = (
        raw.get("invitees")
        or raw.get("participants")
        or (raw.get("meeting") or {}).get("invitees")
        or []
    )

    transcript = raw.get("transcript") or raw.get("transcript_plaintext")
    if isinstance(transcript, list):
        # Fathom às vezes retorna lista de segmentos
        try:
            transcript = "\n".join(
                f"{seg.get('speaker','?')}: {seg.get('text','').strip()}"
                for seg in transcript if isinstance(seg, dict)
            )
        except Exception:
            transcript = json.dumps(transcript, ensure_ascii=False)

    summary = raw.get("summary") or raw.get("summary_markdown")

    return FathomMeeting(
        recording_id=str(rid) if rid is not None else None,
        title=title,
        started_at=started,
        duration_min=duration,
        participants=participants if isinstance(participants, list) else [],
        transcript=transcript if isinstance(transcript, str) else None,
        summary=summary if isinstance(summary, str) else None,
        raw=raw,
    )


def list_meetings(
    since_iso: Optional[str] = None,
    until_iso: Optional[str] = None,
    limit: int = 50,
    include_transcript: bool = True,
    include_summary: bool = True,
    include_action_items: bool = False,
    cursor: Optional[str] = None,
) -> list[FathomMeeting]:
    """Lista meetings via GET /meetings.

    Por padrão já solicita transcript e summary (uma chamada só).
    Em caso de erro de rede, loga e retorna lista vazia (não derruba o cron).
    """
    params: dict[str, Any] = {}
    if since_iso:
        params["created_after"] = since_iso
    if until_iso:
        params["created_before"] = until_iso
    if include_transcript:
        params["include_transcript"] = "true"
    if include_summary:
        params["include_summary"] = "true"
    if include_action_items:
        params["include_action_items"] = "true"
    if cursor:
        params["cursor"] = cursor

    try:
        with _client() as cli:
            resp = cli.get("/meetings", params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPError as e:
        log.error("Falha ao listar meetings Fathom: %s", e)
        return []
    except Exception as e:
        log.error("Erro inesperado em list_meetings: %s", e)
        return []

    # Fathom retorna {"items": [...], "next_cursor": "..."} (formato cursor-based)
    items = data.get("items") or data.get("meetings") or data.get("data") or []
    if not isinstance(items, list):
        log.warning("Formato inesperado de Fathom /meetings: %s", type(items).__name__)
        return []

    out = [_normalize(x) for x in items if isinstance(x, dict)]
    if limit and len(out) > limit:
        out = out[:limit]
    return out


def get_meeting(recording_id: str) -> Optional[FathomMeeting]:
    """Busca uma meeting específica via /meetings (filtra client-side).

    Como a API Fathom não expõe GET /meetings/{id}, fazemos uma listagem
    recente e filtramos pelo recording_id. Para webhooks recém-disparados,
    a meeting deve aparecer nas mais recentes.
    """
    rid_str = str(recording_id)
    candidates = list_meetings(limit=100)
    for m in candidates:
        if m.recording_id and str(m.recording_id) == rid_str:
            return m
    log.warning("Meeting %s não encontrada nas 100 mais recentes do Fathom.", recording_id)
    return None


def get_transcript(recording_id: str) -> Optional[str]:
    """Retorna a transcrição em texto puro (via list_meetings com include_transcript)."""
    meeting = get_meeting(recording_id)
    return meeting.transcript if meeting else None
