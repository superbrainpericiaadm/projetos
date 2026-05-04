"""Ações por ramo de classificação.

Ramo A: extrai decisões/pendências e faz append nos arquivos do Drive.
Ramo B: cria pasta do cliente, salva transcrição, dispara skill, notifica.
Ramo C: salva transcrição na pasta do cliente já existente.
Ramo D: nada.
"""
from __future__ import annotations

import base64
import json
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from email.mime.text import MIMEText
from typing import Optional

import anthropic

from . import config, drive_client, google_auth
from .classifier import Classification, RAMO_A, RAMO_B, RAMO_C, RAMO_D
from .fathom_client import FathomMeeting
from .logger import get_logger, log_event

log = get_logger("actions")


@dataclass
class ActionResult:
    success: bool
    ramo: str
    detail: str
    artifacts: dict       # links/IDs criados
    tokens_in: int = 0
    tokens_out: int = 0
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _slug_filename(s: str) -> str:
    s = unicodedata.normalize("NFD", s)
    s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^A-Za-z0-9._\- ]+", "", s).strip()
    return s.replace(" ", "_") or "sem_titulo"


def _today_brt_date() -> str:
    from datetime import timezone, timedelta
    return datetime.now(timezone(timedelta(hours=-3))).strftime("%Y-%m-%d")


def _meeting_date(meeting: FathomMeeting) -> str:
    """Retorna data da reunião no formato YYYY-MM-DD (BRT)."""
    if meeting.started_at:
        try:
            from datetime import timezone, timedelta
            dt = datetime.fromisoformat(meeting.started_at.replace("Z", "+00:00"))
            dt_brt = dt.astimezone(timezone(timedelta(hours=-3)))
            return dt_brt.strftime("%Y-%m-%d")
        except Exception:
            pass
    return _today_brt_date()


def _extract_service(meeting: FathomMeeting) -> str:
    """Usa Claude Haiku para extrair o serviço/propósito da reunião em 3-5 palavras."""
    try:
        trecho = (meeting.transcript or meeting.title or "")[:3000]
        client = anthropic.Anthropic(api_key=os.environ["CLAUDE_CODE_OAUTH_TOKEN"])
        msg = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=64,
            messages=[{"role": "user", "content": (
                f"Reunião: {meeting.title}\n\nTrecho da transcrição:\n{trecho}\n\n"
                "Em 3 a 6 palavras, qual é o serviço ou propósito principal desta reunião? "
                "Responda APENAS com as palavras do serviço, sem pontuação, em português. "
                "Exemplo: 'Automação Organizacional Eleitoral' ou 'Revisional Financiamento Veículos'."
            )}],
        )
        servico = msg.content[0].text.strip().strip(".")
        return servico or "Servico Nao Identificado"
    except Exception as e:
        log.warning("Falha ao extrair serviço via Haiku: %s", e)
        return "Servico Nao Identificado"


def _claude_client() -> anthropic.Anthropic:
    api_key = os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("CLAUDE_CODE_OAUTH_TOKEN ausente do ambiente.")
    return anthropic.Anthropic(api_key=api_key)


# ---------------------------------------------------------------------------
# Ramo A — Tática
# ---------------------------------------------------------------------------

_PROMPT_TATICA = """Você analisa transcrições de reuniões táticas internas da SuperBrain.

Extraia DUAS listas em JSON estrito:

1. "decisoes": cada item é uma decisão tomada na reunião.
   Campos: o_que (string), quem (string), motivo (string), impacto (string).

2. "pendencias": cada item é uma tarefa/pendência aberta.
   Campos: o_que (string), responsavel (string), prazo (string ou null),
            bloqueio (string ou null).

Se não houver decisões ou pendências, retorne lista vazia.
Não invente. Use apenas o que está claro na transcrição.

Transcrição:
\"\"\"
{transcript}
\"\"\"

Responda apenas com JSON:
{{"decisoes":[...],"pendencias":[...]}}
"""


def _extract_decisoes_pendencias(meeting: FathomMeeting) -> tuple[list[dict], list[dict], int, int]:
    if not meeting.transcript:
        log.warning("Reunião %s sem transcrição; nada a extrair.", meeting.recording_id)
        return [], [], 0, 0

    transcript = meeting.transcript[:60_000]

    cli = _claude_client()
    msg = cli.messages.create(
        model=config.CLAUDE_MODEL,
        max_tokens=config.CLAUDE_MAX_TOKENS_EXTRACT,
        messages=[{"role": "user", "content": _PROMPT_TATICA.format(transcript=transcript)}],
    )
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
        log.warning("Haiku não retornou JSON em ramo A: %s", text[:200])
        return [], [], tokens_in, tokens_out
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as e:
        log.warning("JSON inválido na extração tática: %s", e)
        return [], [], tokens_in, tokens_out

    decisoes = data.get("decisoes") or []
    pendencias = data.get("pendencias") or []
    return decisoes, pendencias, tokens_in, tokens_out


def _format_decisao_md(d: dict, meeting: FathomMeeting) -> str:
    quando = meeting.started_at or "data desconhecida"
    titulo = meeting.title
    return (
        f"\n- {config.AUTO_SUFFIX} **{d.get('o_que','(sem texto)')}**  \n"
        f"  Quem: {d.get('quem','-')}  \n"
        f"  Motivo: {d.get('motivo','-')}  \n"
        f"  Impacto: {d.get('impacto','-')}  \n"
        f"  Origem: {titulo} ({quando})\n"
    )


def _format_pendencia_md(p: dict, meeting: FathomMeeting) -> str:
    quando = meeting.started_at or "data desconhecida"
    titulo = meeting.title
    return (
        f"\n- {config.AUTO_SUFFIX} **{p.get('o_que','(sem texto)')}**  \n"
        f"  Responsável: {p.get('responsavel','-')}  \n"
        f"  Prazo: {p.get('prazo') or '-'}  \n"
        f"  Bloqueio: {p.get('bloqueio') or '-'}  \n"
        f"  Origem: {titulo} ({quando})\n"
    )


def handle_ramo_a(meeting: FathomMeeting, classification: Classification) -> ActionResult:
    decisoes, pendencias, tin, tout = _extract_decisoes_pendencias(meeting)

    artifacts: dict = {
        "decisoes_extraidas": len(decisoes),
        "pendencias_extraidas": len(pendencias),
    }

    origem_tag = f"Origem: {meeting.title}"
    if meeting.recording_id:
        origem_tag += f" [rid={meeting.recording_id}]"

    decisoes_fid = drive_client.resolve_file_path(config.PATH_DECISOES_LOG)
    pendencias_fid = drive_client.resolve_file_path(config.PATH_PENDENCIAS)

    decisoes_added = pendencias_added = 0

    if decisoes_fid and decisoes:
        blocos = [_format_decisao_md(d, meeting) for d in decisoes]
        current = drive_client.download_text(decisoes_fid)
        novos_blocos = []
        for d, bloco in zip(decisoes, blocos):
            sig = f"**{d.get('o_que','(sem texto)')}**"
            origem_sig = meeting.recording_id or meeting.title
            if sig in current and origem_sig in current[max(0, current.find(sig)-200):current.find(sig)+500]:
                continue
            novos_blocos.append(bloco)
        if novos_blocos:
            if not current.endswith("\n"):
                current += "\n"
            drive_client.update_text(decisoes_fid, current + "".join(novos_blocos))
            decisoes_added = len(novos_blocos)
        artifacts["decisoes_log"] = drive_client.file_link(decisoes_fid)
    elif decisoes and not decisoes_fid:
        log.warning("Arquivo decisoes-log.md não encontrado no Drive; pulando append.")
        artifacts["warning_decisoes"] = "decisoes-log.md ausente"

    if pendencias_fid and pendencias:
        blocos = [_format_pendencia_md(p, meeting) for p in pendencias]
        current = drive_client.download_text(pendencias_fid)
        novos_blocos = []
        for p, bloco in zip(pendencias, blocos):
            sig = f"**{p.get('o_que','(sem texto)')}**"
            origem_sig = meeting.recording_id or meeting.title
            if sig in current and origem_sig in current[max(0, current.find(sig)-200):current.find(sig)+500]:
                continue
            novos_blocos.append(bloco)
        if novos_blocos:
            if not current.endswith("\n"):
                current += "\n"
            drive_client.update_text(pendencias_fid, current + "".join(novos_blocos))
            pendencias_added = len(novos_blocos)
        artifacts["pendencias_log"] = drive_client.file_link(pendencias_fid)
    elif pendencias and not pendencias_fid:
        log.warning("Arquivo pendencias-superbrain.md não encontrado no Drive; pulando append.")
        artifacts["warning_pendencias"] = "pendencias-superbrain.md ausente"

    artifacts["decisoes_appended"] = decisoes_added
    artifacts["pendencias_appended"] = pendencias_added

    detail = (
        f"{decisoes_added}/{len(decisoes)} decisões e "
        f"{pendencias_added}/{len(pendencias)} pendências apendadas."
    )
    return ActionResult(True, RAMO_A, detail, artifacts, tokens_in=tin, tokens_out=tout)


# ---------------------------------------------------------------------------
# Ramo B — Anamnese
# ---------------------------------------------------------------------------

_PROMPT_NOME_CLIENTE = """Identifique o NOME do cliente externo nesta reunião.
Não use nome dos integrantes da SuperBrain (Guilherme Luchetta, Edilson).
Se não for possível identificar com certeza, responda "DESCONHECIDO".

Título: {title}
Participantes (e-mails): {participants}
Trecho da transcrição:
\"\"\"
{snippet}
\"\"\"

Responda apenas com o nome (1-3 palavras) ou DESCONHECIDO.
"""


def _identify_client_name(meeting: FathomMeeting, classification: Classification) -> str:
    if classification.cliente_nome:
        return classification.cliente_nome.strip()

    snippet = (meeting.transcript or "")[:3000]
    parts = ", ".join(sorted(meeting.participant_emails)) or "(desconhecidos)"
    try:
        cli = _claude_client()
        msg = cli.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=64,
            messages=[{
                "role": "user",
                "content": _PROMPT_NOME_CLIENTE.format(
                    title=meeting.title, participants=parts, snippet=snippet,
                ),
            }],
        )
        nome = "".join(getattr(b, "text", "") for b in msg.content).strip()
        nome = re.sub(r"[\"'.]+$", "", nome).strip()
        return nome or "DESCONHECIDO"
    except Exception as e:
        log.warning("Falha ao identificar cliente: %s", e)
        return "DESCONHECIDO"


def _send_email(to_addr: str, subject: str, body: str) -> bool:
    try:
        gmail = google_auth.gmail_service()
        msg = MIMEText(body, "plain", "utf-8")
        msg["to"] = to_addr
        msg["from"] = config.FROM_EMAIL
        msg["subject"] = subject
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        gmail.users().messages().send(userId="me", body={"raw": raw}).execute()
        log.info("E-mail enviado para %s: %s", to_addr, subject)
        return True
    except Exception as e:
        log.error("Falha ao enviar e-mail (%s): %s", subject, e)
        return False


def handle_ramo_b(meeting: FathomMeeting, classification: Classification) -> ActionResult:
    nome_cliente = _identify_client_name(meeting, classification)
    data_str = _meeting_date(meeting)
    servico = _extract_service(meeting)
    folder_name = f"{data_str} - {nome_cliente.upper()} - ANAMNESE"

    clientes_root_id = drive_client.resolve_folder_path(
        config.PATH_CLIENTES_ROOT, create_missing=False,
    )
    artifacts: dict = {"cliente": nome_cliente}
    if not clientes_root_id:
        msg = "Pasta raiz de clientes não encontrada no Drive."
        log.error(msg)
        return ActionResult(False, RAMO_B, msg, artifacts, error=msg)

    cliente_folder_id = drive_client.create_or_get_folder(folder_name, clientes_root_id)

    fname = f"{data_str} - [ANAMNESE] - {nome_cliente} - {servico}.md"
    transcript = meeting.transcript or "(transcrição indisponível)"
    conteudo = (
        f"# Anamnese — {nome_cliente}\n\n"
        f"**Data:** {data_str}\n"
        f"**Reunião:** {meeting.title}\n"
        f"**Serviço identificado:** {servico}\n\n"
        f"---\n\n## Transcrição\n\n{transcript}"
    )
    file_id = drive_client.upload_text_file(fname, conteudo, cliente_folder_id)

    artifacts.update({
        "pasta_cliente": drive_client.folder_link(cliente_folder_id),
        "transcricao_id": file_id,
        "transcricao_link": drive_client.file_link(file_id),
        "servico": servico,
        "nome_arquivo": fname,
    })

    skill_path = "/opt/naia/.claude/skills/preencher-registro-anamnese"
    if os.path.isdir(skill_path):
        artifacts["skill"] = "disponível"
        log.info("Skill preencher-registro-anamnese disponível em %s", skill_path)
    else:
        log.warning("Skill preencher-registro-anamnese não encontrada em %s", skill_path)

    body = (
        f"Nova anamnese processada automaticamente.\n\n"
        f"Cliente: {nome_cliente}\n"
        f"Serviço: {servico}\n"
        f"Arquivo: {fname}\n"
        f"Pasta: {artifacts['pasta_cliente']}\n"
        f"Transcrição: {artifacts['transcricao_link']}\n\n"
        f"-- P37 Triagem"
    )
    sent = _send_email(
        to_addr=config.ADM_EMAIL,
        subject=f"[P37] Anamnese: {nome_cliente} — {servico}",
        body=body,
    )
    artifacts["email_sent"] = sent

    return ActionResult(True, RAMO_B, f"Anamnese salva para {nome_cliente}: {fname}", artifacts)


# ---------------------------------------------------------------------------
# Ramo C — Outras com cliente
# ---------------------------------------------------------------------------

def _find_existing_client_folder(nome_cliente: str) -> Optional[str]:
    """Procura pasta de cliente existente em '00 - CLIENTES/00 - PARA ORÇAMENTO'."""
    root_id = drive_client.resolve_folder_path(config.PATH_CLIENTES_ROOT)
    if not root_id:
        return None
    svc = google_auth.drive_service()
    nome_low = nome_cliente.lower()
    page_token = None
    while True:
        resp = svc.files().list(
            q=f"'{root_id}' in parents and mimeType = 'application/vnd.google-apps.folder' "
              f"and trashed = false",
            spaces="drive",
            fields="nextPageToken, files(id, name)",
            pageSize=200,
            pageToken=page_token,
        ).execute()
        for f in resp.get("files", []):
            if nome_low in f["name"].lower():
                return f["id"]
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return None


def handle_ramo_c(meeting: FathomMeeting, classification: Classification) -> ActionResult:
    nome_cliente = _identify_client_name(meeting, classification)
    artifacts: dict = {"cliente": nome_cliente}

    if nome_cliente == "DESCONHECIDO":
        msg = "Cliente não identificado; reunião marcada como processada sem ação."
        log.warning(msg)
        return ActionResult(True, RAMO_C, msg, artifacts)

    folder_id = _find_existing_client_folder(nome_cliente)
    if not folder_id:
        log.warning(
            "Pasta do cliente %s não encontrada; criando subpasta de captura.", nome_cliente,
        )
        clientes_root_id = drive_client.resolve_folder_path(config.PATH_CLIENTES_ROOT)
        if not clientes_root_id:
            msg = "Raiz de clientes ausente."
            return ActionResult(False, RAMO_C, msg, artifacts, error=msg)
        data_str = _today_brt_date()
        fallback_name = f"{data_str} - {nome_cliente.upper()} - FOLLOWUP"
        folder_id = drive_client.create_or_get_folder(fallback_name, clientes_root_id)
        artifacts["pasta_criada"] = True

    reunioes_id = drive_client.create_or_get_folder("Reunioes", folder_id)
    transcript = meeting.transcript or "(transcrição indisponível)"
    fname = f"transcricao_{_today_brt_date()}_{_slug_filename(meeting.title)}.txt"
    file_id = drive_client.upload_text_file(fname, transcript, reunioes_id)

    artifacts.update({
        "pasta_cliente": drive_client.folder_link(folder_id),
        "transcricao_link": drive_client.file_link(file_id),
    })
    return ActionResult(True, RAMO_C, f"Transcrição salva para {nome_cliente}.", artifacts)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

def handle(meeting: FathomMeeting, classification: Classification) -> ActionResult:
    """Dispara a ação correta para o ramo classificado."""
    try:
        if classification.ramo == RAMO_A:
            res = handle_ramo_a(meeting, classification)
        elif classification.ramo == RAMO_B:
            res = handle_ramo_b(meeting, classification)
        elif classification.ramo == RAMO_C:
            res = handle_ramo_c(meeting, classification)
        else:
            res = ActionResult(True, RAMO_D, "ignorada (Ramo D)", {})
    except Exception as e:
        log.exception("Erro inesperado processando ramo %s: %s", classification.ramo, e)
        res = ActionResult(
            False, classification.ramo, "exceção inesperada",
            {}, error=str(e),
        )

    log_event(
        "action_completed",
        ramo=res.ramo,
        success=res.success,
        detail=res.detail,
        artifacts=res.artifacts,
        error=res.error,
        meeting_title=meeting.title,
        meeting_id=meeting.recording_id,
    )
    return res
