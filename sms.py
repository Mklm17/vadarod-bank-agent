"""Одноразовые коды подтверждения платежа — демонстрация СМС-подтверждения."""

import secrets
from datetime import datetime, timedelta, timezone
from threading import Lock

from audit import SESSION, record
from bank_mock import PaymentError

CODE_TTL = timedelta(minutes=3)
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_ATTEMPTS = 5

CODES: dict[tuple[str, str], dict] = {}
LOCK = Lock()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def request_code(payment_id: str) -> dict:
    key = (SESSION.get(), payment_id)
    with LOCK:
        now = _now()
        for expired_key in [key for key, entry in CODES.items() if now >= entry["expires_at"]]:
            del CODES[expired_key]
        current = CODES.get(key)
        if current and now < current["sent_at"] + RESEND_COOLDOWN:
            wait = int((current["sent_at"] + RESEND_COOLDOWN - now).total_seconds()) + 1
            record("sms.code_resend_blocked", payment_id=payment_id, retry_after=wait)
            raise PaymentError(429, f"Код уже отправлен. Повторите через {wait} с.")

        code = f"{secrets.randbelow(10_000):04d}"
        CODES[key] = {
            "code": code,
            "sent_at": now,
            "expires_at": now + CODE_TTL,
            "attempts_left": MAX_ATTEMPTS,
        }
        record(
            "sms.code_sent",
            payment_id=payment_id,
            ttl_seconds=int(CODE_TTL.total_seconds()),
        )
        return {
            "code": code,
            "expires_in": int(CODE_TTL.total_seconds()),
            "resend_after": int(RESEND_COOLDOWN.total_seconds()),
            "attempts_left": MAX_ATTEMPTS,
        }


def check_code(payment_id: str, code: str) -> None:
    with LOCK:
        now = _now()
        current = CODES.get((SESSION.get(), payment_id))
        if current is None:
            record("sms.code_missing", payment_id=payment_id)
            raise PaymentError(409, "Сначала запросите код подтверждения.")
        if now >= current["expires_at"]:
            record("sms.code_expired", payment_id=payment_id)
            raise PaymentError(410, "Срок действия кода истёк. Запросите новый код.")
        if current["attempts_left"] <= 0:
            record("sms.code_blocked", payment_id=payment_id)
            raise PaymentError(429, "Попытки исчерпаны. Запросите новый код.")
        if not secrets.compare_digest(current["code"], code):
            current["attempts_left"] -= 1
            record("sms.code_failed", payment_id=payment_id, attempts_left=current["attempts_left"])
            if current["attempts_left"] <= 0:
                raise PaymentError(429, "Попытки исчерпаны. Запросите новый код.")
            raise PaymentError(401, f"Неверный код. Осталось попыток: {current['attempts_left']}.")
        record("sms.code_verified", payment_id=payment_id)


def consume(payment_id: str) -> None:
    with LOCK:
        CODES.pop((SESSION.get(), payment_id), None)
