"""Подбор фактов для помощника из локального снимка демобанка."""

import re
from collections import Counter

from bank_mock import counterparty_in_message, format_amount, get_bank_state, get_monthly_forecast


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


def _currency(query: str) -> str | None:
    return next((code for code, pattern in CURRENCIES.items() if re.search(pattern, query)), None)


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


ACCOUNTS_STEP = "Проверены доступные счета и остатки в демобанке."


def read_account_data(
    query: str, intent: str | tuple[str, ...] | list[str] | None = None, *, skip_operations: bool = False
) -> tuple[str, list[str]] | None:
    """Факты о счетах, поручениях, операциях, контрагентах и курсах.

    ``intent`` — один интент (старый API) или несколько интентов модели.
    ``skip_operations`` отключает блок операций, когда полную выписку уже строит ``llm``.
    """
    query = query.casefold()
    intents = {intent} if isinstance(intent, str) else set(intent or ())
    overview = bool(re.search(r"что .*на (?:мо[её]м )?(?:аккаунте|профиле)|обзор (?:аккаунта|счетов)|что у меня есть", query))
    asks_accounts = bool(re.search(r"все счета|по всем счетам|общий остаток|какие.*счета|список счетов|сколько.*счетов|мой (?:аккаунт|профиль)", query))
    asks_requisites = "реквизит" in query
    asks_rates = bool(re.search(r"курс|котировк", query))
    asks_payments = bool(re.search(r"на подписи|черновик|отмен[её]н|провед[её]н|статус.*(?:плат|поруч|документ)|плат[её]ж.*№", query))
    asks_operations = bool(re.search(r"выписк|операци|транзакц|последние (?:списани|поступлен)", query))
    asks_directory = "контрагент" in query
    asks_balance = bool(re.search(r"баланс|остаток|денег на|сколько.*(?:средств|денег|доступн)|хватит.*(?:денег|средств)", query))
    currency = _currency(query)
    asks_accounts = asks_accounts or "accounts" in intents
    asks_operations = (asks_operations or "operations" in intents) and not skip_operations
    asks_payments = asks_payments or "payment_status" in intents
    asks_directory = asks_directory or "counterparties" in intents
    asks_rates = asks_rates or "currency_rates" in intents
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
        steps.append(ACCOUNTS_STEP)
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
        alias = counterparty_in_message(query)
        if not alias and re.search(r"(?:контрагент[ауе]?|поставщик[ауе]?)\s+[а-яё]", query):
            return "Не удалось определить нужного контрагента. Уточните название или УНП.", [
                "Для поиска по контрагенту нужно однозначное совпадение в справочнике."
            ]
        matching = next((item["name"] for item in bank["counterparties"] if alias and alias in item["name"].casefold()), None)
        rows = []
        for account in accounts:
            operations = bank["other_operations"].get(account["reference"], bank["operations"])
            rows.extend(
                (item, account["currency"]) for item in operations
                if (not matching or item["name"] == matching)
                and ("аренд" not in query or item["category"] == "Аренда")
                and ("списан" not in query or item["amount_minor"] < 0)
                and ("поступлен" not in query or item["amount_minor"] > 0)
            )
        rows.sort(key=lambda pair: pair[0]["date"], reverse=True)
        facts.append("\n".join(
            f"• {item['date']} · {item['name']} · {item['purpose']} · "
            f"{'−' if item['amount_minor'] < 0 else '+'}{_money(abs(item['amount_minor']), code)}"
            for item, code in rows[:5]
        ) or "В доступной выписке таких операций нет.")
        if len(rows) > 5:
            facts.append("Показано 5 последних операций. Полная история доступна в разделе «Выписка».")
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
