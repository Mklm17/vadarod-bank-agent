import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from bank_mock import expense_kind, format_amount, get_bank_state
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

    def test_batch_payroll_shows_registry_without_creating_payment(self):
        baseline = get_bank_state()
        conversation = uuid4()
        first = chat(ChatRequest(message="Нужно выплатить зарплату всем сотрудникам.", conversation_id=conversation))
        followup = chat(ChatRequest(message="Всем сотрудникам.", conversation_id=conversation))
        payroll = baseline["payroll"]
        for answer in (first, followup):
            self.assertIn(payroll["registry"], answer.reply)
            self.assertIn(f"сотрудников: {len(payroll['employees'])}", answer.reply)
            self.assertIn(format_amount(sum(row["amount_minor"] for row in payroll["employees"])), answer.reply)
            self.assertIn("payroll", answer.sources)
            self.assertIsNone(answer.pending_payment)
            self.assertIsNone(answer.pending_action)
            self.assertEqual(baseline, answer.bank_state)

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

    def test_voice_correction_preserves_the_name_and_minor_units(self):
        self.assertEqual(normalize_transcript("Вереведи зарплату Алёне Васильевне, 320 рублей 5 копеек."),
                         "Переведи зарплату Алёне Васильевне, 320,05 рублей.")
