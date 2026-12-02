import os
import re
import unittest
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from assistant_data import forecast_scenario_arguments
from bank_mock import EXPENSE_RULES, PaymentError, analyze_cashflow_forecast, expense_kind, format_amount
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
        result = chat(ChatRequest(message="Подведи итоги за ноябрь 2026"))
        rows = [row for row in result.bank_state["operations"] if row["date"].startswith("2026-11")]
        income = sum(row["amount_minor"] for row in rows if row["amount_minor"] > 0)
        expense = -sum(row["amount_minor"] for row in rows if row["amount_minor"] < 0)
        self.assertIn("Сводка с 01.11.2026 по 30.11.2026", result.reply)
        self.assertIn(format_amount(income), result.reply)
        self.assertIn(format_amount(expense), result.reply)
        self.assertIn(format_amount(income - expense), result.reply)

    def test_category_expense_summary_is_limited_to_requested_month(self):
        conversation = uuid4()
        result = chat(ChatRequest(
            message="Сколько ушло на доставку за ноябрь 2026", conversation_id=conversation,
        ))
        all_time = chat(ChatRequest(
            message="Сколько ушло на доставку?", conversation_id=conversation,
        ))
        repeated_month = chat(ChatRequest(
            message="Сколько ушло на доставку за ноябрь 2026", conversation_id=conversation,
        ))
        rows = [
            row for row in result.bank_state["operations"]
            if row["date"].startswith("2026-11-")
            and row["amount_minor"] < 0
            and expense_kind(row["purpose"]) == "Доставка"
        ]
        all_rows = [
            row for row in result.bank_state["operations"]
            if row["amount_minor"] < 0 and expense_kind(row["purpose"]) == "Доставка"
        ]
        month_total = -sum(row["amount_minor"] for row in rows)
        all_time_total = -sum(row["amount_minor"] for row in all_rows)
        month_expenses = -sum(
            row["amount_minor"] for row in result.bank_state["operations"]
            if row["date"].startswith("2026-11-") and row["amount_minor"] < 0
        )
        all_time_expenses = -sum(
            row["amount_minor"] for row in result.bank_state["operations"] if row["amount_minor"] < 0
        )
        month_percentage = (
            Decimal(month_total) * 100 / Decimal(month_expenses)
        ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        all_time_percentage = (
            Decimal(all_time_total) * 100 / Decimal(all_time_expenses)
        ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        month_share = f"{month_percentage:.1f}".replace(".", ",") + "%"
        all_time_share = f"{all_time_percentage:.1f}".replace(".", ",") + "%"

        self.assertIn("с 01.11.2026 по 30.11.2026", result.reply)
        self.assertIn(format_amount(month_total), result.reply)
        self.assertIn(f"{month_share} от расходов", result.reply)
        self.assertIn(f"операций: {len(rows)}", result.reply)
        self.assertNotEqual(month_total, all_time_total)
        self.assertNotIn(format_amount(all_time_total), result.reply)
        self.assertIn(format_amount(all_time_total), all_time.reply)
        self.assertIn(f"{all_time_share} от расходов", all_time.reply)
        self.assertNotEqual(month_share, all_time_share)
        self.assertEqual(result.reply, repeated_month.reply)

    def test_expense_category_breakdown_percentages_use_selected_month(self):
        result = chat(ChatRequest(message="Покажи расходы по категориям за ноябрь 2026"))
        operations = [
            row for row in result.bank_state["operations"]
            if row["date"].startswith("2026-11-") and row["amount_minor"] < 0
        ]
        total_expenses = -sum(row["amount_minor"] for row in operations)
        breakdown = result.expense_breakdown
        self.assertIsNotNone(breakdown)
        self.assertEqual(breakdown["period"], {"from": "2026-11-01", "to": "2026-11-30"})
        currency_breakdown = next(group for group in breakdown["currencies"] if group["currency"] == "BYN")
        self.assertEqual(currency_breakdown["total_minor"], total_expenses)
        self.assertEqual(
            sum(category["amount_minor"] for category in currency_breakdown["categories"]),
            total_expenses,
        )

        self.assertIn("с 01.11.2026 по 30.11.2026", result.reply)
        self.assertIn("Всего расходов по выписке", result.reply)
        for category, _ in EXPENSE_RULES:
            category_total = -sum(
                row["amount_minor"] for row in operations
                if expense_kind(row["purpose"]) == category
            )
            if category_total:
                percentage = (
                    Decimal(category_total) * 100 / Decimal(total_expenses)
                ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
                share = f"{percentage:.1f}".replace(".", ",") + "%"
                self.assertIn(f"{category} — {format_amount(category_total)}, {share} от расходов", result.reply)

    def test_scenario_forecast_uses_python_totals_and_separates_facts_from_assumptions(self):
        question = "Что будет, если я сегодня оплачу счёт на 1500 BYN и ещё 800 BYN за аренду?"
        arguments = forecast_scenario_arguments(question)
        self.assertEqual([item["amount"] for item in arguments["hypothetical_expenses"]], [1500, 800])
        self.assertEqual([item["days_from_now"] for item in arguments["hypothetical_expenses"]], [0, 0])

        before = chat(ChatRequest(message="Какой остаток на счёте?")).bank_state["account"]["balance_minor"]
        response = chat(ChatRequest(message=question))
        self.assertIn("Вывод с цифрами:", response.reply)
        self.assertIn("Факты из счетов и выписки:", response.reply)
        self.assertIn("Допущения и каких данных не хватает:", response.reply)
        self.assertIn("1 500,00 BYN", response.reply)
        self.assertIn("800,00 BYN", response.reply)
        self.assertEqual(response.bank_state["account"]["balance_minor"], before)
        self.assertEqual(response.trace["recognized_intent"]["intent"], "scenario_forecast")
        self.assertTrue(response.trace["assumptions"])

    def test_scenario_forecast_rejects_invalid_expenses(self):
        with self.assertRaises(PaymentError):
            analyze_cashflow_forecast([{"amount": 0, "description": "Счёт", "days_from_now": 0}])

    def test_scenario_forecast_warns_when_projection_creates_a_cash_gap(self):
        result = analyze_cashflow_forecast(
            [{"amount": 25000, "description": "Крупная закупка", "days_from_now": 0}],
            days=30,
        )
        self.assertLess(result["projected_balance_minor"], 0)
        self.assertTrue(any("кассовый разрыв" in warning for warning in result["warnings"]))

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
