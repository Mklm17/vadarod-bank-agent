"""Подбор фактов для помощника из локального снимка демобанка."""

import re
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from bank_mock import (
    EXPENSE_RULES, counterparty_in_message, expense_kind, format_amount, get_bank_state, get_monthly_forecast,
)


STATUS_NAMES = {
    "draft": "черновик", "awaiting": "на подписи",
    "completed": "проведено", "cancelled": "отменено",
}
CURRENCIES = {
    "BYN": r"(?<!\w)byn(?!\w)|белорусск",
    "EUR": r"(?<!\w)eur(?!\w)|евро",
    "RUB": r"(?<!\w)rub(?!\w)|российск",
    "USD": r"(?<!\w)usd(?!\w)|доллар",
}
MONTHS = (
    "январ", "феврал", "март", "апрел", "ма[йяе]", "июн",
    "июл", "август", "сентябр", "октябр", "ноябр", "декабр",
)
PERIOD_MISSING = re.compile(r"за (?:заданн\w* |выбранн\w* |определ[её]нн\w* )?период[?.!]*$")


def statement_period(query: str, today: date | None = None) -> tuple[date, date] | None:
    today = today or datetime.now(timezone(timedelta(hours=3))).date()
    dates = re.findall(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)", query)
    if dates:
        if len(dates) > 2:
            raise ValueError("Укажите одну дату или начало и конец периода.")
        try:
            first, last = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
        except ValueError as error:
            raise ValueError("Такая дата отсутствует в календаре. Укажите её в формате ГГГГ-ММ-ДД.") from error
        if first > last:
            raise ValueError("Дата начала позже даты окончания. Уточните период.")
        return first, last
    if "прошлый месяц" in query or "прошлого месяца" in query:
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if "этот месяц" in query or "текущий месяц" in query:
        return today.replace(day=1), today
    month = next(
        (index for index, stem in enumerate(MONTHS, 1)
         if re.search(r"(?:\b(?:за|в)\s+|^)" + stem + r"[а-яё]*\b", query)),
        None,
    )
    if month:
        found_year = re.search(r"(?<!\d)(20\d{2})(?!\d)", query)
        year = int(found_year.group()) if found_year else today.year - int(month > today.month)
        return date(year, month, 1), date(year, month, monthrange(year, month)[1])
    return None


def _currency(query: str) -> str | None:
    return next((code for code, pattern in CURRENCIES.items() if re.search(pattern, query)), None)


def query_amount(query: str) -> int | None:
    match = re.search(
        r"\b(?:на(?: сумму)?|суммой)\s+"
        r"((?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2}|[0-9]{1,9})(?:[,.][0-9]{1,2})?)"
        r"(?![0-9,.])\s*(?:byn|rub|eur|usd|руб\w*|евро|доллар\w*)?\b",
        query,
    )
    if not match:
        return None
    whole, _, fraction = "".join(match[1].split()).replace(",", ".").partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def _money(minor: int, currency: str) -> str:
    return format_amount(minor).replace("BYN", currency)


def _accounts(accounts: list[dict]) -> str:
    return "\n".join(
        f"• {item['label']} {item['reference']} — {_money(item['balance_minor'], item['currency'])}"
        for item in accounts
    ) or "Счета с такими параметрами в демобанке отсутствуют."


def forecast_reply() -> tuple[str, list[str]]:
    account, debts, end = get_monthly_forecast()
    balance = account["balance_minor"]
    steps = ["Взяли текущий остаток основного счёта в BYN.", "Проверили календарь известных списаний до конца месяца."]
    if not debts:
        return (
            f"Сейчас доступно {format_amount(balance)}. В демокалендаре до {end} нет будущих списаний, "
            "поэтому проверить, хватит ли денег на все расходы, по этим данным нельзя.",
            steps,
        )
    total = sum(item["amount_minor"] for item in debts)
    remaining = balance - total
    items = "\n".join(f"• {item['date']} — {item['name']}, {format_amount(item['amount_minor'])}." for item in debts)
    conclusion = (
        f"На известные списания средств хватит. Ожидаемый остаток — {format_amount(remaining)}."
        if remaining >= 0 else f"На известные списания не хватает {format_amount(-remaining)}."
    )
    steps.append(f"Из остатка {format_amount(balance)} вычли известные списания {format_amount(total)}.")
    return (
        f"{conclusion}\n\nТекущий остаток — {format_amount(balance)}. "
        f"Известные списания до {end} — {format_amount(total)}:\n{items}\n\n"
        "Допущение: других поступлений и списаний до конца месяца не будет. Черновики в расчёт не вошли.",
        steps,
    )


def read_account_data(query: str, intent: str | None = None) -> tuple[str, list[str]] | None:
    query = query.casefold()
    overview = bool(re.search(r"что .*на (?:мо[её]м )?(?:аккаунте|профиле)|обзор (?:аккаунта|счетов)|что у меня есть", query))
    asks_accounts = bool(re.search(r"все счета|по всем счетам|общий остаток|какие.*счета|список счетов|сколько.*счетов|мой (?:аккаунт|профиль)", query))
    asks_requisites = "реквизит" in query
    asks_rates = bool(re.search(r"курс|котировк", query))
    asks_payments = bool(re.search(r"на подписи|черновик|отмен[её]н|провед[её]н|статус.*(?:плат|поруч|документ)|плат[её]ж.*№", query))
    asks_operations = bool(re.search(r"выписк|операци|транзакц|движение по сч[её]ту|последние списани|поступлен|зачислен", query))
    asks_directory = "контрагент" in query
    asks_balance = bool(re.search(r"баланс|остаток|денег на|сколько.*(?:средств|денег|доступн)|хватит.*(?:денег|средств)", query))
    currency = _currency(query)
    amount = query_amount(query)
    if amount is not None and not asks_payments and re.search(r"плат[её]ж|перевод|списан", query):
        asks_operations = True
    outgoing = bool(re.search(r"списан|потрат|расход|заплатил|затрат", query))
    incoming = bool(re.search(r"поступлен|поступил|зачислен", query))
    aggregate = "сколько" in query and (outgoing or incoming)
    alias = counterparty_in_message(query)
    if aggregate and (alias or currency or " за " in query or incoming):
        asks_operations = True
    if intent == "accounts":
        asks_accounts = True
    if intent in ("operations", "statement"):
        asks_operations = True
    if intent == "payment_status":
        asks_payments = True
    if intent == "counterparties":
        asks_directory = True
    if intent == "currency_rates":
        asks_rates = True
    if not any((overview, asks_accounts, asks_requisites, asks_rates, asks_payments,
                asks_operations, asks_directory, asks_balance and currency)):
        return None

    bank = get_bank_state()
    reference = re.search(r"demo-[a-z]{3}-[0-9]+", query)
    accounts = [
        item for item in bank["accounts"]
        if (not currency or item["currency"] == currency)
        and (not reference or item["reference"].casefold() == reference.group())
    ]
    facts, steps = [], []
    if overview or asks_accounts or (asks_requisites and not asks_directory) or (asks_balance and not asks_rates):
        if overview:
            facts.append(f"Владелец: {bank['account']['owner']}.")
        facts.append(_accounts(accounts))
        steps.append("Проверены доступные счета и остатки в демобанке.")
    if overview or asks_payments:
        statuses = {
            "awaiting": r"на подписи|ожида",
            "draft": r"черновик",
            "cancelled": r"отмен[её]н",
            "completed": r"провед[её]н",
        }
        selected = {status for status, pattern in statuses.items() if re.search(pattern, query)}
        number = re.search(r"(?:№|номер)\s*([0-9]{1,9})", query)
        payments = [
            item for item in bank["payments"]
            if (not selected or item["status"] in selected)
            and (not number or int(item["id"]) == int(number[1]))
            and (amount is None or item["amount_minor"] == amount)
        ]
        if overview:
            summary = Counter(item["status"] for item in payments)
            facts.append("Поручения — " + (", ".join(f"{count} ({STATUS_NAMES[key]})" for key, count in summary.items()) or "список пуст") + ".")
        else:
            facts.append("\n".join(
                f"• № {item['id']} · {item['name']} · {_money(item['amount_minor'], 'BYN')} · {STATUS_NAMES[item['status']]}"
                for item in payments[:8]
            ) or "Поручений с такими параметрами нет.")
        if len(payments) > 8 and not overview:
            facts.append(f"Показано 8 из {len(payments)} поручений. Полный список в разделе «Расчёты».")
        steps.append("Проверены статусы платёжных поручений.")
    if asks_operations:
        if PERIOD_MISSING.search(query):
            return "За какой период нужна выписка? Например, «за ноябрь» или «с 2026-11-25 по 2026-11-30».", []
        try:
            period = statement_period(query)
        except ValueError as error:
            return str(error), []
        if not alias and re.search(r"(?:контрагент[ауе]?|поставщик[ауе]?)\s+[а-яё]", query):
            return "Не удалось определить нужного контрагента. Уточните название или УНП.", [
                "Для поиска по контрагенту нужно однозначное совпадение в справочнике."
            ]
        matching = next((item["name"] for item in bank["counterparties"] if alias and alias in item["name"].casefold()), None)
        categories = {
            name for name, prefixes in EXPENSE_RULES if any(prefix in query for prefix in prefixes)
        }
        rows = []
        for account in accounts:
            operations = bank["other_operations"].get(account["reference"], bank["operations"])
            rows.extend(
                (item, account["currency"]) for item in operations
                if (not matching or item["name"] == matching)
                and (amount is None or abs(item["amount_minor"]) == amount)
                and (not period or period[0].isoformat() <= item["date"] <= period[1].isoformat())
                and (not categories or expense_kind(item["purpose"]) in categories)
                and (not outgoing or incoming or item["amount_minor"] < 0)
                and (not incoming or outgoing or item["amount_minor"] > 0)
            )
        rows.sort(key=lambda pair: pair[0]["date"], reverse=True)
        if period:
            steps.append(f"Взяты записи за период с {period[0]} по {period[1]} включительно.")
        if matching:
            steps.append("Операции отфильтрованы по контрагенту из справочника.")
        if amount is not None:
            steps.append("Проверено точное совпадение суммы операции.")
        if aggregate and rows:
            totals = Counter()
            for item, code in rows:
                direction = "Списания" if item["amount_minor"] < 0 else "Поступления"
                totals[direction, code] += abs(item["amount_minor"])
            facts.append("\n".join(f"{direction}: {_money(total, code)}." for (direction, code), total in totals.items()))
            steps.append("Суммы рассчитаны отдельно по валютам и направлениям.")
        limit = 20 if "все" in query or "выписк" in query else 5
        facts.append("\n".join(
            f"• {item['date']} · {item['name']} · {item['purpose']} · "
            f"{'−' if item['amount_minor'] < 0 else '+'}{_money(abs(item['amount_minor']), code)}"
            for item, code in rows[:limit]
        ) or "В выписке нет операций по этим условиям. Изменить период или проверить другого контрагента?")
        if len(rows) > limit:
            facts.append(f"Показано {limit} из {len(rows)} операций. Полная история доступна в разделе «Выписка».")
        steps.append("Получены операции по доступным счетам и отсортированы от новых к старым.")
    alias = counterparty_in_message(query) if asks_directory or asks_requisites else None
    if (asks_directory and not asks_operations) or (asks_requisites and alias):
        if not alias and re.search(r"контрагент[ауе]?\s+[а-яё]", query):
            return "В справочнике нет однозначного совпадения. Напишите точное название или УНП.", [
                "Проверен локальный справочник контрагентов."
            ]
        matches = [item for item in bank["counterparties"] if not alias or alias in item["name"].casefold()]
        facts.append("\n".join(f"• {item['name']} · {item['unp']} · {item['reference']} · БИК {item['bic']}" for item in matches))
        steps.append("Реквизиты взяты из локального справочника контрагентов.")
    if asks_rates:
        rates = [item for item in bank["currency_rates"] if not currency or item["currency"] == currency]
        facts.append("\n".join(
            f"• {item['units']} {item['currency']} — покупка {item['buy']} BYN, продажа {item['sell']} BYN."
            for item in rates
        ) or "Демонстрационного курса для этой валюты нет.")
        steps.append("Использована таблица демонстрационных курсов в BYN.")
    return "\n\n".join(fact for fact in facts if fact), steps
