"""Classificador de reuniões em 4 ramos.

Camada 1: regra determinística sobre título + participantes.
Camada 2: fallback Claude Haiku para casos ambíguos.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Optional

import anthropic

from . import config
from .fathom_client import FathomMeeting
from .logger import get_logger

log = get_logger("classifier")

RAMO_A = "A"  # Tática
RAMO_B = "B"  # Anamnese
RAMO_C = "C"  # Outras-cliente
RAMO_D = "D"  # Ignorar


@dataclass
class Classification:
    ramo: str
    confidence: str           # "regra" | "haiku" | "fallback"
    razao: str
    cliente_nome: Optional[str] = None
    tokens_in: int = 0
    tokens_out: int = 0


def _slug(s: str) -> str:
    """Normaliza string para comparação: lowercase, sem acento, sem pontuação."""
    s = unicodedata.normalize("NFD", s)
    s = s.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s+", " ", s.lower()).strip()


def _is_internal_only(emails: Iterable[str]) -> bool:
    """True se todos os participantes são da equipe SB."""
    emails = {e.lower() for e in emails if e}
    if not emails:
        return False
    return emails.issubset({e.lower() for e in config.TEAM_SB_EMAILS})


def _has_external(emails: Iterable[str]) -> set[str]:
    """Retorna set de e-mails externos (não SB)."""
    team = {e.lower() for e in config.TEAM_SB_EMAILS}
    return {e.lower() for e in emails if e and e.lower() not in team}


def _has_guilherme(emails: Iterable[str]) -> bool:
    g = {e.lower() for e in config.GUILHERME_EMAILS}
    return any(e and e.lower() in g for e in emails)


def _is_tatica_time(started_at: Optional[str]) -> bool:
    """True se a reunião começou ~13h15 BRT (janela 13:00–13:30)."""
    if not started_at:
        return False
    try:
        dt = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
    except Exception:
        return False
    from datetime import timezone, timedelta
    brt = dt.astimezone(timezone(timedelta(hours=-3)))
    return brt.weekday() < 5 and brt.hour == 13 and 0 <= brt.minute <= 30


def _classify_by_rules(meeting: FathomMeeting) -> Optional[Classification]:
    titulo_norm = _slug(meeting.title)
    emails = meeting.participant_emails

    # Ramo A: tática
    has_tatica_kw = any(_slug(k) in titulo_norm for k in config.TATICA_KEYWORDS)
    has_edilson = config.EDILSON_EMAIL in emails
    if has_tatica_kw:
        return Classification(RAMO_A, "regra", f"título contém termo tático: {meeting.title!r}")
    if has_edilson and _has_guilherme(emails) and _is_tatica_time(meeting.started_at):
        return Classification(
            RAMO_A, "regra",
            f"reunião com Edilson + Guilherme ~13h15 BRT ({meeting.started_at})",
        )

    # Ramo B: anamnese
    has_anamnese_kw = any(_slug(k) in titulo_norm for k in config.ANAMNESE_KEYWORDS)
    if has_anamnese_kw:
        return Classification(RAMO_B, "regra", f"título contém termo de anamnese: {meeting.title!r}")

    externos = _has_external(emails)
    if externos and _has_guilherme(emails) and not has_edilson:
        # Pode ser B ou C — regra não decide sozinha. Deixa pro Haiku.
        return None

    # Sem participantes / só internos / sem indício → ignorar
    if _is_internal_only(emails) and not (has_tatica_kw or has_anamnese_kw):
        return Classification(
            RAMO_D, "regra", "somente participantes internos sem indício de tática"
        )

    if not emails:
        return None

    return None


_CLASSIFY_PROMPT = """Você classifica reuniões da empresa SuperBrain em 4 ramos.

Ramos:
- A = Reunião tática interna do time SuperBrain (decisões operacionais, pendências)
- B = Anamnese / primeira reunião com cliente novo (descoberta, kickoff)
- C = Reunião com cliente já existente (follow-up, alinhamento, suporte)
- D = Ignorar (lixo, teste, reunião sem valor para registrar)

Time interno SuperBrain (e-mails):
- guilhermeluchetta70@gmail.com (Guilherme)
- guilhermeluchetta@luchettapericias.com (Guilherme)
- edilsongyn@gmail.com (Edilson, sócio)
- superbrainpericia.adm@gmail.com (administrativo)

Reunião:
Título: {title}
Início: {started}
Participantes: {participants}

Responda APENAS com um JSON no formato:
{{"ramo":"A|B|C|D","razao":"motivo curto","cliente_nome":"nome se for B ou C, senão null"}}
"""


def _classify_by_haiku(meeting: FathomMeeting) -> Classification:
    """Fallback via Claude Haiku."""
    api_key = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        log.error("Sem CLAUDE_CODE_OAUTH_TOKEN no ambiente; usando fallback D.")
        return Classification(RAMO_D, "fallback", "sem credencial Claude disponível")

    client = anthropic.Anthropic(api_key=api_key)

    parts_str = ", ".join(sorted(meeting.participant_emails)) or "(desconhecido)"
    prompt = _CLASSIFY_PROMPT.format(
        title=meeting.title,
        started=meeting.started_at or "(desconhecido)",
        participants=parts_str,
    )

    try:
        msg = client.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=config.CLAUDE_MAX_TOKENS_CLASSIFY,
            messages=[{"role": "user", "content": prompt}],
        )
    except Exception as e:
        log.error("Erro chamando Claude para classificar: %s", e)
        return Classification(RAMO_D, "fallback", f"erro Claude: {e}")

    text = "".join(getattr(b, "text", "") for b in msg.content).strip()
    tokens_in = getattr(msg.usage, "input_tokens", 0)
    tokens_out = getattr(msg.usage, "output_tokens", 0)

    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        candidate = fenced.group(1)
    else:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        candidate = m.group(0) if m else None

    if not candidate:
        log.warning("Haiku não retornou JSON: %s", text[:200])
        return Classification(RAMO_D, "fallback", f"resposta inválida: {text[:80]}",
                              tokens_in=tokens_in, tokens_out=tokens_out)
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as e:
        log.warning("JSON inválido do Haiku (%s): %s", e, candidate[:200])
        return Classification(RAMO_D, "fallback", "json inválido",
                              tokens_in=tokens_in, tokens_out=tokens_out)

    ramo = (data.get("ramo") or "D").strip().upper()
    if ramo not in (RAMO_A, RAMO_B, RAMO_C, RAMO_D):
        ramo = RAMO_D

    return Classification(
        ramo=ramo,
        confidence="haiku",
        razao=str(data.get("razao") or "")[:200],
        cliente_nome=data.get("cliente_nome") or None,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def classify(meeting: FathomMeeting) -> Classification:
    """Classifica reunião nos 4 ramos. Camada 1 → 2 (Haiku) se ambíguo."""
    rule = _classify_by_rules(meeting)
    if rule is not None:
        log.info("Classificado por regra: ramo=%s razao=%s", rule.ramo, rule.razao)
        return rule

    log.info("Título ambíguo, consultando Haiku para %r", meeting.title)
    out = _classify_by_haiku(meeting)
    log.info("Haiku classificou: ramo=%s razao=%s", out.ramo, out.razao)
    return out
