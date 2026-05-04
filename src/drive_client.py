"""Wrapper Google Drive: encontrar pasta por path, criar pasta, append em arquivo."""
from __future__ import annotations

import io
import threading
from typing import Iterable, List, Optional

from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

from . import google_auth
from .logger import get_logger

log = get_logger("drive")

FOLDER_MIME = "application/vnd.google-apps.folder"
TEXT_MIME = "text/markdown"
PLAIN_MIME = "text/plain"

_lock = threading.Lock()
_path_cache: dict[tuple, str] = {}  # (parent, name) -> id


def _q_escape(s: str) -> str:
    """Escapa apóstrofo para a query do Drive."""
    return s.replace("'", "\\'")


def find_child(name: str, parent_id: str = "root", mime: Optional[str] = None) -> Optional[str]:
    """Retorna ID de filho por nome, ou None."""
    cache_key = (parent_id, name, mime)
    with _lock:
        if cache_key in _path_cache:
            return _path_cache[cache_key]

    svc = google_auth.drive_service()
    q = f"name = '{_q_escape(name)}' and '{parent_id}' in parents and trashed = false"
    if mime:
        q += f" and mimeType = '{mime}'"
    try:
        resp = svc.files().list(
            q=q,
            spaces="drive",
            fields="files(id,name,mimeType)",
            pageSize=10,
            includeItemsFromAllDrives=False,
            supportsAllDrives=False,
        ).execute()
    except HttpError as e:
        log.error("Drive list falhou para name=%s parent=%s: %s", name, parent_id, e)
        return None

    files = resp.get("files", [])
    if not files:
        return None
    fid = files[0]["id"]
    with _lock:
        _path_cache[cache_key] = fid
    return fid


def resolve_folder_path(path_parts: Iterable[str], create_missing: bool = False) -> Optional[str]:
    """Resolve uma sequência de nomes de pasta a partir do root.

    Ex.: ['09 - AUTOMATIZE', 'CLAUDE'] retorna o ID da pasta CLAUDE.
    Se `create_missing=True`, cria pastas que não existirem.
    Retorna None se não conseguir resolver.
    """
    current = "root"
    for part in path_parts:
        nxt = find_child(part, current, FOLDER_MIME)
        if not nxt:
            if not create_missing:
                log.warning("Pasta não encontrada no Drive: %s (parent=%s)", part, current)
                return None
            nxt = create_folder(part, current)
        current = nxt
    return current


def resolve_file_path(path_parts: List[str]) -> Optional[str]:
    """Resolve um caminho até um arquivo (último elemento).

    Ex.: ['09 - AUTOMATIZE', 'CLAUDE', 'decisoes-log.md']
    Retorna None se não encontrar (não cria automaticamente).
    """
    if not path_parts:
        return None
    *folders, filename = path_parts
    parent = resolve_folder_path(folders) if folders else "root"
    if not parent:
        return None
    return find_child(filename, parent)


def create_folder(name: str, parent_id: str) -> str:
    svc = google_auth.drive_service()
    body = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    file = svc.files().create(body=body, fields="id").execute()
    fid = file["id"]
    log.info("Pasta criada no Drive: %s (id=%s, parent=%s)", name, fid, parent_id)
    with _lock:
        _path_cache[(parent_id, name, FOLDER_MIME)] = fid
    return fid


def create_or_get_folder(name: str, parent_id: str) -> str:
    fid = find_child(name, parent_id, FOLDER_MIME)
    if fid:
        return fid
    return create_folder(name, parent_id)


def upload_text_file(
    name: str,
    content: str,
    parent_id: str,
    mime: str = PLAIN_MIME,
) -> str:
    """Cria arquivo texto no Drive. Retorna o ID."""
    svc = google_auth.drive_service()
    body = {"name": name, "parents": [parent_id]}
    media = MediaIoBaseUpload(
        io.BytesIO(content.encode("utf-8")),
        mimetype=mime,
        resumable=False,
    )
    file = svc.files().create(body=body, media_body=media, fields="id,name").execute()
    log.info("Arquivo criado no Drive: %s (id=%s)", name, file["id"])
    return file["id"]


def download_text(file_id: str) -> str:
    """Baixa conteúdo texto puro de um arquivo. Decodifica UTF-8."""
    svc = google_auth.drive_service()
    request = svc.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        _status, done = downloader.next_chunk()
    return buf.getvalue().decode("utf-8", errors="replace")


def update_text(file_id: str, new_content: str, mime: str = PLAIN_MIME) -> None:
    svc = google_auth.drive_service()
    media = MediaIoBaseUpload(
        io.BytesIO(new_content.encode("utf-8")),
        mimetype=mime,
        resumable=False,
    )
    svc.files().update(fileId=file_id, media_body=media).execute()
    log.info("Arquivo atualizado no Drive: id=%s (size=%d)", file_id, len(new_content))


def append_text(file_id: str, extra: str, mime: str = PLAIN_MIME) -> None:
    """Faz append idempotente: baixa, concatena, regrava."""
    current = download_text(file_id)
    if not current.endswith("\n"):
        current += "\n"
    update_text(file_id, current + extra, mime=mime)


def file_link(file_id: str) -> str:
    return f"https://drive.google.com/file/d/{file_id}/view"


def folder_link(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"
