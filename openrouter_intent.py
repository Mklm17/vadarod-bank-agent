"""Распознавание намерения по ограниченному словарю без отправки реквизитов."""

import json
import os
import re
from urllib.error import URLError
from urllib.request import Request, urlopen

from dotenv import load_dotenv

load_dotenv()


MODEL = "qwen/qwen3-30b-a3b-instruct-2507"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
INTENTS = (
    "balance", "rent_expenses", "balance_and_rent", "expenses", "statement",
    "find_payment", "prepare_payment", "unknown",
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
    "выписка": ("выписк", "операци", "транзакц", "движен"),
    "платёж": ("платёж", "платеж", "оплат", "поручен"),
    "последний": ("последн", "недавн", "крайн"),
    "найти": ("найд", "поиск", "искать", "покаж", "посмотр", "подска", "провер"),
    "подготовить": ("подготов", "сформир", "состав", "созда", "оформ", "сдела", "черновик"),
    "перевести": ("перевед", "перевес", "перевод", "отправ"),
    "повторить": ("повтор", "ещё", "еще"),
    "сколько": ("сколько", "какой", "какая", "какие", "насколько", "хват"),
    "нет": ("не", "нет"),
}
SYSTEM_PROMPT = (
    "Классифицируй запрос предпринимателя по обезличенным смысловым меткам. "
    "Фрагменты заменены маркером [...]. Выбери один intent: balance (остаток), "
    "rent_expenses (расходы на аренду), balance_and_rent (оба), expenses (расходы "
    "по категории: доставка, печать, упаковка, оплата по счетам), statement (все "
    "операции выписки), find_payment (найти платёж), prepare_payment (создать или "
    "повторить платёж), unknown (неясный, неподдерживаемый запрос или отказ). "
    "Не решай задачу, верни только intent."
)

# В запрос попадают только эти фиксированные слова. Исходные фрагменты не подставляются.
SIGNALS = {
    "баланс": ("баланс", "остат", "доступн", "налич", "остал"),
    "деньги": ("деньг", "денег", "средств"),
    "счёт": ("счёт", "счет", "расчёт", "расчет"),
    "аренда": ("аренд", "помещен", "офис"),
    "расходы": ("расход", "потрат", "трата", "трат", "ушло", "списал", "платил", "обошл"),
    "платёж": ("платёж", "платеж", "оплат", "поручен", "операци", "транзакц"),
    "последний": ("последн", "недавн", "крайн"),
    "найти": ("найд", "поиск", "искать", "покаж", "посмотр", "подска", "провер"),
    "подготовить": ("подготов", "сформир", "состав", "созда", "оформ", "сдела", "черновик"),
    "перевести": ("перевед", "перевес", "перевод", "отправ"),
    "повторить": ("повтор", "ещё", "еще"),
    "сколько": ("сколько", "какой", "какая", "какие", "насколько", "хват"),
    "нет": ("не", "нет"),
}
SYSTEM_PROMPT = (
    "Классифицируй запрос предпринимателя по обезличенным смысловым меткам. "
    "Фрагменты заменены маркером […]. Выбери один intent: balance (остаток), "
    "rent_expenses (расходы на аренду), balance_and_rent (оба), find_payment "
    "(найти платёж), prepare_payment (создать или повторить платёж), unknown "
    "(неясный, неподдерживаемый запрос или отказ). Не решай задачу, верни только intent."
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


def classify_intent(message: str) -> str | None:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    prompt = _intent_prompt(message) if key else ""
    if not prompt:
        return None

    payload = {
        "model": os.environ.get("OPENROUTER_MODEL", "").strip() or MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0,
        "max_tokens": 64,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "bank_intent",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {"intent": {"type": "string", "enum": INTENTS}},
                    "required": ["intent"],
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
        intent = result["intent"]
        return intent if intent in INTENTS else None
    except (URLError, TimeoutError, ValueError, KeyError, IndexError, TypeError):
        return None
