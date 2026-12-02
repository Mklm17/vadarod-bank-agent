"""Выбор банковского инструмента по обезличенному запросу."""

import json
import math
import os
import re
from contextvars import ContextVar
from urllib.error import URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

from assistant_data import MONTHS, OPERATION_QUESTION, query_amount
from bank_mock import COUNTERPARTIES, COUNTERPARTY_FORMS

load_dotenv()


MODEL = "qwen/qwen3-30b-a3b-instruct-2507"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
MODEL_STATUS: ContextVar[str] = ContextVar("model_status", default="not_configured")
TOOL_DESCRIPTIONS = {
    "balance": "Посмотреть доступный остаток.",
    "balance_and_rent": "Показать остаток и расходы на аренду.",
    "expenses": "Посчитать расходы или показать их разбивку по категориям.",
    "statement": "Показать список операций за период, по контрагенту или виду операции.",
    "find_payment": "Найти самый последний платёж указанному контрагенту.",
    "prepare_payment": "Начать подготовку поручения и уточнить недостающие поля. Инструмент не проводит платёж.",
    "accounts": "Показать счета и их реквизиты.",
    "payment_status": "Проверить состояние существующего поручения: подтверждено ли, проведено ли, ждёт ли подписи.",
    "counterparties": "Посмотреть справочник или реквизиты контрагента.",
    "currency_rates": "Посмотреть курсы валют.",
    "summary": "Посчитать поступления, списания и чистый поток за период.",
    "compare_periods": "Сопоставить поступления и расходы двух периодов.",
    "top_expenses": "Найти категории или контрагентов, по которым было больше всего расходов за период.",
    "operation_lookup": "Найти конкретное списание или поступление по точной сумме и узнать его назначение или участника.",
    "clarify": "Запросить уточнение, если намерение неясно или относится к другой теме.",
}
CLARIFICATION_FIELDS = ("period", "direction", "counterparty", "amount", "purpose", "operation_or_document", "task")
DIRECTIONS = ("incoming", "outgoing", "both")
TOOL_FIELDS = {
    "clarify": {"focus": CLARIFICATION_FIELDS},
    "statement": {"direction": DIRECTIONS},
    "operation_lookup": {"direction": DIRECTIONS},
}
LEGACY_TOOLS = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {
            key: {"type": "string", "enum": values}
            for key, values in TOOL_FIELDS.get(name, {}).items()
        }, "additionalProperties": False},
    }}
    for name, description in TOOL_DESCRIPTIONS.items()
]
FUNCTION_TOOLS = [
    {"type": "function", "function": {
        "name": "get_transactions",
        "description": "Получить операции, отфильтровать их и посчитать точные суммы. Все данные возвращает банковский инструмент.",
        "parameters": {"type": "object", "properties": {
            "view": {"type": "string", "enum": ["list", "totals", "compare", "top", "lookup"]},
            "period": {"type": "string", "description": "Период запроса, если указан."},
            "category": {"type": "string", "description": "Категория расхода, если указана."},
            "tx_type": {"type": "string", "enum": ["incoming", "outgoing", "both"]},
            "currency": {"type": "string", "enum": ["BYN", "RUB", "EUR", "USD"]},
            "counterparty_present": {"type": "boolean"},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "get_balance",
        "description": "Получить текущие остатки по счетам.",
        "parameters": {"type": "object", "properties": {
            "currency": {"type": "string", "enum": ["BYN", "RUB", "EUR", "USD"]},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "get_forecast",
        "description": "Рассчитать известные регулярные списания и прогноз остатка.",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "minimum": 1, "maximum": 366},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "analyze_cashflow_forecast",
        "description": "Смоделировать остаток с известными обязательными списаниями и заданными пользователем гипотетическими расходами. Расчёты выполняются в Python.",
        "parameters": {"type": "object", "properties": {
            "days": {"type": "integer", "minimum": 1, "maximum": 366},
            "hypothetical_expenses": {"type": "array", "maxItems": 10, "items": {
                "type": "object",
                "properties": {
                    "amount": {"type": "number", "exclusiveMinimum": 0},
                    "currency": {"type": "string", "enum": ["BYN", "RUB", "EUR", "USD"]},
                    "description": {"type": "string"},
                    "days_from_now": {"type": "integer", "minimum": 0, "maximum": 366},
                },
                "required": ["amount", "description", "days_from_now"],
                "additionalProperties": False,
            }},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "create_payment_draft",
        "description": "Подготовить поручение; подтверждение по СМС и списание выполняются отдельно пользователем.",
        "parameters": {"type": "object", "properties": {
            "recipient_present": {"type": "boolean"},
            "amount_present": {"type": "boolean"},
            "purpose_present": {"type": "boolean"},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "execute_payment",
        "description": "Проверить намерение провести существующее поручение. Никогда не обходить подтверждение по СМС.",
        "parameters": {"type": "object", "properties": {
            "payment_id_present": {"type": "boolean"},
        }, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "clarify",
        "description": "Задать короткий уточняющий вопрос, если данных недостаточно или запрос не банковский.",
        "parameters": {"type": "object", "properties": {
            "focus": {"type": "string", "enum": list(CLARIFICATION_FIELDS)},
        }, "additionalProperties": False},
    }},
]
TOOLS = FUNCTION_TOOLS
TOOL_ALIASES = {
    "get_transactions": "statement",
    "get_balance": "balance",
    "get_forecast": "forecast",
    "analyze_cashflow_forecast": "scenario_forecast",
    "create_payment_draft": "prepare_payment",
    "execute_payment": "payment_status",
    "clarify": "clarify",
}

# Только общеупотребительные слова, необходимые для сохранения структуры вопроса.
PUBLIC_WORDS = frozenset("""
    я мы мне нам мой моя мои моим моих у по на за с в из к от о об до для без и или а но не нет
    что чего кто кому кого куда откуда как какой какая какие сколько где когда чем
    хочу нужно надо можно можешь можете покажи посмотри проверь посчитай выясни найди
    объясни скажи подскажи собери сделай подготовь переведи перечисли отправь сравни напиши
    заплатил заплатила потратил потратила списали оплатил оплатила поступило пришло пришли
    ушло двигаются двигались двигалось превысили было были есть всего вместе отдельно
    баланс остаток денег деньги средств средства выручка выручки поступления поступило
    списание списания расход расходы расходов затраты траты по сумме сумма назначение
    платеж платежа платёж платежи банк счета счёта счёту счету выписка выписке выписку
    реквизиты контрагент контрагента получатель получателю получателя поставщик
    статус подписи проведен проведён подтвержден подтверждён подтверждено ли черновик поручение уже
    перевод перевода последний последние период месяца месяц квартал день дату даты
    итоги сводку сводка отчет отчёт обороты оборот оборотов движения движение денежный поток
    больше меньше между разница различались выросли упали
""".split())

# В запрос попадают только эти фиксированные слова. Исходные фрагменты не подставляются.
SIGNALS = {
    "баланс": ("баланс", "остат", "доступн", "налич", "остал"),
    "деньги": ("деньг", "денег", "средств"),
    "счёт": ("счёт", "счет", "расчёт", "расчет"),
    "аренда": ("аренд", "помещен", "офис"),
    "доставка": ("доставк", "перевозк", "курьер", "логистик"),
    "печать": ("печат", "типограф", "полиграф"),
    "упаковка": ("упаковк",),
    "расходы": ("расход", "потрат", "трата", "трат", "ушло", "списал", "платил", "обошл", "затрат"),
    "движение денег": ("движен", "двигал", "поток", "денежн"),
    "итоги": ("сводк", "итог", "отчёт", "отчет", "оборот"),
    "поступления": ("поступ", "зачисл", "пришл"),
    "выписка": ("выписк", "операци", "транзакц", "движен", "истори"),
    "платёж": ("платёж", "платеж", "оплат", "поручен"),
    "последний": ("последн", "недавн", "крайн"),
    "найти": ("найд", "поиск", "искать", "покаж", "посмотр", "подска", "провер"),
    "подготовить": ("подготов", "сформир", "состав", "созда", "оформ", "сдела", "черновик"),
    "перевести": ("перевед", "перевес", "перевод", "отправ"),
    "повторить": ("повтор", "ещё", "еще"),
    "статус": ("статус", "подписи", "отменён", "проведён", "подтвержден", "подтверждён"),
    "контрагент": ("контрагент", "поставщик", "получател"),
    "курс валют": ("курс", "котировк", "валют"),
    "сколько": ("сколько", "какой", "какая", "какие", "насколько", "хват"),
    "нет": ("не", "нет"),
}
SYSTEM_PROMPT = (
    "Ты маршрутизатор Tool Calling помощника бизнес-банка. Всегда вызови ровно одну функцию, "
    "никогда не выдумывай банковские факты и не отвечай обычным текстом. "
    "Понимай синонимы и разговорные слова: траты/расходы/списания, деньги/остаток, "
    "покажи/глянь/посчитай/сколько ушло. Понимай месяцы по-русски, «в этом месяце», "
    "«за прошлый месяц» и даты. "
    "Продолжай незавершённый запрос по переданному состоянию диалога: фразы "
    "«а теперь за ноябрь», «а по этому контрагенту?», «повтори его» наследуют действие "
    "и все не заменённые фильтры. Не подменяй явно названный новый фильтр. "
    "Для данных выписки используй get_transactions: список или итоги — view list/totals; "
    "конкретное списание — lookup; сравнение — compare; крупнейшие расходы — top. "
    "Остаток — get_balance, регулярный календарь — get_forecast. Вопрос «хватит ли денег» "
    "или сценарий «что если» направляй в analyze_cashflow_forecast; передавай валюту, описание "
    "и срок гипотетических расходов; суммы передавай в привычных денежных единицах (1500 BYN), "
    "не пересчитывай в копейки и не выполняй расчёты. "
    "Новый платёж — create_payment_draft. Эта функция не проводит списание: для него всегда "
    "нужно отдельное подтверждение пользователем по СМС. execute_payment лишь маршрутизирует "
    "запрос и не может обходить подтверждение. "
    "Если фраза неполна и состояние не даёт безопасно восстановить намерение, вызови clarify. "
    "На «переведи денег» не угадывай получателя или сумму. При пустом поиске также уточни критерий. "
    "На запрос вне банковской темы вызови clarify с task. Имена, суммы и реквизиты могут быть "
    "скрыты как приватные маркеры; не пытайся их восстановить."
)

def _intent_prompt(
    message: str,
    context: str | None = None,
    *,
    history: tuple[dict, ...] | list[dict] = (),
    session_state: dict | None = None,
) -> str:
    query = message.casefold()
    sanitized = re.sub(r"(?:«[^»]*»|\"[^\"\n]*\")", " […] ", query)
    sanitized = re.sub(r"\bназначение\s*:.*", "назначение […]", sanitized, flags=re.DOTALL)
    sanitized = re.sub(r"\b(?:ооо|оао|зао|ип)\s+[^\s,;!?]+", " [контрагент] ", sanitized)
    labels: list[str] = []
    for word in re.findall(r"[^\W_]+(?:[-@./][^\W_]+)*|[^\s]", sanitized):
        if word in COUNTERPARTIES or word in COUNTERPARTY_FORMS:
            label = "[контрагент]"
        elif word in PUBLIC_WORDS or word in ("?", "!", ",", ":"):
            label = word
        else:
            label = next(
                (key for key, prefixes in SIGNALS.items()
                 if re.fullmatch(r"[а-яё]+", word) and word.startswith(prefixes)),
                "[…]",
            )
        if not labels or labels[-1] != label:
            labels.append(label)
    if query_amount(query) is not None:
        labels.insert(0, "указана точная сумма")
    if re.search(r"(?:№|номер)\s*\d", query):
        labels.insert(0, "указан номер документа")
    if OPERATION_QUESTION.search(query):
        labels.insert(0, "вопрос о назначении или стороне операции")
    if re.search(r"\b(?:" + "|".join(MONTHS) + r")[а-яё]*\b|\d{4}-\d{2}-\d{2}|\bмесяц\b", query):
        labels.insert(0, "указан период")
    if context in TOOL_DESCRIPTIONS:
        labels.insert(0, "Текущий сценарий: " + context + ". Новый вопрос:")
    if not any(label not in ("[…]", "нет") for label in labels):
        return ""
    state = session_state or {}
    summary = {
        "last_intent": state.get("last_intent"),
        "last_period": state.get("last_period"),
        "last_counterparty": "known locally" if state.get("last_counterparty") else None,
        "last_category": state.get("last_category"),
        "last_draft_id": "present" if state.get("last_draft_id") else None,
        "last_tx_type": state.get("last_tx_type"),
    }
    recent = []
    for item in history[-12:]:
        role = item.get("role")
        content = item.get("content", "")
        if role in ("user", "assistant") and isinstance(content, str):
            recent.append(f"{role}: {_intent_prompt(content) or '[bank response]'}")
    context_block = f"\nConversation state: {json.dumps(summary, ensure_ascii=True)}"
    if recent:
        context_block += "\nRecent sanitized turns:\n" + "\n".join(recent)
    return " ".join(labels[:48]) + context_block


def choose_bank_tool(
    message: str,
    context: str | None = None,
    *,
    arguments: dict | None = None,
    history: tuple[dict, ...] | list[dict] = (),
    session_state: dict | None = None,
) -> str | None:
    prompt = _intent_prompt(message, context, history=history, session_state=session_state)
    if not prompt:
        return None
    result = _completion(SYSTEM_PROMPT, prompt, {
        "tools": TOOLS, "tool_choice": "required",
    }, 256, 0)
    try:
        calls = result["tool_calls"]
        if len(calls) != 1 or calls[0]["type"] != "function":
            raise ValueError
        function = calls[0]["function"]
        name = function["name"]
        supplied = json.loads(function["arguments"])
        allowed = TOOL_FIELDS.get(name, {})
        if name in TOOL_ALIASES:
            allowed = {
                "get_transactions": {"view", "period", "category", "tx_type", "currency", "counterparty_present"},
                "get_balance": {"currency"},
                "get_forecast": {"days"},
                "analyze_cashflow_forecast": {"days", "hypothetical_expenses"},
                "create_payment_draft": {"recipient_present", "amount_present", "purpose_present"},
                "execute_payment": {"payment_id_present"},
                "clarify": {"focus"},
            }[name]
        valid = (
            name in TOOL_ALIASES and isinstance(supplied, dict)
            and all(key in allowed for key in supplied)
        )
        if name in TOOL_ALIASES and name == "get_transactions":
            valid = valid and supplied.get("view", "list") in ("list", "totals", "compare", "top", "lookup")
            valid = valid and supplied.get("tx_type", "both") in ("incoming", "outgoing", "both")
            valid = valid and supplied.get("currency", "BYN") in ("BYN", "RUB", "EUR", "USD")
            valid = valid and (not supplied.get("category") or isinstance(supplied["category"], str))
            valid = valid and (not supplied.get("period") or isinstance(supplied["period"], str))
            valid = valid and (not supplied.get("counterparty_present") or isinstance(supplied["counterparty_present"], bool))
        if name in TOOL_ALIASES and name == "get_balance":
            valid = valid and supplied.get("currency", "BYN") in ("BYN", "RUB", "EUR", "USD")
        if name in TOOL_ALIASES and name == "get_forecast":
            days = supplied.get("days", 30)
            valid = valid and isinstance(days, int) and 1 <= days <= 366
        if name in TOOL_ALIASES and name == "analyze_cashflow_forecast":
            days = supplied.get("days", 30)
            expenses = supplied.get("hypothetical_expenses", [])
            valid = (
                valid and isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= 366
                and isinstance(expenses, list) and len(expenses) <= 10
            )
            for expense in (expenses if isinstance(expenses, list) else ()):
                if not isinstance(expense, dict):
                    valid = False
                    break
                amount = expense.get("amount")
                valid = valid and (
                    set(expense) <= {"amount", "currency", "description", "days_from_now"}
                    and isinstance(amount, (int, float)) and not isinstance(amount, bool)
                    and math.isfinite(amount) and amount > 0
                    and expense.get("currency", "BYN") in ("BYN", "RUB", "EUR", "USD")
                    and isinstance(expense.get("description"), str)
                    and 0 < len(expense["description"]) <= 100
                    and isinstance(expense.get("days_from_now"), int)
                    and not isinstance(expense.get("days_from_now"), bool)
                    and 0 <= expense["days_from_now"] <= 366
                )
        if name in TOOL_ALIASES and name in ("create_payment_draft", "execute_payment"):
            valid = valid and all(isinstance(value, bool) for value in supplied.values())
        if name in TOOL_ALIASES and name == "clarify":
            valid = valid and supplied.get("focus") in CLARIFICATION_FIELDS
        if name in TOOL_DESCRIPTIONS:
            allowed = TOOL_FIELDS.get(name, {})
            valid = isinstance(supplied, dict) and all(
                key in allowed and value in allowed[key] for key, value in supplied.items()
            )
        if not valid:
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        if result is not None:
            MODEL_STATUS.set("unavailable")
        return None
    MODEL_STATUS.set("responded")
    if arguments is not None:
        arguments.update(supplied)
    return TOOL_ALIASES.get(name, name)


def compose_tool_response(
    message: str,
    result: dict,
    *,
    history: tuple[dict, ...] | list[dict] = (),
    output_format: str | None = None,
) -> str | None:
    """Формулирует ответ только на основе результата, уже рассчитанного локально."""
    sanitized_result = json.loads(json.dumps(result, ensure_ascii=False))
    private_fields = {
        "owner", "reference", "account_reference", "account_number",
        "iban", "unp", "phone", "payment_id", "label",
    }

    def redact(value):
        if isinstance(value, dict):
            return {
                key: "[скрыто]" if key.casefold() in private_fields else redact(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [redact(item) for item in value]
        if isinstance(value, str):
            for name in sorted((*COUNTERPARTIES, *COUNTERPARTY_FORMS), key=len, reverse=True):
                if name:
                    value = re.sub(re.escape(name), "[контрагент]", value, flags=re.IGNORECASE)
            return value
        return value

    sanitized_result = redact(sanitized_result)
    messages = []
    for item in history[-12:]:
        role = item.get("role")
        content = item.get("content", "")
        if role in ("user", "assistant") and isinstance(content, str):
            messages.append(f"{role}: {_intent_prompt(content) or '[ответ помощника]'}")
    payload = {
        "question": _intent_prompt(message),
        "conversation": messages,
        "tool_result": sanitized_result,
    }
    instructions = (
        "Ты формулируешь краткий ответ пользователю банковского демо. "
        "Используй только факты из tool_result, не выполняй расчёты и не добавляй новые числа, "
        "даты, операции или реквизиты. Если данных нет, сообщи об этом прямо. "
        "Не предлагай и не выполняй списание; платежи подтверждаются отдельно по СМС."
    )
    if output_format == "cashflow":
        instructions += (
            " Для прогноза строго выведи три раздела: «Вывод с цифрами», "
            "«Факты из счетов и выписки», «Допущения и каких данных не хватает». "
            "Отделяй гипотетические расходы от подтверждённых фактов; предупреждения о кассовом "
            "разрыве и безопасном пороге не скрывай."
        )
    response = _completion(
        instructions,
        json.dumps(payload, ensure_ascii=False),
        {}, 256, 0,
    )
    content = response.get("content") if isinstance(response, dict) else None
    return content.strip() if isinstance(content, str) and content.strip() else None


def _completion(
    system: str, prompt: str, options: dict, max_tokens: int, temperature: float
) -> dict | None:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        return None
    payload = {
        "model": os.environ.get("OPENROUTER_MODEL", "").strip() or MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        **options,
        "provider": {"data_collection": "deny", "zdr": True, "require_parameters": True},
    }
    request = Request(
        ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    request.add_unredirected_header("Authorization", f"Bearer {key}")
    try:
        with urlopen(request, timeout=5) as response:
            completion = json.load(response)
        message = completion["choices"][0]["message"]
        if isinstance(message, dict):
            return message
    except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        pass
    if MODEL_STATUS.get() != "responded":
        MODEL_STATUS.set("unavailable")
    return None


def begin_model_request() -> None:
    MODEL_STATUS.set("local" if os.environ.get("OPENROUTER_API_KEY", "").strip() else "not_configured")
