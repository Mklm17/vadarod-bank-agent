"""Выдуманная история демобанка, создаваемая заново при запуске."""

from calendar import monthrange
from datetime import date
from random import SystemRandom


SUPPLIERS = {
    "демокурьер": ("Демокурьер", "Доставка тиража"),
    "демопринт": ("Демопринт", "Печать буклетов"),
    "демотара": ("Демотара", "Упаковка продукции"),
    "демолиния": ("Демолиния", "Связь для мастерской"),
    "демосклад": ("Демосклад", "Доставка материалов"),
    "демобумага": ("Демобумага", "Оплата материалов"),
}
CLIENTS = ("Демосезон", "Демотираж", "Демолист")


def demo_counterparties() -> dict:
    directory = [(alias, name) for alias, (name, _) in SUPPLIERS.items()]
    directory.extend((name.casefold(), name) for name in CLIENTS)
    return {
        alias: {
            "name": f"ООО «{name}»",
            "reference": f"DEMO-BYN-{number:04d}",
            "unp": f"DEMO-UNP-{number:03d}",
            "bic": "DEMO-BIC",
            "category": "Поставщики" if alias in SUPPLIERS else "Прочие списания",
        }
        for number, (alias, name) in enumerate(directory, 101)
    }


def generate_history(counterparties: dict) -> tuple[list[dict], list[dict]]:
    rng = SystemRandom()
    document_ids = iter(rng.sample(range(1000, 9000), 174))
    invoices = iter(rng.sample(range(10000, 99999), 210))
    amounts = iter(rng.sample(range(1500, 350000), 174))
    payments, operations = [], []
    aliases = tuple(SUPPLIERS)

    def add_payment(alias: str, day: date, status: str) -> None:
        recipient = counterparties[alias]
        purpose = f"{SUPPLIERS[alias][1]} по счёту № {next(invoices)}"
        document = {
            **recipient,
            "id": str(next(document_ids)),
            "date": day.isoformat(),
            "purpose": purpose,
            "amount_minor": next(amounts),
            "status": status,
        }
        payments.append(document)
        if status == "completed":
            operations.append({
                "payment_id": document["id"],
                "date": document["date"],
                "name": document["name"],
                "purpose": purpose,
                "category": document["category"],
                "amount_minor": -document["amount_minor"],
            })

    for month in (9, 10, 11):
        days = monthrange(2026, month)[1]
        for index in range(48):
            add_payment(aliases[index % len(aliases)], date(2026, month, rng.randint(1, days)), "completed")
        for index in range(12):
            operations.append({
                "date": date(2026, month, rng.randint(1, days)).isoformat(),
                "name": f"ООО «{CLIENTS[index % len(CLIENTS)]}»",
                "purpose": f"Оплата заказа № {next(invoices)}",
                "category": "Выручка",
                "amount_minor": rng.randint(40000, 410000),
            })

    for status, count in (("awaiting", 12), ("draft", 10), ("cancelled", 8)):
        for index in range(count):
            add_payment(aliases[index % len(aliases)], date(2026, 11, rng.randint(24, 30)), status)
    return payments, operations
