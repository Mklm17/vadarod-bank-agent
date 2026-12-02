"""Локальный журнал действий демобанка в формате JSON Lines."""

import json
from hashlib import sha256
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

AUDIT_PATH = Path(__file__).with_name("var") / "agent-audit.jsonl"
LOCK = Lock()

SESSION: ContextVar[str] = ContextVar("session", default="anonymous")
REQUEST: ContextVar[str] = ContextVar("request", default="")


def record(event: str, **fields: str | int) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "session": sha256(SESSION.get().encode("utf-8")).hexdigest()[:20],
        "request_id": REQUEST.get(),
        "event": event,
        **fields,
    }
    with LOCK:
        AUDIT_PATH.parent.mkdir(exist_ok=True)
        with AUDIT_PATH.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
