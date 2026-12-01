"""Вымышленные данные для демонстрации бизнес-банка."""

from datetime import datetime, timedelta, timezone
from threading import Lock

ACCOUNT = {
    "label": "Расчётный счёт",
    "owner": "ИП Алексей Ланской",
    "reference": "DEMO-BYN-4812",
    "currency": "BYN",
    "balance_minor": 1248060,
}

OPERATIONS = [
    {"date": "2026-11-30", "name": "ООО «Модуль»", "purpose": "Оплата по счёту № 31",
     "category": "Выручка", "amount_minor": 280000},
    {"date": "2026-11-28", "name": "ООО «Квартал»", "purpose": "Аренда мастерской за ноябрь",
     "category": "Аренда", "amount_minor": -95000},
    {"date": "2026-11-27", "name": "ООО «Принтком»", "purpose": "Печать упаковки",
     "category": "Поставщики", "amount_minor": -32000},
    {"date": "2026-11-25", "name": "ООО «Модуль»", "purpose": "Аванс по заказу № 26",
     "category": "Выручка", "amount_minor": 125000},
    {"date": "2026-11-20", "name": "ООО «Принтком»", "purpose": "Доставка тиража",
     "category": "Поставщики", "amount_minor": -18000},
]

PAYMENTS = [
    {"id": "014", "date": "2026-12-01", "name": "ООО «Принтком»",
     "purpose": "Оплата упаковки по счёту № 42", "amount_minor": 64000,
     "status": "awaiting", "reference": "DEMO-BYN-7340", "category": "Поставщики"},
    {"id": "013", "date": "2026-11-28", "name": "ООО «Квартал»",
     "purpose": "Аренда мастерской за ноябрь", "amount_minor": 95000,
     "status": "completed", "reference": "DEMO-BYN-3921", "category": "Аренда"},
]

LOCK = Lock()


class PaymentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def get_bank_state() -> dict:
    with LOCK:
        return {
            "account": ACCOUNT.copy(),
            "operations": [item.copy() for item in OPERATIONS],
            "payments": [item.copy() for item in PAYMENTS],
        }


def _find_payment(payment_id: str) -> dict:
    for payment in PAYMENTS:
        if payment["id"] == payment_id:
            return payment
    raise PaymentError(404, "Платёжное поручение не найдено.")


def _bank_date() -> str:
    return datetime.now(timezone(timedelta(hours=3))).date().isoformat()


def repeat_payment(payment_id: str) -> dict:
    with LOCK:
        original = _find_payment(payment_id)
        if original["status"] != "completed":
            raise PaymentError(409, "Повторять можно только проведённые платежи.")
        for payment in PAYMENTS:
            if payment.get("repeated_from") == payment_id and payment["status"] == "awaiting":
                return payment.copy()
        draft = {
            **original,
            "id": f"{max(int(payment['id']) for payment in PAYMENTS) + 1:03}",
            "date": _bank_date(),
            "status": "awaiting",
            "repeated_from": payment_id,
        }
        PAYMENTS.insert(0, draft)
        return draft.copy()


def confirm_payment(payment_id: str) -> dict:
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "completed":
            return payment.copy()
        amount = payment["amount_minor"]
        if amount > ACCOUNT["balance_minor"]:
            raise PaymentError(409, "На расчётном счёте недостаточно средств.")
        operation = {
            "date": _bank_date(),
            "name": payment["name"],
            "purpose": payment["purpose"],
            "category": payment["category"],
            "amount_minor": -amount,
        }
        ACCOUNT["balance_minor"] -= amount
        OPERATIONS.insert(0, operation)
        payment["status"] = "completed"
        return payment.copy()


def format_amount(amount_minor: int) -> str:
    whole, fraction = divmod(abs(amount_minor), 100)
    return f"{whole:,}".replace(",", " ") + f",{fraction:02d} BYN"
