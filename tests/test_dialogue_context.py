import json
import unittest
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch
from uuid import uuid4

from bank_mock import expense_kind, format_amount, get_bank_state
from llm import _function_result, reply_to
from main import ChatRequest, chat
from openrouter_intent import choose_bank_tool
from voice import normalize_transcript


class DialogueContextTests(unittest.TestCase):
    def test_can_describe_own_capabilities(self):
        reply = chat(ChatRequest(message="Какие у тебя есть функции?"))
        self.assertIn("голос и фото", reply.reply)
        self.assertIn("СМС", reply.reply)

    def test_available_months_after_empty_summary(self):
        conversation = uuid4()
        def ask(message):
            return chat(ChatRequest(message=message, conversation_id=conversation))

        self.assertIn("нет операций", ask("Сделай сводку за июнь 2026").reply)
        answer = ask("В каких месяцах были платежи?")
        self.assertIn("ноябрь 2026", answer.reply)
        self.assertIn("октябрь 2026", answer.reply)
        self.assertNotIn("июнь 2026", answer.reply)
        self.assertIn("operations", answer.sources)
        self.assertIn("01.11.2026", ask("За ноябрь").reply)

    def test_available_months_can_filter_currency_and_year(self):
        reply = chat(ChatRequest(message="В каких месяцах были поступления в EUR за 2026?"))
        self.assertIn("ноябрь 2026", reply.reply)
        self.assertNotIn("октябрь 2026", reply.reply)
        empty = chat(ChatRequest(message="В каких месяцах были платежи за 2025?"))
        self.assertIn("нет операций", empty.reply)

    def test_expense_followup_keeps_intent_and_replaces_period(self):
        conversation = uuid4()
        chat(ChatRequest(message="Какие траты за декабрь 2026?", conversation_id=conversation))
        reply = chat(ChatRequest(message="А теперь за ноябрь 2026", conversation_id=conversation))
        expected = sum(
            -row["amount_minor"] for row in reply.bank_state["operations"]
            if row["date"].startswith("2026-11") and row["amount_minor"] < 0
        )
        self.assertIn("Списания: " + format_amount(expected), reply.reply)
        self.assertIn("01.11.2026", reply.reply)

    def test_local_statement_intent_overrides_model_clarification(self):
        with patch("main.universal_agent_turn", return_value=("Уточните запрос", [], None)) as model:
            response = chat(ChatRequest(message="Какие траты за декабрь 2026?"))
        model.assert_not_called()
        self.assertIn("Расходы по выписке за период с 01.12.2026 по 31.12.2026", response.reply)
        self.assertIn("Всего расходов по выписке", response.reply)
        self.assertIn("% от расходов", response.reply)

    def test_monthly_expense_report_uses_exact_category_shares_without_model_math(self):
        tool_call = {"tool_calls": [{"type": "function", "function": {
            "name": "get_transactions",
            "arguments": json.dumps({"view": "totals", "period": "ноябрь 2026", "tx_type": "outgoing"}),
        }}]}
        with patch("openrouter_intent._completion", return_value=tool_call) as completion:
            response = chat(ChatRequest(message="Какие траты за ноябрь 2026?"))
        self.assertEqual(completion.call_count, 0)
        operations = [
            row for row in response.bank_state["operations"]
            if row["date"].startswith("2026-11") and row["amount_minor"] < 0
        ]
        expected = -sum(row["amount_minor"] for row in operations)
        delivery = -sum(
            row["amount_minor"] for row in operations
            if expense_kind(row["purpose"]) == "Доставка"
        )
        share = (
            Decimal(delivery) * 100 / Decimal(expected)
        ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        expected_share = f"{share:.1f}".replace(".", ",") + "%"
        self.assertIn("Расходы по выписке за период с 01.11.2026 по 30.11.2026", response.reply)
        self.assertIn(f"Всего расходов по выписке — {format_amount(expected)}", response.reply)
        self.assertIn(f"Доставка — {format_amount(delivery)}, {expected_share} от расходов", response.reply)

    def test_balance_tool_formats_minor_units_in_python(self):
        with patch("openrouter_intent.compose_tool_response") as compose:
            result = _function_result(
                "Какой остаток на счёте?", "balance", {},
                history=(), session_state={},
            )
        self.assertIn("12 480,60 BYN", result[0])
        self.assertIn("3 000,00 RUB", result[0])
        self.assertIn("2 000,00 EUR", result[0])
        self.assertIn("300,00 BYN", result[0])
        self.assertNotIn("1 278 060", result[0])
        compose.assert_not_called()

    def test_cashflow_scenario_uses_the_python_tool_and_returns_structured_facts(self):
        question = "Могу ли я позволить себе закупку на 3000 BYN на следующей неделе?"
        tool_call = {"tool_calls": [{"type": "function", "function": {
            "name": "analyze_cashflow_forecast",
            "arguments": json.dumps({"days": 14, "hypothetical_expenses": [{
                "amount": 3000, "currency": "BYN", "description": "Закупка", "days_from_now": 7,
            }]}),
        }}]}
        with patch("openrouter_intent._completion", return_value=tool_call) as completion:
            response = chat(ChatRequest(message=question))
        self.assertEqual(completion.call_count, 1)
        self.assertIn("Вывод с цифрами:", response.reply)
        self.assertIn("Факты из счетов и выписки:", response.reply)
        self.assertIn("Допущения и каких данных не хватает:", response.reply)
        self.assertIn("3 000,00 BYN", response.reply)
        self.assertEqual(response.trace["recognized_intent"]["intent"], "scenario_forecast")

    def test_payroll_request_from_bad_or_corrected_transcript(self):
        for message in ("Вереведи зарплату Альоне, Василий.", "Переведи зарплату Алёне Васильевне."):
            conversation = uuid4()
            answer = chat(ChatRequest(message=message, conversation_id=conversation))
            self.assertIn("Открыть реестр или", answer.reply)
            self.assertIn("payroll", answer.sources)
            self.assertIsNone(answer.pending_payment)
            selected = chat(ChatRequest(message="Реестр", conversation_id=conversation))
            self.assertIn("Список сотрудников", selected.reply)
            self.assertIsNone(selected.pending_payment)
            self.assertEqual(answer.bank_state, selected.bank_state)

    def test_batch_payroll_asks_period_and_previews_only_after_selection(self):
        baseline = get_bank_state()
        conversation = uuid4()
        first = chat(ChatRequest(message="Нужно выплатить зарплату всем сотрудникам.", conversation_id=conversation))
        self.assertIn("За какой месяц", first.reply)
        self.assertIsNone(first.pending_action)

        followup = chat(ChatRequest(message="За ноябрь 2026", conversation_id=conversation))
        payroll = baseline["payroll"]
        self.assertIn(f"сотрудников — {len(payroll['employees'])}", followup.reply)
        self.assertIn(format_amount(sum(row["amount_minor"] for row in payroll["employees"])), followup.reply)
        self.assertIn("Подготовить предпросмотр", followup.reply)
        self.assertIn("payroll", followup.sources)
        self.assertIsNone(followup.pending_payment)
        self.assertIsNone(followup.pending_action)
        self.assertEqual(baseline, followup.bank_state)

    def test_period_replacement_preserves_vendor_category_and_direction(self):
        conversation = uuid4()
        october = chat(ChatRequest(
            message="Сколько я потратил на доставку у РандТранса за октябрь 2026?", conversation_id=conversation,
        ))
        november = chat(ChatRequest(message="А теперь за ноябрь 2026", conversation_id=conversation))
        for month, reply in (("2026-10", october), ("2026-11", november)):
            expected = sum(-row["amount_minor"] for row in reply.bank_state["operations"]
                           if row["date"].startswith(month) and "РандТранс" in row["name"]
                           and row["amount_minor"] < 0 and expense_kind(row["purpose"]) == "Доставка")
            self.assertIn("Списания: " + format_amount(expected), reply.reply)
            self.assertTrue(any(month in step for step in reply.steps))
            self.assertNotIn("ООО «БумТорг»", reply.reply)

    def test_direction_followup_retains_period(self):
        conversation = uuid4()
        chat(ChatRequest(message="Покажи все операции в выписке за ноябрь 2026", conversation_id=conversation))
        reply = chat(ChatRequest(message="Только поступления", conversation_id=conversation))
        self.assertIn("+", reply.reply)
        self.assertNotIn("−", reply.reply)
        self.assertTrue(any("2026-11-01" in step for step in reply.steps))

    def test_model_can_request_one_targeted_question(self):
        def result(arguments):
            return {"tool_calls": [{"type": "function", "function": {
                "name": "clarify", "arguments": json.dumps(arguments),
            }}]}
        with patch("openrouter_intent._completion", return_value=result({"focus": "direction"})):
            response = chat(ChatRequest(message="Посмотри движение по деньгам"))
            self.assertIn("Нужны поступления, списания или все операции?", response.reply)
        with patch("openrouter_intent._completion", return_value=result({"focus": "direction", "amount": 10})):
            self.assertIsNone(choose_bank_tool("Посмотри движение по деньгам"))

    def test_answer_to_payment_clarification_shows_payment_statuses(self):
        reply, steps, _ = reply_to(
            "Статусы платёжных поручений",
            "clarify",
            tool_args={"focus": "operation_or_document"},
        )
        self.assertNotIn("Что посмотреть", reply)
        self.assertIn("Проверены статусы платёжных поручений.", steps)

    def test_voice_correction_preserves_the_name_and_minor_units(self):
        self.assertEqual(normalize_transcript("Вереведи зарплату Алёне Васильевне, 320 рублей 5 копеек."),
                         "Переведи зарплату Алёне Васильевне, 320,05 рублей.")
