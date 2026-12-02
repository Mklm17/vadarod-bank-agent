"""Вымышленные данные для демонстрации бизнес-банка."""

import re
import uuid
from calendar import monthrange
from collections import OrderedDict
from copy import deepcopy
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from threading import Lock
from uuid import uuid4

from audit import SESSION, record
from demo_history import demo_counterparties, generate_history

ACCOUNT = {
    "label": "Расчётный счёт",
    "owner": "ИП Алексей Ланской",
    "reference": "DEMO-BYN-4812",
    "currency": "BYN",
    "balance_minor": 1248060,
}

OTHER_ACCOUNTS = (
    {"label": "Расчётный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-RUB-4813",
     "currency": "RUB", "balance_minor": 300000},
    {"label": "Расчётный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-EUR-4814",
     "currency": "EUR", "balance_minor": 200000},
    {"label": "Карточный счёт", "owner": ACCOUNT["owner"], "reference": "DEMO-BYN-4815",
     "currency": "BYN", "balance_minor": 30000},
)

DEMO_RATES = (
    {"currency": "USD", "units": 1, "buy": "2,8500", "sell": "2,9100"},
    {"currency": "EUR", "units": 1, "buy": "3,3100", "sell": "3,3900"},
    {"currency": "RUB", "units": 100, "buy": "3,5000", "sell": "3,6200"},
)

DEMO_RECURRING_DEBITS = (
    (20, "Оплата поставщику", 173000),
    (28, "Аренда мастерской", 95000),
)

PAYROLL_EMPLOYEES = (
    {"id": "EMP-001", "number": 1, "name": "Ланская Марина Сергеевна", "position": "Главный бухгалтер",
     "department": "Бухгалтерия", "hire_date": "2021-02-01", "payout_account": "DEMO-BYN-1204",
     "pay_type": "Оклад + премия", "base_minor": 130000, "bonus_minor": 20000,
     "deduction_minor": 5000, "note": "Включая премию за план", "amount_minor": 145000, "included": True},
    {"id": "EMP-002", "number": 2, "name": "Ковалёв Дмитрий Андреевич", "position": "Менеджер по продажам",
     "department": "Продажи", "hire_date": "2022-06-13", "payout_account": "DEMO-BYN-3317",
     "pay_type": "Аванс + основная часть", "base_minor": 140000, "bonus_minor": 10000,
     "deduction_minor": 25000, "note": "Аванс 250 BYN учтён", "amount_minor": 125000, "included": True},
    {"id": "EMP-003", "number": 3, "name": "Савицкая Елена Викторовна", "position": "Дизайнер",
     "department": "Производство", "hire_date": "2023-01-09", "payout_account": "DEMO-BYN-5082",
     "pay_type": "Оклад + премия", "base_minor": 115000, "bonus_minor": 15000,
     "deduction_minor": 20000, "note": "Больничный 3 дня", "amount_minor": 110000, "included": True},
    {"id": "EMP-004", "number": 4, "name": "Борисевич Артём Игоревич", "position": "Печатник",
     "department": "Производство", "hire_date": "2022-09-05", "payout_account": "DEMO-BYN-7741",
     "pay_type": "Почасовая", "base_minor": 111000, "bonus_minor": 8000,
     "deduction_minor": 21000, "note": "148 часов × 7,50 BYN", "amount_minor": 98000, "included": True},
    {"id": "EMP-005", "number": 5, "name": "Новик Ольга Петровна", "position": "Кладовщик",
     "department": "Логистика", "hire_date": "2024-03-18", "payout_account": "DEMO-BYN-6620",
     "pay_type": "Оклад", "base_minor": 90000, "bonus_minor": 0,
     "deduction_minor": 5000, "note": "Удержание за аванс", "amount_minor": 85000, "included": True},
    {"id": "EMP-006", "number": 6, "name": "Тарасевич Сергей Николаевич", "position": "Курьер",
     "department": "Логистика", "hire_date": "2024-11-11", "payout_account": "DEMO-BYN-2198",
     "pay_type": "Сдельная / проектная", "base_minor": 68000, "bonus_minor": 12000,
     "deduction_minor": 4000, "note": "Доплата за срочные доставки", "amount_minor": 76000, "included": True},
    {"id": "EMP-007", "number": 7, "name": "Мельникова Дарья Павловна", "position": "Специалист по закупкам",
     "department": "Снабжение", "hire_date": "2025-02-03", "payout_account": "DEMO-BYN-9086",
     "pay_type": "Аванс + основная часть", "base_minor": 102000, "bonus_minor": 9000,
     "deduction_minor": 11000, "note": "Основная часть после аванса", "amount_minor": 100000, "included": True},
    {"id": "EMP-008", "number": 8, "name": "Гончаров Павел Ильич", "position": "Верстальщик",
     "department": "Производство", "hire_date": "2025-08-19", "payout_account": "DEMO-BYN-4432",
     "pay_type": "Сдельная / проектная", "base_minor": 72000, "bonus_minor": 18000,
     "deduction_minor": 5000, "note": "Макеты для ноябрьского тиража", "amount_minor": 85000, "included": True},
)

PAYROLL = {
    "registry": "Реестр № 12",
    "status": "draft",
    "employees": list(PAYROLL_EMPLOYEES),
    "certificates": (
        {"id": "tax-certificate", "title": "Об исполнении налоговых обязательств",
         "document": "Образец DEMO-01", "issued": "2026-12-01", "valid_until": "2027-03-01",
         "status": "Доступна"},
        {"id": "fund-certificate", "title": "Об отсутствии обязательств перед Фондом",
         "document": "Образец DEMO-02", "issued": "2026-12-01", "valid_until": "2027-03-01",
         "status": "Доступна"},
    ),
    "salary_project": "Демореестр",
    "salary_project_info": {
        "status": "Не подключён",
        "bank": "СберБизнес Беларусь",
        "employees": 6,
        "payout_day": "5-е число месяца",
        "note": "Доступен демореестр со списком сотрудников и суммами выплат.",
    },
}

CREDIT_LINES = (
    {"id": "CR-2026-014", "product": "Оборотный кредит «Бизнес-Оборот»",
     "amount_minor": 5000000, "outstanding_minor": 3125000, "rate": "11,5% годовых",
     "term": "24 месяца", "opened": "2026-03-15", "maturity": "2028-03-15",
     "next_payment": "2026-12-15", "next_payment_minor": 312500,
     "status": "Действующий", "purpose": "Пополнение оборотных средств"},
    {"id": "CR-2025-087", "product": "Инвестиционный кредит «Развитие»",
     "amount_minor": 12000000, "outstanding_minor": 8400000, "rate": "10,9% годовых",
     "term": "36 месяцев", "opened": "2025-09-01", "maturity": "2028-09-01",
     "next_payment": "2026-12-01", "next_payment_minor": 420000,
     "status": "Действующий", "purpose": "Покупка печатного оборудования"},
    {"id": "CR-2024-052", "product": "Микрокредит «Старт»",
     "amount_minor": 2000000, "outstanding_minor": 0, "rate": "13,5% годовых",
     "term": "12 месяцев", "opened": "2024-06-10", "maturity": "2025-06-10",
     "next_payment": None, "next_payment_minor": 0,
     "status": "Погашен", "purpose": "Запуск направления полиграфии"},
)

CREDIT_OFFERS = (
    {"id": "overdraft", "title": "Овердрафт «Быстрый»", "limit": "до 30 000 BYN",
     "rate": "от 12,9% годовых", "term": "до 12 месяцев", "security": "Без залога",
     "note": "Закрывает кассовые разрывы на расчётном счёте."},
    {"id": "working-capital", "title": "Кредит «Бизнес-Оборот»", "limit": "до 150 000 BYN",
     "rate": "от 11,5% годовых", "term": "до 24 месяцев", "security": "Поручительство",
     "note": "Финансирование закупок материалов и упаковки."},
    {"id": "investment", "title": "Инвестиционный кредит", "limit": "до 500 000 BYN",
     "rate": "от 10,9% годовых", "term": "до 60 месяцев", "security": "Залог оборудования",
     "note": "Покупка техники и расширение производства."},
    {"id": "credit-line", "title": "Возобновляемая кредитная линия", "limit": "до 200 000 BYN",
     "rate": "от 11,9% годовых", "term": "12 месяцев", "security": "Залог товаров в обороте",
     "note": "Лимит восстанавливается по мере погашения."},
)

DEPOSITS = (
    {"id": "DEP-2026-007", "product": "Срочный депозит «Стабильный»",
     "amount_minor": 8000000, "rate": "8,2% годовых", "opened": "2026-07-01",
     "maturity": "2027-01-01", "interest_minor": 328000, "status": "Действующий",
     "auto_renewal": "Нет", "reference": "DEMO-DEP-007"},
    {"id": "DEP-2026-011", "product": "Срочный депозит «Партнёрский»",
     "amount_minor": 4500000, "rate": "7,8% годовых", "opened": "2026-11-01",
     "maturity": "2027-05-01", "interest_minor": 175500, "status": "Действующий",
     "auto_renewal": "Да", "reference": "DEMO-DEP-011"},
    {"id": "DEP-2026-003", "product": "Срочный депозит «Гибкий»",
     "amount_minor": 2500000, "rate": "6,5% годовых", "opened": "2026-04-12",
     "maturity": "2026-10-12", "interest_minor": 81250, "status": "Закрыт",
     "auto_renewal": "Нет", "reference": "DEMO-DEP-003"},
)

DEPOSIT_OFFERS = (
    {"id": "stable", "title": "«Стабильный»", "min_amount": "от 5 000 BYN",
     "rate": "8,2% годовых", "term": "6 месяцев", "payout": "В конце срока",
     "note": "Фиксированная ставка без пополнения и снятия."},
    {"id": "flexible", "title": "«Гибкий»", "min_amount": "от 1 000 BYN",
     "rate": "6,5% годовых", "term": "3 месяца", "payout": "Ежемесячно",
     "note": "Допускается частичное снятие без потери процентов."},
    {"id": "partner", "title": "«Партнёрский»", "min_amount": "от 20 000 BYN",
     "rate": "7,8% годовых", "term": "6 месяцев", "payout": "В конце срока",
     "note": "Автоматическое продление на новый срок."},
    {"id": "savings", "title": "«Накопительный»", "min_amount": "от 500 BYN",
     "rate": "5,9% годовых", "term": "12 месяцев", "payout": "В конце срока",
     "note": "Пополнение без ограничений, снятие — в конце срока."},
)

CARDS = (
    {"id": "card-4815", "title": "Корпоративная карта «Бизнес»", "number": "•• 4815",
     "reference": "DEMO-BYN-4815", "currency": "BYN", "limit_minor": 500000,
     "holder": "Ланской Алексей Викторович", "expires": "09/28", "status": "Активна"},
    {"id": "card-4817", "title": "Корпоративная карта «Бизнес»", "number": "•• 4817",
     "reference": "DEMO-BYN-4815", "currency": "BYN", "limit_minor": 200000,
     "holder": "Ланская Марина Сергеевна", "expires": "03/27", "status": "Активна"},
    {"id": "card-4818", "title": "Корпоративная карта «Бизнес»", "number": "•• 4818",
     "reference": "DEMO-BYN-4815", "currency": "BYN", "limit_minor": 150000,
     "holder": "Ковалёв Дмитрий Андреевич", "expires": "11/26", "status": "Заблокирована"},
)

ORGANIZATION = {
    "name": "ИП Алексей Ланской",
    "short_name": "ИП Ланской А. В.",
    "unp": "DEMO-UNP-777",
    "registration": "Свидетельство о регистрации № DEMO-REG-4812 от 12.03.2019",
    "address": "220089, г. Минск, ул. Демонстрационная, 12, офис 4",
    "director": "Ланской Алексей Викторович",
    "accountant": "Ланская Марина Сергеевна",
    "phone": "+375 (17) 200-48-12",
    "email": "demo@vadarod.example",
    "activity": "Полиграфия, упаковка и доставка тиражей",
}

PAYMENT_TYPES = (
    {"id": "rent", "title": "Аренда помещения", "category": "Аренда",
     "purpose": "Аренда мастерской за ноябрь 2026"},
    {"id": "utilities", "title": "Коммунальные услуги", "category": "Коммунальные",
     "purpose": "Коммунальные услуги за ноябрь 2026"},
    {"id": "communication", "title": "Связь и интернет", "category": "Связь",
     "purpose": "Связь и интернет за ноябрь 2026"},
    {"id": "delivery", "title": "Доставка и логистика", "category": "Поставщики",
     "purpose": "Доставка тиража по заказу № 26"},
    {"id": "printing", "title": "Печать и полиграфия", "category": "Поставщики",
     "purpose": "Печать буклетов по счёту № 41"},
    {"id": "packaging", "title": "Упаковка", "category": "Поставщики",
     "purpose": "Упаковка продукции по счёту № 42"},
    {"id": "materials", "title": "Материалы и сырьё", "category": "Поставщики",
     "purpose": "Оплата материалов по счёту № 18"},
    {"id": "taxes", "title": "Налоги и сборы", "category": "Налоги",
     "purpose": "Налог при УСН за III квартал 2026"},
    {"id": "salary", "title": "Зарплата и выплаты", "category": "Зарплата",
     "purpose": "Зарплата за ноябрь 2026"},
    {"id": "bank_fee", "title": "Банковская комиссия", "category": "Комиссии",
     "purpose": "Комиссия за расчётно-кассовое обслуживание"},
)

PRODUCTS = (
    {"id": "cards", "title": "Корпоративные карты", "card": "Демокарта •• 4815",
     "reference": "DEMO-BYN-4815", "currency": "BYN", "count": len(CARDS),
     "catalog": "Карты бизнеса и связанные счета"},
    {"id": "credit", "title": "Кредиты", "count": len(CREDIT_LINES),
     "catalog": "Оборотное и инвестиционное финансирование"},
    {"id": "deposit", "title": "Депозиты", "count": len(DEPOSITS),
     "catalog": "Срочный депозит для бизнеса"},
)

OTHER_OPERATIONS = {
    "DEMO-RUB-4813": (
        {"date": "2026-11-28", "name": "ООО «Модуль»", "purpose": "Оплата тиража",
         "category": "Выручка", "amount_minor": 300000},
        {"date": "2026-11-21", "name": "ООО «БелМаркет»", "purpose": "Возврат за материалы",
         "category": "Поступления", "amount_minor": 85000},
        {"date": "2026-11-12", "name": "ООО «ЛогистикПлюс»", "purpose": "Доставка образцов",
         "category": "Логистика", "amount_minor": -42000},
    ),
    "DEMO-EUR-4814": (
        {"date": "2026-11-27", "name": "ООО «Модуль»", "purpose": "Оплата заказа",
         "category": "Выручка", "amount_minor": 200000},
        {"date": "2026-11-18", "name": "ООО «ДемоСезон»", "purpose": "Предоплата за бумагу",
         "category": "Поставщики", "amount_minor": -63000},
        {"date": "2026-11-08", "name": "ООО «БелМаркет»", "purpose": "Поступление за упаковку",
         "category": "Выручка", "amount_minor": 122000},
    ),
    "DEMO-BYN-4815": (
        {"date": "2026-12-01", "name": "АЗС «ДемоТопливо»", "purpose": "Топливо для доставки",
         "category": "Транспорт", "amount_minor": -4850},
        {"date": "2026-11-28", "name": "Магазин «ОфисДемо»", "purpose": "Канцелярские товары",
         "category": "Офис", "amount_minor": -2750},
        {"date": "2026-11-25", "name": "ООО «ДемоМедиа»", "purpose": "Реклама тиража",
         "category": "Реклама", "amount_minor": -6800},
        {"date": "2026-11-20", "name": "Перевод с расчётного счёта", "purpose": "Пополнение карточного счёта",
         "category": "Перевод между счетами", "amount_minor": 35000},
        {"date": "2026-11-18", "name": "АЗС «ДемоТопливо»", "purpose": "Топливо для курьера",
         "category": "Транспорт", "amount_minor": -3920},
        {"date": "2026-11-14", "name": "Магазин «ОфисДемо»", "purpose": "Бумага и расходные материалы",
         "category": "Офис", "amount_minor": -3180},
    ),
}

OPERATIONS = [
    {"date": "2026-11-30", "name": "ООО «Модуль»", "purpose": "Оплата по счёту № 31",
     "category": "Выручка", "amount_minor": 280000},
    {"date": "2026-11-28", "name": "ООО «Квартал»", "purpose": "Аренда мастерской за ноябрь",
     "category": "Аренда", "amount_minor": -95000, "payment_id": "013"},
    {"date": "2026-11-27", "name": "ООО «Принтком»", "purpose": "Печать упаковки",
     "category": "Поставщики", "amount_minor": -32000},
    {"date": "2026-11-26", "name": "ООО «Принтком»", "purpose": "Оплата упаковки по счёту № 39",
     "category": "Поставщики", "amount_minor": -48000},
    {"date": "2026-11-25", "name": "ООО «Модуль»", "purpose": "Аванс по заказу № 26",
     "category": "Выручка", "amount_minor": 125000},
    {"date": "2026-11-22", "name": "ООО «Принтком»", "purpose": "Оплата по счёту № 18 за бумагу",
     "category": "Поставщики", "amount_minor": -45000},
    {"date": "2026-11-20", "name": "ООО «Принтком»", "purpose": "Доставка тиража",
     "category": "Поставщики", "amount_minor": -18000},
]

# Категории расходов для чата. Определяются по назначению платежа, а не по контрагенту:
# один поставщик может выставить и печать, и доставку, и счёт за материалы.
EXPENSE_RULES = (
    ("Доставка", ("доставк", "перевозк", "курьер", "логистик")),
    ("Печать", ("печат", "типограф", "полиграф")),
    ("Аренда", ("аренд", "помещен", "офис")),
    ("Упаковка", ("упаковк",)),
    ("Оплата по счетам", ("по счёт", "по счет", "счётам", "счетам", "инвойс")),
)
EXPENSE_CATEGORIES = tuple(name for name, _ in EXPENSE_RULES)


def expense_kind(purpose: str) -> str | None:
    """Категория расхода по назначению платежа; None для доходов и прочих списаний."""
    text = purpose.casefold()
    for name, prefixes in EXPENSE_RULES:
        if any(prefix in text for prefix in prefixes):
            return name
    return None

PAYMENTS = [
    {"id": "014", "date": "2026-12-01", "name": "ООО «Принтком»",
     "purpose": "Оплата упаковки по счёту № 42", "amount_minor": 64000,
     "status": "awaiting", "reference": "DEMO-BYN-7340", "category": "Поставщики",
     "unp": "DEMO-UNP-001", "bic": "DEMO-BIC"},
    {"id": "013", "date": "2026-11-28", "name": "ООО «Квартал»",
     "purpose": "Аренда мастерской за ноябрь", "amount_minor": 95000,
     "status": "completed", "reference": "DEMO-BYN-3921", "category": "Аренда",
     "unp": "DEMO-UNP-002", "bic": "DEMO-BIC"},
    {"id": "015", "date": "2026-12-01", "name": "ООО «ТелеНет»",
     "purpose": "Связь и интернет за ноябрь 2026", "amount_minor": 14500,
     "status": "awaiting", "reference": "DEMO-BYN-0104", "category": "Связь",
     "unp": "DEMO-UNP-104", "bic": "DEMO-BIC"},
    {"id": "016", "date": "2026-12-01", "name": "Инспекция МНС по г. Минску",
     "purpose": "Налог при УСН за III квартал 2026", "amount_minor": 124000,
     "status": "draft", "reference": "DEMO-BYN-9001", "category": "Налоги",
     "unp": "DEMO-UNP-900", "bic": "DEMO-BIC"},
]

LOCK = Lock()


COUNTERPARTIES = {
    "принтком": {"name": "ООО «Принтком»", "reference": "DEMO-BYN-7340",
                 "unp": "DEMO-UNP-001", "bic": "DEMO-BIC", "category": "Поставщики",
                 "contact": "Сидорова Анна Петровна", "phone": "+375 (17) 210-73-40",
                 "address": "г. Минск, ул. Промышленная, 8",
                 "contract": "Договор поставки № 14-2026", "status": "Активный", "since": "2022-04-18"},
    "квартал": {"name": "ООО «Квартал»", "reference": "DEMO-BYN-3921",
                "unp": "DEMO-UNP-002", "bic": "DEMO-BIC", "category": "Аренда",
                "contact": "Мельник Игорь Васильевич", "phone": "+375 (17) 239-21-05",
                "address": "г. Минск, ул. Квартальная, 3",
                "contract": "Договор аренды № 7-2026", "status": "Активный", "since": "2021-11-01"},
    "модуль": {"name": "ООО «Модуль»", "reference": "DEMO-BYN-1765",
               "unp": "DEMO-UNP-003", "bic": "DEMO-BIC", "category": "Поставщики",
               "contact": "Гурская Наталья Олеговна", "phone": "+375 (17) 217-65-12",
               "address": "г. Минск, пр-т Независимости, 44",
               "contract": "Договор поставки № 22-2026", "status": "Активный", "since": "2023-02-10"},
    "имнс": {"name": "Инспекция МНС по г. Минску", "reference": "DEMO-BYN-9001",
             "unp": "DEMO-UNP-900", "bic": "DEMO-BIC", "category": "Налоги",
             "contact": "Отдел камеральных проверок", "phone": "+375 (17) 229-00-00",
             "address": "г. Минск, ул. Налоговая, 1",
             "contract": "Уведомление № 9001", "status": "Государственный орган", "since": None},
    "фсзн": {"name": "Фонд социальной защиты населения", "reference": "DEMO-BYN-9002",
             "unp": "DEMO-UNP-901", "bic": "DEMO-BIC", "category": "Налоги",
             "contact": "Отдел администрирования", "phone": "+375 (17) 228-00-00",
             "address": "г. Минск, ул. Фондовая, 2",
             "contract": "Регистрация № 9002", "status": "Государственный орган", "since": None},
}
COUNTERPARTIES.update(demo_counterparties())
COUNTERPARTY_FORMS = {
    "принткому": "принтком", "принткома": "принтком",
    "кварталу": "квартал", "квартала": "квартал",
    "модулю": "модуль", "модуля": "модуль",
    "демокурьеру": "демокурьер", "демокурьера": "демокурьер",
    "демопринту": "демопринт", "демопринта": "демопринт",
    "демотаре": "демотара", "демотары": "демотара",
    "демолинии": "демолиния", "демолинию": "демолиния",
    "демоскладу": "демосклад", "демосклада": "демосклад",
    "демобумаге": "демобумага", "демобумаги": "демобумага",
    "демосезону": "демосезон", "демосезона": "демосезон",
    "демотиражу": "демотираж", "демотиража": "демотираж",
    "демолисту": "демолист", "демолиста": "демолист",
    "имнс": "имнс", "фсзн": "фсзн",
    "рандтрансу": "рандтранс", "рандтранса": "рандтранс",
    "полиграфсервису": "полиграфсервис", "полиграфсервиса": "полиграфсервис",
    "упакбелу": "упакбел", "упакбела": "упакбел",
    "теленету": "теленет", "теленета": "теленет",
    "логистикплюсу": "логистикплюс", "логистикплюса": "логистикплюс",
    "бумторгу": "бумторг", "бумторга": "бумторг",
    "белмаркету": "белмаркет", "белмаркета": "белмаркет",
    "торгсезону": "торгсезон", "торгсезона": "торгсезон",
    "промлисту": "промлист", "промлиста": "промлист",
}

_DEMO_PAYMENTS, _DEMO_OPERATIONS = generate_history(COUNTERPARTIES)
PAYMENTS.extend(_DEMO_PAYMENTS)
OPERATIONS.extend(_DEMO_OPERATIONS)
PAYMENTS.sort(key=lambda item: item["date"], reverse=True)
OPERATIONS.sort(key=lambda item: item["date"], reverse=True)


@dataclass
class DemoBank:
    account: dict
    operations: list[dict]
    payments: list[dict]
    other_accounts: list[dict]
    other_operations: dict[str, list[dict]]
    counterparties: dict[str, dict]
    payroll: dict
    cards: list[dict]
    credits: list[dict]
    deposits: list[dict]
    failure: bool = False
    revision: str = field(default_factory=lambda: uuid4().hex)
    action_previews: dict = field(default_factory=dict)
    payroll_history: dict = field(default_factory=dict)
    other_accounts: list[dict] = field(default_factory=lambda: [row.copy() for row in OTHER_ACCOUNTS])
    other_operations: dict = field(default_factory=lambda: {
        key: [row.copy() for row in rows] for key, rows in OTHER_OPERATIONS.items()
    })
    credits: list[dict] = field(default_factory=lambda: [row.copy() for row in CREDIT_LINES])
    deposits: list[dict] = field(default_factory=lambda: [row.copy() for row in DEPOSITS])
    cards: list[dict] = field(default_factory=lambda: [row.copy() for row in CARDS])
    minimum_balance_minor: int = 0


SESSION_BANKS: OrderedDict[str, DemoBank] = OrderedDict()
SESSION_LOCK = Lock()
ACTIVE_BANK: ContextVar[DemoBank | None] = ContextVar("active_bank", default=None)


def register_bank_session(session: str) -> DemoBank:
    with SESSION_LOCK:
        bank = SESSION_BANKS.get(session)
        if bank is None:
            mutable_accounts = list(deepcopy(OTHER_ACCOUNTS))
            mutable_operations = {
                key: list(entries) for key, entries in deepcopy(OTHER_OPERATIONS).items()
            }
            mutable_payroll = deepcopy(PAYROLL)
            mutable_payroll["employees"] = list(mutable_payroll["employees"])
            mutable_payroll["certificates"] = list(mutable_payroll["certificates"])
            bank = DemoBank(
                account=deepcopy(ACCOUNT),
                operations=list(deepcopy(OPERATIONS)),
                payments=list(deepcopy(PAYMENTS)),
                other_accounts=mutable_accounts,
                other_operations=mutable_operations,
                counterparties=deepcopy(COUNTERPARTIES),
                payroll=mutable_payroll,
                cards=list(deepcopy(CARDS)),
                credits=list(deepcopy(CREDIT_LINES)),
                deposits=list(deepcopy(DEPOSITS)),
            )
            SESSION_BANKS[session] = bank
        SESSION_BANKS.move_to_end(session)
        if len(SESSION_BANKS) > 512:
            SESSION_BANKS.popitem(last=False)
        return bank


def find_bank_session(session: str) -> DemoBank | None:
    with SESSION_LOCK:
        bank = SESSION_BANKS.get(session)
        if bank is not None:
            SESSION_BANKS.move_to_end(session)
        return bank


def _session_bank() -> DemoBank:
    return ACTIVE_BANK.get() or register_bank_session(SESSION.get())


class PaymentError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class BankUnavailable(PaymentError):
    """Имитация технического сбоя банка для демонстрации обработки ошибки 500."""

    def __init__(self, message: str = "Сервис демобанка временно недоступен."):
        super().__init__(500, message)


def failure_mode() -> bool:
    return _session_bank().failure


def set_failure_mode(enabled: bool) -> bool:
    _session_bank().failure = enabled
    record("demo.failure_mode", result="enabled" if enabled else "disabled")
    return enabled


def _guard() -> None:
    if _session_bank().failure:
        record("bank.unavailable", result="error_500")
        raise BankUnavailable()


def get_bank_state() -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        salary_project_info = deepcopy(bank.payroll["salary_project_info"])
        salary_project_info["employees"] = len(bank.payroll["employees"])
        return {
            "revision": bank.revision,
            "account": bank.account.copy(),
            "minimum_balance_minor": bank.minimum_balance_minor,
            "accounts": [item.copy() for item in (bank.account, *bank.other_accounts)],
            "operations": [item.copy() for item in bank.operations],
            "other_operations": {key: [item.copy() for item in entries] for key, entries in bank.other_operations.items()},
            "currency_rates": [item.copy() for item in DEMO_RATES],
            "payments": [_payment_view(item) for item in bank.payments],
            "counterparties": [item.copy() for item in bank.counterparties.values()],
            "payroll": {
                **{key: value for key, value in PAYROLL.items() if key not in ("employees", "certificates", "salary_project_info")},
                "employees": [item.copy() for item in PAYROLL_EMPLOYEES],
                "certificates": [item.copy() for item in PAYROLL["certificates"]],
                "salary_project_info": PAYROLL["salary_project_info"].copy(),
                "history": [row.copy() for row in bank.payroll_history.values()],
            },
            "products": [item.copy() for item in PRODUCTS],
            "payment_types": [item.copy() for item in PAYMENT_TYPES],
            "credits": [item.copy() for item in bank.credits],
            "credit_offers": [item.copy() for item in CREDIT_OFFERS],
            "deposits": [item.copy() for item in bank.deposits],
            "deposit_offers": [item.copy() for item in DEPOSIT_OFFERS],
            "cards": [item.copy() for item in bank.cards],
            "organization": ORGANIZATION.copy(),
        }


def scheduled_debits() -> tuple[list[dict], str]:
    today = date.fromisoformat(_bank_date())
    end = today.replace(day=monthrange(today.year, today.month)[1])
    scheduled = [
        {"date": today.replace(day=day).isoformat(), "name": name, "amount_minor": amount}
        for day, name, amount in DEMO_RECURRING_DEBITS
        if today.day <= day <= end.day
    ]
    return scheduled, end.isoformat()


def get_monthly_forecast() -> tuple[dict, list[dict], str]:
    scheduled, end = scheduled_debits()
    with LOCK:
        record("account.forecast", result="found" if scheduled else "no_scheduled_data")
        bank = _session_bank()
        return {**bank.account, "minimum_balance_minor": bank.minimum_balance_minor}, scheduled, end


def _find_payment(payment_id: str) -> dict:
    for payment in _session_bank().payments:
        if payment["id"] == payment_id:
            return payment
    raise PaymentError(404, "Платёжное поручение не найдено.")


def _bank_date() -> str:
    return datetime.now(timezone(timedelta(hours=3))).date().isoformat()


def _payment_view(payment: dict) -> dict:
    result = payment.copy()
    if payment["status"] in ("awaiting", "draft"):
        today = date.fromisoformat(_bank_date())
        first = (today - timedelta(days=3)).isoformat()
        duplicate = next((row for row in _session_bank().operations if
                          first <= row["date"] <= today.isoformat()
                          and row["name"] == payment["name"]
                          and row["amount_minor"] == -payment["amount_minor"]), None)
        if duplicate:
            result["similar_payment_date"] = duplicate["date"]
    return result


def find_counterparty(name: str) -> dict | None:
    _guard()
    key = name.casefold().strip().removeprefix("ооо ").strip(" «»\".?!")
    key = COUNTERPARTY_FORMS.get(key, key)
    normalized_key = re.sub(r"[^а-яёa-z0-9]+", "", key)
    for alias, counterparty in _session_bank().counterparties.items():
        normalized_name = re.sub(
            r"[^а-яёa-z0-9]+", "",
            counterparty["name"].casefold().removeprefix("ооо ").strip(" «»\".?!"),
        )
        if normalized_key in (alias, normalized_name) or key == counterparty["unp"].casefold():
            record("counterparty.lookup", result="found")
            return counterparty.copy()
    record("counterparty.lookup", result="not_found")
    return None


def counterparty_in_message(message: str) -> str | None:
    text = message.casefold()
    words = re.findall(r"demo-unp-[0-9]+|[а-яё]+", text)
    names = {COUNTERPARTY_FORMS.get(word, word) for word in words}
    bank = _session_bank()
    matches = [
        alias for alias, item in bank.counterparties.items()
        if alias in names or item["unp"].casefold() in names
        or item["name"].casefold() in text
    ]
    return matches[0] if len(matches) == 1 else None


def find_latest_outgoing(counterparty: dict) -> dict | None:
    _guard()
    with LOCK:
        operation = next(
            (item for item in _session_bank().operations if item["name"] == counterparty["name"] and item["amount_minor"] < 0),
            None,
        )
        record("operations.search", result="found" if operation else "empty")
        return operation.copy() if operation else None


def _insert_draft(fields: dict, status: str = "awaiting") -> dict:
    payments = _session_bank().payments
    draft = {
        **fields,
        "id": f"{max(int(payment['id']) for payment in payments) + 1:03}",
        "date": _bank_date(),
        "status": status,
    }
    record("payment.draft", result=status, payment_id=draft["id"])
    payments.insert(0, draft)
    return draft.copy()


def _check_funds(amount: int, minimum_remaining: int = 0) -> None:
    bank = _session_bank()
    balance = bank.account["balance_minor"]
    minimum_remaining = max(minimum_remaining, bank.minimum_balance_minor)
    record("account.balance.check", result="insufficient" if amount > balance else "sufficient")
    if amount > balance:
        raise PaymentError(409, f"На счёте доступно {format_amount(balance)}.")
    if balance - amount < minimum_remaining:
        raise PaymentError(409, f"После платежа останется {format_amount(balance - amount)}. "
                                f"Указанный резерв {format_amount(minimum_remaining)}.")


def _validate_payment(amount: int, purpose: str) -> None:
    if amount <= 0 or not 1 <= len(purpose) <= 140:
        raise PaymentError(422, "Укажите положительную сумму и назначение до 140 символов.")


def verify_payment(amount: int, purpose: str, minimum_remaining: int = 0) -> None:
    _validate_payment(amount, purpose)
    _guard()
    with LOCK:
        _check_funds(amount, minimum_remaining)


def _send_to_signature(payment: dict) -> None:
    record("payment.sign_queue", result="awaiting", payment_id=payment["id"])
    payment["status"] = "awaiting"


def create_payment_draft(
    counterparty: dict, amount: int, purpose: str, *, awaiting: bool = True, minimum_remaining: int = 0
) -> tuple[dict, list[str]]:
    _validate_payment(amount, purpose)
    if not 0 <= minimum_remaining <= 99_999_999_999:
        raise PaymentError(422, "Проверьте сумму резерва.")
    _guard()
    bank = _session_bank()
    with LOCK:
        steps = []
        if awaiting:
            _check_funds(amount, minimum_remaining)
            steps.append(f"Проверен остаток счёта: {format_amount(bank.account['balance_minor'])}.")
            if minimum_remaining:
                left = bank.account["balance_minor"] - amount
                steps.append(f"После платежа останется {format_amount(left)}, резерв {format_amount(minimum_remaining)} соблюдён.")
        for payment in bank.payments:
            same_recipient = all(payment[key] == counterparty[key] for key in ("name", "reference", "unp", "bic"))
            if (
                payment["status"] in ("awaiting", "draft")
                and same_recipient
                and payment["amount_minor"] == amount
                and payment.get("minimum_remaining", 0) == minimum_remaining
                and payment["purpose"].casefold() == purpose.casefold()
            ):
                if awaiting and payment["status"] == "draft":
                    _send_to_signature(payment)
                steps.append("Найдено совпадающее поручение.")
                return _payment_view(payment), steps
        stage = "awaiting" if awaiting else "draft"
        draft = _insert_draft(
            {**counterparty, "amount_minor": amount, "purpose": purpose, "minimum_remaining": minimum_remaining}, stage
        )
        steps.append(f"Создан черновик № {draft['id']}.")
        return _payment_view(draft), steps


def submit_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "awaiting":
            return payment.copy()
        if payment["status"] != "draft":
            raise PaymentError(409, "На подпись можно отправить только черновик.")
        _check_funds(payment["amount_minor"], payment.get("minimum_remaining", 0))
        _send_to_signature(payment)
        return payment.copy()


def repeat_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        original = _find_payment(payment_id)
        if original["status"] != "completed":
            raise PaymentError(409, "Повторять можно только проведённые платежи.")
        for payment in _session_bank().payments:
            if payment.get("repeated_from") == payment_id and payment["status"] == "awaiting":
                return payment.copy()
        return _insert_draft({**original, "repeated_from": payment_id})


def confirm_payment(payment_id: str) -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "completed":
            return payment.copy()
        if payment["status"] != "awaiting":
            raise PaymentError(409, "Поручение больше не ожидает подтверждения.")
        amount = payment["amount_minor"]
        _check_funds(amount, payment.get("minimum_remaining", 0))
        operation = {
            "date": _bank_date(),
            "name": payment["name"],
            "purpose": payment["purpose"],
            "category": payment["category"],
            "amount_minor": -amount,
            "payment_id": payment_id,
        }
        record("payment.confirm", result="confirmed", payment_id=payment_id)
        bank.account["balance_minor"] -= amount
        bank.operations.insert(0, operation)
        payment["status"] = "completed"
        if payment.get("payroll_registry"):
            bank.payroll["status"] = "completed"
            bank.payroll["completed_at"] = operation["date"]
            record("payroll.registry", result="completed", payment_id=payment_id, amount_minor=amount)
        return payment.copy()


def cancel_payment(payment_id: str) -> dict:
    _guard()
    with LOCK:
        payment = _find_payment(payment_id)
        if payment["status"] == "completed":
            raise PaymentError(409, "Платёж уже проведён.")
        if payment["status"] != "cancelled":
            record("payment.cancel", result="cancelled", payment_id=payment_id)
        payment["status"] = "cancelled"
        if payment.get("payroll_registry") and _session_bank().payroll["status"] == "awaiting":
            _session_bank().payroll["status"] = "draft"
            _session_bank().payroll.pop("payment_id", None)
        return payment.copy()


def _account(reference: str) -> dict:
    bank = _session_bank()
    account = next((item for item in (bank.account, *bank.other_accounts)
                    if item["reference"] == reference), None)
    if account is None:
        raise PaymentError(404, "Счёт не найден.")
    return account


def _rate(currency: str, *, sell: bool) -> Decimal:
    if currency == "BYN":
        return Decimal("1")
    rate = next((item for item in DEMO_RATES if item["currency"] == currency), None)
    if rate is None:
        raise PaymentError(422, "Для этой валюты нет демонстрационного курса.")
    value = Decimal((rate["sell"] if sell else rate["buy"]).replace(",", "."))
    return value / Decimal(rate["units"])


def _convert_minor(amount_minor: int, from_currency: str, to_currency: str) -> tuple[int, str]:
    if from_currency == to_currency:
        return amount_minor, "1:1"
    if from_currency == "BYN":
        byn_minor = Decimal(amount_minor)
    else:
        byn_minor = Decimal(amount_minor) * _rate(from_currency, sell=False)
    if to_currency == "BYN":
        result = byn_minor
    else:
        result = byn_minor / _rate(to_currency, sell=True)
    received = int(result.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    effective_rate = (Decimal(received) / Decimal(amount_minor)).quantize(
        Decimal("0.000001"), rounding=ROUND_HALF_UP
    )
    return received, f"1 {from_currency} = {effective_rate} {to_currency}"


def transfer_between_accounts(from_reference: str, to_reference: str, amount_minor: int) -> dict:
    _guard()
    if amount_minor <= 0:
        raise PaymentError(422, "Укажите положительную сумму перевода.")
    with LOCK:
        source = _account(from_reference)
        destination = _account(to_reference)
        if source is destination:
            raise PaymentError(422, "Выберите разные счета.")
        record("account.transfer.balance.check",
               result="insufficient" if source["balance_minor"] < amount_minor else "sufficient",
               from_reference=from_reference)
        if source["balance_minor"] < amount_minor:
            raise PaymentError(409, f"На счёте доступно {source['balance_minor'] / 100:.2f} {source['currency']}.")
        received, rate = _convert_minor(amount_minor, source["currency"], destination["currency"])
        transfer_id = uuid.uuid4().hex[:12]
        date_value = _bank_date()
        source_operation = {
            "date": date_value, "name": "Перевод на " + to_reference,
            "purpose": "Перевод между своими счетами", "category": "Перевод между счетами",
            "amount_minor": -amount_minor, "transfer_id": transfer_id,
        }
        destination_operation = {
            "date": date_value, "name": "Перевод с " + from_reference,
            "purpose": "Зачисление между своими счетами", "category": "Перевод между счетами",
            "amount_minor": received, "transfer_id": transfer_id,
        }
        record("account.transfer", result="completed", from_reference=from_reference,
               to_reference=to_reference, amount_minor=amount_minor, received_minor=received)
        source["balance_minor"] -= amount_minor
        destination["balance_minor"] += received
        _operations_for(source).insert(0, source_operation)
        _operations_for(destination).insert(0, destination_operation)
        return {
            "transfer_id": transfer_id, "from_reference": from_reference, "to_reference": to_reference,
            "amount_minor": amount_minor, "received_minor": received, "rate": rate,
        }


def _operations_for(account: dict) -> list[dict]:
    bank = _session_bank()
    if account["reference"] == bank.account["reference"]:
        return bank.operations
    entries = bank.other_operations.setdefault(account["reference"], [])
    if not isinstance(entries, list):
        entries = list(entries)
        bank.other_operations[account["reference"]] = entries
    return entries


def add_employee(employee: dict) -> dict:
    bank = _session_bank()
    with LOCK:
        if bank.payroll["status"] == "awaiting":
            raise PaymentError(409, "Нельзя менять сотрудников, пока реестр ожидает подписи.")
        if bank.payroll["status"] == "completed":
            number = int(bank.payroll["registry"].split("№")[-1].strip()) + 1
            bank.payroll["registry"] = f"Реестр № {number}"
            bank.payroll["status"] = "draft"
            bank.payroll.pop("payment_id", None)
            bank.payroll.pop("completed_at", None)
        number = max((item["number"] for item in bank.payroll["employees"]), default=0) + 1
        item = {
            **employee,
            "id": f"EMP-{number:03}",
            "number": number,
            "amount_minor": employee["base_minor"] + employee["bonus_minor"] - employee["deduction_minor"],
        }
        bank.payroll["employees"].append(item)
        record("payroll.employee", result="added", employee_id=item["id"])
        return deepcopy(item)


def update_employee(employee_id: str, fields: dict) -> dict:
    bank = _session_bank()
    with LOCK:
        if bank.payroll["status"] == "awaiting":
            raise PaymentError(409, "Нельзя менять сотрудников, пока реестр ожидает подписи.")
        employee = next((item for item in bank.payroll["employees"] if item["id"] == employee_id), None)
        if employee is None:
            raise PaymentError(404, "Сотрудник не найден.")
        if bank.payroll["status"] == "completed":
            number = int(bank.payroll["registry"].split("№")[-1].strip()) + 1
            bank.payroll["registry"] = f"Реестр № {number}"
            bank.payroll["status"] = "draft"
            bank.payroll.pop("payment_id", None)
            bank.payroll.pop("completed_at", None)
        employee.update(fields)
        employee["amount_minor"] = employee["base_minor"] + employee["bonus_minor"] - employee["deduction_minor"]
        record("payroll.employee", result="updated", employee_id=employee_id)
        return deepcopy(employee)


def submit_payroll_registry() -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        if bank.payroll["status"] == "awaiting":
            existing = next((item for item in bank.payments if item["id"] == bank.payroll.get("payment_id")), None)
            if existing:
                return _payment_view(existing)
        if bank.payroll["status"] == "completed":
            raise PaymentError(409, "Этот реестр уже выплачен. Измените список сотрудников для нового реестра.")
        employees = [item for item in bank.payroll["employees"] if item["included"]]
        amount = sum(item["amount_minor"] for item in employees)
        if not employees or amount <= 0:
            raise PaymentError(409, "В реестре нет сотрудников с положительной суммой к выплате.")
        _check_funds(amount)
        registry = bank.payroll["registry"]
        counterparty = {
            "name": "Зарплатный реестр", "reference": "DEMO-BYN-0012",
            "unp": "DEMO-UNP-012", "bic": "DEMO-BIC", "category": "Зарплата",
        }
        stored = _insert_draft({
            **counterparty,
            "amount_minor": amount,
            "purpose": f"Выплата заработной платы по реестру № {registry.split('№')[-1].strip()}",
            "payroll_registry": True,
        }, "awaiting")
        stored["payroll_registry"] = True
        bank.payroll["status"] = "awaiting"
        bank.payroll["payment_id"] = stored["id"]
        record("payroll.registry", result="awaiting", payment_id=stored["id"],
               employee_count=len(employees), amount_minor=amount)
        return _payment_view(stored)


def order_payroll_certificate(kind: str) -> dict:
    bank = _session_bank()
    if kind not in ("tax", "fund"):
        raise PaymentError(422, "Выберите справку налоговой или ФСЗН.")
    with LOCK:
        sequence = len(bank.payroll["certificates"]) + 1
        title = ("Об исполнении налоговых обязательств" if kind == "tax"
                 else "Об отсутствии обязательств перед Фондом")
        issued = _bank_date()
        certificate = {
            "id": f"DEMO-CERT-{sequence:03}", "title": title,
            "document": f"DEMO-{kind.upper()}-{sequence:03}", "issued": issued,
            "valid_until": (date.fromisoformat(issued) + timedelta(days=90)).isoformat(),
            "status": "Заказана",
        }
        bank.payroll["certificates"].insert(0, certificate)
        record("payroll.certificate", result="ordered", certificate_id=certificate["id"], kind=kind)
        return deepcopy(certificate)


def add_counterparty(counterparty: dict) -> dict:
    bank = _session_bank()
    key = re.sub(r"[^а-яёa-z0-9]+", "", counterparty["name"].casefold().removeprefix("ооо "))
    with LOCK:
        if any(item["unp"] == counterparty["unp"] or item["reference"] == counterparty["reference"]
               for item in bank.counterparties.values()):
            raise PaymentError(409, "Контрагент с таким УНП или счётом уже есть в справочнике.")
        if key in bank.counterparties:
            raise PaymentError(409, "Такой контрагент уже есть в справочнике.")
        item = {
            **counterparty,
            "contact": counterparty.get("contact", "Контактное лицо DEMO"),
            "phone": counterparty.get("phone", "+375 (17) 200-00-00"),
            "address": counterparty.get("address", "г. Минск, ул. Демонстрационная, 1"),
            "contract": counterparty.get("contract", "Договор DEMO"),
            "status": "Активный",
            "since": _bank_date(),
        }
        bank.counterparties[key] = item
        record("counterparty.created", result="added", unp=item["unp"])
        return deepcopy(item)


def toggle_card(card_id: str) -> dict:
    bank = _session_bank()
    with LOCK:
        card = next((item for item in bank.cards if item["id"] == card_id), None)
        if card is None:
            raise PaymentError(404, "Карта не найдена.")
        card["status"] = "Заблокирована" if card["status"] == "Активна" else "Активна"
        record("card.status", result=card["status"].casefold(), card_id=card_id)
        return deepcopy(card)


def update_card_limit(card_id: str, limit_minor: int) -> dict:
    bank = _session_bank()
    if limit_minor < 0:
        raise PaymentError(422, "Лимит не может быть отрицательным.")
    with LOCK:
        card = next((item for item in bank.cards if item["id"] == card_id), None)
        if card is None:
            raise PaymentError(404, "Карта не найдена.")
        card["limit_minor"] = limit_minor
        record("card.limit", result="updated", card_id=card_id, limit_minor=limit_minor)
        return deepcopy(card)


def pay_credit(credit_id: str, amount_minor: int | None = None) -> dict:
    _guard()
    bank = _session_bank()
    with LOCK:
        credit = next((item for item in bank.credits if item["id"] == credit_id), None)
        if credit is None:
            raise PaymentError(404, "Кредит не найден.")
        if credit["status"] != "Действующий":
            raise PaymentError(409, "Этот кредит уже погашен.")
        amount = min(credit["next_payment_minor"], credit["outstanding_minor"]) if amount_minor is None else amount_minor
        if amount <= 0 or amount > credit["outstanding_minor"]:
            raise PaymentError(422, "Укажите сумму больше нуля и не больше остатка кредита.")
        _check_funds(amount)
        record("credit.payment", result="completed", credit_id=credit_id, amount_minor=amount)
        credit["outstanding_minor"] -= amount
        bank.account["balance_minor"] -= amount
        credit["status"] = "Погашен" if credit["outstanding_minor"] == 0 else credit["status"]
        operation = {
            "date": _bank_date(), "name": credit["product"],
            "purpose": "Погашение кредита " + credit_id, "category": "Кредиты", "amount_minor": -amount,
        }
        bank.operations.insert(0, operation)
        return deepcopy(credit)


def create_deposit(offer_id: str, amount_minor: int) -> dict:
    _guard()
    bank = _session_bank()
    offer = next((item for item in DEPOSIT_OFFERS if item["id"] == offer_id), None)
    if offer is None:
        raise PaymentError(404, "Программа депозита не найдена.")
    minimums = {"stable": 500000, "flexible": 100000, "partner": 2000000, "savings": 50000}
    if amount_minor < minimums[offer_id]:
        raise PaymentError(422, "Сумма меньше минимальной для выбранной программы.")
    with LOCK:
        _check_funds(amount_minor)
        opened = date.fromisoformat(_bank_date())
        term_months = {"stable": 6, "flexible": 3, "partner": 6, "savings": 12}[offer_id]
        maturity_month = opened.month - 1 + term_months
        maturity_year = opened.year + maturity_month // 12
        maturity_month = maturity_month % 12 + 1
        maturity_day = min(opened.day, monthrange(maturity_year, maturity_month)[1])
        sequence = len(bank.deposits) + 1
        rate = Decimal(offer["rate"].split("%")[0].replace(",", "."))
        interest = int((Decimal(amount_minor) * rate * term_months / Decimal(1200)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        deposit = {
            "id": f"DEP-{opened.year}-{sequence:03}", "product": "Депозит " + offer["title"],
            "amount_minor": amount_minor, "rate": offer["rate"], "opened": opened.isoformat(),
            "maturity": date(maturity_year, maturity_month, maturity_day).isoformat(),
            "interest_minor": interest, "status": "Действующий",
            "auto_renewal": "Да" if offer_id == "partner" else "Нет",
            "reference": f"DEMO-DEP-{sequence:03}",
        }
        record("deposit.open", result="completed", deposit_id=deposit["id"], amount_minor=amount_minor)
        bank.account["balance_minor"] -= amount_minor
        bank.deposits.insert(0, deposit)
        bank.operations.insert(0, {
            "date": opened.isoformat(), "name": deposit["product"],
            "purpose": "Открытие депозита " + deposit["reference"],
            "category": "Депозиты", "amount_minor": -amount_minor,
        })
        return deepcopy(deposit)


def format_amount(amount_minor: int) -> str:
    whole, fraction = divmod(abs(amount_minor), 100)
    return f"{whole:,}".replace(",", " ") + f",{fraction:02d} BYN"
