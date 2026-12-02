"""Вымышленные данные для демонстрации бизнес-банка."""

import re
from calendar import monthrange
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from threading import Lock

from audit import SESSION, record
from demo_history import demo_counterparties, generate_history

ACCOUNT = {
    "label": "Расчётный счёт",
    "owner": "ИП Алексей Ланской",
    "reference": "DEMO-BYN-4812",
    "currency": "BYN",
    "balance_minor": 1248060,
}

OTHER_ACCOUNTS = (
    {"label": "Расчётный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-RUB-4813",
     "currency": "RUB", "balance_minor": 300000},
    {"label": "Расчётный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-EUR-4814",
     "currency": "EUR", "balance_minor": 200000},
    {"label": "Карточный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-BYN-4815",
     "currency": "BYN", "balance_minor": 30000},
)

DEMO_RATES = (
    {"currency": "USD", "units": 1, "buy": "2,8500", "sell": "2,9100"},
    {"currency": "EUR", "units": 1, "buy": "3,3100", "sell": "3,3900"},
    {"currency": "RUB", "units": 100, "buy": "3,5000", "sell": "3,6200"},
)

DEMO_RECURRING_DEBITS = (
    (20, "Оплата поставщику", 173000),
    (28, "Аренда мастерской", 95000),
)

OTHER_OPERATIONS = {
    "DEMO-RUB-4813": (
        {"date": "2026-11-28", "name": "ООО «Модуль»", "purpose": "Оплата тиража",
         "category": "Выручка", "amount_minor": 300000},
    ),
    "DEMO-EUR-4814": (
        {"date": "2026-11-27", "name": "ООО «Модуль»", "purpose": "Оплата заказа",
         "category": "Выручка", "amount_minor": 200000},
    ),
    "DEMO-BYN-4815": (),
}

OPERATIONS = [
    {"date": "2026-11-30", "name": "ООО «Модуль»", "purpose": "Оплата по счёту № 31",
     "category": "Выручка", "amount_minor": 280000},
    {"date": "2026-11-28", "name": "ООО «Квартал»", "purpose": "Аренда мастерской за ноябрь",
     "category": "Аренда", "amount_minor": -95000, "payment_id": "013"},
    {"date": "2026-11-27", "name": "ООО «Принтком»", "purpose": "Печать упаковки",
     "category": "Поставщики", "amount_minor": -32000},
    {"date": "2026-11-26", "name": "ООО «Принтком»", "purpose": "Оплата упаковки по счёту № 39",
     "category": "Поставщики", "amount_minor": -48000},
    {"date": "2026-11-25", "name": "ООО «Модуль»", "purpose": "Аванс по заказу № 26",
     "category": "Выручка", "amount_minor": 125000},
    {"date": "2026-11-22", "name": "ООО «Принтком»", "purpose": "Оплата по счёту № 18 за бумагу",
     "category": "Поставщики", "amount_minor": -45000},
    {"date": "2026-11-20", "name": "ООО «Принтком»", "purpose": "Доставка тиража",
     "category": "Поставщики", "amount_minor": -18000},
]

# Категории расходов для чата. Определяются по назначению платежа, а не по контрагенту:
# один поставщик может выставить и печать, и доставку, и счёт за материалы.
EXPENSE_RULES = (
    ("Доставка", ("доставк", "перевозк", "курьер", "логистик")),
    ("Печать", ("печат", "типограф", "полиграф")),
    ("Аренда", ("аренд", "помещен", "офис")),
    ("Упаковка", ("упаковк",)),
    ("Оплата по счетам", ("по счёт", "по счет", "счётам", "счетам", "инвойс")),
)
EXPENSE_CATEGORIES = tuple(name for name, _ in EXPENSE_RULES)


def expense_kind(purpose: str) -> str | None:
    """Категория расхода по назначению платежа; None для доходов и прочих списаний."""
    text = purpose.casefold()
    for name, prefixes in EXPENSE_RULES:
        if any(prefix in text for prefix in prefixes):
            return name
    return None

PAYMENTS = [
    {"id": "014", "date": "2026-12-01", "name": "ООО «Принтком»",
     "purpose": "Оплата упаковки по счёту № 42", "amount_minor": 64000,
     "status": "awaiting", "reference": "DEMO-BYN-7340", "category": "Поставщики",
     "unp": "DEMO-UNP-001", "bic": "DEMO-BIC"},
    {"id": "013", "date": "2026-11-28", "name": "ООО «Квартал»",
     "purpose": "Аренда мастерской за ноябрь", "amount_minor": 95000,
     "status": "completed", "reference": "DEMO-BYN-3921", "category": "Аренда",
     "unp": "DEMO-UNP-002", "bic": "DEMO-BIC"},
]

LOCK = Lock()


COUNTERPARTIES = {
    "принтком": {"name": "ООО «Принтком»", "reference": "DEMO-BYN-7340",
                 "unp": "DEMO-UNP-001", "bic": "DEMO-BIC", "category": "Поставщики"},
    "квартал": {"name": "ООО «Квартал»", "reference": "DEMO-BYN-3921",
                "unp": "DEMO-UNP-002", "bic": "DEMO-BIC", "category": "Аренда"},
    "модуль": {"name": "ООО «Модуль»", "reference": "DEMO-BYN-1765",
               "unp": "DEMO-UNP-003", "bic": "DEMO-BIC", "category": "Поставщики"},
}
COUNTERPARTIES.update(demo_counterparties())
COUNTERPARTY_FORMS = {
    "принткому": "принтком", "принткома": "принтком",
    "кварталу": "квартал", "квартала": "квартал",
    "модулю": "модуль", "модуля": "модуль",
    "демокурьеру": "демокурьер", "демокурьера": "демокурьер",
    "демопринту": "демопринт", "демопринта": "демопринт",
    "демотаре": "демотара", "демотары": "демотара",
    "демолинии": "демолиния", "демолинию": "демолиния",
    "демоскладу": "демосклад", "демосклада": "демосклад",
    "демобумаге": "демобумага", "демобумаги": "демобумага",
    "демосезону": "демосезон", "демосезона": "демосезон",
    "демотиражу": "демотираж", "демотиража": "демотираж",
    "демолисту": "демолист", "демолиста": "демолист",
}

_DEMO_PAYMENTS, _DEMO_OPERATIONS = generate_history(COUNTERPARTIES)
PAYMENTS.extend(_DEMO_PAYMENTS)
OPERATIONS.extend(_DEMO_OPERATIONS)
PAYMENTS.sort(key=lambda item: item["date"], reverse=True)
OPERATIONS.sort(key=lambda item: item["date"], reverse=True)


@dataclass
class DemoBank:
    account: dict
    operations: list[dict]
    payments: list[dict]
    failure: bool = False


SESSION_BANKS: OrderedDict[str, DemoBank] = OrderedDict()
SESSION_LOCK = Lock()
ACTIVE_BANK: ContextVar[DemoBank | None] = ContextVar("active_bank", default=None)


def register_bank_session(session: str) -> DemoBank:
    with SESSION_LOCK:
        bank = SESSION_BANKS.get(session)
        if bank is None:
            bank = DemoBank(ACCOUNT.copy(), [row.copy() for row in OPERATIONS], [row.copy() for row in PAYMENTS])
            SESSION_BANKS[session] = bank
        SESSION_BANKS.move_to_end(session)
        if len(SESSION_BANKS) > 512:
            SESSION_BANKS.popitem(last=False)
        return bank


def find_bank_session(session: str) -> DemoBank | None:
    with SESSION_LOCK:
        bank = SESSION_BANKS.get(session)
        if bank is not None:
            SESSION_BANKS.move_to_end(session)
        return bank


def _session_bank() -> DemoBank:
    return ACTIVE_BANK.get() or register_bank_session(SESSION.get())


class PaymentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class BankUnavailable(PaymentError):
    """Имитация технического сбоя банка для демонстрации обработки ошибки 500."""

    def __init__(self, message: str = "Сервис демобанка временно недоступен."):
        super().__init__(500, message)


def failure_mode() -> bool:
    return _session_bank().failure


def set_failure_mode(enabled: bool) -> bool:
    _session_bank().failure = enabled
    record("demo.failure_mode", result="enabled" if enabled else "disabled")
    return enabled


def _guard() -> None:
    if _session_bank().failure:
        record("bank.unavailable", result="error_500")
        raise BankUnavailable()


def get_bank_state() -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        return {
            "account": bank.account.copy(),
            "accounts": [item.copy() for item in (bank.account, *OTHER_ACCOUNTS)],
            "operations": [item.copy() for item in bank.operations],
            "other_operations": {key: [item.copy() for item in entries] for key, entries in OTHER_OPERATIONS.items()},
            "currency_rates": [item.copy() for item in DEMO_RATES],
            "payments": [_payment_view(item) for item in bank.payments],
            "counterparties": [item.copy() for item in COUNTERPARTIES.values()],
        }


def get_monthly_forecast() -> tuple[dict, list[dict], str]:
    today = date.fromisoformat(_bank_date())
    end = today.replace(day=monthrange(today.year, today.month)[1])
    scheduled = [
        {"date": today.replace(day=day).isoformat(), "name": name, "amount_minor": amount}
        for day, name, amount in DEMO_RECURRING_DEBITS
        if today.day <= day <= end.day
    ]
    with LOCK:
        record("account.forecast", result="found" if scheduled else "no_scheduled_data")
        return _session_bank().account.copy(), scheduled, end.isoformat()


def _find_payment(payment_id: str) -> dict:
    for payment in _session_bank().payments:
        if payment["id"] == payment_id:
            return payment
    raise PaymentError(404, "Платёжное поручение не найдено.")


def _bank_date() -> str:
    return datetime.now(timezone(timedelta(hours=3))).date().isoformat()


def _payment_view(payment: dict) -> dict:
    result = payment.copy()
    if payment["status"] in ("awaiting", "draft"):
        today = date.fromisoformat(_bank_date())
        first = (today - timedelta(days=3)).isoformat()
        duplicate = next((row for row in _session_bank().operations if
                          first <= row["date"] <= today.isoformat()
                          and row["name"] == payment["name"]
                          and row["amount_minor"] == -payment["amount_minor"]), None)
        if duplicate:
            result["similar_payment_date"] = duplicate["date"]
    return result


def find_counterparty(name: str) -> dict | None:
    _guard()
    key = name.casefold().strip().removeprefix("ооо ").strip(" «»\".?!")
    key = COUNTERPARTY_FORMS.get(key, key)
    for alias, counterparty in COUNTERPARTIES.items():
        if key in (alias, counterparty["unp"].casefold()):
            record("counterparty.lookup", result="found")
            return counterparty.copy()
    record("counterparty.lookup", result="not_found")
    return None


def counterparty_in_message(message: str) -> str | None:
    words = re.findall(r"demo-unp-[0-9]+|[а-яё]+", message.casefold())
    names = {COUNTERPARTY_FORMS.get(word, word) for word in words}
    matches = [
        alias for alias, item in COUNTERPARTIES.items()
        if alias in names or item["unp"].casefold() in names
    ]
    return matches[0] if len(matches) == 1 else None


def find_latest_outgoing(counterparty: dict) -> dict | None:
    _guard()
    with LOCK:
        operation = next(
            (item for item in _session_bank().operations if item["name"] == counterparty["name"] and item["amount_minor"] < 0),
            None,
        )
        record("operations.search", result="found" if operation else "empty")
        return operation.copy() if operation else None


def _insert_draft(fields: dict, status: str = "awaiting") -> dict:
    payments = _session_bank().payments
    draft = {
        **fields,
        "id": f"{max(int(payment['id']) for payment in payments) + 1:03}",
        "date": _bank_date(),
        "status": status,
    }
    record("payment.draft", result=status, payment_id=draft["id"], amount_minor=draft["amount_minor"])
    payments.insert(0, draft)
    return draft.copy()


def _check_funds(amount: int) -> None:
    balance = _session_bank().account["balance_minor"]
    record("account.balance.check", result="insufficient" if amount > balance else "sufficient")
    if amount > balance:
        raise PaymentError(409, f"На счёте доступно {format_amount(balance)}.")


def _validate_payment(amount: int, purpose: str) -> None:
    if amount <= 0 or not 1 <= len(purpose) <= 140:
        raise PaymentError(422, "Укажите положительную сумму и назначение до 140 символов.")


def verify_payment(amount: int, purpose: str) -> None:
    _validate_payment(amount, purpose)
    _guard()
    with LOCK:
        _check_funds(amount)


def _send_to_signature(payment: dict) -> None:
    record("payment.sign_queue", result="awaiting", payment_id=payment["id"])
    payment["status"] = "awaiting"


def create_payment_draft(
    counterparty: dict, amount: int, purpose: str, *, awaiting: bool = True
) -> tuple[dict, list[str]]:
    _validate_payment(amount, purpose)
    _guard()
    bank = _session_bank()
    with LOCK:
        steps = []
        if awaiting:
            _check_funds(amount)
            steps.append(f"Проверен остаток счёта: {format_amount(bank.account['balance_minor'])}.")
        for payment in bank.payments:
            same_recipient = all(payment[key] == counterparty[key] for key in ("name", "reference", "unp", "bic"))
            if (
                payment["status"] in ("awaiting", "draft")
                and same_recipient
                and payment["amount_minor"] == amount
                and payment["purpose"].casefold() == purpose.casefold()
            ):
                if awaiting and payment["status"] == "draft":
                    _send_to_signature(payment)
                steps.append("Найдено совпадающее поручение.")
                return _payment_view(payment), steps
        stage = "awaiting" if awaiting else "draft"
        draft = _insert_draft({**counterparty, "amount_minor": amount, "purpose": purpose}, stage)
        steps.append(f"Создан черновик № {draft['id']}.")
        return _payment_view(draft), steps


def submit_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "awaiting":
            return payment.copy()
        if payment["status"] != "draft":
            raise PaymentError(409, "На подпись можно отправить только черновик.")
        _check_funds(payment["amount_minor"])
        _send_to_signature(payment)
        return payment.copy()


def repeat_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        original = _find_payment(payment_id)
        if original["status"] != "completed":
            raise PaymentError(409, "Повторять можно только проведённые платежи.")
        for payment in _session_bank().payments:
            if payment.get("repeated_from") == payment_id and payment["status"] == "awaiting":
                return payment.copy()
        return _insert_draft({**original, "repeated_from": payment_id})


def confirm_payment(payment_id: str) -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "completed":
            return payment.copy()
        if payment["status"] != "awaiting":
            raise PaymentError(409, "Поручение больше не ожидает подтверждения.")
        amount = payment["amount_minor"]
        _check_funds(amount)
        operation = {
            "date": _bank_date(),
            "name": payment["name"],
            "purpose": payment["purpose"],
            "category": payment["category"],
            "amount_minor": -amount,
            "payment_id": payment_id,
        }
        record("payment.confirm", result="confirmed", payment_id=payment_id, amount_minor=amount)
        bank.account["balance_minor"] -= amount
        bank.operations.insert(0, operation)
        payment["status"] = "completed"
        return payment.copy()


def cancel_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "completed":
            raise PaymentError(409, "Платёж уже проведён.")
        if payment["status"] != "cancelled":
            record("payment.cancel", result="cancelled", payment_id=payment_id)
        payment["status"] = "cancelled"
        return payment.copy()


def format_amount(amount_minor: int) -> str:
    whole, fraction = divmod(abs(amount_minor), 100)
    return f"{whole:,}".replace(",", " ") + f",{fraction:02d} BYN"
