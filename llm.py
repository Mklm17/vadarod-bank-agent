"""Локальные сценарии чата на вымышленных данных."""

import re
from dataclasses import dataclass
from datetime import date

from assistant_data import (
    AMOUNT_NUMBER,
    OPERATION_QUESTION,
    STATUS_NAMES,
    ListedBankItem,
    OperationFilters,
    compare_statement_periods,
    forecast_reply,
    query_amount,
    read_account_data,
    statement_summary,
    top_statement_expenses,
)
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
from knowledge_base import answer as knowledge_answer, where as knowledge_where
from openrouter_intent import choose_bank_tool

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
    r"(?:пожалуйста,?\s+)?(?:(?:мне (?:нужно|надо)|можешь|можете|хочу)\s+)?"
    r"(?:состав(?:ь|ить)|сформируй(?:те)?|сформировать|оформ(?:и|ить)|сдела(?:й|ть))\s+"
    r"(?:плат[её]жное поручение|плат[её]ж|перевод)\b(?:\s+(?:для\s+)?|(?=[.?!]?$))",
    re.IGNORECASE,
)
PAYMENT_START = re.compile(
    r"(?:пожалуйста,?\s+)?(?:(?:мне (?:нужно|надо)|хочу|можешь|можете)\s+)?"
    r"(?:" + PAYMENT_COMMAND + r"|перечисли(?:те|ть)?|перевести|оплатить)\b\s*",
    re.IGNORECASE,
)
PAYMENT_PART_AMOUNT = re.compile(
    r"(?<![\w,.+−-])(?P<amount>[+−-]?(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2}|[0-9]{1,9})(?:[,.][0-9]{1,2})?)"
    r"(?:\s*(?P<currency>byn|белорусских рублей|руб(?:\.|лей|ля)?|eur|usd|rub|евро|доллар\w*|российских рублей))?$",
    re.IGNORECASE,
)
PAYMENT_PURPOSE = re.compile(r"(?:^|\s)(?=за\s+|назначение\s*:)", re.IGNORECASE)
PAYMENT_BYN = re.compile(r"byn|белорусских рублей|руб(?:\.|лей|ля)?", re.IGNORECASE)
BARE_PURPOSE = re.compile(r"(?:оплата|предоплата|аванс|по\s+(?:сч[её]ту|договору|документу))\s+\S", re.IGNORECASE)
ORDINAL_STEMS = (
    "перв", "втор", "трет", "четверт", "пят", "шест", "седьм", "восьм", "девят", "десят",
    "одиннадцат", "двенадцат", "тринадцат", "четырнадцат", "пятнадцат", "шестнадцат",
    "семнадцат", "восемнадцат", "девятнадцат", "двадцат",
)
LIST_ACTION = re.compile(r"^(?:пожалуйста,?\s+)?(?:проведи|оплати|подтверди|повтори|покажи|проверь|что с|расскажи про)\b")
ORDINAL = re.compile(r"\b(" + "|".join(ORDINAL_STEMS) + r")(?:ый|ой|ий|ая|ую|ю|ому|ему|им|ым|ого|его|ей|ью|ом|ем)\b")
LIST_NUMBER = re.compile(r"(?:\b(?:пункт\w*|строк\w*)\s*(?:№\s*)?(\d{1,2})\b|\b(\d{1,2})\s*(?:-\w{1,3}\b|в списке\b))")


def listed_payment_turn(
    message: str, items: tuple[ListedBankItem, ...],
) -> tuple[str, list[str], dict | None] | None:
    query = message.casefold().replace("ё", "е")
    action = LIST_ACTION.match(query)
    if not action:
        return None
    written = ORDINAL.search(query, action.end())
    numeric = LIST_NUMBER.search(query, action.end())
    if not written and not numeric:
        return None
    if written and not numeric and not re.fullmatch(
        r"\s*(?:(?:в списке|строк\w*|операци\w*|платеж\w*|поручени\w*|пункт\w*)(?:\s+в списке)?)?[.?!]?",
        query[written.end():],
    ):
        return None
    number = ORDINAL_STEMS.index(written[1]) + 1 if written else int(numeric[1] or numeric[2])
    if not items:
        return "Сначала попросите показать список в этом чате, затем укажите номер строки.", [], None
    if not 1 <= number <= len(items):
        return f"В последнем списке {len(items)} строк. Укажите номер из этого списка.", [], None
    selected = items[number - 1]
    original = selected.row
    amount = format_amount(abs(original["amount_minor"])).replace("BYN", selected.currency)
    line = f"Строка {number} · {original['date']} · {original['name']} · {amount} · {original['purpose']}."
    repeat = "повтори" in action[0]
    wants_payment = bool(re.search(r"проведи|оплати|подтверди", action[0]))
    bank = get_bank_state()
    if selected.kind == "payment":
        payment = next((row for row in bank["payments"] if row["id"] == original["id"]), None)
        if not payment:
            return "Поручение больше не найдено. Обновите список в чате.", [], None
        steps = ["По номеру строки найдено поручение и проверен его текущий статус."]
        line += f" Поручение № {payment['id']}, статус: {STATUS_NAMES[payment['status']]}."
        if wants_payment and payment["status"] in ("awaiting", "draft"):
            next_step = ("Нажмите «Подтвердить по СМС»." if payment["status"] == "awaiting"
                         else "Откройте поручение и отправьте его на подпись.")
            return line + "\n\n" + next_step, steps, payment
        if not (repeat and payment["status"] == "completed"):
            return line, steps, None
    else:
        steps = ["По номеру строки найдена проведённая операция в выписке."]
        if original["amount_minor"] > 0:
            return line + "\n\nЭто поступление. Для нового исходящего платежа укажите получателя, сумму и назначение.", steps, None
        if not repeat:
            return line + f"\n\nЭто списание уже проведено. Чтобы подготовить новый платёж с теми же данными, напишите «Повтори строку {number}».", steps, None
        if selected.account_reference != bank["account"]["reference"]:
            return line + "\n\nПовтор из выписки доступен для основного счёта BYN.", steps, None
    recipient = find_counterparty(original["name"])
    if recipient is None:
        return line + "\n\nПолучатель отсутствует в справочнике. Укажите его реквизиты в «Расчётах».", steps, None
    reply, steps, pending = _draft(recipient, abs(original["amount_minor"]), original["purpose"], steps)
    return line + "\n\n" + reply, steps, pending


@dataclass(frozen=True)
class PaymentInput:
    recipient: str | None = None
    amount: int | None = None
    purpose: str | None = None
    minimum_remaining: int = 0


def payment_conversation(
    message: str, previous: PaymentInput | None, *, minimum_remaining: int | None = None,
) -> tuple[str, list[str], dict | None, PaymentInput | None] | None:
    start = PAYMENT_START.match(message) or NATURAL_DRAFT_PREFIX.match(message)
    if start:
        previous = PaymentInput()
        message = message[start.end():]
    elif previous is None:
        return None
    elif re.fullmatch(r"(?:отмена|отмени подготовку(?: платежа)?|не (?:готовь|делай) плат[её]ж)[.?!]?", message, re.IGNORECASE):
        return "Подготовка платежа отменена.", [], None, None
    elif re.match(r"^(?:как|сколько|какие?|какими|покажи|что|когда|где|сравни|посчитай)\b", message, re.IGNORECASE):
        return None

    reserve = previous.minimum_remaining if minimum_remaining is None else minimum_remaining
    details = message.strip().rstrip(".?!")
    purpose_match = PAYMENT_PURPOSE.search(details)
    purpose = previous.purpose
    if purpose_match:
        purpose = re.sub(r"^назначение\s*:\s*", "", details[purpose_match.end():], flags=re.IGNORECASE)
        details = details[:purpose_match.start()].rstrip(" ,")
    elif (not start and previous.recipient and previous.amount is not None and not previous.purpose
          and not message.endswith("?") and BARE_PURPOSE.match(details)):
        purpose, details = details, ""
    amount_match = PAYMENT_PART_AMOUNT.search(details)
    amount = previous.amount
    unsupported = False
    if amount_match:
        currency = amount_match["currency"]
        unsupported = bool(currency and not PAYMENT_BYN.fullmatch(currency))
        amount = None if unsupported else _parse_minor(amount_match["amount"])
        details = details[:amount_match.start()].strip()
    recipient_text = re.sub(
        r"^(?:для\s+|по\s+|получатель\s*:?\s+)?(?:компани[иея]\s+)?|\s+(?:на(?: сумму)?|сумма)$", "", details,
        flags=re.IGNORECASE,
    ).strip(" ,:")
    if recipient_text.casefold() in ("на", "на сумму", "сумма", "сумма:", "денег", "деньги", "средства"):
        recipient_text = ""
    alias = find_counterparty(recipient_text) if recipient_text and (start or not previous.recipient) else None
    if not start and not amount_match and purpose == previous.purpose and not alias:
        return None
    if recipient_text and not alias:
        updated = PaymentInput(None, amount, purpose, reserve)
        return "Получатель не найден. Укажите точное название компании или УНП.", [], None, updated
    recipient = alias["unp"] if alias else previous.recipient
    if amount is not None and amount <= 0:
        amount = None
    if purpose and len(purpose) > 140:
        return "Сократите назначение платежа до 140 символов.", [], None, PaymentInput(recipient, amount, minimum_remaining=reserve)
    updated = PaymentInput(recipient, amount, purpose, reserve)
    if unsupported:
        return "В демобанке поручения создаются в BYN. Какую сумму в BYN указать?", [], None, updated
    if not recipient:
        return "Кому заплатить? Напишите название компании или УНП.", ["Для поручения нужен получатель из справочника."], None, updated
    if amount is None:
        return "Какую сумму в BYN перевести?", ["Получатель определён. Для расчёта и проверки остатка нужна сумма."], None, updated
    if not purpose:
        return ("Что указать в назначении? Например, «за упаковку» или «назначение: оплата счёта № 42».",
                ["Назначение входит в обязательные реквизиты поручения."], None, updated)
    counterparty = alias or find_counterparty(recipient)
    if counterparty is None:
        return "Укажите получателя из справочника или его УНП.", [], None, PaymentInput(None, amount, purpose, reserve)
    reply, steps, payment = _draft(
        counterparty, amount, purpose, [f"Найдены реквизиты {counterparty['name']} в справочнике демобанка."],
        minimum_remaining=reserve,
    )
    return reply, steps, payment, None if payment else updated


def _parse_minor(value: str) -> int:
    sign = -1 if value.startswith(("-", "−")) else 1
    whole, _, fraction = "".join(value.lstrip("+−-").split()).replace(",", ".").partition(".")
    return sign * (int(whole) * 100 + int(fraction.ljust(2, "0")))


def _draft(
    counterparty: dict, amount: int, purpose: str, steps: list[str], *, minimum_remaining: int = 0,
) -> tuple[str, list[str], dict | None]:
    try:
        draft, bank_steps = create_payment_draft(counterparty, amount, purpose, minimum_remaining=minimum_remaining)
    except PaymentError as error:
        if error.status_code == 409:
            steps.append(f"Проверен остаток: {error}")
            if minimum_remaining:
                return f"Поручение не подготовлено. {error} Измените сумму или условие остатка.", steps, None
            return f"Для платежа на {format_amount(amount)} недостаточно средств.", steps, None
        return str(error), steps, None
    return "Проверьте реквизиты и сумму, затем подтвердите или отмените платёж.", steps + bank_steps, draft


RESERVE_PREFIX = re.compile(r"(?:[,.]\s*)?\s+(?:если\b|но\s+оставь\b)", re.IGNORECASE)
RESERVE_AMOUNT = re.compile(
    r"(?:если\s+(?:на сч[её]те\s+)?(?:после (?:платежа|оплаты)\s+)?"
    r"останется\s+(?:хотя бы|не меньше|минимум)|но\s+оставь\s+(?:на сч[её]те\s+)?(?:хотя бы|не меньше|минимум)?)"
    rf"\s*(?P<amount>{AMOUNT_NUMBER})\s*(?:byn|белорусских рублей)[.?!]?\s*$",
    re.IGNORECASE,
)
CONTROL_HISTORY = re.compile(
    r"найди\s+последний\s+плат[её]ж\s+за\s+(?P<purpose>[^.!?]+)[.!?]\s*"
    rf"подготовь\s+новый(?:\s+плат[её]ж)?\s+на\s+(?P<amount>{AMOUNT_NUMBER})\s*byn",
    re.IGNORECASE,
)


def payment_control_turn(
    message: str, previous: PaymentInput | None,
) -> tuple[str, list[str], dict | None, PaymentInput | None] | None:
    condition = RESERVE_PREFIX.search(message)
    if condition is None:
        return None
    command = message[:condition.start()].rstrip(" ,.")
    historical = CONTROL_HISTORY.fullmatch(command)
    if not historical and not (PAYMENT_START.match(command) or NATURAL_DRAFT_PREFIX.match(command)):
        return None
    reserve = RESERVE_AMOUNT.fullmatch(message[condition.start():].lstrip(" ,"))
    if reserve is None:
        return ("Какой минимальный остаток в BYN сохранить после платежа? "
                "Добавьте к запросу «если останется хотя бы 200 BYN».", [], None, previous)
    minimum = _parse_minor(reserve["amount"])
    if not historical:
        return payment_conversation(command, previous, minimum_remaining=minimum)
    search = historical["purpose"].strip().casefold()
    operations = get_bank_state()["operations"]
    category = expense_kind(search)
    row = max((item for item in operations if item["amount_minor"] < 0
               and (search in item["purpose"].casefold() or category is not None and category == expense_kind(item["purpose"]))),
              key=lambda item: item["date"], default=None)
    recipient = find_counterparty(row["name"]) if row else None
    if recipient is None:
        return "Подтверждённое списание с известным получателем не найдено. Уточните назначение или компанию.", [], None, None
    amount = _parse_minor(historical["amount"].strip())
    reply, steps, payment = _draft(
        recipient, amount, row["purpose"], [f"Найдено списание от {row['date']} в демовыписке."],
        minimum_remaining=minimum,
    )
    return reply, steps, payment, None


def _history_request(action: str, recipient: str | None) -> tuple[str, list[str], dict | None]:
    generic = not recipient or GENERIC_RECIPIENT.fullmatch(recipient.strip())
    if generic and action.casefold() == "повтори":
        return "Какому поставщику повторить платёж? Укажите его название или УНП.", [], None
    if generic:
        bank = get_bank_state()
        suppliers = {item["name"]: item for item in bank["counterparties"] if item["category"] == "Поставщики"}
        operation = max((item for item in bank["operations"]
                         if item["amount_minor"] < 0 and item["name"] in suppliers),
                        key=lambda item: item["date"], default=None)
        if operation is None:
            return "В выписке нет списаний поставщикам из демосправочника.", [], None
        counterparty = suppliers[operation["name"]]
    else:
        counterparty = find_counterparty(recipient)
        operation = find_latest_outgoing(counterparty) if counterparty else None
    if counterparty is None:
        return "Контрагент не найден. Проверьте название или укажите УНП из справочника.", [], None
    steps = [f"Найдены реквизиты {counterparty['name']} в справочнике демобанка."]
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
        return ("Получатель не найден. Проверьте название или УНП в справочнике демобанка.",
                ["В справочнике демобанка нет точного совпадения."], None)

    amount = _parse_minor(match["amount"])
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


CAPABILITIES_QUERY = re.compile(
    r"^(?:какие\s+(?:у тебя\s+есть\s+)?(?:функции|возможности)|что\s+ты\s+умеешь)[.?!]?$"
)


def reply_to(
    message: str, tool: str | None = None, listed_items: list[ListedBankItem] | None = None,
    *, tool_args: dict | None = None, operation_state: list[OperationFilters] | None = None,
) -> tuple[str, list[str], dict | None]:
    tool_args = tool_args or {}
    query = message.casefold()
    if CAPABILITIES_QUERY.fullmatch(query):
        return (
            "Я могу показать остатки и выписку, найти операцию, посчитать расходы или сравнить месяцы. "
            "Могу подготовить демоплатёж для подтверждения по СМС и помочь найти раздел кабинета. "
            "Принимаю текст, голос и фото счёта. Попробуйте «Покажи сводку за ноябрь 2026» "
            "или «Повтори последний платёж Кварталу».",
            [], None,
        )
    if "где" in query:
        if "выписк" in query:
            return "Откройте «Выписка» и выберите нужный счёт и период.", ["Раздел банковской выписки."], None
        if re.search(r"плат[её]ж|поручени|документ", query):
            return "Откройте «Расчёты». Там можно найти поручение по статусу или создать новое.", ["Раздел платёжных поручений."], None
        if "реквизит" in query:
            return "На главной откройте «Реквизиты» рядом с расчётным счётом.", ["Главная, реквизиты и остаток счёта."], None
        knowledge = knowledge_answer(query)
        if knowledge:
            reply, knowledge_steps = knowledge
            return reply, knowledge_steps, None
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
    if re.fullmatch(r"(?:(?:покажи|посмотри|найди)(?: мне)?\s+)?(?:мои\s+)?платежи[.?!]?", query):
        return "Что посмотреть: проведённые операции в выписке или статусы платёжных поручений?", [], None
    if tool == "summary":
        reply, steps = statement_summary(query)
        return reply, steps, None
    if tool == "compare_periods":
        reply, steps = compare_statement_periods(query)
        return reply, steps, None
    if tool == "top_expenses":
        reply, steps = top_statement_expenses(query)
        return reply, steps, None
    if tool == "operation_lookup":
        if query_amount(query) is None:
            return "На какую сумму была операция? Если помните дату, укажите её тоже.", [], None
        data = read_account_data(query, "operations", listed_items=listed_items, operation_state=operation_state,
                                 direction_hint=tool_args.get("direction"))
        if data:
            reply, steps = data
            return reply, steps, None
    if tool == "find_payment":
        return _history_request("найди", counterparty_in_message(message))
    knowledge = knowledge_answer(query)
    if knowledge:
        reply, knowledge_steps = knowledge
        return reply, knowledge_steps, None
    if re.fullmatch(r"(?:а\s+)?в\s+(?:евро|долларах|рублях|eur|usd|rub|byn)[?.!]*", query):
        data = read_account_data(query, "accounts")
        if data:
            reply, steps = data
            return reply, steps, None
    data = read_account_data(query, tool, listed_items=listed_items, operation_state=operation_state,
                             direction_hint=tool_args.get("direction"))
    if data:
        reply, steps = data
        return reply, steps, None
    if any(word in query for word in STATEMENT_WORDS) and not re.search(
        r"(?<!\w)(?:byn|eur|rub|usd)(?!\w)|евро|доллар|рубл", query
    ):
        bank = get_bank_state()
        return (
            _statement_reply(bank),
            ["Прочитана демовыписка (GET /api/bank): все операции с датой, суммой и назначением."],
            None,
        )
    asks_balance = any(word in query for word in ("баланс", "остаток", "денег на", "доступн"))
    categories = _expense_categories(message)
    expense_query = bool(categories) or any(word in query for word in EXPENSE_WORDS)
    asks_expenses = expense_query and bool(re.search(
        r"\bсколько\b|\b(?:покажи|посчитай|подсчитай)\s+(?:все\s+)?(?:расходы|затраты)\b|\bрасходы по категор",
        query,
    ))
    if tool in (None, "clarify") and re.search(
        r"движени[ея]\s+(?:денег|средств)|денежн\w*\s+поток|как\s+двигал\w*\s+(?:деньги|средства)",
        query,
    ):
        reply, steps = statement_summary(query)
        return reply, steps, None
    asks_balance = asks_balance or tool in ("balance", "balance_and_rent")
    if tool == "balance_and_rent":
        categories = ["Аренда"]
        asks_expenses = True
    if tool == "expenses" and not asks_expenses:
        return "Ищем конкретное списание или считаем расходы за период? Укажите сумму или период.", [], None

    replies = []
    steps = []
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
    if not replies:
        if expense_query:
            return "Ищем конкретное списание или считаем расходы за период? Укажите сумму или период.", [], None
        focus = tool_args.get("focus")
        questions = {
            "period": "За какой период нужны данные?",
            "direction": "Нужны поступления, списания или все операции?",
            "counterparty": "По какому получателю или контрагенту проверить операции? Укажите название или УНП.",
            "amount": "На какую сумму была операция? Если помните дату, укажите её тоже.",
            "purpose": "Какое назначение платежа нужно проверить?",
            "operation_or_document": "Что посмотреть: проведённые операции в выписке или статусы платёжных поручений?",
        }
        if focus in questions:
            return questions[focus], ["Для этого запроса нужно уточнить один параметр."], None
        if re.search(r"\b(?:покажи|найди|проверь|что)\b.*\b(?:за|в)\s+", query):
            return "Что показать за этот период: список операций или сводку поступлений и списаний?", [], None
        return ("Не понял запрос. Уточните, что именно хотите узнать: счета, операции, "
                "поручения, контрагентов или курсы.", [], None)
    return "\n".join(replies), steps, None


def banking_turn(
    message: str, context_tool: str | None = None, listed_items: list[ListedBankItem] | None = None,
    *, operation_state: list[OperationFilters] | None = None,
) -> tuple[str, list[str], dict | None, PaymentInput | None]:
    query = message.casefold()
    if CAPABILITIES_QUERY.fullmatch(query):
        reply, steps, payment = reply_to(message)
        return reply, steps, payment, None
    categorized_total = "сколько" in query and bool(_expense_categories(query))
    if OPERATION_QUESTION.search(query) or (
        query_amount(query) is not None and re.search(r"выписк|списан|операци|плат[её]ж", query)
    ) or categorized_total or re.search(r"^покажи\s+(?:все\s+)?(?:операции|выписку|поручения на подписи)\b", query):
        reply, steps, payment = reply_to(message, listed_items=listed_items, operation_state=operation_state)
        return reply, steps, payment, None
    arguments: dict = {}
    tool = choose_bank_tool(message, context_tool, arguments=arguments)
    if tool == "prepare_payment":
        if re.search(r"\bне\s+(?:надо|нужно|хочу|создавай|делай|переводи|готовь)", query):
            return "Понял. Поручение не подготовлено.", [], None, None
        return "Кому заплатить? Напишите название компании или УНП.", [], None, PaymentInput()
    reply, steps, payment = reply_to(message, tool, listed_items, tool_args=arguments, operation_state=operation_state)
    if tool and tool != "clarify":
        steps = ["OpenRouter выбрал инструмент по обезличенному вопросу.", *steps]
    return reply, steps, payment, None
