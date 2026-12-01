"""Локальные сценарии чата на вымышленных данных."""

import re
from datetime import date

from assistant_data import forecast_reply, read_account_data
from knowledge_base import answer as knowledge_answer, where as knowledge_where
from bank_mock import (
    EXPENSE_CATEGORIES,
    EXPENSE_RULES,
    PaymentError,
    counterparty_in_message,
    create_payment_draft,
    expense_kind,
    find_counterparty,
    find_latest_outgoing,
    format_amount,
    get_bank_state,
)
from openrouter_intent import classify_intent

PAYMENT_COMMAND = r"(?:подготовь(?:те)? плат[её]ж|создай(?:те)? плат[её]ж|переведи(?:те)?|оплати(?:те)?)"
PAYMENT_PATTERN = re.compile(
    PAYMENT_COMMAND
    + r"\s+(?P<recipient>[^\n]+?)(?:\s+на)?\s+"
    + r"(?P<amount>(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2}|[0-9]{1,9})(?:[,.][0-9]{1,2})?)"
    + r"\s*(?:byn|белорусских рублей|руб(?:\.|лей|ля)?)\s+"
    + r"(?P<purpose>за\s+[^\n]+|назначение\s*:\s*[^\n]+)",
    re.IGNORECASE,
)
HISTORY_PATTERN = re.compile(r"(найди|покажи|повтори)(?: мой)? последний плат[её]ж(?:\s+(.+))?", re.IGNORECASE)
GENERIC_RECIPIENT = re.compile(r"(?:поставщику|контрагенту|получателю)[.?!]?", re.IGNORECASE)
NATURAL_DRAFT_PREFIX = re.compile(
    r"(?:пожалуйста,?\s+)?(?:(?:мне нужно|можешь|можете)\s+)?"
    r"(?:состав(?:ь|ить)|сформируй(?:те)?|сформировать|оформ(?:и|ить)|сдела(?:й|ть))\s+"
    r"(?:плат[её]жное поручение|плат[её]ж|перевод)\s+(?:для\s+)?",
    re.IGNORECASE,
)


def _draft(counterparty: dict, amount: int, purpose: str, steps: list[str]) -> tuple[str, list[str], dict | None]:
    try:
        draft, bank_steps = create_payment_draft(counterparty, amount, purpose)
    except PaymentError as error:
        if error.status_code == 409:
            steps.append(f"Проверен остаток: {error}")
            return f"Для платежа на {format_amount(amount)} недостаточно средств.", steps, None
        return str(error), steps, None
    return "Проверьте реквизиты и сумму, затем подтвердите или отмените платёж.", steps + bank_steps, draft


def _history_request(action: str, recipient: str | None) -> tuple[str, list[str], dict | None]:
    if not recipient or GENERIC_RECIPIENT.fullmatch(recipient.strip()):
        return "Кому был платёж? Напишите название или УНП, и я проверю выписку.", [], None
    counterparty = find_counterparty(recipient)
    if counterparty is None:
        return "Контрагент не найден. Проверьте название или укажите УНП из справочника.", [], None
    steps = [f"Найдены реквизиты {counterparty['name']} в справочнике демобанка."]
    operation = find_latest_outgoing(counterparty)
    if operation is None:
        steps.append("В демовыписке по этому контрагенту нет списаний.")
        return "Платёж не найден. Укажите другого контрагента или задайте сумму и назначение нового платежа.", steps, None
    amount = -operation["amount_minor"]
    purpose = operation["purpose"]
    shown_date = date.fromisoformat(operation["date"]).strftime("%d.%m.%Y")
    result = f"Последний платёж {counterparty['name']} в демовыписке от {shown_date} на {format_amount(amount)}. Назначение: «{purpose}»."
    steps.append(f"Найдено последнее списание в демовыписке от {shown_date}.")
    if action.casefold() == "повтори":
        reply, steps, draft = _draft(counterparty, amount, purpose, steps)
        return result + " " + reply, steps, draft
    return result, steps, None


def _draft_from_message(message: str) -> tuple[str, list[str], dict | None]:
    match = PAYMENT_PATTERN.fullmatch(message)
    if not match:
        return ("Укажите получателя, сумму в BYN и назначение. Например: "
                "«Подготовь платёж Принтком на 320,50 BYN за упаковку».", [], None)

    counterparty = find_counterparty(match["recipient"])
    if counterparty is None:
        return ("Получатель не найден. В демобанке доступны Принтком, Квартал и Модуль.",
                ["В справочнике демобанка нет точного совпадения."], None)

    whole, _, fraction = "".join(match["amount"].split()).replace(",", ".").partition(".")
    amount = int(whole) * 100 + int(fraction.ljust(2, "0"))
    purpose = re.sub(r"^назначение\s*:\s*", "", match["purpose"], flags=re.IGNORECASE).strip()
    steps = [f"Найдены реквизиты {counterparty['name']} в справочнике демобанка."]
    return _draft(counterparty, amount, purpose, steps)


EXPENSE_WORDS = ("расход", "потрат", "трат", "ушло", "списал", "платил", "обошл", "затрат")
STATEMENT_WORDS = (
    "выписк", "все операции", "все транзакции", "операции по счёту", "операции по счету",
    "движение по счёту", "движение по счету", "покажи операции", "список операций",
)


def _operations_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "операция"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "операции"
    return "операций"


def _expense_categories(message: str) -> list[str]:
    query = message.casefold()
    return [
        name for name, prefixes in EXPENSE_RULES
        if any(prefix in query for prefix in prefixes)
    ]


def _expense_rows(bank: dict, categories: list[str]) -> list[tuple[str, int, int]]:
    rows = []
    for name in categories:
        items = [
            item for item in bank["operations"]
            if item["amount_minor"] < 0 and expense_kind(item["purpose"]) == name
        ]
        rows.append((name, sum(-item["amount_minor"] for item in items), len(items)))
    return rows


def _expense_reply(bank: dict, categories: list[str]) -> list[str]:
    replies = []
    for name, total, count in _expense_rows(bank, categories):
        if count:
            replies.append(
                f"Расходы «{name}» по демовыписке — {format_amount(total)} "
                f"({count} {_operations_word(count)})."
            )
        else:
            replies.append(f"В демовыписке нет списаний в категории «{name}».")
    return replies


def _expense_breakdown(bank: dict) -> str:
    rows = [row for row in _expense_rows(bank, list(EXPENSE_CATEGORIES)) if row[2]]
    if not rows:
        return "В демовыписке нет списаний по категориям расходов."
    parts = [f"{name} — {format_amount(total)}" for name, total, _ in rows]
    total = sum(row[1] for row in rows)
    return f"Расходы по демовыписке: {', '.join(parts)}. Всего {format_amount(total)}."


def _statement_reply(bank: dict) -> str:
    lines = []
    for item in bank["operations"]:
        shown_date = date.fromisoformat(item["date"]).strftime("%d.%m.%Y")
        sign = "+" if item["amount_minor"] > 0 else "−"
        lines.append(
            f"{shown_date} · {item['name']} · {item['purpose']} · {sign}{format_amount(item['amount_minor'])}"
        )
    return "Операции в демовыписке:\n" + "\n".join(lines)


def reply_to(message: str) -> tuple[str, list[str], dict | None]:
    query = message.casefold()
    if "где" in query:
        if "выписк" in query:
            return "Откройте «Выписка» и выберите нужный счёт и период.", ["Раздел банковской выписки."], None
        if re.search(r"плат[её]ж|поручени|документ", query):
            return "Откройте «Расчёты». Там можно найти поручение по статусу или создать новое.", ["Раздел платёжных поручений."], None
        if "реквизит" in query:
            return "На главной откройте «Реквизиты» рядом с расчётным счётом.", ["Главная, реквизиты и остаток счёта."], None
        place = knowledge_where(query)
        if place:
            title, _ = place
            return (f"Раздел «{title}» — в боковом меню слева.",
                    [f"База знаний: раздел «{title}»."], None)
    if re.search(r"до конца месяца|прогноз (?:остатка|баланса)|хватит.*предстоящ", query):
        reply, steps = forecast_reply()
        return reply, steps, None
    history = HISTORY_PATTERN.fullmatch(message)
    if history:
        return _history_request(*history.groups())
    if re.match(PAYMENT_COMMAND + r"\b", query):
        return _draft_from_message(message)
    if re.match(r"(подтверди|спиши|отмени)\w*\b", query):
        return "Откройте платёжное поручение и выберите нужное действие.", [], None
    knowledge = knowledge_answer(query)
    if knowledge:
        reply, knowledge_steps = knowledge
        return reply, knowledge_steps, None
    if any(word in query for word in STATEMENT_WORDS) and not re.search(
        r"(?<!\w)(?:byn|eur|rub|usd)(?!\w)|евро|доллар|рубл", query
    ):
        bank = get_bank_state()
        return (
            _statement_reply(bank),
            ["Прочитана демовыписка (GET /api/bank): все операции с датой, суммой и назначением."],
            None,
        )
    data = read_account_data(query)
    if data:
        reply, steps = data
        return reply, steps, None
    asks_balance = any(word in query for word in ("баланс", "остаток", "денег на"))
    categories = _expense_categories(message)
    asks_expenses = bool(categories) or any(word in query for word in EXPENSE_WORDS)
    asks_statement = any(word in query for word in STATEMENT_WORDS)
    model_steps = []
    if not (asks_balance or asks_expenses or asks_statement):
        intent = classify_intent(message)
        if intent and intent != "unknown":
            model_steps.append("По обезличенным признакам модель определила тип запроса.")
        data = read_account_data(query, intent)
        if data:
            reply, steps = data
            return reply, model_steps + steps, None
        if intent == "find_payment":
            reply, steps, _ = _history_request("найди", counterparty_in_message(message))
            return reply, model_steps + steps, None
        if intent == "prepare_payment":
            prefix = NATURAL_DRAFT_PREFIX.match(message)
            if prefix:
                reply, steps, draft = _draft_from_message("Подготовь платёж " + message[prefix.end():])
                return reply, model_steps + steps, draft
            return _draft_from_message(message)
        asks_balance = intent in ("balance", "balance_and_rent")
        if intent in ("rent_expenses", "balance_and_rent"):
            categories = ["Аренда"]
            asks_expenses = True
        if intent == "expenses":
            asks_expenses = True
        if intent == "statement":
            asks_statement = True

    replies = []
    steps = model_steps
    bank = get_bank_state()
    if asks_balance:
        replies.append(f"На расчётном счёте доступно {format_amount(bank['account']['balance_minor'])}.")
        steps.append("Получен доступный остаток расчётного счёта из демобанка (GET /api/bank).")
    if asks_expenses:
        if categories:
            replies.extend(_expense_reply(bank, categories))
            steps.append(
                "Просмотрена демовыписка (GET /api/bank) и просуммированы списания "
                "по назначению платежа."
            )
        else:
            replies.append(_expense_breakdown(bank))
            steps.append(
                "Просмотрена демовыписка (GET /api/bank) и просуммированы все списания "
                "по категориям расходов."
            )
    if asks_statement:
        replies.append(_statement_reply(bank))
        steps.append(
            "Прочитана демовыписка (GET /api/bank): все операции с датой, суммой и назначением."
        )
    if not replies:
        return ("Не понял запрос. Уточните, что нужно: остаток, выписка или платёж.", [], None)
    return "\n".join(replies), steps, None
