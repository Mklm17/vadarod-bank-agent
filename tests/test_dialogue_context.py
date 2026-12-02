import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from bank_mock import expense_kind, format_amount
from main import ChatRequest, chat
from openrouter_intent import choose_bank_tool
from voice import normalize_transcript


class DialogueContextTests(unittest.TestCase):
    def test_payroll_request_from_bad_or_corrected_transcript(self):
        for message in ("Вереведи зарплату Альоне, Василий.", "Переведи зарплату Алёне Васильевне."):
            conversation = uuid4()
            answer = chat(ChatRequest(message=message, conversation_id=conversation))
            self.assertIn("Открыть реестр или", answer.reply)
            self.assertIn("payroll", answer.sources)
            self.assertIsNone(answer.pending_payment)
            selected = chat(ChatRequest(message="Реестр", conversation_id=conversation))
            self.assertIn("список сотрудников", selected.reply)
            self.assertIsNone(selected.pending_payment)
            self.assertEqual(answer.bank_state, selected.bank_state)

    def test_period_replacement_preserves_vendor_category_and_direction(self):
        conversation = uuid4()
        october = chat(ChatRequest(
            message="Сколько я потратил на доставку у Демокурьера за октябрь 2026?", conversation_id=conversation,
        ))
        november = chat(ChatRequest(message="А теперь за ноябрь 2026", conversation_id=conversation))
        for month, reply in (("2026-10", october), ("2026-11", november)):
            expected = sum(-row["amount_minor"] for row in reply.bank_state["operations"]
                           if row["date"].startswith(month) and "Демокурьер" in row["name"]
                           and row["amount_minor"] < 0 and expense_kind(row["purpose"]) == "Доставка")
            self.assertIn("Списания: " + format_amount(expected), reply.reply)
            self.assertTrue(any(month in step for step in reply.steps))
            self.assertNotIn("ООО «Демобумага»", reply.reply)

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

    def test_voice_correction_preserves_the_name_and_minor_units(self):
        self.assertEqual(normalize_transcript("Вереведи зарплату Алёне Васильевне, 320 рублей 5 копеек."),
                         "Переведи зарплату Алёне Васильевне, 320,05 рублей.")
