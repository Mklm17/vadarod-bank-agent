"""Локальный журнал действий демобанка в формате JSON Lines."""

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

AUDIT_PATH = Path(__file__).with_name("var") / "agent-audit.jsonl"
LOCK = Lock()


def record(event: str, **fields: str | int) -> None:
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event,
        **fields,
    }
    with LOCK:
        AUDIT_PATH.parent.mkdir(exist_ok=True)
        with AUDIT_PATH.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
