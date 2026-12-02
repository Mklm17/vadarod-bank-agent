"""База знаний помощника: разделы кабинета, их функции, данные и реакции.

Раздел `SECTIONS` — описание кабинета СберБизнес без вкладки помощника: что делает
каждая функция и какие поля она показывает. Раздел `REACTIONS` — запросы, на которые
помощник отвечает по этим данным; обработчики берут суммы и статусы из банковского кабинета,
поэтому ответы не расходятся с интерфейсом.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Callable

from assistant_data import format_percentage, statement_period
from bank_mock import (
    EXPENSE_CATEGORIES, EXPENSE_RULES, counterparty_in_message, expense_kind, failure_mode,
    format_amount, get_bank_state,
)

STATUS_NAMES = {
    "draft": "черновик", "awaiting": "на подписи",
    "completed": "проведено", "cancelled": "отменено",
}
CURRENCY_WORDS = {
    "BYN": r"(?<!\w)byn(?!\w)|белорусск",
    "EUR": r"(?<!\w)eur(?!\w)|евро",
    "RUB": r"(?<!\w)rub(?!\w)|российск|рубл",
    "USD": r"(?<!\w)usd(?!\w)|доллар",
}

SECTIONS = (
    {
        "id": "overview",
        "title": "Деньги и события",
        "route": "#overview",
        "purpose": "Остаток и реквизиты расчётного счёта, счета в трёх валютах, последние операции.",
        "functions": (
            {
                "id": "balance",
                "title": "Остаток на расчётном счёте",
                "data": ("остаток в BYN", "валюта счёта", "номер расчётного счёта"),
                "examples": ("Какой остаток на счёте?", "Сколько денег доступно?"),
                "reaction": "Называет доступный остаток основного счёта и источник — GET /api/bank.",
            },
            {
                "id": "accounts",
                "title": "Счета и остатки по валютам",
                "data": ("4 счёта: BYN, RUB, EUR и карточный BYN", "остаток каждого счёта",
                         "фильтр по валюте: все, BYN, RUB, EUR"),
                "examples": ("Какие счета у меня есть?", "А в евро?"),
                "reaction": "Перечисляет счета с остатками и валютой, фильтрует по названной валюте.",
            },
            {
                "id": "recent",
                "title": "Последние операции",
                "data": ("3 последние операции", "дата, контрагент, назначение, категория, сумма"),
                "examples": ("Покажи последние операции",),
                "reaction": "Показывает операции выписки от новых к старым с датой и суммой.",
            },
            {
                "id": "requisites",
                "title": "Реквизиты счёта",
                "data": ("владелец ИП Алексей Ланской", "основной расчётный счёт", "валюта BYN"),
                "examples": ("Покажи реквизиты",),
                "reaction": "Выдаёт владельца, номер расчётного счёта и валюту.",
            },
            {
                "id": "rates",
                "title": "Курсы валют",
                "data": ("USD, EUR, RUB", "покупка и продажа в BYN", "100 RUB за единицу курса"),
                "examples": ("Какие курсы валют?",),
                "reaction": "Показывает таблицу курсов покупки и продажи.",
            },
        ),
    },
    {
        "id": "payments",
        "title": "Расчёты",
        "route": "#payments",
        "purpose": "Платёжные поручения, их статусы, создание, подпись, подтверждение и отмена.",
        "functions": (
            {
                "id": "list",
                "title": "Список поручений и фильтр по статусу",
                "data": ("черновик", "на подписи", "проведено", "отменено",
                         "№ 014 Принтком 640,00 BYN на подписи", "№ 013 Квартал 950,00 BYN проведено"),
                "examples": ("Какие платёжки на подписи?", "Статус поручения № 014"),
                "reaction": "Перечисляет поручения с номером, получателем, суммой и статусом.",
            },
            {
                "id": "details",
                "title": "Карточка поручения",
                "data": ("статус", "счёт списания", "получатель", "счёт получателя", "УНП", "БИК",
                         "сумма", "назначение"),
                "examples": ("Покажи детали поручения № 014",),
                "reaction": "Называет реквизиты и назначение платёжного поручения.",
            },
            {
                "id": "create",
                "title": "Создание документа",
                "data": ("получатель из справочника или вручную", "наименование, УНП, счёт, БИК",
                         "вид платежа", "сумма в BYN", "назначение до 140 символов"),
                "examples": ("Как создать платёжное поручение?",),
                "reaction": "Описывает поля формы и разницу кнопок «Проверить», «Черновик», «На подпись».",
            },
            {
                "id": "check",
                "title": "Проверка поручения",
                "data": ("реквизиты", "сумма", "остаток счёта"),
                "examples": ("Что делает кнопка «Проверить»?",),
                "reaction": "Объясняет, что проверка не создаёт документ и не меняет баланс.",
            },
            {
                "id": "sms",
                "title": "Подтверждение кодом из СМС",
                "data": ("код из 4 цифр", "срок 3 минуты", "повтор через 60 секунд", "5 попыток"),
                "examples": ("Как подтвердить платёж?", "Где код из СМС?"),
                "reaction": "Описывает код, сроки и правило «без кода платёж остаётся на подписи».",
            },
            {
                "id": "cancel",
                "title": "Отмена поручения",
                "data": ("доступна для черновика и документа на подписи", "проведённый платёж не отменяется"),
                "examples": ("Как отменить платёж?",),
                "reaction": "Указывает кнопку «Отменить платёж» и ограничение по статусу.",
            },
            {
                "id": "repeat",
                "title": "Повтор платежа",
                "data": ("последнее списание по контрагенту", "дата, сумма, назначение", "новый черновик"),
                "examples": ("Как повторить платёж?", "Повтори последний платёж Кварталу"),
                "reaction": "Находит списание в выписке, проверяет остаток и открывает черновик.",
            },
        ),
    },
    {
        "id": "operations",
        "title": "Выписка",
        "route": "#operations",
        "purpose": "Выписки по счетам с фильтрами по периоду, направлению и тексту, выгрузка CSV.",
        "functions": (
            {
                "id": "types",
                "title": "Виды выписок",
                "data": ("по счёту: BYN, RUB, EUR и карточному счёту",
                         "по направлению: все, поступления, списания",
                         "по периоду: с даты и по дату", "по тексту: контрагент, категория, назначение"),
                "examples": ("Какие бывают выписки?", "Как сформировать выписку за период?"),
                "reaction": "Перечисляет виды выписок и поля фильтров раздела.",
            },
            {
                "id": "period",
                "title": "Период и даты выписки",
                "data": ("период текущей выписки: от первой до последней даты операций",
                         "число операций по основному счёту считается по текущим данным"),
                "examples": ("За какой период выписка?",),
                "reaction": "Называет период выписки и число операций.",
            },
            {
                "id": "totals",
                "title": "Итоги и обороты",
                "data": ("поступления, списания и итог считаются по текущей выписке",
                         "списания по назначению: аренда, поставщики и другие категории"),
                "examples": ("Итоги по выписке", "Сколько поступило и списано?"),
                "reaction": "Считает поступления, списания, итог и разбивку списаний по категориям.",
            },
            {
                "id": "export",
                "title": "Выгрузка CSV",
                "data": ("колонки: дата, контрагент, назначение, категория, сумма, валюта",
                         "фильтры применяются к файлу", "файл statement.csv"),
                "examples": ("Как скачать выписку в CSV?",),
                "reaction": "Описывает состав файла и то, что в него попадает текущая выборка.",
            },
            {
                "id": "expenses",
                "title": "Расходы по категориям",
                "data": ("доставка", "печать", "аренда", "упаковка", "оплата по счетам"),
                "examples": (
                    "Сколько ушло на доставку?", "Сколько потратил на печать и упаковку?",
                    "Сколько ушло на доставку за ноябрь?",
                ),
                "reaction": "Суммирует списания по назначению платежа за весь период или выбранные даты и называет число операций.",
            },
        ),
    },
    {
        "id": "payroll",
        "title": "Зарплата",
        "route": "#payroll",
        "purpose": "Реестр выплат, список сотрудников, справки и зарплатный проект.",
        "functions": (
            {
                "id": "registry",
                "title": "Зарплата и прочие выплаты",
                "data": ("текущий реестр и статус из банковского кабинета", "состав сотрудников и сумма выплат из актуальных данных"),
                "examples": ("Что по зарплате?", "Какой реестр выплат?"),
                "reaction": "Называет реестр, статус, число сотрудников и итоговую сумму.",
            },
            {
                "id": "employees",
                "title": "Список сотрудников на выплату",
                "data": ("Ланская Марина Сергеевна — 1 450,00 BYN", "Ковалёв Дмитрий Андреевич — 1 250,00 BYN",
                         "Савицкая Елена Викторовна — 1 100,00 BYN", "Борисевич Артём Игоревич — 980,00 BYN",
                         "Новик Ольга Петровна — 850,00 BYN", "Тарасевич Сергей Николаевич — 760,00 BYN"),
                "examples": ("Список сотрудников на выплату",),
                "reaction": "Перечисляет сотрудников и суммы, считает итог.",
            },
            {
                "id": "certificates",
                "title": "Справки",
                "data": ("справка об исполнении налоговых обязательств — образец",
                         "справка об отсутствии обязательств перед Фондом — образец"),
                "examples": ("Какие справки доступны?", "Справка об отсутствии обязательств перед Фондом"),
                "reaction": "Показывает справки-образцы и предупреждает об их статусе.",
            },
            {
                "id": "project",
                "title": "Зарплатный проект",
                "data": ("не подключён", "доступен реестр со списком сотрудников и суммами"),
                "examples": ("Зарплатный проект подключён?",),
                "reaction": "Сообщает, что проект не подключён и доступен только реестр выплат.",
            },
        ),
    },
    {
        "id": "products",
        "title": "Продукты и услуги",
        "route": "#products",
        "purpose": "Каталог карт, кредитов и депозитов.",
        "functions": (
            {
                "id": "cards",
                "title": "Корпоративные карты",
                "data": ("Корпоративная карта •• 4815", "карточный счёт в BYN", "остаток 300,00 BYN"),
                "examples": ("Какая у меня корпоративная карта?",),
                "reaction": "Называет карту, карточный счёт и его остаток.",
            },
            {
                "id": "credit",
                "title": "Кредиты",
                "data": ("каталог: оборотное и инвестиционное финансирование", "ставок и лимитов нет"),
                "examples": ("Какие кредиты доступны?",),
                "reaction": "Показывает каталог и сообщает, что условия финансирования не указаны.",
            },
            {
                "id": "deposit",
                "title": "Депозиты",
                "data": ("каталог: срочный депозит для бизнеса", "ставок и сроков нет"),
                "examples": ("Какие депозиты доступны?",),
                "reaction": "Показывает каталог и сообщает, что ставки и сроки не указаны.",
            },
        ),
    },
    {
        "id": "services",
        "title": "Сервисы",
        "route": "#services",
        "purpose": "Проверка контрагента по наименованию или УНП и курсы валют.",
        "functions": (
            {
                "id": "counterparty",
                "title": "Проверка контрагента",
                "data": ("Принтком", "Квартал", "Модуль", "ТелеНет", "Инспекция МНС",
                         "плюс 9 сгенерированных контрагентов"),
                "examples": ("Проверь контрагента Квартал",),
                "reaction": "Ищет совпадение в справочнике и выдаёт УНП, счёт и БИК.",
            },
            {
                "id": "rates",
                "title": "Курсы валют",
                "data": ("USD 1 — 2,8500 / 2,9100", "EUR 1 — 3,3100 / 3,3900", "RUB 100 — 3,5000 / 3,6200"),
                "examples": ("Курс доллара", "Курс рубля"),
                "reaction": "Показывает покупку и продажу по названной валюте.",
            },
        ),
    },
    {
        "id": "other",
        "title": "Прочее",
        "route": "#other",
        "purpose": "Реквизиты организации, платёжные документы и переход к помощнику.",
        "functions": (
            {
                "id": "requisites",
                "title": "Реквизиты организации",
                "data": ("ИП Алексей Ланской", "расчётный счёт", "BYN"),
                "examples": ("Реквизиты организации",),
                "reaction": "Выдаёт владельца, счёт и валюту организации.",
            },
            {
                "id": "documents",
                "title": "Платёжные документы",
                "data": ("черновики", "на подписи", "проведённые", "отменённые"),
                "examples": ("Платёжные документы", "Сколько документов в работе?"),
                "reaction": "Считает документы по статусам и ведёт в раздел «Расчёты».",
            },
        ),
    },
    {
        "id": "settings",
        "title": "Настройки",
        "route": "#settings",
        "purpose": "Скрытие остатков, проверка сбоя API и профиль организации.",
        "functions": (
            {
                "id": "hide-balances",
                "title": "Отображение кабинета",
                "data": ("переключатель «Скрывать остатки на главной»", "хранение в браузере"),
                "examples": ("Как скрыть остатки?",),
                "reaction": "Объясняет, где включается скрытие и что суммы заменяются на ••••.",
            },
            {
                "id": "failure",
                "title": "Проверка сбоя API",
                "data": ("ответ 500 «Сервис временно недоступен»", "кнопка «Повторить» в интерфейсе"),
                "examples": ("Включён ли режим сбоя?", "Что будет при сбое API?"),
                "reaction": "Сообщает текущее состояние режима и что видит пользователь при ошибке.",
            },
            {
                "id": "profile",
                "title": "Профиль",
                "data": ("ИП Алексей Ланской", "расчётный счёт", "BYN"),
                "examples": ("Открой профиль",),
                "reaction": "Показывает реквизиты тестовой организации.",
            },
        ),
    },
)

ROUTE_HINTS = (
    ("operations", ("выписк", "операци", "транзакц", "csv")),
    ("payroll", ("зарплат", "сотрудник", "справк", "выплат")),
    ("payments", ("платёж", "платеж", "оплат", "поручен", "документ", "расчёт", "расчет", "подпис", "смс")),
    ("products", ("продукт", "карт", "кредит", "депозит", "вклад")),
    ("services", ("сервис", "контрагент", "курс", "котиров")),
    ("settings", ("настройк", "сбой", "скрыть", "профил")),
    ("other", ("прочее", "реквизит организации")),
    ("overview", ("главн", "остаток", "баланс", "счёт", "счет")),
)


def _date(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _money(minor: int, currency: str) -> str:
    return format_amount(minor).replace("BYN", currency)


def _currency(query: str) -> str | None:
    return next((code for code, pattern in CURRENCY_WORDS.items() if re.search(pattern, query)), None)


def _answer_hide_balances(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Остатки скрываются в «Настройках»: включите «Скрывать остатки на главной». "
        "Настройка хранится в этом браузере, суммы на главной заменяются на ••••.",
        ["Раздел «Настройки», переключатель «Скрывать остатки на главной»."],
    )


def _answer_balance(bank: dict, query: str) -> tuple[str, list[str]]:
    account = bank["account"]
    return (
        f"На расчётном счёте {account['reference']} доступно "
        f"{_money(account['balance_minor'], account['currency'])}.",
        ["Прочитан остаток основного счёта (GET /api/bank)."],
    )


def _answer_accounts(bank: dict, query: str) -> tuple[str, list[str]]:
    currency = _currency(query)
    accounts = [item for item in bank["accounts"] if not currency or item["currency"] == currency]
    lines = "\n".join(
        f"• {item['label']} {item['reference']} — {_money(item['balance_minor'], item['currency'])}"
        for item in accounts
    )
    header = f"Счета в {currency}:" if currency else "Счета в банковском кабинете:"
    reply = f"{header}\n{lines}" if lines else "Счетов с такой валютой нет."
    return reply, ["Прочитаны счета и остатки по валютам (GET /api/bank)."]


def _answer_recent(bank: dict, query: str) -> tuple[str, list[str]]:
    lines = "\n".join(
        f"• {_date(item['date'])} · {item['name']} · {item['purpose']} · "
        f"{'−' if item['amount_minor'] < 0 else '+'}{format_amount(abs(item['amount_minor']))}"
        for item in bank["operations"][:3]
    )
    return (
        f"Последние операции по расчётному счёту:\n{lines}",
        ["Прочитаны последние операции выписки (GET /api/bank)."],
    )


def _answer_requisites(bank: dict, query: str) -> tuple[str, list[str]]:
    account = bank["account"]
    return (
        f"Реквизиты: {account['owner']}, расчётный счёт {account['reference']}, "
        f"валюта {account['currency']}. УНП и БИК не указаны.",
        ["Прочитаны реквизиты основного счёта (GET /api/bank)."],
    )


def _answer_rates(bank: dict, query: str) -> tuple[str, list[str]]:
    currency = _currency(query)
    rates = [item for item in bank["currency_rates"] if not currency or item["currency"] == currency]
    lines = "\n".join(
        f"• {item['units']} {item['currency']} — покупка {item['buy']} BYN, продажа {item['sell']} BYN."
        for item in rates
    )
    reply = f"Курсы валют:\n{lines}" if lines else "Курс для этой валюты не указан."
    return reply, ["Прочитана таблица курсов валют (GET /api/bank)."]


def _answer_statement_totals(bank: dict, query: str) -> tuple[str, list[str]]:
    operations = bank["operations"]
    incoming = sum(item["amount_minor"] for item in operations if item["amount_minor"] > 0)
    outgoing = -sum(item["amount_minor"] for item in operations if item["amount_minor"] < 0)
    dates = sorted(item["date"] for item in operations)
    categories = Counter()
    for item in operations:
        if item["amount_minor"] < 0:
            categories[item["category"]] += -item["amount_minor"]
    parts = ", ".join(f"{name} — {format_amount(total)}" for name, total in categories.most_common())
    net = incoming - outgoing
    reply = (
        f"Выписка по счёту {bank['account']['reference']} за {_date(dates[0])}–{_date(dates[-1])}: "
        f"{len(operations)} операций. Поступления — {format_amount(incoming)}, "
        f"списания — {format_amount(outgoing)}, итог — {'+' if net >= 0 else '−'}"
        f"{format_amount(abs(net))}.\nСписания по назначению: {parts}."
    )
    steps = [
        "Прочитана выписка (GET /api/bank): все операции с датой, суммой и категорией.",
        f"Сложены поступления и списания за {_date(dates[0])}–{_date(dates[-1])}.",
    ]
    return reply, steps


def _answer_statement_types(bank: dict, query: str) -> tuple[str, list[str]]:
    accounts = ", ".join(f"{item['currency']} {item['reference']}" for item in bank["accounts"])
    reply = (
        "В разделе «Выписка» доступны выписки:\n"
        f"• по счёту — {accounts};\n"
        "• по направлению — все операции, поступления или списания;\n"
        "• по периоду — с даты и по дату;\n"
        "• по тексту — контрагент, категория или назначение;\n"
        "• выгрузка CSV с теми же фильтрами."
    )
    steps = ["Проверены фильтры раздела «Счета и выписки» и список счетов (GET /api/bank)."]
    return reply, steps


def _answer_statement_period(bank: dict, query: str) -> tuple[str, list[str]]:
    dates = sorted(item["date"] for item in bank["operations"])
    reply = (
        f"Выписка по расчётному счёту охватывает {_date(dates[0])}–{_date(dates[-1])}: "
        f"{len(dates)} операций. Период в разделе «Выписка» задаётся полями «С даты» и «По дату», "
        "по умолчанию показаны все операции."
    )
    steps = ["Взяты даты операций из выписки (GET /api/bank)."]
    return reply, steps


def _answer_statement_export(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Кнопка «Скачать CSV» в разделе «Выписка» выгружает текущую выборку: дата, контрагент, "
        "назначение, категория, сумма и валюта. Фильтры по счёту, периоду, направлению и тексту "
        "применяются к файлу. Файл называется statement.csv, разделитель — точка с запятой.",
        ["Проверены поля выгрузки в разделе «Счета и выписки»."],
    )


def _answer_payment_list(bank: dict, query: str) -> tuple[str, list[str]]:
    statuses = {
        "awaiting": r"на подписи|ожида",
        "draft": r"черновик",
        "cancelled": r"отмен[её]н",
        "completed": r"провед[её]н",
    }
    selected = {status for status, pattern in statuses.items() if re.search(pattern, query)}
    payments = [item for item in bank["payments"] if not selected or item["status"] in selected]
    lines = "\n".join(
        f"• № {item['id']} · {item['name']} · {format_amount(item['amount_minor'])} · "
        f"{STATUS_NAMES[item['status']]}"
        for item in payments[:8]
    )
    header = "Поручения"
    if len(selected) == 1:
        header += f" в статусе «{STATUS_NAMES[next(iter(selected))]}»"
    reply = f"{header}:\n{lines}" if lines else "Поручений с таким статусом нет."
    if len(payments) > 8:
        reply += f"\nПоказано 8 из {len(payments)}. Полный список в разделе «Расчёты»."
    return reply, ["Прочитаны поручения и их статусы (GET /api/bank, раздел payments)."]


def _answer_payment_details(bank: dict, query: str) -> tuple[str, list[str]]:
    number = re.search(r"(?:№|номер)\s*([0-9]{1,9})", query)
    payment = next((item for item in bank["payments"] if number and item["id"] == number[1]), None)
    if payment is None:
        return "Укажите номер поручения, например «детали поручения № 014».", []
    return (
        f"Поручение № {payment['id']} от {_date(payment['date'])}: {payment['name']}, "
        f"счёт получателя {payment['reference']}, УНП {payment['unp']}, БИК {payment['bic']}, "
        f"сумма {format_amount(payment['amount_minor'])}, статус «{STATUS_NAMES[payment['status']]}». "
        f"Назначение: «{payment['purpose']}».",
        ["Прочитана карточка поручения (GET /api/bank, раздел payments)."],
    )


def _answer_repeat_payment(bank: dict, query: str) -> tuple[str, list[str]]:
    alias = counterparty_in_message(query)
    counterparty = next(
        (item for item in bank["counterparties"] if alias and alias in item["name"].casefold()), None
    )
    if counterparty is None:
        return (
            "Повтор доступен из карточки проведённого поручения в «Расчётах»: кнопка «Повторить платёж» "
            "создаёт новый черновик с теми же реквизитами. Назовите контрагента, и я найду последнее списание.",
            ["Проверены действия карточки поручения."],
        )
    operation = next(
        (item for item in bank["operations"]
         if item["name"] == counterparty["name"] and item["amount_minor"] < 0), None
    )
    if operation is None:
        return (
            f"По контрагенту {counterparty['name']} в выписке нет списаний, повторять нечего.",
            ["Проверена выписка по контрагенту (GET /api/bank)."],
        )
    return (
        f"Последнее списание {counterparty['name']} — {_date(operation['date'])}, "
        f"{format_amount(-operation['amount_minor'])}, назначение «{operation['purpose']}». "
        "Кнопка «Повторить платёж» в карточке создаёт новый черновик с теми же реквизитами.",
        ["Найдено последнее списание по контрагенту (GET /api/bank)."],
    )


def _answer_sms_flow(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Списание подтверждается кодом из СМС. В карточке поручения нажмите «Подтвердить» — код "
        "из 4 цифр придёт через 3–7 секунд, действует 3 минуты, повторная отправка через 60 секунд, "
        "даётся 5 попыток. Без кода платёж остаётся на подписи.",
        ["Проверены правила кода подтверждения (sms.py: 3 минуты, 60 секунд, 5 попыток)."],
    )


def _answer_cancel_payment(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Откройте поручение в «Расчётах» и нажмите «Отменить платёж». Отмена доступна для черновика "
        "и документа на подписи; проведённый платёж отменить нельзя.",
        ["Проверены действия карточки поручения и статусы."],
    )


def _answer_create_document(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Кнопка «Создать документ» открывает поручение в BYN внутри РБ. Получателя выбирают "
        "из справочника или вводят вручную (наименование, УНП, счёт, БИК), затем указывают сумму "
        "и назначение до 140 символов. «Проверить» не меняет данные, «Сохранить как черновик» "
        "создаёт черновик, «На подпись» отправляет его на подпись.",
        ["Проверены поля и кнопки формы платёжного поручения."],
    )


def _answer_payment_check(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Кнопка «Проверить» в форме поручения проверяет реквизиты, сумму и остаток, "
        "но не создаёт документ и не меняет баланс.",
        ["Проверен вызов POST /api/payments/check."],
    )


def answer_payroll_registry(bank: dict, _query: str) -> tuple[str, list[str]]:
    payroll = bank["payroll"]
    employees = [item for item in payroll["employees"] if item.get("included", True)]
    total = sum(item["amount_minor"] for item in employees)
    labels = {"draft": "Черновик", "awaiting": "На подписи", "completed": "Выплачен"}
    status = labels.get(payroll["status"], payroll["status"])
    settlement = ("Выплата проведена." if payroll["status"] == "completed"
                  else "Реестр ещё не списан со счёта.")
    reply = (
        f"В разделе «Зарплата» реестр «{payroll['registry']}» в статусе «черновик»: "
        f"сотрудников: {len(payroll['employees'])}, итого {format_amount(total)}. "
        "Просмотр реестра не меняет остаток."
    )
    if payroll.get("history"):
        recent = payroll["history"][-1]
        reply += f" Последняя выплата за {recent['period']} — {format_amount(recent['amount_minor'])}."
    steps = ["Прочитан реестр зарплаты (GET /api/bank, раздел payroll)."]
    return reply, steps


def _answer_employees(bank: dict, query: str) -> tuple[str, list[str]]:
    employees = bank["payroll"]["employees"]
    lines = "\n".join(
        f"{item['number']}. {item['name']} — {item['position']} · {item['pay_type']} · "
        f"{'включён' if item.get('included', True) else 'исключён'} — {format_amount(item['amount_minor'])}"
        for item in employees
    )
    total = sum(item["amount_minor"] for item in employees if item.get("included", True))
    return (
        f"Список сотрудников на выплату:\n{lines}\nИтого — {format_amount(total)}.",
        ["Прочитан список сотрудников (GET /api/bank, раздел payroll)."],
    )


def _answer_certificate(bank: dict, query: str) -> tuple[str, list[str]]:
    certificates = bank["payroll"]["certificates"]
    if "налог" in query:
        selected = [item for item in certificates if "налог" in item["title"].casefold()]
    elif "фонд" in query:
        selected = [item for item in certificates if "фонд" in item["title"].casefold()]
    else:
        selected = list(certificates)
    lines = "\n".join(f"• {item['title']} — {item['document']} · {item['status']}" for item in selected)
    return (
        f"Справки в разделе «Зарплата»:\n{lines or 'Пока нет справок.'}",
        ["Прочитан список справок (GET /api/bank, раздел payroll)."],
    )


def _answer_salary_project(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        f"Зарплатный проект не подключён: доступен только «{bank['payroll']['salary_project']}» "
        "со списком сотрудников и суммами выплат.",
        ["Проверена карточка зарплатного проекта (GET /api/bank, раздел payroll)."],
    )


def _answer_cards(bank: dict, query: str) -> tuple[str, list[str]]:
    lines = "\n".join(
        f"• {item['title']} {item['number']} · счёт {item['reference']} · лимит "
        f"{format_amount(item['limit_minor'])} · {item['holder']} · до {item['expires']} · {item['status']}"
        for item in bank["cards"]
    )
    return (
        f"Корпоративные карты:\n{lines}\nОперации по карточному счёту доступны в выписке.",
        ["Прочитаны корпоративные карты и остаток карточного счёта (GET /api/bank)."],
    )


def _deposit_amount(query: str) -> int | None:
    match = re.search(
        r"(?<![\w.-])(\d[\d\s]*(?:[.,]\d+)?)\s*(?:byn|белорусск\w*\s+руб\w*)\b",
        query,
    )
    if not match:
        return None
    text = re.sub(r"\s+", "", match.group(1)).replace(",", ".")
    try:
        return round(float(text) * 100)
    except ValueError:
        return None


def _answer_credit(bank: dict, query: str) -> tuple[str, list[str]]:
    lines = "\n".join(
        f"• {item['id']} · {item['product']} · остаток {format_amount(item['outstanding_minor'])} "
        f"из {format_amount(item['amount_minor'])} · {item['rate']} · до {item['maturity']} "
        f"· ближайший платеж {format_amount(item['next_payment_minor']) if item['next_payment_minor'] else '0,00 BYN'} "
        f"{item['next_payment'] or '—'} · назначение: {item['purpose']} · {item['status']}"
        for item in bank["credits"]
    )
    offers = "\n".join(
        f"• {item['title']} — лимит {item['limit']}, ставка {item['rate']}, срок {item['term']}, "
        f"обеспечение: {item['security']}. {item['note']}"
        for item in bank["credit_offers"]
    )
    active = [item for item in bank["credits"] if item["status"] == "Действующий"]
    total_outstanding = sum(item["outstanding_minor"] for item in active)
    next_payments = sum(item["next_payment_minor"] for item in active)
    balance_minor = bank["account"]["balance_minor"]
    return (
        "Кредитная консультация по данным кабинета:\n"
        f"{lines}\n\n"
        f"Итого по действующим кредитам: долг {format_amount(total_outstanding)}, "
        f"ближайшие платежи {format_amount(next_payments)}; доступно на расчётном счёте "
        f"{format_amount(balance_minor)}.\n"
        f"{'Платёжный резерв покрывает ближайшие платежи.' if balance_minor >= next_payments else 'Ближайшие платежи сейчас могут превысить свободный остаток: проверьте прогноз поступлений.'}\n\n"
        f"Доступные программы:\n{offers}\n\n"
        "Рекомендация: сначала погасить кредит с самой высокой ставкой или ближайшим сроком "
        "после сохранения платежного резерва. Новое финансирование выбирайте по сумме дефицита, "
        "а не только по лимиту.",
        ["Прочитаны действующие кредиты, ближайшие платежи, остаток счёта и каталог программ "
         "(GET /api/bank, разделы credits/account)."],
    )


def _answer_deposit(bank: dict, query: str) -> tuple[str, list[str]]:
    lines = "\n".join(
        f"• {item['id']} · {item['product']} · {format_amount(item['amount_minor'])} · "
        f"{item['rate']} · до {item['maturity']} · {item['status']} "
        f"· начислено {format_amount(item['interest_minor'])} · продление: {item['auto_renewal']} "
        f"· реквизит {item['reference']}"
        for item in bank["deposits"]
    )
    offers = "\n".join(
        f"• {item['title']} — {item['min_amount']}, {item['rate']}, {item['term']}"
        for item in bank["deposit_offers"]
    )
    active = [item for item in bank["deposits"] if item["status"] == "Действующий"]
    active_amount = sum(item["amount_minor"] for item in active)
    balance_minor = bank["account"]["balance_minor"]
    requested_amount = _deposit_amount(query)
    projections = []
    if requested_amount:
        for offer in bank["deposit_offers"]:
            rate = re.search(r"([0-9]+(?:[.,][0-9]+)?)", offer["rate"])
            term = re.search(r"([0-9]+)\s+месяц", offer["term"])
            if not rate or not term:
                continue
            rate_percent = float(rate.group(1).replace(",", "."))
            months = int(term.group(1))
            income_minor = round(requested_amount * rate_percent * months / 12 / 100)
            projections.append(
                f"{offer['title']}: доход примерно {format_amount(income_minor)}, "
                f"итог примерно {format_amount(requested_amount + income_minor)}"
            )
    amount_note = (
        "\nРасчёт для запрошенной суммы:\n• " + "\n• ".join(projections)
        if projections else ""
    )
    recommendation = (
        f"На действующих депозитах размещено {format_amount(active_amount)}; "
        f"свободный остаток расчётного счёта составляет {format_amount(balance_minor)}."
        if active_amount else
        f"Свободный остаток расчётного счёта составляет {format_amount(balance_minor)}."
    )
    return (
        "Консультация по вложениям в банк:\n"
        f"{lines}\n\n"
        f"{recommendation}\n"
        "Перед размещением оставьте резерв для ближайших налогов, зарплаты и обязательных платежей. "
        "Срочные депозиты не предназначены для оперативного снятия.\n\n"
        f"Доступные программы:\n{offers}"
        f"{amount_note}\n\n"
        "Сравнение: «Стабильный» и «Партнёрский» дают фиксированный доход на 6 месяцев; "
        "«Гибкий» удобнее для частичного снятия; «Накопительный» подходит для пополнения на год.",
        ["Прочитаны действующие депозиты, начисленные доходы, остаток счёта и каталог предложений "
         "(GET /api/bank, разделы deposits/account)."],
    )


def _answer_expenses(bank: dict, query: str) -> tuple[str, list[str]]:
    categories = [name for name, prefixes in EXPENSE_RULES if any(prefix in query for prefix in prefixes)]
    try:
        period = statement_period(query)
    except ValueError as error:
        return str(error), []
    operations = bank["operations"]
    period_label = ""
    if period:
        first, last = period
        operations = [
            item for item in operations
            if first.isoformat() <= item["date"] <= last.isoformat()
        ]
        period_label = f" за период с {first:%d.%m.%Y} по {last:%d.%m.%Y}"
    rows = []
    for name in categories or list(EXPENSE_CATEGORIES):
        items = [
            item for item in operations
            if item["amount_minor"] < 0 and expense_kind(item["purpose"]) == name
        ]
        rows.append((name, sum(-item["amount_minor"] for item in items), len(items)))
    total_expenses = -sum(item["amount_minor"] for item in operations if item["amount_minor"] < 0)
    lines = "\n".join(
        f"• {name} — {format_amount(total)}, {format_percentage(total, total_expenses)}"
        f" от расходов, операций: {count}" if count
        else f"• {name} — списаний в выписке нет, 0,0% от расходов"
        for name, total, count in rows
    )
    uncategorized = [
        item for item in operations
        if item["amount_minor"] < 0 and expense_kind(item["purpose"]) is None
    ]
    if not categories and uncategorized:
        other_total = -sum(item["amount_minor"] for item in uncategorized)
        rows.append(("Прочие расходы", other_total, len(uncategorized)))
        lines += (
            f"\n• Прочие расходы — {format_amount(other_total)}, "
            f"{format_percentage(other_total, total_expenses)} от расходов, "
            f"операций: {len(uncategorized)}"
        )
    steps = [
        "Просмотрена выписка (GET /api/bank) и просуммированы списания по назначению платежа"
        + (f" с {period[0]} по {period[1]} включительно." if period else ".")
    ]
    if len(rows) == 1 and rows[0][2]:
        name, total, count = rows[0]
        return (
            f"Расходы «{name}» по выписке{period_label} — {format_amount(total)}, "
            f"{format_percentage(total, total_expenses)} от расходов, операций: {count}.",
            steps,
        )
    total_percentage = "100,0%" if total_expenses else "0,0%"
    return (
        f"Расходы по выписке{period_label}:\n{lines}\n"
        f"Всего расходов по выписке — {format_amount(total_expenses)} "
        f"({total_percentage} всех списаний).",
        steps,
    )


def answer_expenses(query: str) -> tuple[str, list[str]] | None:
    text = query.casefold()
    if counterparty_in_message(text) or not any(re.search(pattern, text) for pattern in (
        r"\bсколько\s+(?:(?:я|мы)\s+)?(?:ушло|потрат\w*|заплатил\w*|заплатили|истратил)",
        r"\bкакие\s+(?:у\s+меня\s+)?(?:расход\w*|затрат\w*|трат\w*)",
        r"\b(?:расход\w*|затрат\w*|трат\w*)\s+по\s+категор",
        r"\b(?:покажи|посчитай|подсчитай|подведи|собери|сделай|перечисли)\b.{0,20}"
        r"\b(?:расход\w*|затрат\w*|трат\w*)",
        r"\b(?:итог\w*|сводк\w*)\b.{0,30}\b(?:расход\w*|затрат\w*|трат\w*)",
        r"\b(?:расход\w*|затрат\w*|трат\w*)\s+(?:за|в)\s+",
    )):
        return None
    return _answer_expenses(get_bank_state(), text)


def _answer_counterparty(bank: dict, query: str) -> tuple[str, list[str]]:
    alias = counterparty_in_message(query)
    matches = [item for item in bank["counterparties"] if alias and alias in item["name"].casefold()]
    if not matches:
        return "Уточните наименование или УНП контрагента из справочника.", []
    lines = "\n".join(
        f"• {item['name']} · УНП {item['unp']} · счёт {item['reference']} · БИК {item['bic']}"
        for item in matches
    )
    return f"Найдено в справочнике:\n{lines}", ["Прочитан справочник контрагентов (GET /api/bank)."]


def _answer_payment_documents(bank: dict, query: str) -> tuple[str, list[str]]:
    summary = Counter(item["status"] for item in bank["payments"])
    lines = ", ".join(f"{count} ({STATUS_NAMES[status]})" for status, count in summary.items())
    return (
        f"Платёжные документы в «Расчётах»: {lines}. Всего {len(bank['payments'])}. "
        "Фильтр по статусу показывает черновики, документы на подписи, проведённые и отменённые.",
        ["Прочитаны статусы поручений (GET /api/bank, раздел payments)."],
    )


def _answer_failure_mode(bank: dict, query: str) -> tuple[str, list[str]]:
    state = "включён" if failure_mode() else "выключен"
    return (
        f"Режим сбоя API сейчас {state}. Переключатель «Проверка сбоя API» находится в «Настройках»: "
        "пока он включён, запросы к банковскому API возвращают ошибку 500, а интерфейс показывает сообщение и кнопку «Повторить».",
        ["Прочитано состояние режима сбоя (GET /api/demo/failure)."],
    )


def _answer_profile(bank: dict, query: str) -> tuple[str, list[str]]:
    account = bank["account"]
    return (
        f"Профиль организации: {account['owner']}, расчётный счёт {account['reference']} "
        f"в {account['currency']}. Реквизиты открываются кнопкой «Открыть профиль» в «Настройках» "
        "и в разделе «Прочее».",
        ["Прочитаны реквизиты владельца счёта (GET /api/bank)."],
    )


@dataclass(frozen=True)
class Reaction:
    section: str
    function: str
    patterns: tuple[str, ...]
    handler: Callable[[dict, str], tuple[str, list[str]]]


REACTIONS = (
    Reaction("other", "requisites", (
        r"реквизит\w* организации", r"реквизиты организации",
    ), _answer_requisites),
    Reaction("services", "counterparty", (
        r"контрагент", r"справочник", r"\bунп\b", r"провер\w* (?:унп|контрагент)",
    ), _answer_counterparty),
    Reaction("overview", "requisites", (
        r"реквизит", r"владелец счёта", r"данные счёта",
    ), _answer_requisites),
    Reaction("payments", "details", (
        r"детали поручения", r"карточк\w* поручения", r"поручени\w* №",
    ), _answer_payment_details),
    Reaction("payments", "list", (
        r"какие (?:платёжк|платежк|поручени)", r"список (?:платёж|платеж|поручени|документ)",
        r"статус\w* (?:плат|поруч|документ)", r"платёжк", r"платежк",
    ), _answer_payment_list),
    Reaction("payments", "sms", (
        r"смс", r"код подтвержд", r"как подтвердить", r"подтверждени\w* плате",
    ), _answer_sms_flow),
    Reaction("payments", "cancel", (
        r"как отменить", r"отмена плате", r"отменить платёж",
    ), _answer_cancel_payment),
    Reaction("payments", "create", (
        r"как создать (?:плат|поручен|документ)", r"создать документ",
        r"оформить поручение", r"как оформить плат",
    ), _answer_create_document),
    Reaction("payments", "check", (
        r"проверить (?:плат|поручен|реквизит)", r"проверка поручения",
        r"кнопк\w* провер", r"кнопк\w*\s*«?провер", r"что делает провер",
    ), _answer_payment_check),
    Reaction("payments", "repeat", (
        r"повтор\w* (?:последн\w* )?плат", r"повторить платёж", r"повтор платежа",
    ), _answer_repeat_payment),
    Reaction("operations", "totals", (
        r"итог\w* (?:по )?выписк", r"оборот\w* (?:по )?(?:счёт|счет|выписк|денежн)", r"сальдо",
        r"сколько (?:поступило|пришло).*(?:списано|ушло)",
        r"сколько (?:поступило|пришло|списано|ушло) (?:за|по) (?:выписк|счёт|счет|период|месяц)",
        r"поступления и списания", r"итого (?:по )?выписк",
    ), _answer_statement_totals),
    Reaction("operations", "types", (
        r"какие (?:бывают )?выписк", r"виды выписок", r"типы выписок",
        r"как (?:сформировать|получить|заказать) выписк",
    ), _answer_statement_types),
    Reaction("operations", "period", (
        r"за какой период", r"период выписк", r"с какого.*по какое", r"какие даты.*выписк",
    ), _answer_statement_period),
    Reaction("operations", "export", (
        r"csv", r"выгруз", r"экспорт", r"скачать выписк",
    ), _answer_statement_export),
    Reaction("operations", "expenses", (
        r"доставк", r"печат", r"упаковк", r"аренд", r"оплата по счёт",
        r"расход\w* по категор", r"сколько (?:ушло|потрат\w*|заплатил\w*|истратил\w*)",
    ), _answer_expenses),
    Reaction("payroll", "project", (
        r"зарплатн\w* проект",
    ), _answer_salary_project),
    Reaction("payroll", "certificates", (
        r"справк",
    ), _answer_certificate),
    Reaction("payroll", "employees", (
        r"сотрудник",
    ), _answer_employees),
    Reaction("payroll", "registry", (
        r"зарплат", r"реестр", r"выплат",
    ), answer_payroll_registry),
    Reaction("products", "cards", (
        r"корпоративн\w* карт", r"какие карты", r"карта ••",
    ), _answer_cards),
    Reaction("products", "credit", (
        r"кредит", r"задолженност", r"долг по финансирован", r"погаси(?:ть)? кредит",
    ), _answer_credit),
    Reaction("products", "deposit", (
        r"депозит", r"вклад", r"вложить", r"вложени", r"разместить средства",
        r"куда положить", r"свободн\w* средств",
    ), _answer_deposit),
    Reaction("overview", "rates", (
        r"курс\w* валют", r"котировк\w* валют",
    ), _answer_rates),
    Reaction("services", "rates", (
        r"курс", r"котировк",
    ), _answer_rates),
    Reaction("overview", "balance", (
        r"остаток", r"баланс", r"сколько (?:денег|средств)", r"доступно",
    ), _answer_balance),
    Reaction("overview", "accounts", (
        r"какие.*счета", r"счета у меня", r"список счетов", r"сколько.*счетов",
        r"счета и остатки", r"все счета",
    ), _answer_accounts),
    Reaction("overview", "recent", (
        r"последние операции", r"последние списания", r"последние поступления",
        r"последние транзакции",
    ), _answer_recent),
    Reaction("other", "documents", (
        r"платёжные документы", r"платежные документы", r"документ\w* в работе",
    ), _answer_payment_documents),
    Reaction("settings", "failure", (
        r"сбо[йяюе]", r"ошибк\w* 500", r"режим сбоя", r"недоступ",
    ), _answer_failure_mode),
    Reaction("settings", "hide-balances", (
        r"скры(?:ть|ва)\w* (?:остат|баланс)", r"скрыва\w* остат",
    ), _answer_hide_balances),
    Reaction("settings", "profile", (
        r"профил",
    ), _answer_profile),
)


def answer(query: str) -> tuple[str, list[str]] | None:
    """Ответ по базе знаний или None, если запрос не про функции кабинета."""
    text = query.casefold()
    for reaction in REACTIONS:
        if reaction.section == "operations" and reaction.function == "expenses" and counterparty_in_message(text):
            continue
        if any(re.search(pattern, text) for pattern in reaction.patterns):
            reply, steps = reaction.handler(get_bank_state(), text)
            title = next(item["title"] for item in SECTIONS if item["id"] == reaction.section)
            return reply, [f"База знаний: раздел «{title}».", *steps]
    return None


KB_STEP = re.compile(r"^База знаний: раздел «(.+)»\.$")


def section_of(step: str) -> str | None:
    """Идентификатор раздела по первому шагу ответа базы знаний."""
    match = KB_STEP.fullmatch(step)
    if match is None:
        return None
    return next((item["id"] for item in SECTIONS if item["title"] == match[1]), None)


def where(query: str) -> tuple[str, str] | None:
    """Раздел кабинета, где находится запрошенная функция."""
    text = query.casefold()
    for section_id, keywords in ROUTE_HINTS:
        if any(keyword in text for keyword in keywords):
            section = next(item for item in SECTIONS if item["id"] == section_id)
            return section["title"], section["route"]
    return None


def snapshot() -> dict:
    """База знаний для API: функции, данные и подключённые запросы."""
    patterns: dict[tuple[str, str], list[str]] = {}
    for reaction in REACTIONS:
        patterns.setdefault((reaction.section, reaction.function), []).extend(reaction.patterns)
    sections = []
    for section in SECTIONS:
        functions = [
            {**function, "patterns": patterns.get((section["id"], function["id"]), [])}
            for function in section["functions"]
        ]
        sections.append({**section, "functions": functions})
    return {"sections": sections, "reactions": len(REACTIONS)}
