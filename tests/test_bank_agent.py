import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from main import ChatRequest, chat
from openrouter_intent import _intent_prompt, choose_bank_tool


class BankAgentTests(unittest.TestCase):
    def test_statement_position_identifies_operation_without_debit(self):
        conversation = uuid4()
        listing = chat(ChatRequest(message="Покажи все операции в выписке за ноябрь 2026", conversation_id=conversation))
        fifth = next(line for line in listing.reply.splitlines() if line.startswith("5. "))
        selected = chat(ChatRequest(message="проведи пятому в списке", conversation_id=conversation))
        self.assertIn("Строка 5", selected.reply)
        self.assertIn(fifth.split(" · ")[1], selected.reply)
        self.assertIsNone(selected.pending_payment)
        self.assertEqual(listing.bank_state, selected.bank_state)

    def test_pending_position_opens_correct_approval_without_debit(self):
        conversation = uuid4()
        listing = chat(ChatRequest(message="Покажи поручения на подписи", conversation_id=conversation))
        first = next(line for line in listing.reply.splitlines() if line.startswith("1. "))
        selected = chat(ChatRequest(message="Проведи строку 1", conversation_id=conversation))
        self.assertEqual(selected.pending_payment["id"], first.split()[2])
        self.assertIn("Подтвердить по СМС", selected.reply)
        self.assertEqual(listing.bank_state, selected.bank_state)
        missing = chat(ChatRequest(message="проведи пятому в списке", conversation_id=uuid4()))
        self.assertIn("Сначала попросите показать список", missing.reply)

    @patch("llm.choose_bank_tool")
    def test_supplier_debt_and_date_suggestions_stay_in_same_dialogue(self, choose):
        conversation = uuid4()
        for message in ("сколько я должен за упаковку", "не помню дату, предложи мне даты"):
            result = chat(ChatRequest(message=message, conversation_id=conversation))
            self.assertIn("нет реестра счетов поставщиков", result.reply)
            self.assertIn("2026-12-01", result.reply)
            self.assertIn("Принтком", result.reply)
            self.assertIsNone(result.pending_payment)
        self.assertIn("Даты проведённых списаний", result.reply)
        selected = chat(ChatRequest(message="2026-12-01", conversation_id=conversation))
        self.assertIn("640,00 BYN", selected.reply)
        self.assertIn("счёту № 42", selected.reply)
        self.assertNotIn("Даты проведённых списаний", selected.reply)
        choose.assert_not_called()

    @patch("llm.choose_bank_tool")
    def test_statement_lookup_can_offer_dates_then_read_selected_date(self, choose):
        conversation = uuid4()
        first = chat(ChatRequest(message="На что я потратил?", conversation_id=conversation))
        self.assertIn("На какую сумму", first.reply)
        suggestions = chat(ChatRequest(message="Не помню дату, предложи даты", conversation_id=conversation))
        self.assertIn("Вот несколько дат из выписки", suggestions.reply)
        day = suggestions.reply.split("• ", 1)[1].split(" ", 1)[0]
        selected = chat(ChatRequest(message=day, conversation_id=conversation))
        self.assertIn(day, selected.reply)
        self.assertNotIn("На какую сумму", selected.reply)
        choose.assert_not_called()

    def test_model_input_keeps_question_structure_and_masks_bank_values(self):
        prompt = _intent_prompt(
            "Кому я заплатил 444,17 BYN за ноябрь 2026? Квартал, "
            "DEMO-BYN-3921, person@example.test, назначение: закрытие секрета"
        )
        self.assertIn("кому я заплатил", prompt)
        self.assertIn("указана точная сумма", prompt)
        for value in ("444", "2026", "ноябрь", "квартал", "3921", "example", "секрета"):
            self.assertNotIn(value, prompt)

    def test_provider_can_only_select_one_known_tool_without_values(self):
        call = {"type": "function", "function": {"name": "summary", "arguments": "{}"}}
        with patch("openrouter_intent._completion", return_value={"tool_calls": [call]}) as complete:
            self.assertEqual(choose_bank_tool("Как двигались деньги за ноябрь 2026?"), "summary")
            self.assertIn("tools", complete.call_args.args[2])
            self.assertNotIn("2026", complete.call_args.args[1])
        for calls in ([call, call], [{**call, "function": {"name": "sign_payment", "arguments": "{}"}}],
                      [{**call, "function": {"name": "summary", "arguments": '{"amount":100}'}}]):
            with self.subTest(calls=calls), patch("openrouter_intent._completion", return_value={"tool_calls": calls}):
                self.assertIsNone(choose_bank_tool("Покажи движение денег"))

    @patch.dict(os.environ, {"OPENROUTER_API_KEY": ""})
    def test_exact_lookup_clarifies_then_uses_original_question(self):
        conversation = uuid4()
        first = chat(ChatRequest(message="На что я потратил?", conversation_id=conversation))
        self.assertIn("На какую сумму", first.reply)
        second = chat(ChatRequest(message="950 BYN", conversation_id=conversation))
        self.assertIn("Аренда мастерской", second.reply)
        self.assertIn("operations", second.sources)
        missing = chat(ChatRequest(message="За что списали 999 999,17 BYN?", conversation_id=uuid4()))
        self.assertTrue(missing.reply.startswith("В выписке не нашёл списания"))

    @patch("llm.choose_bank_tool", return_value="summary")
    def test_summary_from_model_and_short_followup(self, choose):
        conversation = uuid4()
        for message in ("Как двигались деньги за ноябрь 2026?", "Какими были обороты за ноябрь 2026?"):
            first = chat(ChatRequest(message=message, conversation_id=conversation))
            self.assertTrue(first.reply.startswith("Сводка с 01.11.2026 по 30.11.2026"))
        self.assertEqual(choose.call_count, 2)
        next_month = chat(ChatRequest(message="А за октябрь 2026?", conversation_id=conversation))
        self.assertTrue(next_month.reply.startswith("Сводка с 01.10.2026 по 31.10.2026"))

    @patch("llm.choose_bank_tool", return_value="prepare_payment")
    def test_model_proposal_needs_explicit_payment_details(self, _choose):
        conversation = uuid4()
        proposed = chat(ChatRequest(message="Надо бы оплатить поставщику", conversation_id=conversation))
        self.assertIn("Кому заплатить?", proposed.reply)
        self.assertIsNone(proposed.pending_payment)
        recipient = chat(ChatRequest(message="Принткому", conversation_id=conversation))
        self.assertIn("Какую сумму", recipient.reply)
        self.assertIsNone(recipient.pending_payment)
        summary = chat(ChatRequest(message="Сделай сводку за ноябрь 2026", conversation_id=conversation))
        self.assertIn("Сводка с", summary.reply)
        amount = chat(ChatRequest(message="250 BYN", conversation_id=conversation))
        self.assertIn("назначении", amount.reply)
        with patch("llm.create_payment_draft", return_value=({"status": "awaiting", "id": "test"}, [])) as create:
            ready = chat(ChatRequest(message="Оплата упаковки", conversation_id=conversation))
            self.assertEqual(ready.pending_payment["status"], "awaiting")
            self.assertEqual(create.call_args.args[1:], (25000, "Оплата упаковки"))
        self.assertEqual(proposed.bank_state["account"]["balance_minor"], ready.bank_state["account"]["balance_minor"])
