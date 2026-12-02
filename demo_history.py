"""Выдуманная история демобанка, создаваемая заново при запуске."""

from calendar import monthrange
from datetime import date
from random import SystemRandom


SUPPLIERS = {
    "рандтранс": ("РандТранс", "Доставка тиража"),
    "полиграфсервис": ("ПолиграфСервис", "Печать буклетов"),
    "упакбел": ("УпакБел", "Упаковка продукции"),
    "теленет": ("ТелеНет", "Связь для мастерской"),
    "логистикплюс": ("ЛогистикПлюс", "Доставка материалов"),
    "бумторг": ("БумТорг", "Оплата материалов"),
}
CLIENTS = ("БелМаркет", "ТоргСезон", "ПромЛист")
CONTACTS = (
    "Кулик Андрей Сергеевич", "Ромашко Ирина Павловна", "Дубовик Павел Олегович",
    "Жукова Светлана Игоревна", "Лещенко Виктор Михайлович", "Астапенко Дарья Юрьевна",
    "Гриневич Олег Николаевич", "Пашкевич Мария Андреевна", "Савчук Илья Дмитриевич",
)
STREETS = (
    "ул. Заводская, 14", "ул. Толстого, 6", "пр-т Победителей, 21", "ул. Кальварийская, 9",
    "ул. Машиностроителей, 17", "ул. Притыцкого, 62", "ул. Гурского, 30",
    "ул. Бирюзова, 4", "ул. Кнорина, 12",
)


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
            "contact": CONTACTS[(number - 101) % len(CONTACTS)],
            "phone": f"+375 (17) 2{number:03d}-{number % 90 + 10:02d}-{number % 80 + 10:02d}",
            "address": f"г. Минск, {STREETS[(number - 101) % len(STREETS)]}",
            "contract": f"Договор № {number}-2026",
            "status": "Активный",
            "since": f"202{number % 5 + 1}-0{number % 9 + 1}-1{number % 9}",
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
