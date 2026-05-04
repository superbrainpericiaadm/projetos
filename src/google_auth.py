"""Carregamento e refresh do token Google unificado."""
from __future__ import annotations

import pickle
import threading
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build, Resource

from . import config
from .logger import get_logger

log = get_logger("google_auth")
_lock = threading.Lock()
_creds_cache: Optional[Credentials] = None


def load_credentials(force_reload: bool = False) -> Credentials:
    """Carrega credenciais Google. Faz refresh se necessário e persiste."""
    global _creds_cache
    with _lock:
        if _creds_cache is None or force_reload:
            with open(config.GOOGLE_TOKEN_PATH, "rb") as f:
                _creds_cache = pickle.load(f)

        creds = _creds_cache
        if not creds.valid:
            if creds.expired and creds.refresh_token:
                log.info("Token Google expirado, fazendo refresh.")
                try:
                    creds.refresh(Request())
                except Exception as e:
                    log.error("Falha ao refrescar token Google: %s", e)
                    raise
                with open(config.GOOGLE_TOKEN_PATH, "wb") as f:
                    pickle.dump(creds, f)
                log.info("Token Google refrescado e persistido.")
            else:
                raise RuntimeError(
                    "Token Google inválido e sem refresh_token. "
                    "Rode o fluxo de OAuth para reautorizar."
                )
        return creds


def gmail_service() -> Resource:
    creds = load_credentials()
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def drive_service() -> Resource:
    creds = load_credentials()
    return build("drive", "v3", credentials=creds, cache_discovery=False)
