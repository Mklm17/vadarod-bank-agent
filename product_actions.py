"""Расчёты и изменения для продуктов демобанка."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from bank_mock import DEMO_RATES, DEPOSIT_OFFERS, DemoBank, PaymentError, format_amount, scheduled_debits

ProductKind = Literal["exchange", "transfer", "loan_repayment", "deposit_opening", "card_status", "minimum_balance"]


@dataclass(frozen=True)
class ProductOrder:
    type: ProductKind
    target: str
    amount_minor: int = 0
    direction: str = ""


@dataclass(frozen=True)
class AccountMovement:
    account: str
    currency: str
    balance_before_minor: int
    change_minor: int


@dataclass(frozen=True)
class ProductPlan:
    title: str
    details: tuple[str, ...]
    movements: tuple[AccountMovement, ...] = ()
    updates: tuple[tuple[str, str | int | None], ...] = ()
    reserve_minor: int = 0


def _money(minor: int, currency: str = "BYN") -> str:
    return format_amount(minor).replace("BYN", currency)


def _round_minor(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _find(items: list[dict] | tuple[dict, ...], key: str, value: str, label: str) -> dict:
    found = next((item for item in items if item[key] == value), None)
    if found is None:
        raise PaymentError(404, f"{label} не найден. Проверьте данные в разделе приложения.")
    return found


def _movement(account: dict, delta: int, reserve: int = 0) -> AccountMovement:
    balance = account["balance_minor"]
    if balance + delta < 0:
        raise PaymentError(409, f"Доступно {_money(balance, account['currency'])} на счёте {account['reference']}.")
    if balance + delta < reserve:
        raise PaymentError(409, f"Нужно сохранить резерв {_money(reserve, account['currency'])}.")
    return AccountMovement(account["reference"], account["currency"], balance, delta)


def exchange(bank: DemoBank, order: ProductOrder, reserve: int) -> ProductPlan:
    if order.direction not in ("buy", "sell") or order.target not in ("EUR", "RUB"):
        raise PaymentError(422, "Выберите покупку или продажу EUR либо RUB. Для USD в демо нет счёта.")
    foreign = _find(bank.other_accounts, "currency", order.target, "Валютный счёт")
    rate = _find(DEMO_RATES, "currency", order.target, "Демокурс")
    buying = order.direction == "buy"
    quote = rate["sell" if buying else "buy"]
    byn = _round_minor(Decimal(order.amount_minor) * Decimal(quote.replace(",", ".")) / rate["units"])
    if byn <= 0:
        raise PaymentError(422, "После округления сумма в BYN меньше одной копейки. Увеличьте сумму.")
    primary = _movement(bank.account, -byn if buying else byn, reserve if buying else 0)
    foreign_movement = _movement(foreign, order.amount_minor if buying else -order.amount_minor)
    return ProductPlan(
        "Покупка валюты" if buying else "Продажа валюты",
        (f"Демокурс {quote} BYN за {rate['units']} {order.target}", "Комиссия 0,00 BYN"),
        (primary, foreign_movement), reserve_minor=reserve if buying else 0,
    )


def transfer(bank: DemoBank, order: ProductOrder, reserve: int) -> ProductPlan:
    if order.direction not in ("to_card", "from_card"):
        raise PaymentError(422, "Выберите направление перевода между расчётным и карточным счетами BYN.")
    card = _find(bank.other_accounts, "reference", "DEMO-BYN-4815", "Карточный счёт")
    to_card = order.direction == "to_card"
    delta = -order.amount_minor if to_card else order.amount_minor
    return ProductPlan("Перевод между своими счетами", (),
                       (_movement(bank.account, delta, reserve if to_card else 0), _movement(card, -delta)),
                       reserve_minor=reserve if to_card else 0)


def loan_repayment(bank: DemoBank, order: ProductOrder, reserve: int) -> ProductPlan:
    loan = _find(bank.credits, "id", order.target, "Кредит")
    if order.amount_minor > loan["outstanding_minor"]:
        raise PaymentError(409, f"Основной долг составляет {_money(loan['outstanding_minor'])}.")
    remaining = loan["outstanding_minor"] - order.amount_minor
    updates = (("outstanding_minor", remaining),)
    if remaining == 0:
        updates += (("status", "Погашен"), ("next_payment", None), ("next_payment_minor", 0))
    return ProductPlan(
        "Досрочное погашение основного долга",
        (f"{loan['product']} · {loan['id']}", f"Основной долг после выплаты {_money(remaining)}",
         "В демосценарии начисленные проценты и график при частичном погашении не пересчитываются."),
        (_movement(bank.account, -order.amount_minor, reserve),), updates, reserve,
    )


def deposit_opening(bank: DemoBank, order: ProductOrder, reserve: int, today: date) -> ProductPlan:
    offer = _find(DEPOSIT_OFFERS, "id", order.target, "Депозитное предложение")
    if order.target not in ("stable", "savings"):
        raise PaymentError(422, "Для открытия в демо выберите «Стабильный» или «Накопительный».")
    minimum = int(offer["min_amount"].removeprefix("от ").removesuffix(" BYN").replace(" ", "")) * 100
    if order.amount_minor < minimum:
        raise PaymentError(422, f"Минимальная сумма по предложению {_money(minimum)}.")
    months = int(offer["term"].split()[0])
    annual_rate = Decimal(offer["rate"].split("%")[0].replace(",", ".")) / 100
    year_offset, zero_month = divmod(today.month - 1 + months, 12)
    year, month = today.year + year_offset, zero_month + 1
    maturity = date(year, month, min(today.day, monthrange(year, month)[1])).isoformat()
    interest = _round_minor(order.amount_minor * annual_rate * months / 12)
    updates = (
        ("product", "Депозит " + offer["title"]), ("amount_minor", order.amount_minor),
        ("rate", offer["rate"]), ("opened", today.isoformat()), ("maturity", maturity),
        ("interest_minor", interest), ("status", "Действующий"), ("auto_renewal", "Нет"),
    )
    return ProductPlan(
        "Открытие депозита",
        (f"{offer['title']} · {offer['rate']} · {offer['term']}", f"Окончание {maturity}",
         f"Расчётный доход без капитализации {_money(interest)}"),
        (_movement(bank.account, -order.amount_minor, reserve),), updates, reserve,
    )


def card_status(bank: DemoBank, order: ProductOrder, today: date) -> ProductPlan:
    card = _find(bank.cards, "id", order.target, "Карта")
    if order.direction not in ("block", "unblock"):
        raise PaymentError(422, "Выберите блокировку или разблокировку карты.")
    block = order.direction == "block"
    status = "Заблокирована" if block else "Активна"
    if card["status"] == status:
        raise PaymentError(409, f"Текущий статус карты: {status.lower()}.")
    month, year = map(int, card["expires"].split("/"))
    if not block and (2000 + year, month) < (today.year, today.month):
        raise PaymentError(409, "Срок действия карты истёк. Выберите действующую карту.")
    return ProductPlan("Блокировка карты" if block else "Разблокировка карты",
                       (card["title"] + " " + card["number"], f"{card['status']} → {status}"),
                       updates=(("status", status),))


def build_product_plan(bank: DemoBank, order: ProductOrder, today: date) -> ProductPlan:
    if order.type == "card_status":
        return card_status(bank, order, today)
    if order.type == "minimum_balance":
        if not 0 <= order.amount_minor <= 99_999_999_999:
            raise PaymentError(422, "Проверьте сумму минимального остатка.")
        return ProductPlan("Изменение минимального остатка",
                           (bank.account["reference"],
                            f"{_money(bank.minimum_balance_minor)} → {_money(order.amount_minor)}",
                            "Списание со счёта не требуется."),
                           updates=(("minimum_balance_minor", order.amount_minor),))
    if not 0 < order.amount_minor <= 99_999_999_999:
        raise PaymentError(422, "Введите положительную сумму в валюте операции.")
    scheduled, _ = scheduled_debits()
    reserve = max(sum(row["amount_minor"] for row in scheduled), bank.minimum_balance_minor)
    if order.type == "deposit_opening":
        return deposit_opening(bank, order, reserve, today)
    return PRODUCT_HANDLERS[order.type](bank, order, reserve)


PRODUCT_HANDLERS = {"exchange": exchange, "transfer": transfer, "loan_repayment": loan_repayment}


def apply_product_plan(bank: DemoBank, order: ProductOrder, plan: ProductPlan, action_id: str, today: date) -> None:
    accounts = {row["reference"]: row for row in (bank.account, *bank.other_accounts)}
    for move in plan.movements:
        accounts[move.account]["balance_minor"] += move.change_minor
        ledger = bank.operations if move.account == bank.account["reference"] else bank.other_operations.setdefault(move.account, [])
        ledger.insert(0, {"date": today.isoformat(), "name": plan.title, "purpose": " · ".join(plan.details) or plan.title,
                          "category": plan.title, "amount_minor": move.change_minor, "action_id": action_id})
    if order.type == "loan_repayment":
        _find(bank.credits, "id", order.target, "Кредит").update(plan.updates)
    elif order.type == "card_status":
        _find(bank.cards, "id", order.target, "Карта").update(plan.updates)
    elif order.type == "deposit_opening":
        number = "DEP-DEMO-" + action_id[:8]
        bank.deposits.insert(0, {"id": number, "reference": "DEMO-" + number, **dict(plan.updates)})
    elif order.type == "minimum_balance":
        bank.minimum_balance_minor = order.amount_minor
