"""Подбор фактов для помощника из локального снимка демобанка."""

import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, replace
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
SUMMARY_QUERY = re.compile(
    r"^(?:пожалуйста,?\s+)?(?:(?:сделай|собери|подготовь|покажи|дай|сформируй|подведи)\s+)?"
    r"(?:сводк\w*|итоги|отч[её]т)\b"
)
COMPARE_QUERY = re.compile(
    r"\b(?:сравни\w*|разница|насколько (?:больше|меньше|выросли|упали))\b.{0,80}"
    r"(?:расход|поступлен|доход|выписк|оборот|период|месяц|\d{4}-\d{2}-\d{2}|\b(?:" + "|".join(MONTHS) + r"))"
)
TOP_SPENDING_QUERY = re.compile(
    r"\b(?:(?:куда|на что|кому)\b.{0,55}\bбольше всего|(?:самые большие|крупнейш\w*)\s+расход\w*)\b"
)
AMOUNT_NUMBER = r"(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,2}|[0-9]{1,9})(?:[,.][0-9]{1,2})?"
AMOUNT_UNIT = r"(?:byn|rub|eur|usd|руб\w*|евро|доллар\w*)"
PAYMENT_DIRECTION = r"(?:потрат\w*|потрач\w*|(?:за|о)?платил\w*|списа[лн]\w*|ушл\w*|перев[её](?:л|ла|ли)|перечисл\w*|пришл\w*|поступил\w*|зачислил\w*)"
OPERATION_QUESTION = re.compile(
    rf"\b(?:кому|кто|на что|за что|куда|от кого|откуда)(?:\s+[а-яё]+){{0,3}}\s+{PAYMENT_DIRECTION}\b"
)
AMOUNT_FOLLOWUP = re.compile(rf"(?:на(?: сумму)?\s+)?{AMOUNT_NUMBER}(?:\s*{AMOUNT_UNIT})?[?!]?")
DEBT_QUERY = re.compile(
    r"\b(?:сколько\s+(?:я\s+|мы\s+|ещ[её]\s+){0,3}(?:долж(?:ен|на|ны)|осталось\s+(?:за)?платить)"
    r"|задолженность|неоплаченн\w*\s+сч[её]т\w*)\b"
)
DATE_HELP = re.compile(
    r"\b(?:не\s+(?:помню|знаю)\s+(?:точн\w*\s+)?дат\w*|"
    r"(?:предложи\w*|покажи\w*|подскажи\w*|какие|выбери\w*)\s+(?:доступн\w*\s+)?дат\w*)\b"
)


@dataclass(frozen=True)
class ListedBankItem:
    kind: str
    row: dict
    currency: str
    account_reference: str | None = None


@dataclass(frozen=True)
class OperationFilters:
    period: tuple[date, date] | None
    counterparty: str | None
    categories: frozenset[str]
    direction: str
    currency: str | None
    amount: int | None
    reference: str | None
    aggregate: bool
    limit: int


def operation_followup(query: str, previous: OperationFilters) -> OperationFilters | None:
    query = re.sub(r"^(?:а\s+)?(?:(?:теперь|давай|только)\s+)?", "", query.casefold()).strip(" ?.!")
    if re.fullmatch(r"поступления|входящие(?: операции)?", query):
        return replace(previous, direction="incoming")
    if re.fullmatch(r"списания|исходящие(?: операции)?", query):
        return replace(previous, direction="outgoing")
    category = next((name for name, prefixes in EXPENSE_RULES if
                     re.fullmatch(r"(?:на\s+|по\s+)?(?:" + "|".join(prefixes) + r")[а-яё]*", query)), None)
    if category:
        return replace(previous, categories=frozenset({category}))
    if re.fullmatch(r"(?:от|для|по|у)\s+(?:ооо\s+)?[\w«»\"-]+", query):
        recipient = counterparty_in_message(query)
        if recipient:
            return replace(previous, counterparty=recipient)
    if re.fullmatch(
        r"(?:(?:за|в)\s+)?(?:" + "|".join(MONTHS)
        + r")[а-яё]*(?:\s+20\d{2})?|(?:за\s+)?(?:прошлый|этот|текущий)\s+месяц"
        + r"|(?:за\s+|с\s+)?\d{4}-\d{2}-\d{2}(?:\s+по\s+\d{4}-\d{2}-\d{2})?",
        query,
    ):
        return replace(previous, period=statement_period(query))
    return None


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
    match = re.search(rf"\b({AMOUNT_NUMBER})\s*{AMOUNT_UNIT}\b", query)
    if not match:
        match = re.search(
            rf"\b(?:на(?: сумму)?|суммой|{PAYMENT_DIRECTION})\s+({AMOUNT_NUMBER})\b(?![0-9,.:-]|\s+год\b)",
            query,
        )
    if not match:
        return None
    whole, _, fraction = "".join(match[1].split()).replace(",", ".").partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def _money(minor: int, currency: str) -> str:
    sign = "−" if minor < 0 else ""
    return sign + format_amount(minor).replace("BYN", currency)


def supplier_payment_evidence(query: str, clarification: str = "", *, suggest_dates: bool = False) -> tuple[str, list[str]]:
    try:
        period = statement_period(clarification) or statement_period(query)
    except ValueError as error:
        return str(error), []
    bank = get_bank_state()
    alias = counterparty_in_message(clarification) or counterparty_in_message(query)
    terms = [prefix for _, prefixes in EXPENSE_RULES for prefix in prefixes if prefix in query]
    scoped = _currency(query) not in (None, "BYN") or bool(re.search(r"кредит|ипотек", query))
    unsupported = "Точную сумму долга по данным демобанка определить нельзя: здесь нет реестра счетов поставщиков."

    def matches(row: dict) -> bool:
        return (
            not scoped
            and (not alias or alias in row["name"].casefold())
            and (not terms or any(prefix in row["purpose"].casefold() for prefix in terms))
            and (not period or period[0].isoformat() <= row["date"] <= period[1].isoformat())
        )

    awaiting = [row for row in bank["payments"] if row["status"] == "awaiting" and matches(row)]
    debits = [row for row in bank["operations"] if row["amount_minor"] < 0 and matches(row)]
    steps = ["Проверены поручения на подписи и проведённые списания по теме запроса."]
    if not awaiting and not debits:
        return unsupported + " Подходящих записей по указанным условиям нет.", steps

    def line(row: dict) -> str:
        return f"• {row['date']} · {row['name']} · {format_amount(abs(row['amount_minor']))} · {row['purpose']}"

    parts = [unsupported]
    if awaiting:
        parts.append(
            "Поручения на подписи на " + format_amount(sum(row["amount_minor"] for row in awaiting)) + ":\n"
            + "\n".join(line(row) for row in awaiting[:4])
        )
    if (suggest_dates or not awaiting) and debits:
        latest_by_date = {}
        for row in debits:
            latest_by_date.setdefault(row["date"], row)
        parts.append("Даты проведённых списаний:\n" + "\n".join(
            line(latest_by_date[day]) for day in sorted(latest_by_date, reverse=True)[:4]
        ))
    if not period or period[0] != period[1]:
        parts.append("Какую из этих дат проверить подробнее?")
    return "\n\n".join(parts), steps


def _period_rows(bank: dict, period: tuple[date, date], currency: str | None):
    start, end = (day.isoformat() for day in period)
    for account in bank["accounts"]:
        code = account["currency"]
        if currency and code != currency:
            continue
        if not currency and account["reference"] != bank["account"]["reference"]:
            continue
        rows = (bank["operations"] if account["reference"] == bank["account"]["reference"]
                else bank["other_operations"].get(account["reference"], ()))
        for row in rows:
            if start <= row["date"] <= end:
                yield row, code


def _period_totals(bank: dict, period: tuple[date, date], currency: str | None) -> dict[str, Counter]:
    totals: dict[str, Counter] = {}
    for row, code in _period_rows(bank, period, currency):
        amount = row["amount_minor"]
        total = totals.setdefault(code, Counter())
        total["income" if amount > 0 else "expenses"] += abs(amount)
        total["count"] += 1
    return totals


def statement_summary(query: str) -> tuple[str, list[str]]:
    try:
        period = statement_period(query)
    except ValueError as error:
        return str(error), []
    if not period:
        return "За какой период собрать сводку? Например, за ноябрь 2026.", []
    totals = _period_totals(get_bank_state(), period, _currency(query))
    header = f"Сводка с {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y}"
    lines = [
        f"• {code}: поступило {_money(total['income'], code)}, списано {_money(total['expenses'], code)}. "
        f"Чистый поток {_money(total['income'] - total['expenses'], code)}. Операций: {total['count']}."
        for code, total in totals.items()
    ]
    return (
        header + "\n\n" + ("\n".join(lines) or "За этот период в выписке нет операций по выбранным счетам."),
        ["В выписке выбраны проведённые операции за указанный период. Итоги рассчитаны отдельно по валютам."],
    )


AVAILABLE_MONTHS_QUERY = re.compile(
    r"\b(?:в\s+каких|за\s+какие|какие)\s+месяц\w*\b|\bза\s+какие\s+периоды\b"
)


def available_operation_months(query: str) -> tuple[str, list[str]]:
    currency = _currency(query)
    year = re.search(r"\b20\d{2}\b", query)
    incoming = bool(re.search(r"поступлен|зачислен|входящ", query))
    outgoing = bool(re.search(r"плат[её]ж|списан|расход|исходящ", query))
    counts = Counter(
        row["date"][:7]
        for row, _ in _period_rows(get_bank_state(), (date.min, date.max), currency)
        if (not year or row["date"][:4] == year.group())
        and (not incoming or outgoing or row["amount_minor"] > 0)
        and (not outgoing or incoming or row["amount_minor"] < 0)
    )
    steps = ["Доступные месяцы рассчитаны по датам проведённых операций в выписке."]
    if not counts:
        return "В выписке нет операций по этим условиям. Можно проверить другой год или валюту.", steps
    names = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
             "сентябрь", "октябрь", "ноябрь", "декабрь")
    title = ("Исходящие платежи были" if outgoing and not incoming
             else "Поступления были" if incoming and not outgoing else "Операции были")
    months = ", ".join(f"{names[int(month[5:7]) - 1]} {month[:4]}" for month in sorted(counts, reverse=True))
    return f"{title} в следующие месяцы: {months}. Хотите сводку за один из них?", steps


def compare_statement_periods(query: str) -> tuple[str, list[str]]:
    months = re.findall(r"\b((?:" + "|".join(MONTHS) + r")[а-яё]*)\b(?:\s+(20\d{2})\b)?", query)
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", query)
    if len(months) == 2 and not dates:
        shared_year = next((year for _, year in months if year), "")
        inputs = [f"{month} {year or shared_year}" for month, year in months]
    elif len(dates) in (2, 4):
        length = len(dates) // 2
        inputs = [" ".join(dates[:length]), " ".join(dates[length:])]
    else:
        return "Какие два периода сравнить? Например, ноябрь и октябрь 2026.", []
    try:
        first, second = (statement_period(item) for item in inputs)
    except ValueError as error:
        return str(error), []
    if not first or not second:
        return "Какие два периода сравнить? Например, ноябрь и октябрь 2026.", []
    bank = get_bank_state()
    before, after = (_period_totals(bank, period, _currency(query)) for period in (first, second))
    lines = []
    for code in sorted(before.keys() | after.keys()):
        left, right = before.get(code, Counter()), after.get(code, Counter())
        lines.append(
            f"• {code}: поступления {_money(left['income'], code)} и {_money(right['income'], code)} "
            f"(разница между первым и вторым периодом {_money(left['income'] - right['income'], code)}). "
            f"Списания {_money(left['expenses'], code)} и {_money(right['expenses'], code)} "
            f"(разница {_money(left['expenses'] - right['expenses'], code)})."
        )
    heading = f"Сравнение {first[0]:%d.%m.%Y}–{first[1]:%d.%m.%Y} и {second[0]:%d.%m.%Y}–{second[1]:%d.%m.%Y}."
    return (heading + "\n\n" + ("\n".join(lines) or "За эти периоды операций нет."),
            ["Сравнены проведённые операции двух периодов отдельно по валютам."])


def top_statement_expenses(query: str) -> tuple[str, list[str]]:
    try:
        period = statement_period(query)
    except ValueError as error:
        return str(error), []
    if not period:
        return "За какой период посмотреть крупнейшие расходы? Например, за ноябрь 2026.", []
    by_recipient = bool(re.search(r"кому|контрагент|поставщик", query))
    totals: dict[str, Counter] = {}
    for row, code in _period_rows(get_bank_state(), period, _currency(query)):
        if row["amount_minor"] < 0:
            group = row["name"] if by_recipient else expense_kind(row["purpose"]) or "Прочие расходы"
            totals.setdefault(code, Counter())[group] -= row["amount_minor"]
    lines = [
        f"• {group} — {_money(amount, code)}"
        for code, values in totals.items() for group, amount in values.most_common(3)
    ]
    heading = f"Крупнейшие расходы с {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y}."
    return (heading + "\n\n" + ("\n".join(lines) or "Списаний за этот период нет."),
            ["Списания из выписки сгруппированы отдельно по валютам."])


def _accounts(accounts: list[dict]) -> str:
    return "\n".join(
        f"• {item['label']} {item['reference']} — {_money(item['balance_minor'], item['currency'])}"
        for item in accounts
    ) or "Счета с такими параметрами в демобанке отсутствуют."


def forecast_reply() -> tuple[str, list[str]]:
    account, debts, end = get_monthly_forecast()
    balance = account["balance_minor"]
    reserve = account.get("minimum_balance_minor", 0)
    steps = ["Взяли текущий остаток основного счёта в BYN.", "Проверили календарь известных списаний до конца месяца."]
    if not debts:
        reserve_text = f" Установлен минимальный остаток {format_amount(reserve)}." if reserve else ""
        return (
            f"Сейчас доступно {format_amount(balance)}. В демокалендаре до {end} нет будущих списаний, "
            "поэтому проверить, хватит ли денег на все расходы, по этим данным нельзя." + reserve_text,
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
    if reserve:
        conclusion += (f" Минимальный остаток {format_amount(reserve)} "
                       + ("сохранится." if remaining >= reserve else "будет нарушен."))
        steps.append("Сравнили прогноз с установленным минимальным остатком.")
    return (
        f"{conclusion}\n\nТекущий остаток — {format_amount(balance)}. "
        f"Известные списания до {end} — {format_amount(total)}:\n{items}\n\n"
        "Допущение: других поступлений и списаний до конца месяца не будет. Черновики в расчёт не вошли.",
        steps,
    )


def read_account_data(
    query: str, intent: str | None = None, *, suggest_dates: bool = False,
    listed_items: list[ListedBankItem] | None = None,
    operation_filters: OperationFilters | None = None,
    operation_state: list[OperationFilters] | None = None,
    direction_hint: str | None = None,
) -> tuple[str, list[str]] | None:
    query = query.casefold()
    overview = bool(re.search(r"что .*на (?:мо[её]м )?(?:аккаунте|профиле)|обзор (?:аккаунта|счетов)|что у меня есть", query))
    asks_accounts = bool(re.search(r"все счета|по всем счетам|общий остаток|какие.*счета|список счетов|сколько.*счетов|мой (?:аккаунт|профиль)", query))
    asks_requisites = "реквизит" in query
    asks_rates = bool(re.search(r"курс|котировк", query))
    asks_payments = bool(re.search(r"на подписи|черновик|отмен[её]н|провед[её]н|статус.*(?:плат|поруч|документ)|плат[её]ж.*№|поручен\w*.*№", query))
    asks_operations = bool(re.search(r"выписк|операци|транзакц|движение по сч[её]ту|последние списани|поступлен|зачислен", query))
    asks_directory = "контрагент" in query
    asks_balance = bool(re.search(r"баланс|остаток|денег на|сколько.*(?:средств|денег|доступн)|хватит.*(?:денег|средств)", query))
    currency = _currency(query)
    amount = query_amount(query)
    transfer_received = bool(re.search(r"\b(?:перев[её]л\w*|перечислил\w*)\s+(?:мне|нам)\b", query))
    incoming = transfer_received or bool(re.search(r"поступлен|поступил|зачислен|зачислил|пришл", query))
    outgoing = not transfer_received and bool(re.search(
        r"списан|списал|потрат|потрач|расход|(?:за|о)?платил|затрат|ушл|перев[её]л|перечисл", query
    ))
    if not incoming and not outgoing:
        incoming, outgoing = direction_hint == "incoming", direction_hint == "outgoing"
    specific_operation = bool(OPERATION_QUESTION.search(query))
    exact_lookup = amount is not None and (specific_operation or incoming or outgoing or asks_operations or
                                           bool(re.search(r"плат[её]ж|перевод", query)))
    if specific_operation and amount is None and not asks_operations and not suggest_dates:
        try:
            has_period = statement_period(query) is not None
        except ValueError as error:
            return str(error), []
        if not has_period:
            return "На какую сумму была операция? Если помните дату, укажите её тоже.", []
        asks_operations = True
    if (exact_lookup and not asks_payments) or suggest_dates:
        asks_operations = True
    aggregate = amount is None and "сколько" in query and (outgoing or incoming)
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
    reference_value = reference.group() if reference else None
    if operation_filters is not None:
        currency, reference_value = operation_filters.currency, operation_filters.reference
    accounts = [
        item for item in bank["accounts"]
        if (not currency or item["currency"] == currency)
        and (not reference_value or item["reference"].casefold() == reference_value)
    ]
    facts, steps = [], []
    if asks_requisites and not asks_directory and not counterparty_in_message(query):
        account = bank["account"]
        facts.append(
            f"Реквизиты основного счёта: {account['owner']}, {account['reference']}, "
            f"валюта {account['currency']}."
        )
        steps.append("Реквизиты взяты из данных основного счёта демобанка.")
    elif overview or asks_accounts or (asks_balance and not asks_rates):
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
            payment_lines = []
            for item in payments[:8]:
                prefix = "•"
                if listed_items is not None:
                    listed_items.append(ListedBankItem("payment", item, "BYN"))
                    prefix = f"{len(listed_items)}."
                payment_lines.append(
                    f"{prefix} № {item['id']} · {item['name']} · {_money(item['amount_minor'], 'BYN')} · {STATUS_NAMES[item['status']]}"
                )
            facts.append("\n".join(payment_lines) or "Поручений с такими параметрами нет.")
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
        limit = 20 if "все" in query or "выписк" in query else 5
        if operation_filters is not None:
            filters = operation_filters
            period, amount, categories = filters.period, filters.amount, filters.categories
            aggregate, limit = filters.aggregate, filters.limit
            incoming, outgoing = filters.direction == "incoming", filters.direction == "outgoing"
            exact_lookup = amount is not None
            alias = filters.counterparty
            matching = next((item["name"] for item in bank["counterparties"]
                             if alias and alias in item["name"].casefold()), None)
        else:
            direction = "incoming" if incoming and not outgoing else "outgoing" if outgoing and not incoming else "both"
            filters = OperationFilters(period, alias, frozenset(categories), direction, currency, amount,
                                       reference_value, aggregate, limit)
        if operation_state is not None:
            operation_state.append(filters)
        rows = []
        for account in accounts:
            operations = (bank["operations"] if account["reference"] == bank["account"]["reference"]
                          else bank["other_operations"].get(account["reference"], ()))
            rows.extend(
                (item, account["currency"], account["reference"]) for item in operations
                if (not matching or item["name"] == matching)
                and (amount is None or abs(item["amount_minor"]) == amount)
                and (not period or period[0].isoformat() <= item["date"] <= period[1].isoformat())
                and (not categories or expense_kind(item["purpose"]) in categories)
                and (not outgoing or incoming or item["amount_minor"] < 0)
                and (not incoming or outgoing or item["amount_minor"] > 0)
            )
        rows.sort(key=lambda pair: pair[0]["date"], reverse=True)
        if suggest_dates:
            dates = {}
            for item, code, _ in rows:
                dates.setdefault(item["date"], (item, code))
            options = "\n".join(
                f"• {day} · {item['name']} · {_money(abs(item['amount_minor']), code)} · {item['purpose']}"
                for day, (item, code) in list(dates.items())[:5]
            )
            reply = ("Вот несколько дат из выписки по вашему запросу:\n" + options + "\n\nКакую дату проверить?"
                     if options else "По этим условиям подходящих дат в выписке нет. Может быть, помните получателя или сумму?")
            return reply, ["Проверены даты подходящих операций в выписке."]
        if period:
            steps.append(f"Взяты записи за период с {period[0]} по {period[1]} включительно.")
        if matching:
            steps.append("Операции отфильтрованы по контрагенту из справочника.")
        if amount is not None:
            steps.append("Проверено точное совпадение суммы операции.")
        if aggregate and rows:
            totals = Counter()
            for item, code, _ in rows:
                direction = "Списания" if item["amount_minor"] < 0 else "Поступления"
                totals[direction, code] += abs(item["amount_minor"])
            facts.append("\n".join(f"{direction}: {_money(total, code)}." for (direction, code), total in totals.items()))
            steps.append("Суммы рассчитаны отдельно по валютам и направлениям.")
        no_rows = "В выписке нет операций по этим условиям. Изменить период или проверить другого контрагента?"
        if exact_lookup:
            value = _money(amount, currency) if currency else format_amount(amount).removesuffix(" BYN")
            operation = "списания" if outgoing and not incoming else "поступления" if incoming and not outgoing else "операции"
            no_rows = f"В выписке не нашёл {operation} на {value}. Проверьте сумму или валюту."
            if len(rows) > 1:
                facts.append("Есть несколько совпадений по сумме. Какую дату или контрагента проверить?")
        operation_lines = []
        for item, code, reference in rows[:limit]:
            prefix = "•"
            if listed_items is not None:
                listed_items.append(ListedBankItem("operation", item, code, reference))
                prefix = f"{len(listed_items)}."
            operation_lines.append(
                f"{prefix} {item['date']} · {item['name']} · {item['purpose']} · "
                f"{'−' if item['amount_minor'] < 0 else '+'}{_money(abs(item['amount_minor']), code)}"
            )
        facts.append("\n".join(operation_lines) or no_rows)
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
