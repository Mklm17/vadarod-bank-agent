"""Выбор банковского инструмента по обезличенному запросу."""

import hmac
import json
import os
import re
import secrets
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
    "payment_status": "Найти платёжные поручения по номеру или состоянию.",
    "counterparties": "Посмотреть справочник или реквизиты контрагента.",
    "currency_rates": "Посмотреть курсы валют.",
    "summary": "Посчитать поступления, списания и чистый поток за период.",
    "operation_lookup": "Найти конкретное списание или поступление по точной сумме и узнать его назначение или участника.",
    "clarify": "Запросить уточнение, если намерение неясно или относится к другой теме.",
}
TOOLS = [
    {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }}
    for name, description in TOOL_DESCRIPTIONS.items()
]

# Только общеупотребительные слова, необходимые для сохранения структуры вопроса.
PUBLIC_WORDS = frozenset("""
    я мы мне нам мой моя мои моим моих у по на за с в из к от о об до для без и или а но не нет
    что чего кто кому кого куда откуда как какой какая какие сколько где когда чем
    хочу нужно надо можно можешь можете покажи посмотри проверь посчитай выясни найди
    объясни скажи подскажи собери сделай подготовь переведи перечисли отправь сравни
    заплатил заплатила потратил потратила списали оплатил оплатила поступило пришло пришли
    ушло двигаются двигались двигалось превысили было были есть всего вместе отдельно
    баланс остаток денег деньги средств средства выручка выручки поступления поступило
    списание списания расход расходы расходов затраты траты по сумме сумма назначение
    платеж платежа платёж платежи банк счета счёта счёту счету выписка выписке выписку
    реквизиты контрагент контрагента получатель получателю получателя поставщик
    статус подписи проведен проведён подтвержден подтверждён черновик поручение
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
    "статус": ("статус", "подписи", "отменён", "проведён"),
    "контрагент": ("контрагент", "поставщик", "получател"),
    "курс валют": ("курс", "котировк", "валют"),
    "сколько": ("сколько", "какой", "какая", "какие", "насколько", "хват"),
    "нет": ("не", "нет"),
}
SYSTEM_PROMPT = (
    "Ты выбираешь инструмент помощника банка. Вызови ровно одну функцию и передай {}. "
    "Даты, суммы, имена и реквизиты остаются на сервере. Маркеры обозначают их наличие. "
    "Вопрос о назначении, получателе или отдельной сумме — operation_lookup. "
    "Поступления, списания или движение денег за период в целом — summary; "
    "запрос списка строк выписки — statement. "
    "Просьба подготовить новый платёж — prepare_payment; статус прежнего — payment_status. "
    "Отрицание, неоднозначное намерение или посторонний запрос — clarify. Не отвечай текстом."
)

def _intent_prompt(message: str, context: str | None = None) -> str:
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
    if OPERATION_QUESTION.search(query):
        labels.insert(0, "вопрос о назначении или стороне операции")
    if re.search(r"\b(?:" + "|".join(MONTHS) + r")[а-яё]*\b|\d{4}-\d{2}-\d{2}|\bмесяц\b", query):
        labels.insert(0, "указан период")
    if context in TOOL_DESCRIPTIONS:
        labels.insert(0, "Текущий сценарий: " + context + ". Новый вопрос:")
    if not any(label not in ("[…]", "нет") for label in labels):
        return ""
    return " ".join(labels[:48])


def choose_bank_tool(message: str, context: str | None = None) -> str | None:
    prompt = _intent_prompt(message, context)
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
        if function["name"] not in TOOL_DESCRIPTIONS or json.loads(function["arguments"]) != {}:
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        if result is not None:
            MODEL_STATUS.set("unavailable")
        return None
    MODEL_STATUS.set("responded")
    return function["name"]


def assess_payment_evidence(document: dict | None, debit: dict | None) -> str | None:
    if not os.environ.get("OPENROUTER_API_KEY", "").strip():
        return None
    salt = secrets.token_bytes(32)

    def tag(field: str, value: str) -> str:
        return hmac.digest(salt, f"{field}\0{value}".encode("utf-8"), "sha256").hex()[:32]

    evidence = []
    for source, row in (("document", document), ("ledger_debit", debit)):
        if row is None:
            continue
        document_id = row.get("id") if source == "document" else row.get("payment_id")
        evidence.append({
            "source": source,
            "state": row["status"] if source == "document" else "posted",
            "document_tag": tag("document", str(document_id)) if document_id else None,
            "recipient_tag": tag("recipient", row["name"].casefold().strip()),
            "amount_tag": tag("amount", str(abs(row["amount_minor"]))),
            "purpose_tag": tag("purpose", " ".join(row["purpose"].casefold().split())),
            "date_tag": tag("date", row["date"]),
        })

    conclusions = ("settled", "awaiting", "draft", "cancelled", "document_only", "conflict")
    result = _complete(
        "Сопоставь обезличенные доказательства. Списанию в выписке соответствует settled, "
        "если поручение отсутствует или completed и его document_tag, recipient_tag, amount_tag и "
        "purpose_tag совпадают. Если есть обе записи и статус или эти метки расходятся, верни conflict. "
        "Если есть только поручение, верни его состояние awaiting/draft/cancelled либо document_only "
        "для completed. Хэши сравнивай только на равенство.",
        json.dumps(evidence, ensure_ascii=True),
        "bank_payment_evidence",
        {"conclusion": {"type": "string", "enum": conclusions}},
        64,
        0,
    )
    conclusion = result.get("conclusion") if result else None
    return conclusion if conclusion in conclusions else None


def _complete(
    system: str, prompt: str, schema: str, properties: dict, max_tokens: int, temperature: float
) -> dict | None:
    response = _completion(system, prompt, {"response_format": {
        "type": "json_schema",
        "json_schema": {
            "name": schema, "strict": True,
            "schema": {"type": "object", "properties": properties,
                       "required": list(properties), "additionalProperties": False},
        },
    }}, max_tokens, temperature)
    try:
        result = json.loads(response["content"])
        if isinstance(result, dict):
            MODEL_STATUS.set("responded")
            return result
    except (ValueError, KeyError, TypeError):
        pass
    if response is not None:
        MODEL_STATUS.set("unavailable")
    return None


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
