"""Локальная сверка платёжных поручений и выписки."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from assistant_data import MONTHS, query_amount, statement_period
from audit import record
from bank_mock import EXPENSE_RULES, counterparty_in_message, expense_kind, format_amount, get_bank_state


STATUS_QUERY = re.compile(
    r"оплачен|оплатили|прош[её]л ли|уш[её]л ли|провели ли|провед[её]н ли|"
    r"уже.{0,30}провед|(?:плат[её]ж|поручени\w*).{0,45}подтвержд[её]н|"
    r"(?:ещ[её]|вс[её] ещё).{0,15}на подписи|"
    r"проверь.{0,35}(?:прош[её]л|уш[её]л|оплат)",
    re.IGNORECASE,
)
MONTH_WORD = re.compile(r"\b(" + "|".join(MONTHS) + r")[а-яё]*\b")
INVOICE = re.compile(r"сч[её]т[ауе]?\s*№\s*([0-9]{1,9})")
DOCUMENT = re.compile(r"№\s*([0-9]{1,9})")
PaymentConclusion = Literal["settled", "awaiting", "draft", "cancelled", "document_only", "conflict"]


@dataclass(frozen=True)
class Evidence:
    document: dict | None
    debit: dict | None

    @property
    def item(self) -> dict:
        return self.document if self.document is not None else self.debit or {}


def _signature(item: dict) -> tuple[str, int, str]:
    return (
        item["name"].casefold().strip(),
        abs(item["amount_minor"]),
        " ".join(item["purpose"].casefold().split()),
    )


def _search(bank: dict, query: str, clarification: str) -> list[Evidence]:
    alias = counterparty_in_message(clarification) or counterparty_in_message(query)
    categories = {
        kind for kind, terms in EXPENSE_RULES if any(term in query for term in terms)
    }
    clarified_invoice = INVOICE.search(clarification)
    invoice = clarified_invoice or INVOICE.search(query)
    number = (None if clarified_invoice else DOCUMENT.search(clarification)) or (
        None if invoice else DOCUMENT.search(query)
    )
    if invoice:
        categories.discard("Оплата по счетам")
    date_filter = statement_period(clarification) or statement_period(query)
    amount = query_amount(clarification)
    if amount is None:
        amount = query_amount(query)
    billing_month = MONTH_WORD.search(query)
    if not date_filter and billing_month:
        date_filter = statement_period("за " + billing_month.group())

    def matches(item: dict) -> bool:
        if alias and alias not in item["name"].casefold():
            return False
        if amount is not None and abs(item["amount_minor"]) != amount:
            return False
        if categories and expense_kind(item["purpose"]) not in categories:
            return False
        if number and int(item.get("id") or item.get("payment_id") or 0) != int(number[1]):
            return False
        if invoice:
            found = INVOICE.search(item["purpose"].casefold())
            if not found or int(found[1]) != int(invoice[1]):
                return False
        if date_filter and not (date_filter[0] <= date.fromisoformat(item["date"]) <= date_filter[1]):
            purpose_month = MONTH_WORD.search(item["purpose"].casefold())
            if clarification or not billing_month or not purpose_month or purpose_month[1] != billing_month[1]:
                return False
        return True

    # Поручения в текущем демобанке относятся только к основному счёту BYN.
    debits = [item for item in bank["operations"] if item["amount_minor"] < 0]
    grouped = {item["payment_id"]: item for item in debits if item.get("payment_id")}
    documents = [item for item in bank["payments"] if matches(item)]
    candidates = [Evidence(item, grouped.get(item["id"])) for item in documents]
    known_ids = {item["id"] for item in bank["payments"]}
    candidates.extend(
        Evidence(None, item) for item in debits if item.get("payment_id") not in known_ids and matches(item)
    )
    if date_filter and candidates:
        in_period = [
            value for value in candidates
            if date_filter[0] <= date.fromisoformat(value.item["date"]) <= date_filter[1]
        ]
        if in_period:
            candidates = in_period
    return sorted(candidates, key=lambda value: value.item["date"], reverse=True)


def _conclusion(item: Evidence) -> PaymentConclusion:
    if item.debit:
        if item.document and (
            item.document["status"] != "completed" or _signature(item.debit) != _signature(item.document)
        ):
            return "conflict"
        return "settled"
    if item.document:
        status = item.document["status"]
        if status in ("awaiting", "draft", "cancelled"):
            return status
    return "document_only"


def _describe(item: Evidence) -> str:
    row = item.item
    number = f"Поручение № {row['id']} · " if "id" in row else ""
    return f"{number}{row['date']} · {row['name']} · {format_amount(row['amount_minor'])} · {row['purpose']}"


def reconcile_payment(query: str, clarification: str = "") -> tuple[str, list[str], bool]:
    query, clarification = query.casefold(), clarification.casefold()
    steps = ["Проверены выписка и статусы платёжных поручений основного счёта в BYN."]
    try:
        candidates = _search(get_bank_state(), query, clarification)
    except ValueError as error:
        return str(error), steps, True
    if not candidates:
        record("assistant.reconcile", result="no_evidence")
        return "По этим условиям не нашёл платёж. Уточните получателя, дату или номер поручения.", steps, True
    if len(candidates) != 1:
        record("assistant.reconcile", result="ambiguous")
        choices = "\n".join(f"• {_describe(item)}" for item in candidates[:4])
        return "Подходит несколько платежей. Какой проверить? Укажите дату, сумму или номер поручения.\n\n" + choices, steps, True

    item = candidates[0]
    verified = _conclusion(item)
    if item.debit and item.document:
        steps.append("Списание сопоставлено с поручением по внутреннему идентификатору.")
    record("assistant.reconcile", result=verified)
    summaries = {
        "settled": "Да, в выписке есть списание по этому платежу. Данные о зачислении у получателя в демобанке отсутствуют.",
        "awaiting": "Поручение ещё на подписи. Связанного списания в выписке нет.",
        "draft": "Поручение сохранено как черновик. Связанного списания в выписке нет.",
        "cancelled": "Поручение отменено. Связанного списания в выписке нет.",
        "document_only": "Поручение помечено как проведённое, но связанного списания в выписке пока нет. По доступным данным подтвердить оплату нельзя.",
        "conflict": "Статус поручения и данные выписки расходятся. Хочешь проверить поручение по номеру или открыть выписку?",
    }
    return summaries[verified] + "\n\n" + _describe(item), steps, verified == "conflict"
