"""Локальные сценарии чата на вымышленных данных."""

from bank_mock import format_amount, get_bank_state


def reply_to(message: str) -> tuple[str, list[str]]:
    query = message.casefold()
    asks_balance = any(word in query for word in ("баланс", "остаток", "денег на"))
    asks_rent = "аренд" in query
    asks_payment = any(word in query for word in ("переведи", "оплати", "создай платёж",
                                                  "создай платеж", "подтверди", "спиши"))
    if asks_payment:
        return (
            "В этой версии можно посмотреть пример платёжного поручения в разделе «Платежи».",
            [],
        )

    replies = []
    steps = []
    bank = get_bank_state()
    if asks_balance:
        replies.append(f"На расчётном счёте доступно {format_amount(bank['account']['balance_minor'])}.")
        steps.append("Получен доступный остаток расчётного счёта из демобанка.")
    if asks_rent:
        rent = [item for item in bank["operations"] if item["category"] == "Аренда"]
        total = sum(-item["amount_minor"] for item in rent)
        replies.append(f"Расходы на аренду по демовыписке — {format_amount(total)}.")
        steps.append("Просмотрена демовыписка и просуммированы списания в категории «Аренда».")
    if not replies:
        return ("Демочат на связи. Спросите про баланс счёта или расходы на аренду.", [])
    return " ".join(replies), steps
