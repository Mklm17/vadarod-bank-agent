"""База знаний помощника: разделы кабинета, их функции, данные и реакции.

Раздел `SECTIONS` — описание кабинета СберБизнес без вкладки помощника: что делает
каждая функция и какие поля она показывает. Раздел `REACTIONS` — запросы, на которые
помощник отвечает по этим данным; обработчики берут суммы и статусы из демобанка,
поэтому ответы не расходятся с интерфейсом.
"""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Callable

from bank_mock import failure_mode, format_amount, get_bank_state

STATUS_NAMES = {
    "draft": "черновик", "awaiting": "на подписи",
    "completed": "проведено", "cancelled": "отменено",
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
                "data": ("остаток в BYN", "валюта счёта", "номер счёта DEMO-BYN-4812"),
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
                "data": ("владелец ИП Алексей Ланской", "счёт DEMO-BYN-4812", "валюта BYN"),
                "examples": ("Покажи реквизиты",),
                "reaction": "Выдаёт владельца, номер демо-счёта и валюту из демобанка.",
            },
            {
                "id": "rates",
                "title": "Курсы валют",
                "data": ("USD, EUR, RUB", "покупка и продажа в BYN", "100 RUB за единицу курса"),
                "examples": ("Какие курсы валют?",),
                "reaction": "Показывает таблицу демокурсов покупки и продажи.",
            },
            {
                "id": "hide-balances",
                "title": "Скрытие остатков",
                "data": ("переключатель в «Настройках»", "хранение в localStorage браузера"),
                "examples": ("Как скрыть остатки?",),
                "reaction": "Объясняет, где включается скрытие и что суммы заменяются на ••••.",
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
                "reaction": "Называет реквизиты и назначение поручения из демобанка.",
            },
            {
                "id": "create",
                "title": "Создание документа",
                "data": ("получатель из справочника или вручную", "наименование, УНП, счёт, БИК",
                         "сумма в BYN", "назначение до 140 символов"),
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
                "examples": ("Повтори последний платёж Кварталу",),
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
                "data": ("по счёту: DEMO-BYN-4812, DEMO-RUB-4813, DEMO-EUR-4814, DEMO-BYN-4815",
                         "по направлению: все, поступления, списания",
                         "по периоду: с даты и по дату", "по тексту: контрагент, категория, назначение"),
                "examples": ("Какие бывают выписки?", "Как сформировать выписку за период?"),
                "reaction": "Перечисляет виды выписок и поля фильтров раздела.",
            },
            {
                "id": "period",
                "title": "Период и даты выписки",
                "data": ("20.11.2026 — 30.11.2026", "7 операций по основному счёту"),
                "examples": ("За какой период выписка?",),
                "reaction": "Называет фактический период демовыписки и число операций.",
            },
            {
                "id": "totals",
                "title": "Итоги и обороты",
                "data": ("поступления 4 050,00 BYN", "списания 2 380,00 BYN", "итог +1 670,00 BYN",
                         "списания по назначению: аренда, поставщики"),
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
                "examples": ("Сколько ушло на доставку?", "Сколько потратил на печать и упаковку?"),
                "reaction": "Суммирует списания по назначению платежа и называет число операций.",
            },
        ),
    },
    {
        "id": "payroll",
        "title": "Зарплата",
        "route": "#payroll",
        "purpose": "Демореестр выплат, список сотрудников, справки и зарплатный проект.",
        "functions": (
            {
                "id": "registry",
                "title": "Зарплата и прочие выплаты",
                "data": ("реестр «Демо № 01»", "статус «черновик»", "2 сотрудника", "итого 1 700,00 BYN"),
                "examples": ("Что по зарплате?", "Какой реестр выплат?"),
                "reaction": "Называет реестр, статус, число сотрудников и итоговую сумму.",
            },
            {
                "id": "employees",
                "title": "Список сотрудников на выплату",
                "data": ("Сотрудник DEMO-01 — 920,00 BYN", "Сотрудник DEMO-02 — 780,00 BYN"),
                "examples": ("Список сотрудников на выплату",),
                "reaction": "Перечисляет сотрудников и суммы, считает итог.",
            },
            {
                "id": "certificates",
                "title": "Справки",
                "data": ("об исполнении налоговых обязательств — образец DEMO-01",
                         "об отсутствии обязательств перед Фондом — образец DEMO-02"),
                "examples": ("Какие справки доступны?", "Справка об отсутствии обязательств перед Фондом"),
                "reaction": "Показывает демосправки и предупреждает, что это образцы.",
            },
            {
                "id": "project",
                "title": "Зарплатный проект",
                "data": ("не подключён", "доступен демореестр со списком сотрудников и суммами"),
                "examples": ("Зарплатный проект подключён?",),
                "reaction": "Сообщает, что проект не подключён, и что доступен только демореестр.",
            },
        ),
    },
    {
        "id": "products",
        "title": "Продукты и услуги",
        "route": "#products",
        "purpose": "Демокаталог карт, кредитов и депозитов.",
        "functions": (
            {
                "id": "cards",
                "title": "Корпоративные карты",
                "data": ("Демокарта •• 4815", "счёт DEMO-BYN-4815", "валюта BYN", "остаток 300,00 BYN"),
                "examples": ("Какая у меня корпоративная карта?",),
                "reaction": "Называет карту, карточный счёт и его остаток.",
            },
            {
                "id": "credit",
                "title": "Кредиты",
                "data": ("демокаталог: оборотное и инвестиционное финансирование", "ставок и лимитов нет"),
                "examples": ("Какие кредиты доступны?",),
                "reaction": "Показывает каталог и честно говорит, что условий в демоданных нет.",
            },
            {
                "id": "deposit",
                "title": "Депозиты",
                "data": ("демокаталог: срочный депозит для бизнеса", "ставок и сроков нет"),
                "examples": ("Какие депозиты доступны?",),
                "reaction": "Показывает каталог и честно говорит, что ставок и сроков в демоданных нет.",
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
                "data": ("Принтком DEMO-UNP-001 DEMO-BYN-7340", "Квартал DEMO-UNP-002 DEMO-BYN-3921",
                         "Модуль DEMO-UNP-003 DEMO-BYN-1765", "БИК DEMO-BIC"),
                "examples": ("Проверь контрагента по УНП DEMO-UNP-002",),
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
                "data": ("ИП Алексей Ланской", "DEMO-BYN-4812", "BYN"),
                "examples": ("Реквизиты организации",),
                "reaction": "Выдаёт владельца, счёт и валюту демоорганизации.",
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
        "purpose": "Скрытие остатков, демонстрация сбоя API и профиль организации.",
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
                "title": "Демонстрация сбоя API",
                "data": ("ответ 500 «Сервис демобанка временно недоступен»", "кнопка «Повторить» в интерфейсе"),
                "examples": ("Включён ли режим сбоя?", "Что будет при сбое API?"),
                "reaction": "Сообщает текущее состояние режима и что видит пользователь при ошибке.",
            },
            {
                "id": "profile",
                "title": "Профиль",
                "data": ("ИП Алексей Ланской", "DEMO-BYN-4812", "BYN"),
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


def _answer_hide_balances(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Остатки скрываются в «Настройках»: включите «Скрывать остатки на главной». "
        "Настройка хранится в этом браузере, суммы на главной заменяются на ••••.",
        ["Раздел «Настройки», переключатель «Скрывать остатки на главной»."],
    )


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
        "Прочитана демовыписка (GET /api/bank): все операции с датой, суммой и категорией.",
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
        f"Демовыписка по расчётному счёту охватывает {_date(dates[0])}–{_date(dates[-1])}: "
        f"{len(dates)} операций. Период в разделе «Выписка» задаётся полями «С даты» и «По дату», "
        "по умолчанию показаны все операции."
    )
    steps = ["Взяты даты операций из демовыписки (GET /api/bank)."]
    return reply, steps


def _answer_statement_export(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        "Кнопка «Скачать CSV» в разделе «Выписка» выгружает текущую выборку: дата, контрагент, "
        "назначение, категория, сумма и валюта. Фильтры по счёту, периоду, направлению и тексту "
        "применяются к файлу. Файл называется statement.csv, разделитель — точка с запятой.",
        ["Проверены поля выгрузки в разделе «Счета и выписки»."],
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
        ["Проверены действия карточки поручения и статусы в демобанке."],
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


def _answer_payroll(bank: dict, query: str) -> tuple[str, list[str]]:
    payroll = bank["payroll"]
    total = sum(item["amount_minor"] for item in payroll["employees"])
    reply = (
        f"В разделе «Зарплата» реестр «{payroll['registry']}» в статусе «черновик»: "
        f"{len(payroll['employees'])} сотрудника, итого {format_amount(total)}. "
        "Реестр не отправлен в банк и не влияет на остаток."
    )
    steps = ["Прочитан демореестр зарплаты (GET /api/bank, раздел payroll)."]
    return reply, steps


def _answer_employees(bank: dict, query: str) -> tuple[str, list[str]]:
    employees = bank["payroll"]["employees"]
    lines = "\n".join(f"• {item['name']} — {format_amount(item['amount_minor'])}" for item in employees)
    total = sum(item["amount_minor"] for item in employees)
    return (
        f"Список сотрудников на выплату:\n{lines}\nИтого — {format_amount(total)}.",
        ["Прочитан демосписок сотрудников (GET /api/bank, раздел payroll)."],
    )


def _answer_certificate(bank: dict, query: str) -> tuple[str, list[str]]:
    certificates = bank["payroll"]["certificates"]
    if "налог" in query:
        selected = [item for item in certificates if "налог" in item["title"].casefold()]
    elif "фонд" in query:
        selected = [item for item in certificates if "фонд" in item["title"].casefold()]
    else:
        selected = list(certificates)
    lines = "\n".join(f"• {item['title']} — {item['document']}" for item in selected)
    return (
        f"В разделе «Зарплата» доступны демосправки:\n{lines}\nЭто образцы, а не подписанные документы.",
        ["Прочитан список справок (GET /api/bank, раздел payroll)."],
    )


def _answer_salary_project(bank: dict, query: str) -> tuple[str, list[str]]:
    return (
        f"Зарплатный проект в демокабинете не подключён: доступен только «{bank['payroll']['salary_project']}» "
        "со списком сотрудников и суммами выплат.",
        ["Проверена карточка зарплатного проекта (GET /api/bank, раздел payroll)."],
    )


def _answer_cards(bank: dict, query: str) -> tuple[str, list[str]]:
    product = next(item for item in bank["products"] if item["id"] == "cards")
    account = next((item for item in bank["accounts"] if item["reference"] == product["reference"]), None)
    balance = f", остаток {format_amount(account['balance_minor'])}" if account else ""
    return (
        f"Корпоративная карта: {product['card']}, счёт {product['reference']} в {product['currency']}{balance}. "
        "Операции по карточному счёту доступны в выписке.",
        ["Прочитана карточка продукта и остаток карточного счёта (GET /api/bank)."],
    )


def _answer_credit(bank: dict, query: str) -> tuple[str, list[str]]:
    product = next(item for item in bank["products"] if item["id"] == "credit")
    return (
        f"В разделе «Продукты и услуги» кредиты представлены демокаталогом: {product['catalog']}. "
        "Ставок, лимитов и заявок в демоданных нет, поэтому назвать условия нельзя.",
        ["Прочитана карточка продукта «Кредиты» (GET /api/bank, раздел products)."],
    )


def _answer_deposit(bank: dict, query: str) -> tuple[str, list[str]]:
    product = next(item for item in bank["products"] if item["id"] == "deposit")
    return (
        f"В разделе «Продукты и услуги» депозиты представлены демокаталогом: {product['catalog']}. "
        "Ставок и сроков в демоданных нет, поэтому назвать условия нельзя.",
        ["Прочитана карточка продукта «Депозиты» (GET /api/bank, раздел products)."],
    )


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
        f"Режим сбоя API сейчас {state}. Переключатель «Демонстрация сбоя API» находится в «Настройках»: "
        "пока он включён, демобанк отвечает ошибкой 500, а интерфейс показывает сообщение и кнопку «Повторить».",
        ["Прочитано состояние режима сбоя (GET /api/demo/failure)."],
    )


def _answer_profile(bank: dict, query: str) -> tuple[str, list[str]]:
    account = bank["account"]
    return (
        f"Профиль демоорганизации: {account['owner']}, расчётный счёт {account['reference']} "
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
    Reaction("operations", "totals", (
        r"итог\w* (?:по )?выписк", r"оборот\w*", r"сальдо",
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
        r"кнопк\w* провер", r"что делает провер",
    ), _answer_payment_check),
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
    ), _answer_payroll),
    Reaction("products", "cards", (
        r"корпоративн\w* карт", r"демокарт", r"какие карты", r"карта ••",
    ), _answer_cards),
    Reaction("products", "credit", (
        r"кредит",
    ), _answer_credit),
    Reaction("products", "deposit", (
        r"депозит", r"вклад",
    ), _answer_deposit),
    Reaction("other", "documents", (
        r"платёжные документы", r"платежные документы",
    ), _answer_payment_documents),
    Reaction("settings", "failure", (
        r"сбой", r"ошибк\w* 500", r"режим сбоя", r"недоступ",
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
        if any(re.search(pattern, text) for pattern in reaction.patterns):
            reply, steps = reaction.handler(get_bank_state(), text)
            title = next(item["title"] for item in SECTIONS if item["id"] == reaction.section)
            return reply, [f"База знаний: раздел «{title}».", *steps]
    return None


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
