import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from audit import SESSION
from bank_actions import cancel_action
from bank_mock import (
    analyze_cashflow_forecast,
    get_bank_state,
)
from main import ChatRequest, ForecastObligationRequest, chat, create_forecast_obligation


@patch.dict(os.environ, {"OPENROUTER_API_KEY": ""})
class AgreedChatReactionTests(unittest.TestCase):
    def setUp(self):
        self.session_token = SESSION.set("reaction-test-" + uuid4().hex)

    def tearDown(self):
        SESSION.reset(self.session_token)

    def test_payroll_requires_period_and_employee_selection_before_preview(self):
        conversation = uuid4()
        ask = lambda text: chat(ChatRequest(message=text, conversation_id=conversation))

        first = ask("Выплати зарплату")
        self.assertIn("За какой месяц", first.reply)
        self.assertIsNone(first.pending_action)

        second = ask("За ноябрь 2026")
        self.assertIn("выберите сотрудников", second.reply)
        self.assertIn("1. Ланская", second.reply)
        self.assertIsNone(second.pending_action)

        third = ask("1, 2")
        self.assertIn("сотрудников — 2", third.reply)
        self.assertIn("Подготовить предпросмотр", third.reply)
        self.assertIsNone(third.pending_action)

        fourth = ask("да")
        self.assertIsNotNone(fourth.pending_action)
        self.assertEqual(len(fourth.pending_action["lines"]), 2)
        cancel_action(fourth.pending_action["id"])

    def test_analytics_without_year_offers_choices_then_lists_exact_operations(self):
        conversation = uuid4()
        first = chat(ChatRequest(
            message="Сколько поступило от Модуля за ноябрь?",
            conversation_id=conversation,
        ))
        self.assertIn("За какой год", first.reply)
        self.assertIn("1. ", first.reply)

        selected = chat(ChatRequest(message="1", conversation_id=conversation))
        self.assertIn("Операции за ноябрь", selected.reply)
        self.assertIn("Итого BYN:", selected.reply)
        self.assertIn("Показаны проведённые операции", " ".join(selected.steps))
        self.assertEqual(first.bank_state, selected.bank_state)

    def test_empty_monthly_obligations_are_marked_incomplete_and_can_be_added(self):
        forecast = analyze_cashflow_forecast(days=31)
        self.assertFalse(forecast["obligations_configured"])
        self.assertTrue(any("список" in item.lower() for item in forecast["assumptions"]))

        today = int(forecast["from"][-2:])
        obligation_result = create_forecast_obligation(ForecastObligationRequest(
            name="Тестовый обязательный платёж",
            amount_minor=12345,
            due_day=today,
        ))
        obligation = obligation_result["obligation"]
        updated = obligation_result["forecast"]
        self.assertTrue(updated["obligations_configured"])
        self.assertEqual(updated["scheduled_total_minor"], 12345)
        self.assertEqual(updated["scheduled"][0]["id"], obligation["id"])
        self.assertEqual(get_bank_state()["monthly_obligations"][0]["id"], obligation["id"])
        self.assertEqual(get_bank_state()["monthly_obligations"][0]["amount_minor"], 12345)

    def test_forecast_reply_exposes_obligation_editor_context(self):
        response = chat(ChatRequest(message="Хватит ли денег до конца месяца?"))
        self.assertIn("неполный", response.reply.lower())
        self.assertEqual(response.forecast["month"], response.bank_state["forecast_month"])
        self.assertFalse(response.forecast["obligations_configured"])


if __name__ == "__main__":
    unittest.main()
