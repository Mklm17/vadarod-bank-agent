"""Распознавание намерения по ограниченному словарю без отправки реквизитов."""

import hmac
import json
import os
import re
import secrets
from contextvars import ContextVar
from urllib.error import URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

load_dotenv()


MODEL = "qwen/qwen3-30b-a3b-instruct-2507"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
MODEL_STATUS: ContextVar[str] = ContextVar("model_status", default="not_configured")
INTENTS = (
    "balance", "rent_expenses", "balance_and_rent", "expenses", "statement",
    "find_payment", "prepare_payment", "accounts", "operations", "payment_status",
    "counterparties", "currency_rates", "unknown",
)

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
# Описание каждого интента — единый источник для системного промпта и документации.
INTENT_DESCRIPTIONS = {
    "balance": "остаток на основном расчётном счёте",
    "rent_expenses": "расходы на аренду",
    "balance_and_rent": "устаревший составной интент: остаток + аренда (используйте два интента)",
    "expenses": "расходы по категориям: доставка, печать, упаковка, оплата по счетам или все расходы",
    "statement": "полная выписка — все операции",
    "find_payment": "найти последний платёж конкретному контрагенту",
    "prepare_payment": "подготовить черновик платёжного поручения",
    "accounts": "список счетов и остатки по ним, включая валютные",
    "operations": "последние операции/выписка с фильтрами (валюта, контрагент, списания)",
    "payment_status": "статусы платёжных поручений (на подписи, черновик, проведён, отменён)",
    "counterparties": "справочник контрагентов и их реквизиты",
    "currency_rates": "курсы валют",
    "unknown": "неясный, неподдерживаемый запрос или отказ",
}
MAX_INTENTS = 4
SYSTEM_PROMPT = (
    "Ты классификатор запросов предпринимателя к бизнес-банку. Запрос заменён "
    "обезличенными смысловыми метками, прочие слова — маркером […].\n"
    "Доступные интенты:\n"
    + "\n".join(f"- {name}: {text}" for name, text in INTENT_DESCRIPTIONS.items() if name != "balance_and_rent")
    + "\nПравила:\n"
    "1. Верни ВСЕ интенты, которые есть в запросе, в порядке упоминания (не более "
    f"{MAX_INTENTS}). Например, «баланс и расходы на аренду» → [\"balance\", \"rent_expenses\"].\n"
    "2. Если ничего не подходит — верни [\"unknown\"]. unknown не сочетается с другими.\n"
    "3. Не решай задачу и не придумывай данные. Формат ответа строго JSON: "
    "{\"intents\": [\"...\"]}."
)

def _intent_prompt(message: str) -> str:
    labels = []
    for word in re.findall(r"[а-яё]+", message.casefold()):
        label = next(
            (key for key, prefixes in SIGNALS.items()
             if (word in prefixes if key == "нет" else word.startswith(prefixes))),
            "[…]",
        )
        if not labels or labels[-1] != label:
            labels.append(label)
    if not any(label not in ("[…]", "нет") for label in labels):
        return ""
    return " ".join(labels[:48])


def classify_intents(message: str) -> tuple[str, ...]:
    """Список интентов запроса (составные запросы → несколько интентов).

    Возвращает пустой кортеж, если признаков нет, ключ не задан, модель недоступна
    или вернула только ``unknown``. Устаревший ``balance_and_rent`` раскрывается.
    """
    prompt = _intent_prompt(message)
    if not prompt:
        return ()
    result = _complete(
        SYSTEM_PROMPT, prompt, "bank_intents",
        {"intents": {"type": "array", "items": {"type": "string", "enum": list(INTENTS)}}}, 96, 0,
    )
    return normalize_intents(result.get("intents") if result else None)


def normalize_intents(raw: object) -> tuple[str, ...]:
    """Фильтрует ответ модели: только известные интенты, без дублей и ``unknown``."""
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return ()
    intents: list[str] = []
    for item in raw:
        expanded = ("balance", "rent_expenses") if item == "balance_and_rent" else (item,)
        for intent in expanded:
            if intent in INTENTS and intent != "unknown" and intent not in intents:
                intents.append(intent)
    return tuple(intents[:MAX_INTENTS])


def classify_intent(message: str) -> str | None:
    """Обратная совместимость: один интент. Составной запрос → первый интент
    (или ``balance_and_rent`` для пары остаток + аренда)."""
    intents = classify_intents(message)
    if not intents:
        return None
    if set(intents) == {"balance", "rent_expenses"}:
        return "balance_and_rent"
    return intents[0]


def phrase_answer(message: str, topic: str, facts: str) -> str:
    if not os.environ.get("OPENROUTER_API_KEY"):
        return facts
    marker = "[[ФАКТЫ]]"
    result = _complete(
        "Напиши живой короткий ответ банковского помощника по обезличенной теме. "
        "Вставь ровно один раз маркер [[ФАКТЫ]] на отдельной строке; там появятся факты демобанка. "
        "Добавь уместное вступление или короткое уточнение, не пересказывай маркер. "
        "Не добавляй суммы, имена, даты, обещания, статусы и другие факты. "
        "Не утверждай, что какие-либо платежи выполнены. Максимум два коротких предложения вокруг маркера.",
        f"Тема: {topic}. Признаки вопроса: {_intent_prompt(message) or '[…]'}.",
        "bank_wording", {"answer": {"type": "string"}}, 128, 0.4,
    )
    answer = result.get("answer") if result else None
    if not isinstance(answer, str) or answer.count(marker) != 1 or len(answer) > 400:
        return facts
    surrounding = answer.replace(marker, "").strip()
    if not surrounding or re.search(r"\d|[<>\[\]{}]|https?://", surrounding):
        return facts
    if re.search(
        r"выполнен|провед[её]н|отправлен|успешно|перев[её]ден|"
        r"списан[ыо]|хват[аи]|достаточ|недост|отклон[её]н|блокир|одобрен",
        surrounding.casefold(),
    ):
        return facts
    return answer.replace(marker, facts).strip()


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
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": schema,
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": properties,
                    "required": list(properties),
                    "additionalProperties": False,
                },
            },
        },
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
        result = json.loads(completion["choices"][0]["message"]["content"])
        if isinstance(result, dict):
            MODEL_STATUS.set("responded")
            return result
    except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        pass
    if MODEL_STATUS.get() != "responded":
        MODEL_STATUS.set("unavailable")
    return None


def begin_model_request() -> None:
    MODEL_STATUS.set("local" if os.environ.get("OPENROUTER_API_KEY", "").strip() else "not_configured")
