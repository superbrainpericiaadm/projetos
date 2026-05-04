"""Cria bloco de 30 min no Calendar SuperBrain no primeiro slot livre amanha."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "/opt/naia/superbrain/p37-triagem")

from googleapiclient.discovery import build
from src.google_auth import load_credentials

BRT = timezone(timedelta(hours=-3))
TARGET_DATE = datetime(2026, 5, 5, tzinfo=BRT)
WORK_START_H = 9
WORK_END_H = 18
SLOT_MIN = 30


def main() -> int:
    creds = load_credentials()
    service = build("calendar", "v3", credentials=creds, cache_discovery=False)

    day_start = TARGET_DATE.replace(hour=WORK_START_H, minute=0, second=0, microsecond=0)
    day_end = TARGET_DATE.replace(hour=WORK_END_H, minute=0, second=0, microsecond=0)

    print(f"Buscando eventos entre {day_start.isoformat()} e {day_end.isoformat()} ...")

    events_result = service.events().list(
        calendarId="primary",
        timeMin=day_start.isoformat(),
        timeMax=day_end.isoformat(),
        singleEvents=True,
        orderBy="startTime",
    ).execute()

    events = events_result.get("items", [])
    print(f"Encontrados {len(events)} eventos no dia.")

    busy = []
    for ev in events:
        start_raw = ev["start"].get("dateTime") or ev["start"].get("date")
        end_raw = ev["end"].get("dateTime") or ev["end"].get("date")
        if "T" not in (start_raw or ""):
            continue
        s = datetime.fromisoformat(start_raw).astimezone(BRT)
        e = datetime.fromisoformat(end_raw).astimezone(BRT)
        if e <= day_start or s >= day_end:
            continue
        s = max(s, day_start)
        e = min(e, day_end)
        busy.append((s, e))
        print(f"  Ocupado: {s.strftime('%H:%M')} -> {e.strftime('%H:%M')} | {ev.get('summary','(sem titulo)')}")

    busy.sort(key=lambda x: x[0])

    cursor = day_start
    chosen_start = None
    for s, e in busy:
        if (s - cursor) >= timedelta(minutes=SLOT_MIN):
            chosen_start = cursor
            break
        cursor = max(cursor, e)
    if chosen_start is None:
        if (day_end - cursor) >= timedelta(minutes=SLOT_MIN):
            chosen_start = cursor
        else:
            print("ERRO: sem slot livre de 30 min entre 9h e 18h.")
            return 1

    chosen_end = chosen_start + timedelta(minutes=SLOT_MIN)
    print(f"\nSlot livre escolhido: {chosen_start.strftime('%H:%M')} -> {chosen_end.strftime('%H:%M')} BRT")

    event = {
        "summary": "[SUPERBRAIN] Resolucao de pendencia - 30 min",
        "description": "Bloco reservado para Guilherme resolver 1 problema operacional da SuperBrain Pericial.",
        "start": {"dateTime": chosen_start.isoformat(), "timeZone": "America/Sao_Paulo"},
        "end": {"dateTime": chosen_end.isoformat(), "timeZone": "America/Sao_Paulo"},
        "attendees": [{"email": "guilhermeluchetta@luchettapericias.com"}],
    }

    created = service.events().insert(
        calendarId="primary",
        body=event,
        sendUpdates="all",
    ).execute()

    print("\nEvento criado.")
    print(f"  ID:    {created.get('id')}")
    print(f"  Link:  {created.get('htmlLink')}")
    print(f"  Inicio: {created['start'].get('dateTime')}")
    print(f"  Fim:    {created['end'].get('dateTime')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
