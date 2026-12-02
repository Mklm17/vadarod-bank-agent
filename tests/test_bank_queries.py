import os
import re
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from bank_mock import EXPENSE_RULES, expense_kind, format_amount
from main import ChatRequest, chat


EXAMPLE_CHECKS = {
    "Какой остаток на счёте?": "доступно",
    "Сколько ушло на доставку?": "Доставка",
    "Сколько потратил на печать и упаковку?": "Упаковка",
    "Сколько оплачено по счетам?": "Оплата по счетам",
    "Покажи все операции в выписке": "1.",
    "Подготовь платёж Принтком на 320,50 BYN за упаковку": "подтвердите",
    "Повтори последний платёж Кварталу": "950,00 BYN",
    "Найди мой последний платёж поставщику": "Последний платёж",
    "Хватит ли мне денег до конца месяца?": "остаток",
    "Какие счета у меня есть?": "DEMO-BYN",
    "Ноябрьская аренда уже оплачена?": "в выписке есть списание",
    "Сколько я заплатил РандТрансу за ноябрь 2026?": "Списания:",
    "Сделай сводку за ноябрь 2026": "30.11.2026",
    "Сделай платёж Принткому": "Какую сумму",
    "Покажи поступления от БелМаркета за октябрь 2026": "БелМаркет",
    "Сколько сотрудников в зарплатном реестре?": "зарплатный реестр",
}


@patch.dict(os.environ, {"OPENROUTER_API_KEY": ""})
class BankQueryTests(unittest.TestCase):
    def test_all_questions_in_demo_sidebar(self):
        page = (Path(__file__).parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        questions = re.findall(r'<button class="prompt" type="button">([^<]+)</button>', page)
        self.assertEqual(set(questions), EXAMPLE_CHECKS.keys())
        fake = {"id": "test", "status": "awaiting", "amount_minor": 32050}
        with patch("llm.create_payment_draft", return_value=(fake, [])):
            for question in questions:
                with self.subTest(question=question):
                    result = chat(ChatRequest(message=question, conversation_id=uuid4()))
                    self.assertIn(EXAMPLE_CHECKS[question], result.reply)

    def test_alternative_phrases_and_edge_cases(self):
        cases = (
            ("На что я потратил 950 BYN за ноябрь 2026?", "Аренда мастерской"),
            ("За что были списаны 950 BYN?", "Аренда мастерской"),
            ("Кому я заплатила 950,00?", "Квартал"),
            ("Что за списание на сумму 950 BYN?", "Аренда мастерской"),
            ("На что я потратил 999 999,17 BYN?", "не нашёл списания"),
            ("Кто перечислил мне 2 000 EUR?", "Модуль"),
            ("Покажи поступления на 2 000 EUR", "Модуль"),
            ("Выписка за 2026-02-31", "Такая дата отсутствует"),
            ("Выписка с 2026-11-30 по 2026-11-01", "Дата начала позже"),
            ("Покажи выписку за период", "За какой период"),
            ("Сделай отчёт", "За какой период собрать сводку"),
            ("Сводка с 2026-10-01 по 2026-10-31", "31.10.2026"),
            ("Обороты по неизвестному запросу", "Уточните"),
            ("Покажи мои платежи", "операции в выписке или статусы"),
            ("Покажи статус платежа № 014", "на подписи"),
            ("Оплачен ли счёт № 42?", "ещё на подписи"),
            ("Поручение № 014 уже подтверждено?", "ещё на подписи"),
            ("Сколько я должен за упаковку?", "нет реестра счетов поставщиков"),
            ("Какие курсы валют?", "EUR"),
            ("Напиши стих про море", "Уточните"),
        )
        for question, expected in cases:
            with self.subTest(question=question):
                result = chat(ChatRequest(message=question, conversation_id=uuid4()))
                self.assertIn(expected, result.reply)
                self.assertIsNone(result.pending_payment)

    def test_summary_totals_match_actual_snapshot(self):
        result = chat(ChatRequest(message="Сделай сводку за ноябрь 2026"))
        rows = [row for row in result.bank_state["operations"] if row["date"].startswith("2026-11")]
        income = sum(row["amount_minor"] for row in rows if row["amount_minor"] > 0)
        expense = -sum(row["amount_minor"] for row in rows if row["amount_minor"] < 0)
        self.assertIn(format_amount(income), result.reply)
        self.assertIn(format_amount(expense), result.reply)
        self.assertIn(format_amount(income - expense), result.reply)

    def test_expense_category_matches_assignment_from_statement(self):
        result = chat(ChatRequest(message="Сколько ушло на доставку?"))
        self.assertIn("Доставка", dict(EXPENSE_RULES))
        total = -sum(row["amount_minor"] for row in result.bank_state["operations"]
                     if row["amount_minor"] < 0 and expense_kind(row["purpose"]) == "Доставка")
        self.assertIn(format_amount(total), result.reply)

    def test_compare_two_months_and_clarify_missing_periods(self):
        conversation = uuid4()
        result = chat(ChatRequest(message="Сравни поступления и расходы", conversation_id=conversation))
        self.assertIn("Какие два периода сравнить?", result.reply)
        result = chat(ChatRequest(message="Ноябрь и октябрь 2026", conversation_id=conversation))
        self.assertIn("01.11.2026–30.11.2026", result.reply)
        self.assertIn("01.10.2026–31.10.2026", result.reply)
        rows = result.bank_state["operations"]
        november = -sum(row["amount_minor"] for row in rows
                        if row["date"].startswith("2026-11") and row["amount_minor"] < 0)
        october = -sum(row["amount_minor"] for row in rows
                       if row["date"].startswith("2026-10") and row["amount_minor"] < 0)
        self.assertIn(format_amount(november - october), result.reply)

    def test_top_counterparty_looks_up_period_after_clarification(self):
        conversation = uuid4()
        first = chat(ChatRequest(message="Кому я больше всего заплатил?", conversation_id=conversation))
        self.assertIn("За какой период", first.reply)
        result = chat(ChatRequest(message="За ноябрь 2026", conversation_id=conversation))
        by_name = Counter()
        for row in result.bank_state["operations"]:
            if row["date"].startswith("2026-11") and row["amount_minor"] < 0:
                by_name[row["name"]] -= row["amount_minor"]
        name, amount = by_name.most_common(1)[0]
        self.assertIn(f"{name} — {format_amount(amount)}", result.reply)
