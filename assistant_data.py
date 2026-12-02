"""Подбор фактов для помощника из локального банковского состояния."""

import re
from calendar import monthrange
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from bank_mock import (
    EXPENSE_RULES, analyze_cashflow_forecast, compare_transactions, counterparty_in_message, format_amount,
    find_counterparty, get_bank_state, get_monthly_forecast_data, get_payments, get_transactions,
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


def percentage_value(part: int, total: int) -> Decimal:
    if total <= 0:
        return Decimal("0.0")
    return (Decimal(part) * 100 / Decimal(total)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP,
    )


def format_percentage(part: int, total: int) -> str:
    return f"{percentage_value(part, total):.1f}".replace(".", ",") + "%"


def supplier_payment_evidence(query: str, clarification: str = "", *, suggest_dates: bool = False) -> tuple[str, list[str]]:
    try:
        period = statement_period(clarification) or statement_period(query)
    except ValueError as error:
        return str(error), []
    bank = get_bank_state()
    alias = counterparty_in_message(clarification) or counterparty_in_message(query)
    terms = [prefix for _, prefixes in EXPENSE_RULES for prefix in prefixes if prefix in query]
    scoped = _currency(query) not in (None, "BYN") or bool(re.search(r"кредит|ипотек", query))
    unsupported = "Точную сумму долга по банковским данным определить нельзя: здесь нет реестра счетов поставщиков."
    period_filter = " ".join(day.isoformat() for day in period) if period else None
    awaiting_result = get_payments(
        statuses={"awaiting"}, period=period_filter,
        counterparty=alias, purpose_terms=terms,
    ) if not scoped else {"payments": [], "count": 0, "amount_minor": 0}
    debits_result = get_transactions(
        period=period_filter, counterparty=alias, purpose_terms=terms,
        tx_type="outgoing", currency="BYN",
        account_reference=bank["account"]["reference"], limit=500,
    ) if not scoped else {"transactions": [], "count": 0}
    awaiting = awaiting_result["payments"]
    debits = debits_result["transactions"]
    steps = ["Проверены поручения на подписи и проведённые списания по теме запроса."]
    if not awaiting_result["count"] and not debits_result["count"]:
        return unsupported + " Подходящих записей по указанным условиям нет.", steps

    def line(row: dict) -> str:
        return f"• {row['date']} · {row['name']} · {format_amount(abs(row['amount_minor']))} · {row['purpose']}"

    parts = [unsupported]
    if awaiting:
        parts.append(
            "Поручения на подписи на " + format_amount(awaiting_result["amount_minor"]) + ":\n"
            + "\n".join(line(row) for row in awaiting[:4])
        )
    if (suggest_dates or not awaiting) and debits:
        parts.append("Даты проведённых списаний:\n" + "\n".join(
            line(row) for row in debits[:4]
        ))
    if not period or period[0] != period[1]:
        parts.append("Какую из этих дат проверить подробнее?")
    return "\n\n".join(parts), steps


def _period_totals(bank: dict, period: tuple[date, date], currency: str | None) -> dict[str, Counter]:
    start, end = (day.isoformat() for day in period)
    result = get_transactions(
        period=f"{start} {end}", currency=currency,
        account_reference=bank["account"]["reference"] if not currency else None,
        limit=500,
    )
    return {
        code: Counter(
            income=values["incoming_minor"],
            expenses=values["outgoing_minor"],
            count=values["count"],
        )
        for code, values in result["totals"].items()
    }


def statement_expense_breakdown(query: str) -> dict:
    period = statement_period(query)
    period_filter = " ".join(day.isoformat() for day in period) if period else None
    bank = get_bank_state()
    currency = _currency(query)
    result = get_transactions(
        period=period_filter,
        tx_type="outgoing",
        currency=currency,
        account_reference=bank["account"]["reference"] if not currency else None,
        group_by="category",
        limit=500,
    )
    currencies = []
    for code, totals in sorted(result["totals"].items()):
        total_expenses = totals["outgoing_minor"]
        currencies.append({
            "currency": code,
            "total_minor": total_expenses,
            "categories": [
                {
                    "name": item["name"],
                    "amount_minor": item["amount_minor"],
                    "count": item["count"],
                    "share_percent": float(percentage_value(item["amount_minor"], total_expenses)),
                    "share_label": format_percentage(item["amount_minor"], total_expenses),
                }
                for item in result["groups"].get(code, [])
            ],
        })
    return {"period": result["period"], "currencies": currencies}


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


def analytics_year_prompt(query: str) -> tuple[dict | None, tuple[str, list[str]] | None]:
    normalized = query.casefold().replace("ё", "е")
    if re.search(r"\b20\d{2}\b", normalized) or not re.search(
        r"\b(?:сколько|заплат\w*|потрат\w*|выписк\w*|операци\w*|списан\w*|платеж\w*)\b",
        normalized,
    ):
        return None, None
    month_number = next(
        (index for index, stem in enumerate(MONTHS, 1)
         if re.search(r"\b" + stem + r"[а-яё]*\b", normalized)),
        None,
    )
    counterparty_alias = counterparty_in_message(query)
    if month_number is None or counterparty_alias is None:
        return None, None
    counterparty = find_counterparty(counterparty_alias)
    name = counterparty["name"] if counterparty else counterparty_alias
    incoming = bool(re.search(r"поступлен\w*|зачислен\w*", normalized))
    outgoing = not incoming and bool(re.search(r"заплат\w*|потрат\w*|списан\w*|расход\w*|платеж\w*", normalized))
    direction = "incoming" if incoming else "outgoing" if outgoing else "all"
    rows = get_transactions(counterparty=name, tx_type=None if direction == "all" else direction, limit=500)["transactions"]
    years = sorted(
        {int(row["date"][:4]) for row in rows if int(row["date"][5:7]) == month_number},
        reverse=True,
    )
    month_names = (
        "январь", "февраль", "март", "апрель", "май", "июнь",
        "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
    )
    month_name = month_names[month_number - 1]
    if not years:
        return None, (
            f"В выписке нет совпадений по контрагенту «{name}» за {month_name} "
            f"при направлении «{direction}». Можно изменить период или фильтры.",
            ["Проверены операции по указанному контрагенту и месяцу; совпадений нет."],
        )
    flow = {
        "query": query,
        "counterparty": name,
        "month": month_number,
        "month_name": month_name,
        "direction": direction,
        "years": years,
    }
    options = "\n".join(f"{index}. {year}" for index, year in enumerate(years, 1))
    return flow, (
        f"За какой год показать операции по «{name}» за {month_name}?\n{options}",
        ["Найдены годы с операциями по выбранному контрагенту и месяцу; период пока не выбран."],
    )


def analytics_year_result(flow: dict, answer: str) -> tuple[str, list[str], dict | None]:
    choice = re.fullmatch(r"\s*(\d{1,4})\s*[.!]?\s*", answer)
    selected_year = None
    if choice:
        value = int(choice[1])
        selected_year = flow["years"][value - 1] if 1 <= value <= len(flow["years"]) else (
            value if value in flow["years"] else None
        )
    if selected_year is None:
        options = "\n".join(f"{index}. {year}" for index, year in enumerate(flow["years"], 1))
        return (
            f"Выберите год номером или укажите его полностью:\n{options}",
            ["Список доступных годов сохранён; банковское состояние не менялось."],
            flow,
        )
    month = flow["month"]
    start = date(selected_year, month, 1)
    end = date(selected_year, month, monthrange(selected_year, month)[1])
    direction = flow["direction"]
    result = get_transactions(
        period=f"{start.isoformat()} {end.isoformat()}",
        counterparty=flow["counterparty"],
        tx_type=None if direction == "all" else direction,
        limit=500,
    )
    rows = result["transactions"]
    if not rows:
        return (
            f"В выписке нет совпадений по «{flow['counterparty']}» за "
            f"{flow['month_name']} {selected_year}. Фильтры: {direction}, "
            f"{start.isoformat()}–{end.isoformat()}. Можно выбрать другой год или изменить фильтры.",
            ["Проверены операции по выбранному году, месяцу, контрагенту и направлению; совпадений нет."],
            None,
        )
    lines = [
        f"• {row['date']} — {row['name']}: "
        f"{'+' if row['amount_minor'] > 0 else '−'}"
        f"{format_amount(abs(row['amount_minor'])).replace('BYN', row['currency'])}"
        for row in rows
    ]
    totals = result["totals"]
    totals_text = "\n".join(
        f"Итого {code}: поступило {_money(values['incoming_minor'], code)}, "
        f"списано {_money(values['outgoing_minor'], code)}."
        for code, values in totals.items()
    )
    return (
        f"Операции за {flow['month_name']} {selected_year} по «{flow['counterparty']}»:\n"
        + "\n".join(lines) + "\n\n" + totals_text,
        [
            f"Показаны проведённые операции за {start.isoformat()}–{end.isoformat()}.",
            "Итоги рассчитаны из строк выписки отдельно по валютам.",
        ],
        None,
    )


AVAILABLE_MONTHS_QUERY = re.compile(
    r"\b(?:в\s+каких|за\s+какие|какие)\s+месяц\w*\b|\bза\s+какие\s+периоды\b"
)


def available_operation_months(query: str) -> tuple[str, list[str]]:
    currency = _currency(query)
    year = re.search(r"\b20\d{2}\b", query)
    incoming = bool(re.search(r"поступлен|зачислен|входящ", query))
    outgoing = bool(re.search(r"плат[её]ж|списан|расход|исходящ", query))
    period = f"{year.group()}-01-01 {year.group()}-12-31" if year else None
    tx_type = "incoming" if incoming and not outgoing else "outgoing" if outgoing and not incoming else "both"
    months = get_transactions(period=period, currency=currency, tx_type=tx_type, limit=500)["months"]
    steps = ["Доступные месяцы рассчитаны по датам проведённых операций в выписке."]
    if not months:
        return "В выписке нет операций по этим условиям. Можно проверить другой год или валюту.", steps
    names = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август",
             "сентябрь", "октябрь", "ноябрь", "декабрь")
    title = ("Исходящие платежи были" if outgoing and not incoming
             else "Поступления были" if incoming and not outgoing else "Операции были")
    labels = ", ".join(f"{names[int(month[5:7]) - 1]} {month[:4]}" for month in months)
    return f"{title} в следующие месяцы: {labels}. Хотите сводку за один из них?", steps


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
    comparison = compare_transactions(
        " ".join(day.isoformat() for day in first),
        " ".join(day.isoformat() for day in second),
        currency=_currency(query),
        account_reference=get_bank_state()["account"]["reference"] if not _currency(query) else None,
    )
    lines = []
    for code, difference in sorted(comparison["differences"].items()):
        left = comparison["first_totals"].get(code, {})
        right = comparison["second_totals"].get(code, {})
        lines.append(
            f"• {code}: поступления {_money(left.get('incoming_minor', 0), code)} "
            f"и {_money(right.get('incoming_minor', 0), code)} "
            f"(разница между первым и вторым периодом {_money(difference['incoming_minor'], code)}). "
            f"Списания {_money(left.get('outgoing_minor', 0), code)} и "
            f"{_money(right.get('outgoing_minor', 0), code)} "
            f"(разница {_money(difference['outgoing_minor'], code)})."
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
    currency = _currency(query)
    bank = get_bank_state()
    grouped = get_transactions(
        period=" ".join(day.isoformat() for day in period),
        tx_type="outgoing", currency=currency,
        account_reference=bank["account"]["reference"] if not currency else None,
        group_by="counterparty" if by_recipient else "category", limit=500,
    )["groups"]
    lines = [
        f"• {item['name']} — {_money(item['amount_minor'], code)}"
        for code, values in grouped.items() for item in values[:3]
    ]
    heading = f"Крупнейшие расходы с {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y}."
    return (heading + "\n\n" + ("\n".join(lines) or "Списаний за этот период нет."),
            ["Списания из выписки сгруппированы отдельно по валютам."])


def _accounts(accounts: list[dict]) -> str:
    return "\n".join(
        f"• {item['label']} {item['reference']} — {_money(item['balance_minor'], item['currency'])}"
        for item in accounts
    ) or "Счета с такими параметрами отсутствуют."


def forecast_reply() -> tuple[str, list[str]]:
    forecast = get_monthly_forecast_data()
    account = forecast["account"]
    debts, end = forecast["scheduled"], forecast["to"]
    balance = account["balance_minor"]
    reserve = account.get("minimum_balance_minor", 0)
    steps = ["Взяли текущий остаток основного счёта в BYN.", "Проверили календарь известных списаний до конца месяца."]
    if not debts:
        reserve_text = f" Установлен минимальный остаток {format_amount(reserve)}." if reserve else ""
        return (
            f"Сейчас доступно {format_amount(balance)}. В календаре обязательств до {end} нет будущих списаний, "
            "поэтому проверить, хватит ли денег на все расходы, по этим данным нельзя." + reserve_text,
            steps,
        )
    total = forecast["scheduled_total_minor"]
    remaining = forecast["projected_balance_minor"]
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


def forecast_scenario_arguments(query: str) -> dict:
    normalized = query.casefold().replace("ё", "е")
    today = date.today()
    if "до конца месяца" in normalized:
        days = monthrange(today.year, today.month)[1] - today.day + 1
    elif re.search(r"следующ\w*\s+недел", normalized):
        days = 14
    else:
        day_match = re.search(r"через\s+(\d{1,3})\s+дн", normalized)
        days = min(366, int(day_match[1]) + 1) if day_match else (
            monthrange(today.year, today.month)[1] - today.day + 1
        )

    amount_pattern = re.compile(
        rf"(?P<amount>{AMOUNT_NUMBER})(?:\s*(?P<currency>byn|rub|eur|usd|руб\w*|евро|доллар\w*))?",
        re.IGNORECASE,
    )
    matches = list(amount_pattern.finditer(normalized))
    currency_prefixes = (
        ("byn", "BYN"), ("rub", "RUB"), ("руб", "RUB"),
        ("eur", "EUR"), ("евро", "EUR"), ("usd", "USD"), ("доллар", "USD"),
    )
    default_currency = next(
        (code for match in matches if match["currency"]
         for prefix, code in currency_prefixes if match["currency"].casefold().startswith(prefix)),
        "BYN",
    )
    expenses = []
    for match in matches:
        raw_amount = match["amount"].replace(" ", "").replace("\u00a0", "").replace("\u202f", "").replace(",", ".")
        amount = Decimal(raw_amount)
        if amount == amount.to_integral_value() and 1900 <= amount <= 2099:
            continue
        prefix = normalized[max(0, match.start() - 48):match.start()]
        suffix = normalized[match.end():match.end() + 48]
        context = prefix + " " + suffix
        if re.search(r"\b20\d{2}[-/.]\d{1,2}", context) or re.search(r"\b\d{1,3}\s+дн", context):
            continue
        explicit_currency = match["currency"]
        if not explicit_currency and not re.search(
            r"на\s*$|(?:сч[её]т|закупк|аренд|покупк|оплат|плат[её]ж|расход|потрат|ещ[её]|и)\w*\s*$",
            prefix,
        ):
            continue
        currency = default_currency
        if explicit_currency:
            unit = explicit_currency.casefold()
            currency = ("BYN" if unit.startswith("byn") else "RUB" if unit.startswith(("rub", "руб"))
                        else "EUR" if unit.startswith(("eur", "евро")) else "USD")

        description_match = re.match(r"\s+(?:за|для)\s+([^,.!?]+)", suffix)
        if description_match:
            description = description_match[1].strip()
        else:
            label = re.search(r"(сч[её]т|закупк\w*|аренд\w*|покупк\w*|плат[её]ж\w*|поставк\w*)\s*(?:на\s*)?$", prefix)
            description = label[1].strip() if label else "Гипотетический расход"

        timing = re.search(r"через\s+(\d{1,3})\s+дн", context)
        offset = min(366, int(timing[1])) if timing else (
            7 if re.search(r"следующ\w*\s+недел", context) else
            1 if "завтра" in context else 0
        )
        expenses.append({
            "amount": int(amount) if amount == amount.to_integral_value() else float(amount),
            "currency": currency,
            "description": description[:100],
            "days_from_now": offset,
        })
    if expenses:
        days = min(366, max(days, max(item["days_from_now"] for item in expenses) + 1))
    return {"days": days, "hypothetical_expenses": expenses}


def format_cashflow_scenario(result: dict) -> tuple[str, list[str]]:
    projected = result["projected_balance_minor"]
    signed_projected = ("−" if projected < 0 else "") + format_amount(abs(projected))
    if projected < 0:
        conclusion = f"Вывод с цифрами: средств не хватит; расчётный кассовый разрыв — {format_amount(-projected)}."
    elif result["warnings"]:
        conclusion = f"Вывод с цифрами: формально средств хватит, но остаток будет {signed_projected}."
    else:
        conclusion = f"Вывод с цифрами: средств хватит; расчётный остаток — {signed_projected}."

    facts = [
        f"Период: {result['from']} — {result['to']} ({result['days']} дн.).",
        f"Текущая ликвидность счетов: {format_amount(result['total_liquid_minor'])} в эквиваленте BYN.",
    ]
    for account in result["accounts"]:
        original = format_amount(account["balance_minor"]).replace("BYN", account["currency"])
        facts.append(
            f"{account['reference']}: {original}; эквивалент {format_amount(account['byn_equivalent_minor'])}."
        )
    facts.append(
        f"Известные обязательные списания: {format_amount(result['scheduled_total_minor'])}."
    )
    if result["scheduled"]:
        facts.extend(
            f"{item['date']} — {item['name']}: {format_amount(item['amount_minor'])}."
            for item in result["scheduled"]
        )
    elif result["obligations_configured"]:
        facts.append("В списке обязательных платежей на этот период нет совпадений.")
    else:
        facts.append(
            "Список обязательных платежей на этот месяц пуст: прогноз неполный, "
            "расходы не добавлялись автоматически."
        )
    if result["hypothetical_expenses"]:
        facts.append(
            f"Гипотетические расходы: {format_amount(result['hypothetical_total_minor'])} в эквиваленте BYN."
        )
        facts.extend(
            f"{item['description']}: {format_amount(item['amount_minor']).replace('BYN', item['currency'])}"
            + (f" (эквивалент {format_amount(item['byn_equivalent_minor'])})" if item["currency"] != "BYN" else "")
            + f", через {item['days_from_now']} дн."
            for item in result["hypothetical_expenses"]
        )
    if result["excluded_expenses"]:
        facts.append("За пределами горизонта не учтены:")
        facts.extend(
            f"{item['description']}: {format_amount(item['amount_minor']).replace('BYN', item['currency'])}, "
            f"через {item['days_from_now']} дн."
            for item in result["excluded_expenses"]
        )
    if result["warnings"]:
        facts.extend("Предупреждение: " + warning for warning in result["warnings"])
    facts.append(f"Расчётный остаток: {signed_projected}.")
    assumptions = result["assumptions"]
    reply = (
        conclusion + "\n\nФакты из счетов и выписки:\n"
        + "\n".join("• " + item for item in facts)
        + "\n\nДопущения и каких данных не хватает:\n"
        + "\n".join("• " + item for item in assumptions)
    )
    steps = [
        "Сверены остатки всех счетов и приведены к BYN по расчётным условиям обмена.",
        "Проверен список обязательных платежей, внесённых на этот месяц.",
        f"Учтены гипотетические расходы: {len(result['hypothetical_expenses'])}.",
        "Сравнен расчётный остаток с нулём и безопасным порогом.",
    ]
    steps.extend("Предупреждение: " + warning for warning in result["warnings"])
    steps.extend("Допущение: " + assumption for assumption in assumptions)
    if not result["obligations_configured"]:
        steps.append("Список обязательных платежей не настроен; расчёт не включает неизвестные расходы.")
    return reply, steps


def forecast_scenario_reply(query: str) -> tuple[str, list[str]]:
    result = analyze_cashflow_forecast(**forecast_scenario_arguments(query))
    return format_cashflow_scenario(result)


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
        steps.append("Реквизиты взяты из данных основного счёта.")
    elif overview or asks_accounts or (asks_balance and not asks_rates):
        if overview:
            facts.append(f"Владелец: {bank['account']['owner']}.")
        facts.append(_accounts(accounts))
        steps.append("Проверены доступные счета и остатки.")
    if overview or asks_payments:
        statuses = {
            "awaiting": r"на подписи|ожида",
            "draft": r"черновик",
            "cancelled": r"отмен[её]н",
            "completed": r"провед[её]н",
        }
        selected = {status for status, pattern in statuses.items() if re.search(pattern, query)}
        number = re.search(r"(?:№|номер)\s*([0-9]{1,9})", query)
        payment_result = get_payments(
            statuses=selected,
            number=int(number[1]) if number else None,
            amount_minor=amount,
            limit=500,
        )
        payments = payment_result["payments"]
        if overview:
            summary = payment_result["by_status"]
            facts.append("Поручения — " + (
                ", ".join(f"{values['count']} ({STATUS_NAMES[key]})" for key, values in summary.items())
                or "список пуст"
            ) + ".")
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
        if payment_result["count"] > 8 and not overview:
            facts.append(
                f"Показано 8 из {payment_result['count']} поручений. Полный список в разделе «Расчёты»."
            )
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
        else:
            direction = "incoming" if incoming and not outgoing else "outgoing" if outgoing and not incoming else "both"
            filters = OperationFilters(period, alias, frozenset(categories), direction, currency, amount,
                                       reference_value, aggregate, limit)
        if operation_state is not None:
            operation_state.append(filters)
        transaction_result = get_transactions(
            period=" ".join(day.isoformat() for day in period) if period else None,
            counterparty=alias,
            category=next(iter(categories)) if len(categories) == 1 else None,
            categories=categories,
            tx_type="incoming" if incoming and not outgoing else
                    "outgoing" if outgoing and not incoming else "both",
            currency=currency,
            limit=500,
            account_reference=reference_value,
            amount_minor=amount,
        )
        rows = [
            (item, item["currency"], item["account_reference"])
            for item in transaction_result["transactions"]
        ]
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
        if alias:
            steps.append("Операции отфильтрованы по контрагенту из справочника.")
        if amount is not None:
            steps.append("Проверено точное совпадение суммы операции.")
        if aggregate and rows:
            totals = transaction_result["totals"]
            facts.append("\n".join(
                line
                for code, values in totals.items()
                for line in (
                    f"Поступления: {_money(values['incoming_minor'], code)}."
                    if values["incoming_minor"] else "",
                    f"Списания: {_money(values['outgoing_minor'], code)}."
                    if values["outgoing_minor"] else "",
                )
                if line
            ))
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
        ) or "Курс для этой валюты не указан.")
        steps.append("Использована таблица курсов обмена в BYN.")
    return "\n\n".join(fact for fact in facts if fact), steps
