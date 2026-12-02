"""Локальный журнал действий банковского кабинета в формате JSON Lines."""

import json
from hashlib import sha256
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

AUDIT_PATH = Path(__file__).with_name("var") / "agent-audit.jsonl"
LOCK = Lock()

SESSION: ContextVar[str] = ContextVar("session", default="anonymous")
REQUEST: ContextVar[str] = ContextVar("request", default="")


def session_hash(session: str | None = None) -> str:
    return sha256((SESSION.get() if session is None else session).encode("utf-8")).hexdigest()[:20]


def record(event: str, **fields: Any) -> None:
    parameters = {key: value for key, value in fields.items() if key != "status"}
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session": session_hash(),
        "request_id": REQUEST.get(),
        "type": event,
        "event": event,
        "status": fields.get("status", fields.get("result", "recorded")),
        "parameters": parameters,
        **fields,
    }
    with LOCK:
        AUDIT_PATH.parent.mkdir(exist_ok=True)
        with AUDIT_PATH.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def recent_events(limit: int = 30) -> list[dict[str, Any]]:
    if not 1 <= limit <= 100:
        raise ValueError("Audit event limit must be between 1 and 100.")
    current_session = session_hash()
    with LOCK:
        if not AUDIT_PATH.exists():
            return []
        events = []
        with AUDIT_PATH.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                entry = json.loads(line)
                if entry.get("session") == current_session:
                    events.append(entry)
    return list(reversed(events[-limit:]))
