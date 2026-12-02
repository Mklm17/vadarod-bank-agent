"""Синтетические данные для локальной модели банковского кабинета."""

import re
import uuid
from calendar import monthrange
from collections import OrderedDict
from copy import deepcopy
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from threading import Lock, RLock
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

FORECAST_SAFE_BUFFER_MINOR = 100000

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
         "document": "Образец № 01", "issued": "2026-12-01", "valid_until": "2027-03-01",
         "status": "Доступна"},
        {"id": "fund-certificate", "title": "Об отсутствии обязательств перед Фондом",
         "document": "Образец № 02", "issued": "2026-12-01", "valid_until": "2027-03-01",
         "status": "Доступна"},
    ),
    "salary_project": "Зарплатный реестр",
    "salary_project_info": {
        "status": "Не подключён",
        "bank": "СберБизнес Беларусь",
        "employees": 6,
        "payout_day": "5-е число месяца",
        "note": "Доступен зарплатный реестр со списком сотрудников и суммами выплат.",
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
    "address": "220089, г. Минск, ул. Заводская, 12, офис 4",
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
    {"id": "cards", "title": "Корпоративные карты", "card": "Корпоративная карта •• 4815",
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
        {"date": "2026-11-18", "name": "ООО «ТоргСезон»", "purpose": "Предоплата за бумагу",
         "category": "Поставщики", "amount_minor": -63000},
        {"date": "2026-11-08", "name": "ООО «БелМаркет»", "purpose": "Поступление за упаковку",
         "category": "Выручка", "amount_minor": 122000},
    ),
    "DEMO-BYN-4815": (
        {"date": "2026-12-01", "name": "АЗС «АвтоМаршрут»", "purpose": "Топливо для доставки",
         "category": "Транспорт", "amount_minor": -4850},
        {"date": "2026-11-28", "name": "Магазин «КанцМаркет»", "purpose": "Канцелярские товары",
         "category": "Офис", "amount_minor": -2750},
        {"date": "2026-11-25", "name": "ООО «МедиаФормат»", "purpose": "Реклама тиража",
         "category": "Реклама", "amount_minor": -6800},
        {"date": "2026-11-20", "name": "Перевод с расчётного счёта", "purpose": "Пополнение карточного счёта",
         "category": "Перевод между счетами", "amount_minor": 35000},
        {"date": "2026-11-18", "name": "АЗС «АвтоМаршрут»", "purpose": "Топливо для курьера",
         "category": "Транспорт", "amount_minor": -3920},
        {"date": "2026-11-14", "name": "Магазин «КанцМаркет»", "purpose": "Бумага и расходные материалы",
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

LOCK = RLock()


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
    "имнс": "имнс", "фсзн": "фсзн",
    "рандтрансу": "рандтранс", "рандтранса": "рандтранс",
    "полиграфсервису": "полиграфсервис", "полиграфсервиса": "полиграфсервис",
    "упакбелу": "упакбел", "упакбела": "упакбел",
    "теленету": "теленет", "теленета": "теленет",
    "логистикплюсу": "логистикплюс", "логистикплюса": "логистикплюс",
    "бумторгу": "бумторг", "бумторга": "бумторг",
    "белмаркету": "белмаркет", "белмаркета": "белмаркет",
    "торгсезону": "торгсезон", "торгсезона": "торгсезон",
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
    pending_actions: dict = field(default_factory=dict)
    payroll_history: dict = field(default_factory=dict)
    minimum_balance_minor: int = 0
    monthly_obligations: dict[str, list[dict]] = field(default_factory=dict)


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
    """Имитация технического сбоя API для проверки обработки ошибки 500."""

    def __init__(self, message: str = "Банковский сервис временно недоступен."):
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
            "forecast_month": _bank_date()[:7],
            "monthly_obligations": [
                item.copy() for item in bank.monthly_obligations.get(_bank_date()[:7], [])
            ],
            "accounts": [item.copy() for item in (bank.account, *bank.other_accounts)],
            "operations": [item.copy() for item in bank.operations],
            "other_operations": {key: [item.copy() for item in entries] for key, entries in bank.other_operations.items()},
            "currency_rates": [item.copy() for item in DEMO_RATES],
            "payments": [_payment_view(item) for item in bank.payments],
            "counterparties": [item.copy() for item in bank.counterparties.values()],
            "payroll": {
                **{key: value for key, value in PAYROLL.items() if key not in ("employees", "certificates", "salary_project_info")},
                "employees": [item.copy() for item in bank.payroll["employees"]],
                "certificates": [item.copy() for item in bank.payroll["certificates"]],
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
        item.copy() for item in _session_bank().monthly_obligations.get(today.strftime("%Y-%m"), [])
        if today.replace(day=1).isoformat() <= item["date"] <= end.isoformat()
    ]
    return scheduled, end.isoformat()


def add_monthly_obligation(name: str, amount_minor: int, due_day: int) -> dict:
    _guard()
    name = name.strip() if isinstance(name, str) else ""
    if not name or len(name) > 100:
        raise PaymentError(422, "Укажите название платежа до 100 символов.")
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or not 1 <= amount_minor <= 99_999_999_999:
        raise PaymentError(422, "Сумма обязательного платежа должна быть положительной.")
    if isinstance(due_day, bool) or not isinstance(due_day, int):
        raise PaymentError(422, "Укажите день платежа в пределах текущего месяца.")
    today = date.fromisoformat(_bank_date())
    last_day = monthrange(today.year, today.month)[1]
    if not 1 <= due_day <= last_day:
        raise PaymentError(422, f"День платежа должен быть от 1 до {last_day}.")
    month = today.strftime("%Y-%m")
    item = {
        "id": uuid4().hex,
        "name": name,
        "date": date(today.year, today.month, due_day).isoformat(),
        "amount_minor": amount_minor,
        "currency": _session_bank().account["currency"],
    }
    bank = _session_bank()
    with LOCK:
        entries = bank.monthly_obligations.setdefault(month, [])
        if any(row["name"].casefold() == name.casefold() and row["date"] == item["date"] for row in entries):
            raise PaymentError(409, "Такой обязательный платёж на эту дату уже есть в списке.")
        entries.append(item)
        entries.sort(key=lambda row: (row["date"], row["name"].casefold()))
        record("account.obligation", result="added", obligation_id=item["id"], amount_minor=amount_minor)
        return item.copy()


def get_monthly_forecast() -> tuple[dict, list[dict], str]:
    scheduled, end = scheduled_debits()
    with LOCK:
        record("account.forecast", result="found" if scheduled else "no_scheduled_data")
        bank = _session_bank()
        return {**bank.account, "minimum_balance_minor": bank.minimum_balance_minor}, scheduled, end


_MONTH_NAMES = (
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("ма", 5),
    ("июн", 6), ("июл", 7), ("август", 8), ("сентябр", 9), ("октябр", 10),
    ("ноябр", 11), ("декабр", 12),
)


def _transaction_period(period: str | None) -> tuple[str, str] | None:
    if not period:
        return None
    query = period.casefold().replace("ё", "е").strip()
    today = date.fromisoformat(_bank_date())
    if "этот месяц" in query or "текущий месяц" in query or "в этом месяце" in query:
        month = today.replace(day=1)
        end = today
    elif "прошлый месяц" in query or "за прошлый месяц" in query or "прошлом месяце" in query:
        end = today.replace(day=1) - timedelta(days=1)
        month = end.replace(day=1)
    else:
        dates = re.findall(r"(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)", query)
        if dates:
            try:
                first = date.fromisoformat(dates[0])
                last = date.fromisoformat(dates[-1]) if len(dates) > 1 else first
            except ValueError as error:
                raise PaymentError(422, "Укажите корректные даты периода.") from error
            if first > last:
                raise PaymentError(422, "Дата начала периода позже даты окончания.")
            return first.isoformat(), last.isoformat()
        year_match = re.search(r"\b(20\d{2})\b", query)
        month_number = next(
            (number for stem, number in _MONTH_NAMES if re.search(r"\b" + stem + r"[а-я]*\b", query)),
            None,
        )
        if month_number is None:
            month_match = re.fullmatch(r"(20\d{2})-(0[1-9]|1[0-2])", query)
            if not month_match:
                raise PaymentError(422, "Не удалось определить период. Укажите месяц или даты в формате ГГГГ-ММ-ДД.")
            year, month_number = int(month_match[1]), int(month_match[2])
        else:
            year = int(year_match[1]) if year_match else today.year - int(month_number > today.month)
        month = date(year, month_number, 1)
        end = date(year, month_number, monthrange(year, month_number)[1])
    return month.isoformat(), end.isoformat()


def get_transactions(
    period: str | None = None,
    category: str | None = None,
    counterparty: str | None = None,
    tx_type: str | None = None,
    currency: str | None = None,
    limit: int = 100,
    account_reference: str | None = None,
    group_by: str | None = None,
    amount_minor: int | None = None,
    reference: str | None = None,
    categories: set[str] | frozenset[str] | None = None,
    purpose_terms: tuple[str, ...] | list[str] | set[str] | None = None,
) -> dict:
    """Фильтрует выписки и считает точные итоги исключительно в Python."""
    _guard()
    if tx_type not in (None, "all", "both", "incoming", "outgoing"):
        raise PaymentError(422, "Неизвестный тип операции.")
    if currency and currency not in ("BYN", "RUB", "EUR", "USD"):
        raise PaymentError(422, "Неизвестная валюта.")
    if group_by not in (None, "category", "counterparty"):
        raise PaymentError(422, "Неизвестная группировка операций.")
    if not 1 <= limit <= 500:
        raise PaymentError(422, "Лимит выборки должен быть от 1 до 500.")
    bounds = _transaction_period(period)
    bank = _session_bank()
    needle = counterparty.casefold().strip() if counterparty else None
    if needle:
        matched = find_counterparty(counterparty)
        if matched:
            needle = matched["name"].casefold()
    rows = []
    with LOCK:
        accounts = (bank.account, *bank.other_accounts)
        for account in accounts:
            if account_reference and account["reference"] != account_reference:
                continue
            code = account["currency"]
            if currency and code != currency:
                continue
            entries = (bank.operations if account["reference"] == bank.account["reference"]
                       else bank.other_operations.get(account["reference"], ()))
            for operation in entries:
                amount = operation["amount_minor"]
                if bounds and not bounds[0] <= operation["date"] <= bounds[1]:
                    continue
                if tx_type == "incoming" and amount <= 0 or tx_type == "outgoing" and amount >= 0:
                    continue
                if amount_minor is not None and abs(amount) != amount_minor:
                    continue
                if reference and reference.casefold() not in str(
                    operation.get("reference", operation.get("payment_id", ""))
                ).casefold():
                    continue
                if needle and needle not in operation["name"].casefold():
                    continue
                if purpose_terms and not any(
                    term.casefold() in operation["purpose"].casefold() for term in purpose_terms
                ):
                    continue
                if categories and expense_kind(operation["purpose"]) not in categories:
                    continue
                if category and expense_kind(operation["purpose"]) != category:
                    if category.casefold() not in operation.get("category", "").casefold():
                        continue
                rows.append({**operation, "currency": code, "account_reference": account["reference"]})
    rows.sort(key=lambda operation: (operation["date"], operation.get("payment_id", "")), reverse=True)
    totals = {}
    grouped = {}
    for row in rows:
        code = row["currency"]
        total = totals.setdefault(code, {
            "incoming_minor": 0, "outgoing_minor": 0, "net_minor": 0, "count": 0,
        })
        amount = row["amount_minor"]
        total["incoming_minor"] += max(amount, 0)
        total["outgoing_minor"] += max(-amount, 0)
        total["net_minor"] += amount
        total["count"] += 1
        if group_by and amount < 0:
            label = (
                row["name"] if group_by == "counterparty"
                else expense_kind(row["purpose"]) or "Прочие расходы"
            )
            group = grouped.setdefault(code, {}).setdefault(label, {"amount_minor": 0, "count": 0})
            group["amount_minor"] -= amount
            group["count"] += 1
    return {
        "period": {"from": bounds[0], "to": bounds[1]} if bounds else None,
        "filters": {"category": category, "counterparty": needle, "tx_type": tx_type, "currency": currency},
        "totals": totals,
        "months": sorted({row["date"][:7] for row in rows}, reverse=True),
        "groups": {
            code: [
                {"name": name, **values}
                for name, values in sorted(groups.items(), key=lambda item: item[1]["amount_minor"], reverse=True)
            ]
            for code, groups in grouped.items()
        },
        "transactions": rows[:limit],
        "count": len(rows),
    }


def compare_transactions(
    first_period: str,
    second_period: str,
    currency: str | None = None,
    account_reference: str | None = None,
) -> dict:
    """Compares two filtered periods without moving arithmetic into presentation code."""
    first = get_transactions(
        period=first_period, currency=currency, account_reference=account_reference, limit=500,
    )
    second = get_transactions(
        period=second_period, currency=currency, account_reference=account_reference, limit=500,
    )
    codes = first["totals"].keys() | second["totals"].keys()
    differences = {
        code: {
            "incoming_minor": first["totals"].get(code, {}).get("incoming_minor", 0)
            - second["totals"].get(code, {}).get("incoming_minor", 0),
            "outgoing_minor": first["totals"].get(code, {}).get("outgoing_minor", 0)
            - second["totals"].get(code, {}).get("outgoing_minor", 0),
        }
        for code in codes
    }
    return {
        "first_period": first["period"],
        "second_period": second["period"],
        "first_totals": first["totals"],
        "second_totals": second["totals"],
        "differences": differences,
    }


def get_balance(currency: str | None = None) -> dict:
    _guard()
    if currency and currency not in ("BYN", "RUB", "EUR", "USD"):
        raise PaymentError(422, "Неизвестная валюта.")
    bank = _session_bank()
    accounts = [account.copy() for account in (bank.account, *bank.other_accounts)
                if not currency or account["currency"] == currency]
    return {
        "accounts": accounts,
        "total_by_currency": {
            code: sum(account["balance_minor"] for account in accounts if account["currency"] == code)
            for code in sorted({account["currency"] for account in accounts})
        },
    }


def get_forecast(days: int | None = None) -> dict:
    """Считает платежи только из списка обязательств текущего месяца."""
    _guard()
    today = date.fromisoformat(_bank_date())
    horizon = monthrange(today.year, today.month)[1] - today.day + 1 if days is None else days
    if not 1 <= horizon <= 366:
        raise PaymentError(422, "Период прогноза должен быть от 1 до 366 дней.")
    end = today + timedelta(days=horizon - 1)
    month_items = _session_bank().monthly_obligations.get(today.strftime("%Y-%m"), [])
    scheduled = [
        item.copy() for item in month_items
        if today.replace(day=1).isoformat() <= item["date"] <= end.isoformat()
    ]
    record("account.forecast", result="found" if scheduled else "no_scheduled_data")
    balance = _session_bank().account.copy()
    total = sum(item["amount_minor"] for item in scheduled)
    return {
        "account": balance, "from": today.isoformat(), "to": end.isoformat(),
        "scheduled": scheduled, "scheduled_total_minor": total,
        "projected_balance_minor": balance["balance_minor"] - total,
        "obligations_configured": bool(month_items),
        "obligations_month": today.strftime("%Y-%m"),
    }


def analyze_cashflow_forecast(
    hypothetical_expenses: list[dict] | None = None, days: int | None = None,
) -> dict:
    """Project liquid balances, scheduled debits, and user-provided expenses in BYN."""
    _guard()
    today = date.fromisoformat(_bank_date())
    horizon = monthrange(today.year, today.month)[1] - today.day + 1 if days is None else days
    if not isinstance(horizon, int) or isinstance(horizon, bool) or not 1 <= horizon <= 366:
        raise PaymentError(422, "Период прогноза должен быть от 1 до 366 дней.")
    expenses = hypothetical_expenses or []
    if not isinstance(expenses, list) or len(expenses) > 10:
        raise PaymentError(422, "Для сценария можно указать не более 10 расходов.")

    forecast = get_forecast(horizon)
    bank = _session_bank()
    account_balances = []
    total_liquid_minor = 0
    for account in (bank.account, *bank.other_accounts):
        rate = _rate(account["currency"], sell=False)
        converted = int((Decimal(account["balance_minor"]) * rate).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP,
        ))
        account_balances.append({
            "reference": account["reference"],
            "currency": account["currency"],
            "balance_minor": account["balance_minor"],
            "byn_equivalent_minor": converted,
        })
        total_liquid_minor += converted

    included_expenses = []
    excluded_expenses = []
    for expense in expenses:
        if not isinstance(expense, dict):
            raise PaymentError(422, "Проверьте параметры гипотетического расхода.")
        currency = expense.get("currency", "BYN")
        description = expense.get("description", "Гипотетический расход")
        offset = expense.get("days_from_now", 0)
        amount = expense.get("amount")
        if (
            currency not in ("BYN", "RUB", "EUR", "USD")
            or not isinstance(description, str) or not description.strip() or len(description) > 100
            or not isinstance(offset, int) or isinstance(offset, bool) or not 0 <= offset <= 366
            or isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal))
        ):
            raise PaymentError(422, "Проверьте сумму, валюту, описание и срок расхода.")
        try:
            major = Decimal(str(amount))
        except (InvalidOperation, ValueError) as error:
            raise PaymentError(422, "Укажите корректную сумму гипотетического расхода.") from error
        if (
            not major.is_finite() or major <= 0 or major.as_tuple().exponent < -2
            or major * 100 > 99_999_999_999
        ):
            raise PaymentError(422, "Сумма гипотетического расхода должна быть положительной, до 2 знаков.")
        amount_minor = int((major * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        rate = _rate(currency, sell=True)
        byn_minor = int((Decimal(amount_minor) * rate).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP,
        ))
        row = {
            "description": description.strip(),
            "amount_minor": amount_minor,
            "currency": currency,
            "byn_equivalent_minor": byn_minor,
            "days_from_now": offset,
        }
        (included_expenses if offset < horizon else excluded_expenses).append(row)

    known_total = forecast["scheduled_total_minor"]
    hypothetical_total = sum(item["byn_equivalent_minor"] for item in included_expenses)
    projected = total_liquid_minor - known_total - hypothetical_total
    safe_threshold = max(bank.minimum_balance_minor, FORECAST_SAFE_BUFFER_MINOR)
    warnings = []
    if projected < 0:
        warnings.append(f"Прогноз показывает кассовый разрыв {format_amount(-projected)}.")
    elif projected < safe_threshold:
        warnings.append(
            f"Остаток ниже безопасного порога {format_amount(safe_threshold)}."
        )

    assumptions = [
        "Новых поступлений и незапланированных списаний до конца периода не будет.",
        "Остатки в валютах оценены в BYN по условным курсам покупки; фактический обмен не выполнялся.",
        "Учитываются только обязательные платежи, внесённые в список на этот месяц; список может быть неполным.",
        f"Безопасный порог прогноза — не ниже {format_amount(safe_threshold)}.",
    ]
    if excluded_expenses:
        assumptions.append("Расходы позже горизонта прогноза перечислены, но в расчёт не включены.")

    record(
        "account.scenario_forecast",
        result="warning" if warnings else "clear",
        days=horizon,
        hypothetical_count=len(included_expenses),
        warning_count=len(warnings),
    )
    return {
        "from": forecast["from"],
        "to": forecast["to"],
        "days": horizon,
        "accounts": account_balances,
        "total_liquid_minor": total_liquid_minor,
        "scheduled": forecast["scheduled"],
        "scheduled_total_minor": known_total,
        "hypothetical_expenses": included_expenses,
        "hypothetical_total_minor": hypothetical_total,
        "excluded_expenses": excluded_expenses,
        "projected_balance_minor": projected,
        "safe_threshold_minor": safe_threshold,
        "warnings": warnings,
        "assumptions": assumptions,
        "obligations_configured": forecast["obligations_configured"],
        "obligations_month": forecast["obligations_month"],
    }


def get_monthly_forecast_data() -> dict:
    today = date.fromisoformat(_bank_date())
    return get_forecast(monthrange(today.year, today.month)[1] - today.day + 1)


def get_payments(
    statuses: set[str] | frozenset[str] | None = None,
    number: int | None = None,
    amount_minor: int | None = None,
    limit: int = 100,
    period: str | None = None,
    counterparty: str | None = None,
    purpose_terms: tuple[str, ...] | list[str] | set[str] | None = None,
) -> dict:
    _guard()
    valid_statuses = {"draft", "awaiting", "completed", "cancelled"}
    if statuses and not statuses <= valid_statuses:
        raise PaymentError(422, "Неизвестный статус платёжного поручения.")
    if not 1 <= limit <= 500:
        raise PaymentError(422, "Лимит выборки должен быть от 1 до 500.")
    bounds = _transaction_period(period)
    needle = counterparty.casefold().strip() if counterparty else None
    if needle:
        matched = find_counterparty(counterparty)
        if matched:
            needle = matched["name"].casefold()
    rows = [
        payment for payment in _session_bank().payments
        if (not statuses or payment["status"] in statuses)
        and (number is None or int(payment["id"]) == number)
        and (amount_minor is None or payment["amount_minor"] == amount_minor)
        and (not bounds or bounds[0] <= payment["date"] <= bounds[1])
        and (not needle or needle in payment["name"].casefold())
        and (not purpose_terms or any(
            term.casefold() in payment["purpose"].casefold() for term in purpose_terms
        ))
    ]
    totals_by_status = {}
    for payment in rows:
        status = payment["status"]
        total = totals_by_status.setdefault(status, {"count": 0, "amount_minor": 0})
        total["count"] += 1
        total["amount_minor"] += payment["amount_minor"]
    return {
        "payments": rows[:limit],
        "count": len(rows),
        "amount_minor": sum(payment["amount_minor"] for payment in rows),
        "by_status": totals_by_status,
    }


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


def _payment_risk_warnings(counterparty: dict, amount: int) -> list[str]:
    bank = _session_bank()
    today = date.fromisoformat(_bank_date())
    recipient = re.sub(r"[^а-яёa-z0-9]+", "", counterparty["name"].casefold())
    history = []
    for operation in bank.operations:
        if operation["amount_minor"] >= 0:
            continue
        name = re.sub(r"[^а-яёa-z0-9]+", "", operation["name"].casefold())
        if name == recipient:
            history.append((operation, -operation["amount_minor"]))

    warnings = []
    recent = []
    for operation, historical_amount in history:
        try:
            operation_date = date.fromisoformat(operation["date"])
        except (KeyError, TypeError, ValueError):
            continue
        if timedelta(0) <= today - operation_date <= timedelta(days=7):
            recent.append((operation, historical_amount))

    close_amount = max(500, amount // 10)
    duplicate = next(
        (operation for operation, historical_amount in recent
         if abs(historical_amount - amount) <= close_amount),
        None,
    )
    if duplicate:
        warnings.append(
            f"Возможный дубль: за последние 7 дней уже было списание этому получателю "
            f"{format_amount(-duplicate['amount_minor'])} ({duplicate['date']})."
        )

    if history:
        average = sum(value for _, value in history) / len(history)
        if amount > 2 * average:
            warnings.append(
                f"Сумма более чем вдвое выше среднего платежа этому получателю "
                f"({format_amount(round(average))})."
            )

    scheduled = get_forecast(30)["scheduled_total_minor"]
    remaining = bank.account["balance_minor"] - amount
    if remaining < scheduled:
        warnings.append(
            f"После платежа останется {format_amount(remaining)}, меньше известных "
            f"обязательных списаний на 30 дней ({format_amount(scheduled)})."
        )

    record(
        "payment.risk_check",
        result="warning" if warnings else "clear",
        amount_minor=amount,
        warning_count=len(warnings),
    )
    return warnings


def _check_funds(amount: int, minimum_remaining: int = 0) -> None:
    bank = _session_bank()
    balance = bank.account["balance_minor"]
    minimum_remaining = max(minimum_remaining, bank.minimum_balance_minor)
    record("account.balance.check", result="insufficient" if amount > balance else "sufficient")
    if amount > balance:
        raise PaymentError(
            409,
            f"На основном счёте доступно {format_amount(balance)}. "
            "Проверьте другой счёт или скорректируйте сумму.",
        )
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
        risk_warnings = _payment_risk_warnings(counterparty, amount)
        steps = []
        if awaiting:
            _check_funds(amount, minimum_remaining)
            steps.append(f"Проверен остаток счёта: {format_amount(bank.account['balance_minor'])}.")
            if minimum_remaining:
                left = bank.account["balance_minor"] - amount
                steps.append(f"После платежа останется {format_amount(left)}, резерв {format_amount(minimum_remaining)} соблюдён.")
        if risk_warnings:
            steps.append(f"Финансовый щит: {len(risk_warnings)} предупреждение(й).")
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
                return {**_payment_view(payment), "risk_warnings": risk_warnings}, steps
        stage = "awaiting" if awaiting else "draft"
        draft = _insert_draft(
            {**counterparty, "amount_minor": amount, "purpose": purpose, "minimum_remaining": minimum_remaining,
             "risk_warnings": risk_warnings}, stage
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
        raise PaymentError(422, "Для этой валюты курс не указан.")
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
            "document": f"Справка № {sequence:03}", "issued": issued,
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
            "address": counterparty.get("address", "г. Минск, ул. Заводская, 1"),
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


def _agent_amount_minor(value: int | float | str, currency: str = "BYN") -> int:
    if currency not in ("BYN", "RUB", "EUR", "USD") or isinstance(value, bool):
        raise PaymentError(422, "Проверьте сумму и валюту операции.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise PaymentError(422, "Укажите корректную сумму.") from error
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise PaymentError(422, "Сумма должна быть положительной и содержать не более двух знаков.")
    minor = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minor > 99_999_999_999:
        raise PaymentError(422, "Сумма превышает допустимый предел.")
    return minor


def _agent_nonnegative_minor(value: int | float | str) -> int:
    if isinstance(value, bool):
        raise PaymentError(422, "Укажите корректную сумму.")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise PaymentError(422, "Укажите корректную сумму.") from error
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        raise PaymentError(422, "Сумма должна быть неотрицательной и содержать не более двух знаков.")
    minor = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minor > 99_999_999_999:
        raise PaymentError(422, "Сумма превышает допустимый предел.")
    return minor


def _agent_public_action(action: dict) -> dict:
    return deepcopy(action["public"])


def _agent_action_parameters(**values: object) -> list[dict]:
    return [{"label": label, "value": str(value)} for label, value in values.items() if value is not None]


def _agent_account(value: str) -> dict:
    bank = _session_bank()
    token = value.casefold().strip()
    accounts = (bank.account, *bank.other_accounts)
    matches = [
        account for account in accounts
        if token in (
            account["reference"].casefold(), account["currency"].casefold(),
            account["label"].casefold(),
        )
        or token in account["label"].casefold()
        or token in account["reference"].casefold()
    ]
    if len(matches) != 1:
        raise PaymentError(422, "Уточните счёт списания или зачисления по названию или валюте.")
    return matches[0]


def _agent_employee(value: str) -> dict:
    employees = _session_bank().payroll["employees"]
    token = value.casefold().strip()
    matches = [
        employee for employee in employees
        if token == employee["id"].casefold()
        or token == employee["name"].casefold()
        or token in employee["name"].casefold()
    ]
    if len(matches) != 1:
        raise PaymentError(422, "Уточните фамилию сотрудника из зарплатного реестра.")
    return matches[0]


def _agent_card(value: str) -> dict:
    cards = _session_bank().cards
    token = value.casefold().strip()
    matches = [
        card for card in cards
        if token == card["id"].casefold()
        or token in card["number"].casefold()
        or token in card["holder"].casefold()
    ]
    if len(matches) != 1:
        raise PaymentError(422, "Уточните карту по владельцу или последним цифрам.")
    return matches[0]


def _agent_pending_action(
    kind: str,
    title: str,
    parameters: dict,
    display: list[dict],
    *,
    warnings: list[str] | None = None,
    requires_sms: bool = False,
) -> dict:
    bank = _session_bank()
    if len(bank.pending_actions) >= 20:
        raise PaymentError(429, "Открыто слишком много действий. Отмените ненужные и попробуйте снова.")
    action_id = uuid4().hex
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)
    public = {
        "id": action_id,
        "action_id": action_id,
        "type": kind,
        "title": title,
        "parameters": display,
        "warnings": warnings or [],
        "requires_sms": requires_sms,
        "expires_at": expires_at.isoformat(),
        "status": "awaiting_confirmation",
    }
    bank.pending_actions[action_id] = {
        "id": action_id,
        "kind": kind,
        "payload": deepcopy(parameters),
        "public": public,
        "expires_at": expires_at,
        "requires_sms": requires_sms,
    }
    record("action.prepared", action_id=action_id, tool_name=kind,
           execution_status="awaiting_confirmation", validation_result="passed")
    return deepcopy(public)


def prepare_pending_action(tool_name: str, arguments: dict) -> dict:
    """Validate a proposed assistant write and store it without changing bank state."""
    _guard()
    if not isinstance(arguments, dict):
        raise PaymentError(422, "Проверьте параметры действия.")
    bank = _session_bank()

    if tool_name == "propose_payment":
        counterparty = find_counterparty(str(arguments.get("counterparty", "")))
        if counterparty is None:
            raise PaymentError(422, "Укажите контрагента из справочника.")
        amount = _agent_amount_minor(arguments.get("amount"), arguments.get("currency", "BYN"))
        if arguments.get("currency", "BYN") != "BYN":
            raise PaymentError(422, "Платёж контрагенту доступен в BYN.")
        purpose = str(arguments.get("purpose", "")).strip()
        _validate_payment(amount, purpose)
        minimum_remaining = _agent_nonnegative_minor(arguments.get("minimum_remaining", 0))
        _check_funds(amount, minimum_remaining)
        warnings = _payment_risk_warnings(counterparty, amount)
        for payment in bank.payments:
            if (
                payment["status"] in ("awaiting", "draft")
                and payment["name"] == counterparty["name"]
                and payment["amount_minor"] == amount
                and payment["purpose"].casefold() == purpose.casefold()
            ):
                warnings.append("Похоже, такое поручение уже ожидает подписи или оплаты.")
                break
        return _agent_pending_action(
            "payment", "Платёж контрагенту",
            {"counterparty": counterparty, "amount_minor": amount, "purpose": purpose,
             "minimum_remaining": minimum_remaining},
            _agent_action_parameters(
                Контрагент=counterparty["name"], Счёт=counterparty["reference"],
                УНП=counterparty["unp"], Сумма=format_amount(amount),
                Назначение=purpose, Резерв=format_amount(minimum_remaining) if minimum_remaining else None,
            ),
            warnings=warnings, requires_sms=True,
        )

    if tool_name == "propose_transfer":
        if arguments.get("operation", "transfer") == "set_minimum_balance":
            amount = _agent_nonnegative_minor(arguments.get("amount"))
            return _agent_pending_action(
                "minimum_balance", "Изменение минимального остатка",
                {"minimum_balance_minor": amount, "expected_minimum": bank.minimum_balance_minor},
                _agent_action_parameters(
                    Счёт=bank.account["label"], Текущий_порог=format_amount(bank.minimum_balance_minor),
                    Новый_порог=format_amount(amount),
                ),
            )
        source = _agent_account(str(arguments.get("from_account", "")))
        destination = _agent_account(str(arguments.get("to_account", "")))
        if source["reference"] == destination["reference"]:
            raise PaymentError(422, "Выберите разные счета.")
        amount = _agent_amount_minor(arguments.get("amount"), source["currency"])
        if amount > source["balance_minor"]:
            raise PaymentError(409, f"На счёте доступно {format_amount(source['balance_minor'])} {source['currency']}.")
        received, rate = _convert_minor(amount, source["currency"], destination["currency"])
        return _agent_pending_action(
            "transfer", "Перевод между своими счетами",
            {"from_reference": source["reference"], "to_reference": destination["reference"],
             "amount_minor": amount},
            _agent_action_parameters(
                Откуда=f"{source['label']} · {source['currency']}",
                Куда=f"{destination['label']} · {destination['currency']}",
                Сумма=format_amount(amount).replace("BYN", source["currency"]),
                Зачисление=format_amount(received).replace("BYN", destination["currency"]),
                Курс=rate,
            ),
            requires_sms=True,
        )

    if tool_name == "propose_payroll_change":
        operation = arguments.get("operation")
        if bank.payroll["status"] == "awaiting":
            raise PaymentError(409, "Нельзя менять сотрудников, пока реестр ожидает подписи.")
        if operation == "submit_registry":
            employees = [row for row in bank.payroll["employees"] if row.get("included", True)]
            total = sum(row["amount_minor"] for row in employees)
            if not employees or total <= 0:
                raise PaymentError(409, "В реестре нет сотрудников с положительной суммой к выплате.")
            _check_funds(total)
            return _agent_pending_action(
                "payroll", bank.payroll["registry"],
                {"operation": operation},
                _agent_action_parameters(
                    Реестр=bank.payroll["registry"], Сотрудников=len(employees),
                    К_выплате=format_amount(total), Остаток=format_amount(bank.account["balance_minor"] - total),
                ),
                warnings=["Списание произойдёт только после подтверждения по СМС."],
                requires_sms=True,
            )
        if operation == "update_employee":
            employee = _agent_employee(str(arguments.get("employee", "")))
            fields = {}
            for name in ("base_amount", "bonus_amount", "deduction_amount"):
                if name in arguments:
                    fields[name.replace("_amount", "_minor")] = _agent_nonnegative_minor(arguments[name])
            if "pay_type" in arguments:
                fields["pay_type"] = str(arguments["pay_type"]).strip()
            if not fields:
                raise PaymentError(422, "Укажите, какие данные сотрудника изменить.")
            projected = {
                "base_minor": fields.get("base_minor", employee["base_minor"]),
                "bonus_minor": fields.get("bonus_minor", employee["bonus_minor"]),
                "deduction_minor": fields.get("deduction_minor", employee["deduction_minor"]),
            }
            if projected["base_minor"] + projected["bonus_minor"] - projected["deduction_minor"] <= 0:
                raise PaymentError(422, "Итоговая выплата сотруднику должна быть положительной.")
            return _agent_pending_action(
                "payroll_change", "Изменение данных сотрудника",
                {"operation": operation, "employee_id": employee["id"], "fields": fields},
                _agent_action_parameters(
                    Сотрудник=employee["name"],
                    **{label: format_amount(fields[key]) if key.endswith("_minor") else fields[key]
                       for key, label in (("base_minor", "Оклад"), ("bonus_minor", "Премия"),
                                          ("deduction_minor", "Удержание"), ("pay_type", "Схема оплаты"))
                       if key in fields},
                ),
            )
        if operation == "add_employee":
            required = ("name", "payout_account", "hire_date", "base_amount")
            if any(not arguments.get(key) for key in required):
                raise PaymentError(422, "Для нового сотрудника укажите ФИО, счёт, дату приёма и оклад.")
            try:
                date.fromisoformat(str(arguments["hire_date"]))
            except ValueError as error:
                raise PaymentError(422, "Укажите дату приёма в формате ГГГГ-ММ-ДД.") from error
            employee = {
                "name": str(arguments["name"]).strip(),
                "payout_account": str(arguments["payout_account"]).strip(),
                "hire_date": str(arguments["hire_date"]),
                "position": str(arguments.get("position", "Сотрудник")).strip(),
                "department": str(arguments.get("department", "Не указан")).strip(),
                "pay_type": str(arguments.get("pay_type", "Оклад")).strip(),
                "base_minor": _agent_amount_minor(arguments["base_amount"]),
                "bonus_minor": int(_agent_amount_minor(arguments["bonus_amount"])) if arguments.get("bonus_amount") else 0,
                "deduction_minor": int(_agent_amount_minor(arguments["deduction_amount"])) if arguments.get("deduction_amount") else 0,
                "note": str(arguments.get("note", "")).strip(),
                "included": True,
            }
            if employee["base_minor"] + employee["bonus_minor"] - employee["deduction_minor"] <= 0:
                raise PaymentError(422, "Итоговая выплата сотруднику должна быть положительной.")
            if not re.fullmatch(r"DEMO-BYN-\d{4,12}", employee["payout_account"]):
                raise PaymentError(422, "Проверьте реквизит счёта сотрудника.")
            return _agent_pending_action(
                "payroll_change", "Добавление сотрудника в реестр",
                {"operation": operation, "employee": employee},
                _agent_action_parameters(
                    Сотрудник=employee["name"], Счёт=employee["payout_account"],
                    Оклад=format_amount(employee["base_minor"]),
                    Премия=format_amount(employee["bonus_minor"]),
                    Удержание=format_amount(employee["deduction_minor"]),
                ),
            )
        raise PaymentError(422, "Выберите изменение сотрудника, добавление или отправку реестра.")

    if tool_name == "propose_card_action":
        operation = arguments.get("operation")
        card = _agent_card(str(arguments.get("card", "")))
        if operation == "set_limit":
            if "limit" not in arguments:
                raise PaymentError(422, "Укажите новый лимит карты.")
            limit = _agent_nonnegative_minor(arguments["limit"])
            return _agent_pending_action(
                "card_action", "Изменение лимита корпоративной карты",
                {"operation": operation, "card_id": card["id"], "expected_limit": card["limit_minor"],
                 "limit_minor": limit},
                _agent_action_parameters(
                    Карта=f"{card['title']} {card['number']}", Владелец=card["holder"],
                    Лимит=format_amount(card["limit_minor"]) + " → " + format_amount(limit),
                ),
                requires_sms=True,
            )
        expected = "Активна" if operation == "block" else "Заблокирована"
        desired = "Заблокирована" if operation == "block" else "Активна"
        if operation not in ("block", "unblock") or card["status"] != expected:
            raise PaymentError(409, f"Текущий статус карты: {card['status'].casefold()}.")
        return _agent_pending_action(
            "card_action", "Блокировка карты" if operation == "block" else "Разблокировка карты",
            {"operation": operation, "card_id": card["id"], "expected_status": expected},
            _agent_action_parameters(
                Карта=f"{card['title']} {card['number']}", Владелец=card["holder"],
                Статус=f"{expected} → {desired}",
            ),
            requires_sms=True,
        )

    if tool_name == "propose_credit_or_deposit":
        operation = arguments.get("operation")
        if operation == "credit_payment":
            token = str(arguments.get("product", "")).casefold()
            credit = next((item for item in bank.credits
                           if token in (item["id"].casefold(), item["product"].casefold())
                           or token in item["product"].casefold()), None)
            if not credit:
                raise PaymentError(422, "Уточните кредит по названию или номеру.")
            amount = int(_agent_amount_minor(arguments["amount"])) if arguments.get("amount") else min(
                credit["next_payment_minor"], credit["outstanding_minor"],
            )
            if credit["status"] != "Действующий" or amount > credit["outstanding_minor"]:
                raise PaymentError(409, "Проверьте статус кредита и сумму платежа.")
            _check_funds(amount)
            return _agent_pending_action(
                "credit_or_deposit", "Платёж по кредиту",
                {"operation": operation, "credit_id": credit["id"], "amount_minor": amount,
                 "expected_outstanding": credit["outstanding_minor"]},
                _agent_action_parameters(
                    Кредит=credit["product"], Номер=credit["id"], Сумма=format_amount(amount),
                    Остаток_после=format_amount(credit["outstanding_minor"] - amount),
                ),
                requires_sms=True,
            )
        if operation == "open_deposit":
            token = str(arguments.get("product", "")).casefold()
            offer = next((item for item in DEPOSIT_OFFERS
                          if token in (item["id"].casefold(), item["title"].casefold())
                          or token in item["title"].casefold()), None)
            if not offer:
                raise PaymentError(422, "Уточните программу депозита.")
            if "amount" not in arguments:
                raise PaymentError(422, "Укажите сумму депозита.")
            amount = _agent_amount_minor(arguments["amount"])
            create_deposit_minimums = {"stable": 500000, "flexible": 100000, "partner": 2000000, "savings": 50000}
            if amount < create_deposit_minimums[offer["id"]]:
                raise PaymentError(422, "Сумма меньше минимальной для выбранной программы.")
            _check_funds(amount)
            return _agent_pending_action(
                "credit_or_deposit", "Открытие депозита",
                {"operation": operation, "offer_id": offer["id"], "amount_minor": amount,
                 "expected_balance": bank.account["balance_minor"]},
                _agent_action_parameters(
                    Программа=offer["title"], Сумма=format_amount(amount),
                    Ставка=offer["rate"], Срок=offer["term"],
                ),
                requires_sms=True,
            )
        raise PaymentError(422, "Выберите платёж по кредиту или открытие депозита.")

    if tool_name == "propose_directory_or_certificate":
        operation = arguments.get("operation")
        if operation == "order_certificate":
            kind = arguments.get("kind")
            if kind not in ("tax", "fund"):
                raise PaymentError(422, "Уточните тип справки: налоговая или ФСЗН.")
            title = ("Справка об исполнении налоговых обязательств" if kind == "tax"
                     else "Справка об отсутствии обязательств перед ФСЗН")
            return _agent_pending_action(
                "directory_or_certificate", "Заказ справки",
                {"operation": operation, "kind": kind},
                _agent_action_parameters(Справка=title),
            )
        if operation == "add_counterparty":
            fields = {
                "name": str(arguments.get("name", "")).strip(),
                "unp": str(arguments.get("unp", "")).strip(),
                "reference": str(arguments.get("account_reference", "")).strip(),
                "bic": str(arguments.get("bic", "")).strip(),
                "category": str(arguments.get("category", "Другие списания")).strip(),
            }
            if not fields["name"] or not re.fullmatch(r"DEMO-UNP-\d{3,9}", fields["unp"]) \
                    or not re.fullmatch(r"DEMO-BYN-\d{4,12}", fields["reference"]) \
                    or not re.fullmatch(r"DEMO-[A-Z0-9]{3,12}", fields["bic"]):
                raise PaymentError(422, "Для добавления контрагента нужны название и корректные реквизиты.")
            if any(row["unp"] == fields["unp"] or row["reference"] == fields["reference"]
                   for row in bank.counterparties.values()):
                raise PaymentError(409, "Контрагент с таким УНП или счётом уже есть в справочнике.")
            return _agent_pending_action(
                "directory_or_certificate", "Добавление контрагента",
                {"operation": operation, "counterparty": fields},
                _agent_action_parameters(
                    Контрагент=fields["name"], УНП=fields["unp"], Счёт=fields["reference"],
                    БИК=fields["bic"], Категория=fields["category"],
                ),
            )
        raise PaymentError(422, "Выберите добавление контрагента или заказ справки.")

    raise PaymentError(422, "Неизвестный банковский инструмент записи.")


def get_pending_action(action_id: str) -> dict | None:
    action = _session_bank().pending_actions.get(action_id)
    if action is None:
        return None
    return _agent_public_action(action)


def pending_action_requires_sms(action_id: str) -> bool:
    action = _session_bank().pending_actions.get(action_id)
    return bool(action and action["requires_sms"])


def _get_pending_agent_action(action_id: str) -> dict:
    _guard()
    action = _session_bank().pending_actions.get(action_id)
    if action is None:
        raise PaymentError(404, "Отложенное действие не найдено.")
    if datetime.now(timezone.utc) >= action["expires_at"]:
        del _session_bank().pending_actions[action_id]
        raise PaymentError(410, "Предпросмотр истёк. Подготовьте новый.")
    return action


def send_pending_action_code(action_id: str) -> dict:
    from sms import request_code
    with LOCK:
        action = _get_pending_agent_action(action_id)
        if not action["requires_sms"]:
            raise PaymentError(409, "Для этого действия код из СМС не требуется.")
        return request_code(action_id)


def cancel_pending_action(action_id: str) -> dict:
    from sms import consume
    with LOCK:
        action = _get_pending_agent_action(action_id)
        del _session_bank().pending_actions[action_id]
        consume(action_id)
        record("action.cancelled", action_id=action_id, tool_name=action["kind"],
               execution_status="cancelled")
        return {"id": action_id, "status": "cancelled"}


def confirm_pending_action(action_id: str, code: str | None = None) -> dict:
    from sms import check_code, consume
    with LOCK:
        action = _get_pending_agent_action(action_id)
        if action["requires_sms"]:
            if code is None:
                raise PaymentError(409, "Запросите и введите код из СМС.")
            check_code(action_id, code)
        kind = action["kind"]
        payload = action["payload"]
        if kind == "payment":
            _check_funds(payload["amount_minor"], payload["minimum_remaining"])
            payment, _ = create_payment_draft(
                payload["counterparty"], payload["amount_minor"], payload["purpose"],
                awaiting=True, minimum_remaining=payload["minimum_remaining"],
            )
            result = confirm_payment(payment["id"])
        elif kind == "transfer":
            source = _account(payload["from_reference"])
            if source["balance_minor"] < payload["amount_minor"]:
                raise PaymentError(409, "Остаток счёта изменился. Подготовьте новый перевод.")
            result = transfer_between_accounts(
                payload["from_reference"], payload["to_reference"], payload["amount_minor"],
            )
        elif kind == "minimum_balance":
            bank = _session_bank()
            if bank.minimum_balance_minor != payload["expected_minimum"]:
                raise PaymentError(409, "Минимальный остаток изменился. Подготовьте новое действие.")
            bank.minimum_balance_minor = payload["minimum_balance_minor"]
            record("account.minimum_balance", result="updated",
                   amount_minor=payload["minimum_balance_minor"])
            result = {"minimum_balance_minor": bank.minimum_balance_minor}
        elif kind == "payroll":
            amount = sum(row["amount_minor"] for row in _session_bank().payroll["employees"] if row.get("included", True))
            _check_funds(amount)
            result = submit_payroll_registry()
        elif kind == "payroll_change":
            if payload["operation"] == "update_employee":
                result = update_employee(payload["employee_id"], payload["fields"])
            else:
                result = add_employee(payload["employee"])
        elif kind == "card_action":
            card = next((row for row in _session_bank().cards if row["id"] == payload["card_id"]), None)
            if card is None:
                raise PaymentError(404, "Карта не найдена.")
            if payload["operation"] == "set_limit":
                if card["limit_minor"] != payload["expected_limit"]:
                    raise PaymentError(409, "Лимит карты изменился. Подготовьте новое действие.")
                result = update_card_limit(card["id"], payload["limit_minor"])
            else:
                if card["status"] != payload["expected_status"]:
                    raise PaymentError(409, "Статус карты изменился. Подготовьте новое действие.")
                result = toggle_card(card["id"])
        elif kind == "credit_or_deposit":
            if payload["operation"] == "credit_payment":
                credit = next((row for row in _session_bank().credits if row["id"] == payload["credit_id"]), None)
                if credit is None or credit["outstanding_minor"] != payload["expected_outstanding"]:
                    raise PaymentError(409, "Остаток кредита изменился. Подготовьте новый платёж.")
                _check_funds(payload["amount_minor"])
                result = pay_credit(payload["credit_id"], payload["amount_minor"])
            else:
                if _session_bank().account["balance_minor"] != payload["expected_balance"]:
                    raise PaymentError(409, "Остаток счёта изменился. Подготовьте новый депозит.")
                result = create_deposit(payload["offer_id"], payload["amount_minor"])
        elif kind == "directory_or_certificate":
            if payload["operation"] == "order_certificate":
                result = order_payroll_certificate(payload["kind"])
            else:
                result = add_counterparty(payload["counterparty"])
        else:
            raise PaymentError(422, "Неизвестный тип отложенного действия.")
        del _session_bank().pending_actions[action_id]
        if action["requires_sms"]:
            consume(action_id)
        record("action.completed", action_id=action_id, tool_name=kind,
               execution_status="completed")
        return {"id": action_id, "status": "completed", "title": action["public"]["title"],
                "result": deepcopy(result)}


def format_amount(amount_minor: int) -> str:
    whole, fraction = divmod(abs(amount_minor), 100)
    return f"{whole:,}".replace(",", " ") + f",{fraction:02d} BYN"
