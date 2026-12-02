"""Локальные сценарии чата на вымышленных данных."""

import json
import re
from dataclasses import dataclass
from datetime import date
from contextvars import ContextVar

from audit import record
from assistant_data import (
    AMOUNT_NUMBER,
    OPERATION_QUESTION,
    STATUS_NAMES,
    ListedBankItem,
    OperationFilters,
    compare_statement_periods,
    format_percentage,
    format_cashflow_scenario,
    forecast_scenario_arguments,
    forecast_scenario_reply,
    forecast_reply,
    query_amount,
    read_account_data,
    statement_period,
    statement_summary,
    top_statement_expenses,
)
from bank_mock import (
    EXPENSE_CATEGORIES,
    EXPENSE_RULES,
    PaymentError,
    DEMO_RATES,
    analyze_cashflow_forecast,
    counterparty_in_message,
    create_payment_draft,
    get_monthly_forecast_data,
    expense_kind,
    find_counterparty,
    find_latest_outgoing,
    format_amount,
    get_balance,
    get_bank_state,
    get_payments,
    get_forecast,
    get_transactions,
    prepare_pending_action,
)
from knowledge_base import answer as knowledge_answer, where as knowledge_where
from openrouter_intent import (
    choose_bank_tool,
    complete_agent,
    model_configured,
    MODEL_STATUS,
    validate_agent_arguments,
)

LAST_TOOL_CALL: ContextVar[dict | None] = ContextVar("last_tool_call", default=None)
LAST_PENDING_ACTION: ContextVar[dict | None] = ContextVar("last_pending_action", default=None)
LAST_TOOL_CALLS: ContextVar[tuple[dict, ...]] = ContextVar("last_tool_calls", default=())
TOOL_DATA_SOURCES = {
    "statement": "bank_mock.get_transactions",
    "balance": "bank_mock.get_balance",
    "forecast": "bank_mock.get_forecast",
    "scenario_forecast": "bank_mock.analyze_cashflow_forecast",
    "prepare_payment": "bank_mock.create_payment_draft",
    "payment_status": "bank_mock.get_payments",
    "counterparties": "bank_mock.find_counterparty",
    "currency_rates": "bank_mock.DEMO_RATES",
    "clarify": "local clarification router",
}


def clear_tool_call() -> None:
    LAST_TOOL_CALL.set(None)
    LAST_PENDING_ACTION.set(None)
    LAST_TOOL_CALLS.set(())


def last_tool_call() -> dict | None:
    call = LAST_TOOL_CALL.get()
    return call.copy() if call else None


def last_pending_action() -> dict | None:
    action = LAST_PENDING_ACTION.get()
    return action.copy() if action else None


def last_tool_calls() -> list[dict]:
    return [call.copy() for call in LAST_TOOL_CALLS.get()]


def _record_tool_call(tool: str, arguments: dict, status: str, error_type: str | None = None) -> None:
    safe_arguments = {key: value for key, value in arguments.items() if not key.startswith("_")}
    call = {
        "name": tool,
        "arguments": safe_arguments,
        "source": TOOL_DATA_SOURCES.get(tool, "bank_mock session state"),
        "status": status,
    }
    if error_type:
        call["error_type"] = error_type
    LAST_TOOL_CALL.set(call)
    LAST_TOOL_CALLS.set((*LAST_TOOL_CALLS.get(), call))
    record("agent.tool_call", tool=tool, arguments=safe_arguments, source=call["source"],
           status=status, error_type=error_type or "")


UNIVERSAL_TOOL_SOURCES = {
    "get_accounts_and_rates": "bank_mock.get_bank_state",
    "get_operations_analytics": "bank_mock.get_transactions",
    "get_forecast": "bank_mock.get_forecast",
    "get_payroll_info": "bank_mock.get_bank_state.payroll",
    "get_products_and_partners": "bank_mock.get_bank_state",
    "propose_payment": "bank_mock.prepare_pending_action",
    "propose_transfer": "bank_mock.prepare_pending_action",
    "propose_payroll_change": "bank_mock.prepare_pending_action",
    "propose_card_action": "bank_mock.prepare_pending_action",
    "propose_credit_or_deposit": "bank_mock.prepare_pending_action",
    "propose_directory_or_certificate": "bank_mock.prepare_pending_action",
}


def _agent_bank_summary(bank: dict) -> dict:
    return {
        "accounts": [
            {"id": item["reference"], "label": item["label"], "currency": item["currency"]}
            for item in bank["accounts"]
        ],
        "organization": bank["organization"],
        "employees": [
            {"id": item["id"], "name": item["name"]}
            for item in bank["payroll"]["employees"]
        ],
        "cards": [
            {"id": item["id"], "number": item["number"], "holder": item["holder"],
             "status": item["status"]}
            for item in bank["cards"]
        ],
        "credits": [
            {"id": item["id"], "product": item["product"], "status": item["status"]}
            for item in bank["credits"]
        ],
        "counterparties": [
            {"name": item["name"], "unp": item["unp"], "account_reference": item["reference"]}
            for item in bank["counterparties"]
        ],
    }


def _period_argument(arguments: dict, first: str = "period_from", last: str = "period_to") -> str | None:
    start, end = arguments.get(first), arguments.get(last)
    if start and end and start > end:
        raise PaymentError(422, "Дата начала периода позже даты окончания.")
    if start and end:
        return f"{start} {end}"
    if start:
        return f"{start} 2099-12-31"
    if end:
        return f"2000-01-01 {end}"
    return None


def _execute_agent_read(tool: str, arguments: dict) -> dict:
    bank = get_bank_state()
    if tool == "get_accounts_and_rates":
        return {
            "accounts": get_balance()["accounts"],
            "organization": bank["organization"],
            "currency_rates": bank["currency_rates"],
        }
    if tool == "get_operations_analytics":
        mode = arguments.get("mode", "list")
        record_type = arguments.get("record_type", "operations")
        currency = arguments.get("account_currency")
        direction = arguments.get("direction", "all")
        counterparty = arguments.get("counterparty")
        category = arguments.get("category")
        period = _period_argument(arguments)
        if record_type == "payments":
            statuses = {arguments["status"]} if arguments.get("status") else None
            return get_payments(
                statuses=statuses,
                period=period,
                counterparty=counterparty,
                limit=100,
            )
        if mode == "compare":
            first = period
            second = _period_argument(arguments, "compare_period_from", "compare_period_to")
            if not first or not second:
                raise PaymentError(422, "Для сравнения укажите даты обоих периодов.")
            from bank_mock import compare_transactions
            return compare_transactions(first, second, currency=currency)
        group_by = arguments.get("top_by") if mode == "top" else None
        return get_transactions(
            period=period,
            category=category,
            counterparty=counterparty,
            tx_type=None if direction == "all" else direction,
            currency=currency,
            limit=100,
            group_by=group_by,
        )
    if tool == "get_forecast":
        monthly = get_monthly_forecast_data()
        start = date.fromisoformat(monthly["from"])
        end = date.fromisoformat(monthly["to"])
        days = arguments.get("days", (end - start).days + 1)
        expenses = arguments.get("hypothetical_expenses", [])
        if expenses:
            return analyze_cashflow_forecast(expenses, days)
        return get_forecast(days)
    if tool == "get_payroll_info":
        payroll = bank["payroll"]
        employee = arguments.get("employee")
        if employee:
            term = employee.casefold()
            payroll = {
                **payroll,
                "employees": [item for item in payroll["employees"]
                              if term == item["id"].casefold() or term in item["name"].casefold()],
            }
        return payroll
    if tool == "get_products_and_partners":
        section = arguments.get("section", "all")
        values = {
            "cards": bank["cards"],
            "credits": bank["credits"],
            "deposits": bank["deposits"],
            "partners": bank["counterparties"],
            "programs": {"credit_offers": bank["credit_offers"], "deposit_offers": bank["deposit_offers"]},
        }
        return values if section == "all" else {section: values.get(section, [])}
    raise PaymentError(422, "Неизвестный инструмент чтения.")


def _agent_final(message: dict) -> tuple[str, list[str]]:
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        return "Не удалось сформировать ответ. Уточните запрос.", []
    if re.search(r"<tool_call\b|</tool_call\s*>", content, re.IGNORECASE):
        return "Не удалось безопасно обработать служебный вызов. Уточните, какие данные показать.", []
    try:
        result = json.loads(content)
    except (TypeError, ValueError):
        return "Не удалось сформировать проверенный ответ. Уточните запрос.", []
    if not isinstance(result, dict) or not isinstance(result.get("reply"), str):
        return "Не удалось сформировать проверенный ответ. Уточните запрос.", []
    steps = result.get("steps", [])
    if not isinstance(steps, list) or not all(isinstance(step, str) for step in steps):
        steps = []
    return result["reply"].strip(), steps


def _text_tool_calls(content: object, step_number: int) -> list[dict] | None:
    if not isinstance(content, str):
        return None
    match = re.fullmatch(r"\s*<tool_call>\s*(\{.*\})\s*</tool_call>\s*", content, re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    try:
        call = json.loads(match.group(1))
    except (TypeError, ValueError):
        return None
    name = call.get("name") if isinstance(call, dict) else None
    arguments = call.get("arguments", {}) if isinstance(call, dict) else {}
    if name == "get_counterparty_details":
        name, arguments = "get_products_and_partners", {"section": "partners"}
    if not isinstance(name, str) or not validate_agent_arguments(name, arguments):
        return None
    return [{
        "id": f"text-tool-{step_number}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }]


def _universal_agent_turn(
    message: str,
    history: tuple[dict, ...] | list[dict],
    session_state: dict,
) -> tuple[str, list[str], dict | None] | None:
    if not model_configured() or MODEL_STATUS.get() == "unavailable":
        return None
    bank = get_bank_state()
    context_text = {
        "current_bank_state": _agent_bank_summary(bank),
        "pending_action": session_state.get("pending_action"),
    }
    messages = [
        {"role": "system", "content": "Актуальный контекст кабинета: " + json.dumps(context_text, ensure_ascii=False)},
        *[
            {"role": item["role"], "content": item["content"]}
            for item in history[-10:]
            if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str)
        ],
        {"role": "user", "content": message},
    ]
    tool_steps: list[str] = []
    pending_action = None
    clarification = None

    for step_number in range(3):
        response = complete_agent(messages)
        if response is None:
            if pending_action:
                reply = f"Подготовлено действие «{pending_action['title']}». Проверьте параметры и подтвердите его в карточке."
                return reply, tool_steps, pending_action
            return None
        calls = response.get("tool_calls")
        if not calls:
            calls = _text_tool_calls(response.get("content"), step_number)
            if not calls:
                reply, model_steps = _agent_final(response)
                if reply.startswith("Не удалось сформировать проверенный ответ."):
                    reply = (
                        f"Подготовил действие «{pending_action['title']}». Проверьте параметры в карточке."
                        if pending_action else
                        "Не удалось надёжно сформировать ответ. Повторите запрос короче или уточните период, счёт либо контрагента."
                    )
                return reply, [*tool_steps, *model_steps], pending_action
        if not isinstance(calls, list) or len(calls) > 4:
            return "Запрос получился неоднозначным. Уточните, какое действие нужно выполнить.", tool_steps, None
        messages.append({
            "role": "assistant",
            "content": response.get("content"),
            "tool_calls": calls,
        })
        for call in calls:
            function = call.get("function", {})
            name = function.get("name")
            try:
                arguments = json.loads(function.get("arguments", "{}"))
            except (TypeError, ValueError):
                arguments = None
            if not validate_agent_arguments(name, arguments):
                result = {"error": "Параметры инструмента не прошли проверку. Уточни недостающие данные."}
                _record_tool_call(str(name), {}, "invalid", "InvalidToolArguments")
            elif name == "clarify":
                result = {"question": arguments["question"]}
                clarification = arguments["question"]
                tool_steps.append("Запрошено уточнение; банковские данные не изменялись.")
                _record_tool_call(name, arguments, "completed")
            elif name in ("get_accounts_and_rates", "get_operations_analytics", "get_forecast",
                          "get_payroll_info", "get_products_and_partners"):
                _record_tool_call(name, arguments, "started")
                try:
                    result = _execute_agent_read(name, arguments)
                except PaymentError as error:
                    if error.status_code >= 500:
                        raise
                    result = {"error": str(error)}
                    _record_tool_call(name, arguments, "error", type(error).__name__)
                else:
                    _record_tool_call(name, arguments, "completed")
                    tool_steps.append(f"Проверены данные через {name}.")
            else:
                if pending_action:
                    result = {"error": "За один ход можно подготовить только одно действие."}
                else:
                    _record_tool_call(name, arguments, "started")
                    try:
                        pending_action = prepare_pending_action(name, arguments)
                    except PaymentError as error:
                        if error.status_code >= 500:
                            raise
                        result = {"error": str(error)}
                        _record_tool_call(name, arguments, "error", type(error).__name__)
                    else:
                        LAST_PENDING_ACTION.set(pending_action)
                        result = {"pending_action": pending_action}
                        _record_tool_call(name, arguments, "completed")
                        tool_steps.append("Параметры действия и доступность средств проверены; операция ожидает подтверждения.")
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id", ""),
                "name": str(name),
                "content": json.dumps(result, ensure_ascii=False, default=str),
            })
        if pending_action:
            return (
                f"Подготовлен предпросмотр «{pending_action['title']}». Операция не выполнена; "
                "проверьте параметры и подтвердите действие в карточке.",
                tool_steps,
                pending_action,
            )
        if clarification:
            return clarification, tool_steps, None

    response = complete_agent(messages, tool_choice="none")
    if response is not None:
        reply, model_steps = _agent_final(response)
        if reply.startswith("Не удалось сформировать проверенный ответ."):
            reply = (
                f"Подготовил действие «{pending_action['title']}». Проверьте параметры в карточке."
                if pending_action else
                "Не удалось надёжно сформировать ответ. Повторите запрос короче или уточните период, счёт либо контрагента."
            )
        return reply, [*tool_steps, *model_steps], pending_action
    if pending_action:
        return f"Подготовлено действие «{pending_action['title']}». Проверьте параметры и подтвердите его в карточке.", tool_steps, pending_action
    return "Не удалось надёжно сформировать ответ. Повторите запрос короче или уточните период, счёт либо контрагента.", tool_steps, None


def universal_agent_turn(
    message: str,
    history: tuple[dict, ...] | list[dict] = (),
    session_state: dict | None = None,
) -> tuple[str, list[str], dict | None] | None:
    return _universal_agent_turn(message, history, session_state or {})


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
        return (
            "Сумма должна быть положительной. Укажите сумму в BYN больше нуля.",
            [], None, PaymentInput(recipient, purpose=purpose, minimum_remaining=reserve),
        )
    if purpose and len(purpose) > 140:
        return "Сократите назначение платежа до 140 символов.", [], None, PaymentInput(recipient, amount, minimum_remaining=reserve)
    updated = PaymentInput(recipient, amount, purpose, reserve)
    if unsupported:
        return "Платёжные поручения оформляются в BYN. Какую сумму указать?", [], None, updated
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
        counterparty, amount, purpose, [f"Найдены реквизиты {counterparty['name']} в справочнике контрагентов."],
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
            return (
                f"Для платежа на {format_amount(amount)} недостаточно средств на основном счёте BYN. "
                "Проверьте другой счёт или скорректируйте сумму.",
                steps, None,
            )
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
        recipient, amount, row["purpose"], [f"Найдено списание от {row['date']} в выписке."],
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
            return "В выписке нет списаний поставщикам из справочника контрагентов.", [], None
        counterparty = suppliers[operation["name"]]
    else:
        counterparty = find_counterparty(recipient)
        operation = find_latest_outgoing(counterparty) if counterparty else None
    if counterparty is None:
        return "Контрагент не найден. Проверьте название или укажите УНП из справочника.", [], None
    steps = [f"Найдены реквизиты {counterparty['name']} в справочнике контрагентов."]
    if operation is None:
        steps.append("В выписке по этому контрагенту нет списаний.")
        return "Платёж не найден. Укажите другого контрагента или задайте сумму и назначение нового платежа.", steps, None
    amount = -operation["amount_minor"]
    purpose = operation["purpose"]
    shown_date = date.fromisoformat(operation["date"]).strftime("%d.%m.%Y")
    result = f"Последний платёж {counterparty['name']} в выписке от {shown_date} на {format_amount(amount)}. Назначение: «{purpose}»."
    steps.append(f"Найдено последнее списание в выписке от {shown_date}.")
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
        return ("Получатель не найден. Проверьте название или УНП в справочнике контрагентов.",
                ["В справочнике контрагентов нет точного совпадения."], None)

    amount = _parse_minor(match["amount"])
    purpose = re.sub(r"^назначение\s*:\s*", "", match["purpose"], flags=re.IGNORECASE).strip()
    steps = [f"Найдены реквизиты {counterparty['name']} в справочнике контрагентов."]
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


def _function_result(
    message: str,
    tool: str,
    arguments: dict,
    *,
    history: tuple[dict, ...] | list[dict],
    session_state: dict,
) -> tuple[str, list[str], dict | None] | None:
    query = message.casefold()
    if tool == "balance":
        result = get_balance(arguments.get("currency"))
        rendered = "\n".join(
            f"{account['label']}: "
            f"{_format_money_minor(account['balance_minor'], account['currency'])}"
            for account in result["accounts"]
        ) or "Счета с такой валютой не найдены."
        session_state["last_intent"] = "balance"
        return rendered, ["Остатки получены из текущего состояния банковского кабинета."], None

    if tool == "forecast":
        result = get_forecast(arguments.get("days"))
        session_state["last_intent"] = "forecast"
        scheduled = "\n".join(
            f"• {item['date']} — {item['name']}: {_format_money_minor(item['amount_minor'], item['currency'])}"
            for item in result["scheduled"]
        ) or (
            "В списке обязательных платежей на этот период нет совпадений."
            if result["obligations_configured"]
            else "Список обязательных платежей на этот месяц пуст; прогноз неполный."
        )
        reply = (
            f"Прогноз с {result['from']} по {result['to']}.\n"
            f"Текущий остаток: {_format_money_minor(result['account']['balance_minor'], result['account']['currency'])}.\n"
            f"Плановые списания: {_format_money_minor(result['scheduled_total_minor'], result['account']['currency'])}.\n"
            f"Остаток после них: {_format_money_minor(result['projected_balance_minor'], result['account']['currency'])}.\n"
            f"{scheduled}\n"
            "Учтены только внесённые обязательные платежи; поступления и другие операции не прогнозируются."
        )
        steps = ["Прогноз рассчитан по текущему остатку и внесённым обязательным платежам."]
        if not result["obligations_configured"]:
            steps.append("Список обязательных платежей не настроен; расчёт неполный, расходы не выдумывались.")
        return reply, steps, None

    if tool == "scenario_forecast":
        result = analyze_cashflow_forecast(
            arguments.get("hypothetical_expenses", []), arguments.get("days"),
        )
        session_state["last_intent"] = "forecast"
        session_state["last_period"] = f"{result['from']} {result['to']}"
        reply, steps = format_cashflow_scenario(result)
        return reply, steps, None

    if tool != "statement":
        return None

    view = arguments.get("view") or session_state.get("last_view") or "list"
    if view == "compare":
        reply, steps = compare_statement_periods(message)
        return reply, steps, None
    if view == "top":
        reply, steps = top_statement_expenses(message)
        return reply, steps, None

    try:
        parsed_period = statement_period(message)
    except ValueError as error:
        return str(error), [], None
    period = (
        " ".join(day.isoformat() for day in parsed_period)
        if parsed_period else arguments.get("period")
    )
    if not period:
        previous_period = session_state.get("last_period")
        if previous_period:
            period = previous_period

    category = arguments.get("category")
    if category not in EXPENSE_CATEGORIES:
        category = next(iter(_expense_categories(message)), None)
    if not category:
        category = session_state.get("last_category")

    counterparty = counterparty_in_message(message)
    if not counterparty and arguments.get("counterparty_present"):
        counterparty = session_state.get("last_counterparty")
    if not counterparty and session_state.get("last_intent") == "transactions":
        counterparty = session_state.get("last_counterparty")
    if counterparty:
        known = find_counterparty(counterparty)
        if known:
            counterparty = known["name"]

    tx_type = arguments.get("tx_type")
    asks_outgoing = bool(re.search(
        r"\b(?:расход\w*|трат\w*|потрат\w*|списан\w*|ушл\w*|заплатил\w*|оплатил\w*|платил\w*)", query
    ))
    asks_incoming = bool(re.search(
        r"\b(?:поступлен\w*|зачислен\w*|пришл\w*|перечислил\w*\s+(?:мне|нам))", query
    ))
    if asks_outgoing and asks_incoming:
        tx_type = "both"
    elif asks_outgoing:
        tx_type = "outgoing"
    elif asks_incoming:
        tx_type = "incoming"
    elif tx_type not in ("incoming", "outgoing", "both"):
        tx_type = session_state.get("last_tx_type") or "both"

    list_requested = bool(re.search(r"\b(?:список|операции|выписку|транзакции)\b", query))
    summary_requested = bool(re.search(
        r"\b(?:траты|расход\w*|потрат\w*|ушл\w*|списан\w*|итог\w*|сводк\w*|оборот\w*)\b", query
    ))
    if summary_requested and not list_requested:
        view = "totals"
    elif list_requested:
        view = "list"
    explicit_all_accounts = bool(re.search(r"\b(?:все счета|по всем счетам|всех счетах)\b", query))
    main_account = get_bank_state()["account"]["reference"]
    try:
        result = get_transactions(
            period=period,
            category=category,
            counterparty=counterparty,
            tx_type=tx_type,
            currency=arguments.get("currency"),
            limit=100,
            account_reference=None if explicit_all_accounts else main_account,
        )
    except PaymentError as error:
        return error.detail, [], None

    session_state["last_intent"] = "transactions"
    session_state["last_period"] = (
        " ".join((result["period"]["from"], result["period"]["to"]))
        if result["period"] else None
    )
    session_state["last_counterparty"] = counterparty
    session_state["last_category"] = category
    session_state["last_tx_type"] = tx_type
    session_state["last_view"] = view

    if view == "list" and result["count"] == 0:
        rendered = "За выбранный период операций с такими фильтрами нет."
    elif view == "list":
        rows = []
        for index, item in enumerate(result["transactions"], start=1):
            shown_date = date.fromisoformat(item["date"]).strftime("%d.%m.%Y")
            sign = "+" if item["amount_minor"] > 0 else "−"
            rows.append(
                f"{index}. {shown_date} · {item['name']} · {item['purpose']} · {sign}"
                f"{_format_money_minor(abs(item['amount_minor']), item['currency'])}"
            )
            listed_items = arguments.setdefault("_listed_items", [])
            listed_items.append(ListedBankItem(
                "operation", item, item["currency"], item["account_reference"],
            ))
        rendered = "Операции в выписке:\n" + "\n".join(rows)
    else:
        totals = result["totals"]
        rendered = "\n".join(
            f"{code}: Поступления: {_format_money_minor(values['incoming_minor'], code)}; "
            f"Списания: {_format_money_minor(values['outgoing_minor'], code)}; "
            f"чистый поток: {_format_money_minor(values['net_minor'], code)}; операций: {values['count']}."
            for code, values in sorted(totals.items())
        ) or "За выбранный период операций нет."
        if result["period"]:
            first = date.fromisoformat(result["period"]["from"])
            last = date.fromisoformat(result["period"]["to"])
            rendered = f"Сводка с {first:%d.%m.%Y} по {last:%d.%m.%Y}\n\n{rendered}"
    return rendered, [
        f"В Python отфильтровано и рассчитано операций: {result['count']}."
    ], None


def _format_money_minor(amount_minor: int, currency: str) -> str:
    sign = "−" if amount_minor < 0 else ""
    amount = format_amount(abs(amount_minor)).removesuffix(" BYN")
    return f"{sign}{amount} {currency}"


def _expense_rows(
    bank: dict, categories: list[str], period: tuple[date, date] | None = None,
) -> tuple[list[tuple[str, int, int]], int]:
    period_filter = " ".join(day.isoformat() for day in period) if period else None
    result = get_transactions(
        period=period_filter, tx_type="outgoing", account_reference=bank["account"]["reference"],
        group_by="category", limit=500,
    )
    grouped = {item["name"]: item for item in result["groups"].get("BYN", [])}
    rows = []
    for name in categories:
        values = grouped.get(name, {})
        rows.append((name, values.get("amount_minor", 0), values.get("count", 0)))
    total_expenses = result["totals"].get("BYN", {}).get("outgoing_minor", 0)
    return rows, total_expenses


def _expense_reply(
    bank: dict, categories: list[str], period: tuple[date, date] | None = None,
) -> list[str]:
    replies = []
    period_label = (
        f" за период с {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y}"
        if period else ""
    )
    rows, total_expenses = _expense_rows(bank, categories, period)
    for name, total, count in rows:
        if count:
            replies.append(
                f"Расходы «{name}» по выписке{period_label} — {format_amount(total)} "
                f"({format_percentage(total, total_expenses)} от расходов, "
                f"{count} {_operations_word(count)})."
            )
        else:
            replies.append(
                f"В выписке{period_label} нет списаний в категории «{name}» "
                f"(0,0% от расходов)."
            )
    return replies


def _expense_breakdown(bank: dict, period: tuple[date, date] | None = None) -> str:
    period_filter = " ".join(day.isoformat() for day in period) if period else None
    result = get_transactions(
        period=period_filter, tx_type="outgoing", account_reference=bank["account"]["reference"],
        group_by="category", limit=500,
    )
    groups = result["groups"].get("BYN", [])
    total_expenses = result["totals"].get("BYN", {}).get("outgoing_minor", 0)
    rows = [
        (item["name"], item["amount_minor"], item["count"], format_percentage(
            item["amount_minor"], total_expenses,
        ))
        for item in groups
    ]
    period_label = (
        f" за период с {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y}"
        if period else ""
    )
    if not rows:
        return f"В выписке{period_label} нет списаний по категориям расходов."
    parts = [
        f"{name} — {format_amount(total)} ({percentage})"
        for name, total, _, percentage in rows
    ]
    total_percentage = "100,0%" if total_expenses else "0,0%"
    return (
        f"Расходы по выписке{period_label}: {', '.join(parts)}. "
        f"Всего {format_amount(total_expenses)} ({total_percentage})."
    )


def _statement_reply(bank: dict) -> str:
    lines = []
    for item in bank["operations"]:
        shown_date = date.fromisoformat(item["date"]).strftime("%d.%m.%Y")
        sign = "+" if item["amount_minor"] > 0 else "−"
        lines.append(
            f"{shown_date} · {item['name']} · {item['purpose']} · {sign}{format_amount(item['amount_minor'])}"
        )
    return "Операции в выписке:\n" + "\n".join(lines)


CAPABILITIES_QUERY = re.compile(
    r"^(?:какие\s+(?:у тебя\s+есть\s+)?(?:функции|возможности)|что\s+ты\s+умеешь)[.?!]?$"
)


def reply_to(
    message: str, tool: str | None = None, listed_items: list[ListedBankItem] | None = None,
    *, tool_args: dict | None = None, operation_state: list[OperationFilters] | None = None,
) -> tuple[str, list[str], dict | None]:
    tool_args = tool_args or {}
    query = message.casefold()
    resolved_clarification = False
    if tool == "clarify" and tool_args.get("focus") == "operation_or_document":
        if re.search(r"статус\w*|на\s+подпис\w*|исполнен\w*|отмен[её]н\w*|черновик\w*", query) and re.search(
            r"плат[её]ж|поручен\w*|документ\w*", query
        ):
            tool = "payment_status"
            resolved_clarification = True
        elif re.search(r"выписк\w*|операци\w*|транзакц\w*", query):
            tool = "statement"
            resolved_clarification = True
    if resolved_clarification:
        data = read_account_data(
            query, tool, listed_items=listed_items, operation_state=operation_state,
            direction_hint=tool_args.get("direction"),
        )
        if data:
            reply, steps = data
            return reply, steps, None
    if CAPABILITIES_QUERY.fullmatch(query):
        return (
            "Я могу показать остатки и выписку, найти операцию, посчитать расходы или сравнить месяцы. "
            "Могу подготовить платёжное поручение для подтверждения по СМС и помочь найти раздел кабинета. "
            "Принимаю текст, голос и фото счёта. Попробуйте «Покажи сводку за ноябрь 2026» "
            "или «Повтори последний платёж Кварталу».",
            [], None,
        )
    if tool == "clarify":
        questions = {
            "period": "За какой период нужны данные?",
            "direction": "Нужны поступления, списания или все операции?",
            "counterparty": "По какому получателю или контрагенту проверить операции? Укажите название или УНП.",
            "amount": "На какую сумму была операция? Если помните дату, укажите её тоже.",
            "purpose": "Какое назначение платежа нужно проверить?",
            "operation_or_document": "Что посмотреть: проведённые операции в выписке или статусы платёжных поручений?",
            "task": (
                "Я помогаю со счетами, выпиской и платёжными поручениями в кабинете СберБизнес Беларусь. "
                "Например: «Какие траты за декабрь?», «Какой остаток на счёте?» или "
                "«Покажи поступления за прошлый месяц»."
            ),
        }
        focus = tool_args.get("focus")
        if focus in questions:
            return questions[focus], ["Для этого запроса нужно уточнить один параметр."], None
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
    if re.search(
        r"что\s+(?:будет|если)|\bесли\b.{0,80}\b(?:оплат|плат|куп|закуп|потрат)"
        r"|\bхватит\b.{0,80}\b(?:денег|средств|до конца)"
        r"|\bмогу ли\b.{0,80}(?:позволить|оплат|куп|закуп)|позволить себе",
        query,
    ):
        reply, steps = forecast_scenario_reply(message)
        return reply, steps, None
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
            ["Прочитана выписка (GET /api/bank): все операции с датой, суммой и назначением."],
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
        steps.append("Получен доступный остаток расчётного счёта (GET /api/bank).")
    if asks_expenses:
        try:
            period = statement_period(query)
        except ValueError as error:
            return str(error), [], None
        if categories:
            replies.extend(_expense_reply(bank, categories, period))
            steps.append(
                "Просмотрена выписка и просуммированы списания по назначению платежа"
                + (f" с {period[0]} по {period[1]} включительно." if period else ".")
            )
        else:
            replies.append(_expense_breakdown(bank, period))
            steps.append(
                "Просмотрена выписка и просуммированы списания по категориям"
                + (f" с {period[0]} по {period[1]} включительно." if period else ".")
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
            "task": (
                "Я помогаю со счетами, выпиской и платёжными поручениями в кабинете СберБизнес Беларусь. "
                "Например: «Какие траты за декабрь?», «Какой остаток на счёте?» или "
                "«Покажи поступления за прошлый месяц»."
            ),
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
    history: tuple[dict, ...] | list[dict] = (),
    session_state: dict | None = None,
) -> tuple[str, list[str], dict | None, PaymentInput | None]:
    clear_tool_call()
    listed_items = listed_items if listed_items is not None else []
    session_state = session_state or {}
    universal = _universal_agent_turn(message, history, session_state)
    if universal is not None:
        reply, steps, pending_action = universal
        if pending_action:
            LAST_PENDING_ACTION.set(pending_action)
        return reply, steps, None, None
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
    tool = None if MODEL_STATUS.get() == "unavailable" else choose_bank_tool(
        message, context_tool, arguments=arguments, history=history, session_state=session_state,
    )
    scenario_query = bool(re.search(
        r"что\s+(?:будет|если)|\bесли\b.{0,80}\b(?:оплат|плат|куп|закуп|потрат)"
        r"|\bхватит\b.{0,80}\b(?:денег|средств|до конца)"
        r"|\bмогу ли\b.{0,80}(?:позволить|оплат|куп|закуп)|позволить себе",
        query,
    ))
    if scenario_query:
        parsed = forecast_scenario_arguments(message)
        tool = "scenario_forecast"
        arguments.setdefault("days", parsed["days"])
        if parsed["hypothetical_expenses"]:
            arguments["hypothetical_expenses"] = parsed["hypothetical_expenses"]
        else:
            arguments.setdefault("hypothetical_expenses", [])
    try:
        has_followup_period = statement_period(message) is not None
    except ValueError:
        has_followup_period = True
    continuing_transactions = session_state.get("last_intent") == "transactions" and (
        has_followup_period
        or re.fullmatch(r"(?:а\s+)?по\s+этому\s+контрагенту[?.!]*", query)
    )
    if continuing_transactions:
        tool = "statement"
        arguments.setdefault("view", session_state.get("last_view", "totals"))
        arguments.setdefault("tx_type", session_state.get("last_tx_type", "both"))
    elif tool in (None, "clarify") and (
        any(word in query for word in EXPENSE_WORDS)
        or any(word in query for word in STATEMENT_WORDS)
    ):
        tool = "statement"
        is_expense_question = any(word in query for word in EXPENSE_WORDS)
        arguments.update({
            "view": "totals" if is_expense_question else "list",
            "tx_type": "outgoing" if is_expense_question else "both",
        })
    if tool in ("statement", "balance", "forecast", "scenario_forecast"):
        _record_tool_call(tool, arguments, "started")
        try:
            function_result = _function_result(
                message, tool, arguments, history=history, session_state=session_state,
            )
        except Exception as error:
            _record_tool_call(tool, arguments, "error", type(error).__name__)
            raise
        _record_tool_call(tool, arguments, "completed")
        if function_result is not None:
            reply, steps, payment = function_result
            listed_items.extend(arguments.get("_listed_items", ()))
            if tool != "clarify":
                steps = ["OpenRouter вызвал банковскую функцию, расчёты выполнены локально в Python.", *steps]
            return reply, steps, payment, None
    if tool == "prepare_payment":
        _record_tool_call(tool, arguments, "started")
        if re.search(r"\bне\s+(?:надо|нужно|хочу|создавай|делай|переводи|готовь)", query):
            _record_tool_call(tool, arguments, "completed")
            return "Понял. Поручение не подготовлено.", [], None, None
        _record_tool_call(tool, arguments, "completed")
        return "Кому заплатить? Напишите название компании или УНП.", [], None, PaymentInput()
    if tool:
        _record_tool_call(tool, arguments, "started")
    try:
        reply, steps, payment = reply_to(
            message, tool, listed_items, tool_args=arguments, operation_state=operation_state,
        )
    except Exception as error:
        if tool:
            _record_tool_call(tool, arguments, "error", type(error).__name__)
        raise
    if tool:
        _record_tool_call(tool, arguments, "completed")
    if tool and tool != "clarify":
        steps = ["OpenRouter выбрал инструмент по обезличенному вопросу.", *steps]
    return reply, steps, payment, None
