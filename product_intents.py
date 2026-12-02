"""Локальная маршрутизация запросов на предпросмотр банковского продукта."""

import re
from dataclasses import dataclass

from assistant_data import AMOUNT_NUMBER, query_amount
from product_actions import ProductOrder


@dataclass(frozen=True)
class ProductIntent:
    order: ProductOrder | None
    question: str = ""


def product_intent(query: str) -> ProductIntent | None:
    if re.search(r"\bне\s+(?:покупай|продавай|переводи|открывай|блокируй|погашай)\b", query):
        return None
    if re.search(r"\b(?:установи|измени|задай|сбрось|убери)\b", query) and "минимальн" in query and "остат" in query:
        amount = 0 if re.search(r"\b(?:сбрось|убери)\b", query) else _byn_amount(query)
        if amount is None:
            return ProductIntent(None, "Какой минимальный остаток установить на основном расчётном счёте? Укажите сумму в BYN.")
        if re.search(r"\bкарточн\w*|\b(?:eur|rub|usd)\b", query):
            return ProductIntent(None, "Настройка минимального остатка доступна для основного расчётного счёта BYN.")
        return ProductIntent(ProductOrder("minimum_balance", "BYN", amount))
    if re.search(r"\b(?:купи(?:ть)?|продай|продать|обменяй)\b", query) and re.search(
        r"\b(?:eur|rub|usd|byn|евро|доллар\w*|валют\w*|российск\w*)\b", query,
    ):
        currencies = [code for code, pattern in (
            ("EUR", r"\b(?:eur|евро)\b"), ("RUB", r"\b(?:rub|российск\w*\s+руб\w*)\b"),
            ("USD", r"\b(?:usd|доллар\w*)\b"),
        ) if re.search(pattern, query)]
        if len(currencies) != 1:
            return ProductIntent(None, "Какую валюту купить или продать? В демо доступны EUR и RUB за BYN.")
        if "обменяй" in query:
            return ProductIntent(None, "Укажите направление. Например, «Купи 500 EUR» или «Продай 500 EUR».")
        currency = currencies[0]
        units = {"EUR": r"eur|евро", "RUB": r"rub|российск\w*\s+руб\w*", "USD": r"usd|доллар\w*"}
        amount = _explicit_amount(query, units[currency])
        if amount is None:
            return ProductIntent(None, "Сколько валюты обменять? Укажите сумму и валюту, например 500 EUR.")
        return ProductIntent(ProductOrder("exchange", currency, amount,
                                          "sell" if re.search(r"\bпрод", query) else "buy"))
    if re.search(r"\b(?:заблокируй|заблокировать|разблокируй|разблокировать)\b", query) and "карт" in query:
        numbers = set(re.findall(r"(?<!\d)\d{4}(?!\d)", query))
        if len(numbers) != 1:
            return ProductIntent(None, "Укажите последние четыре цифры нужной карты из раздела «Продукты и услуги».")
        direction = "unblock" if "разблокир" in query else "block"
        return ProductIntent(ProductOrder("card_status", "card-" + numbers.pop(), direction=direction))
    if re.search(r"\b(?:открой|открыть|оформи)\b", query) and "депозит" in query:
        offers = [code for code, stem in (("stable", "стабильн"), ("savings", "накопительн")) if stem in query]
        if len(offers) != 1:
            return ProductIntent(None, "Какой депозит открыть? В демо доступны «Стабильный» и «Накопительный».")
        amount = _byn_amount(query)
        if amount is None:
            return ProductIntent(None, "Какую сумму разместить? Укажите её в BYN.")
        return ProductIntent(ProductOrder("deposit_opening", offers[0], amount))
    if re.search(r"\b(?:погаси(?:ть)?|внеси)\b", query) and "кредит" in query:
        loans = set(re.findall(r"\bcr-20\d{2}-\d{3}\b", query))
        if len(loans) != 1:
            return ProductIntent(None, "Укажите номер кредита из раздела «Продукты и услуги», например CR-2026-014.")
        amount = _byn_amount(query)
        if amount is None:
            return ProductIntent(None, "Какую сумму основного долга погасить? Укажите её в BYN.")
        return ProductIntent(ProductOrder("loan_repayment", loans.pop().upper(), amount))
    if re.search(r"\b(?:переведи|перевести|пополни)\b", query) and re.search(r"\b(?:с|на)\s+карточн\w*\b|\bкарточн\w*\s+сч[её]т\w*", query):
        direction = ("from_card" if re.search(r"\bс\s+карточн\w*", query) else
                     "to_card" if re.search(r"\bна\s+карточн\w*|\bпополни", query) else "")
        if not direction or not re.search(r"\b(?:расч[её]тн\w*\s+сч[её]т\w*|сво\w*\s+сч[её]т\w*)", query):
            return ProductIntent(None, "Укажите направление между своими расчётным и карточным счетами BYN.")
        amount = _byn_amount(query)
        if amount is None:
            return ProductIntent(None, "Какую сумму перевести между своими счетами? Укажите её в BYN.")
        return ProductIntent(ProductOrder("transfer", "BYN", amount, direction))
    return None


def _byn_amount(query: str) -> int | None:
    return _explicit_amount(query, r"byn|белорусск\w*\s+руб\w*")


def _explicit_amount(query: str, units: str) -> int | None:
    pattern = rf"({AMOUNT_NUMBER})\s*(?:{units})\b"
    if re.search(rf"[-−]\s*{pattern}", query):
        return None
    amounts = set(re.findall(rf"(?<![\w,.-]){pattern}", query))
    return query_amount(amounts.pop() + " byn") if len(amounts) == 1 else None
