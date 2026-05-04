"""Configurações do P37 Triagem.

Centraliza paths, constantes, time members e mapeamentos de classificação.
"""
from __future__ import annotations

import os
from pathlib import Path

# ---- Paths -----------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent

CRED_DIR = ROOT / "credentials"
GOOGLE_TOKEN_PATH = CRED_DIR / "tokens" / "unified.token.pickle"
FATHOM_TOKEN_PATH = CRED_DIR / "fathom" / "token.json"

DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

PROCESSED_DB = DATA_DIR / "processed.db"
JSONL_LOG = DATA_DIR / "triagem.jsonl"

# ---- Time SuperBrain (e-mails internos) ------------------------------------

TEAM_SB_EMAILS = {
    "guilhermeluchetta70@gmail.com",       # Guilherme pessoal
    "guilhermeluchetta@luchettapericias.com",  # Guilherme empresarial
    "edilsongyn@gmail.com",                # Edilson
    "superbrainpericia.adm@gmail.com",     # Conta SB administrativa
}

GUILHERME_EMAILS = {
    "guilhermeluchetta70@gmail.com",
    "guilhermeluchetta@luchettapericias.com",
}

EDILSON_EMAIL = "edilsongyn@gmail.com"
ADM_EMAIL = "superbrainpericia.adm@gmail.com"

# ---- Classificação por título (regex/string) -------------------------------

# Termos que indicam reunião tática (Ramo A)
TATICA_KEYWORDS = (
    "tatico", "tático", "tática", "tatica",
    "reuniao tatica", "reunião tática",
    "weekly tatico", "weekly tático",
)

# Termos que indicam anamnese / primeira conversa (Ramo B)
ANAMNESE_KEYWORDS = (
    "anamnese",
    "descoberta",
    "primeira reuniao", "primeira reunião",
    "diagnostico", "diagnóstico",
    "kickoff",
    "kick-off",
    "kick off",
    "discovery",
)

# ---- Drive: paths-alvo (tradução de paths Windows do Drive p/ folder IDs) --
# Os caminhos abaixo são as referências usadas pelo Chefe; o drive_client
# resolve o caminho real procurando por nome dentro de "Meu Drive".

PATH_DECISOES_LOG = ["09 - AUTOMATIZE", "CLAUDE", "decisoes-log.md"]
PATH_PENDENCIAS = ["09 - AUTOMATIZE", "CLAUDE", "pendencias-superbrain.md"]
# Estrutura real do Drive (validada em 2026-04-30):
PATH_CLIENTES_ROOT = ["00 - CLIENTES", "00 - AUTOMAÇÕES", "01 - PARA ORÇAMENTO"]

# Sufixo aplicado em todas as linhas geradas automaticamente
AUTO_SUFFIX = "[auto]"

# ---- Fathom ----------------------------------------------------------------

FATHOM_DEFAULT_BASE_URL = "https://api.fathom.ai/external/v1"
FATHOM_TIMEOUT = 30  # segundos

# ---- Anthropic / Claude ----------------------------------------------------

CLAUDE_MODEL = "claude-haiku-4-5-20251001"
CLAUDE_MAX_TOKENS_CLASSIFY = 256
CLAUDE_MAX_TOKENS_EXTRACT = 2048

# ---- Webhook ---------------------------------------------------------------

WEBHOOK_PORT = int(os.getenv("P37_WEBHOOK_PORT", "8001"))

# ---- E-mail diário ---------------------------------------------------------

DAILY_DIGEST_TO = os.getenv("P37_DAILY_DIGEST_TO", ADM_EMAIL)
FROM_EMAIL = os.getenv("P37_FROM_EMAIL", ADM_EMAIL)

# ---- Logging ---------------------------------------------------------------

LOG_LEVEL = os.getenv("P37_LOG_LEVEL", "INFO").upper()

# ---- Gmail polling ---------------------------------------------------------

# Termos no remetente / assunto que indicam e-mail de transcrição Fathom
GMAIL_QUERY = (
    'from:(noreply@fathom.video OR notifications@fathom.video OR hello@fathom.video) '
    'newer_than:2d'
)

# ---- Custos estimados (US$ por 1M tokens, Haiku 4.5) -----------------------
# Usado só para estimativa simples no resumo diário.
HAIKU_PRICE_INPUT_PER_MTOK = 1.0
HAIKU_PRICE_OUTPUT_PER_MTOK = 5.0
USD_BRL = 5.20
