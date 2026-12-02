import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from bank_mock import expense_kind, format_amount, get_bank_state
from knowledge_base import REACTIONS, SECTIONS, snapshot
from main import ChatRequest, chat
from openrouter_intent import _intent_prompt, choose_bank_tool


class BankAgentTests(unittest.TestCase):
    @patch("llm.choose_bank_tool", return_value=None)
    def test_credit_consultation_uses_all_credit_and_account_data(self, _choose):
        reply = chat(ChatRequest(message="Посоветуй по кредитам и платежам"))
        self.assertIn("Кредитная консультация", reply.reply)
        self.assertIn("CR-2026-014", reply.reply)
        self.assertIn("CR-2025-087", reply.reply)
        self.assertIn("Итого по действующим кредитам", reply.reply)
        self.assertIn("Доступные программы", reply.reply)
        self.assertEqual(reply.sources, ["products"])

    @patch("llm.choose_bank_tool", return_value=None)
    def test_deposit_consultation_calculates_requested_amount(self, _choose):
        reply = chat(ChatRequest(message="Куда вложить 10 000 BYN?"))
        self.assertIn("Консультация по вложениям", reply.reply)
        self.assertIn("DEP-2026-007", reply.reply)
        self.assertIn("Расчёт для запрошенной суммы", reply.reply)
        self.assertIn("Стабильный", reply.reply)
        self.assertIn("Гибкий", reply.reply)
        self.assertEqual(reply.sources, ["products"])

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

    @patch("llm.choose_bank_tool", return_value=None)
    def test_every_section_function_answers_with_its_section(self, _choose):
        for section in SECTIONS:
            for function in section["functions"]:
                with self.subTest(section=section["id"], function=function["id"]):
                    result = chat(ChatRequest(message=function["examples"][0], conversation_id=uuid4()))
                    self.assertTrue(result.reply.strip())
                    self.assertNotIn("Не понял запрос", result.reply)
                    self.assertEqual(result.sources, [section["id"]])

    def test_reactions_cover_section_functions(self):
        known = {(section["id"], function["id"]) for section in SECTIONS for function in section["functions"]}
        patterns = {
            (section["id"], function["id"]): function["patterns"]
            for section in snapshot()["sections"] for function in section["functions"]
        }
        for reaction in REACTIONS:
            with self.subTest(reaction=(reaction.section, reaction.function)):
                self.assertIn((reaction.section, reaction.function), known)
        for key in known:
            with self.subTest(function=key):
                self.assertTrue(patterns[key])

    @patch("llm.choose_bank_tool", return_value=None)
    def test_statement_totals_without_period_use_operations(self, _choose):
        totals = chat(ChatRequest(message="Итоги по выписке", conversation_id=uuid4()))
        self.assertIn("Поступления", totals.reply)
        self.assertNotIn("За какой период", totals.reply)
        self.assertEqual(totals.sources, ["operations"])
        period = chat(ChatRequest(message="Итоги по выписке за ноябрь 2026", conversation_id=uuid4()))
        self.assertTrue(period.reply.startswith("Сводка с 01.11.2026 по 30.11.2026"))

    @patch("llm.choose_bank_tool", return_value=None)
    def test_requisites_answers_show_owner_and_account(self, _choose):
        for message, section in (("Покажи реквизиты", "overview"), ("Реквизиты организации", "other")):
            with self.subTest(message=message):
                result = chat(ChatRequest(message=message, conversation_id=uuid4()))
                self.assertIn("ИП Алексей Ланской", result.reply)
                self.assertIn("DEMO-BYN-4812", result.reply)
                self.assertNotIn("DEMO-RUB-4813", result.reply)
                self.assertEqual(result.sources, [section])

    @patch("llm.choose_bank_tool", return_value=None)
    def test_delivery_expenses_use_dynamic_operations(self, _choose):
        bank = get_bank_state()
        rows = [
            item for item in bank["operations"]
            if item["amount_minor"] < 0 and expense_kind(item["purpose"]) == "Доставка"
        ]
        self.assertTrue(rows)
        total = sum(-item["amount_minor"] for item in rows)
        first = chat(ChatRequest(message="Сколько ушло на доставку?", conversation_id=uuid4()))
        second = chat(ChatRequest(message="Сколько ушло на доставку?", conversation_id=uuid4()))
        self.assertIn(format_amount(total), first.reply)
        self.assertIn(f"операций: {len(rows)}", first.reply)
        self.assertEqual(first.reply, second.reply)
        self.assertEqual(first.sources, ["operations"])

    @patch("llm.choose_bank_tool", return_value=None)
    def test_unknown_request_gets_short_fallback(self, _choose):
        result = chat(ChatRequest(message="Расскажи анекдот про бухгалтера", conversation_id=uuid4()))
        self.assertTrue(result.reply.startswith("Не понял запрос"))
        for title in ("Настройки", "Зарплата", "Продукты и услуги", "Сервисы", "Прочее", "Выписка"):
            self.assertNotIn(title, result.reply)

    @patch("llm.choose_bank_tool", return_value=None)
    def test_generic_supplier_lookup_uses_actual_operations_and_repeat_asks_for_recipient(self, _choose):
        found = chat(ChatRequest(message="Найди мой последний платёж поставщику", conversation_id=uuid4()))
        suppliers = {row["name"] for row in found.bank_state["counterparties"] if row["category"] == "Поставщики"}
        latest = max((row for row in found.bank_state["operations"]
                      if row["amount_minor"] < 0 and row["name"] in suppliers), key=lambda row: row["date"])
        self.assertIn(latest["name"], found.reply)
        self.assertIsNone(found.pending_payment)
        conversation_id = uuid4()
        request = chat(ChatRequest(message="Повтори последний платёж поставщику", conversation_id=conversation_id))
        self.assertIn("Какому поставщику", request.reply)
        self.assertIsNone(request.pending_payment)
        repeated = chat(ChatRequest(message="Кварталу", conversation_id=conversation_id))
        self.assertEqual(repeated.pending_payment["name"], "ООО «Квартал»")
        self.assertEqual(found.bank_state["account"]["balance_minor"], repeated.bank_state["account"]["balance_minor"])
        exact = chat(ChatRequest(message="Найди мой последний платёж Принткому", conversation_id=uuid4()))
        self.assertIn("ООО «Принтком»", exact.reply)
        unknown = chat(ChatRequest(message="Найди мой последний платёж бухгалтеру", conversation_id=uuid4()))
        self.assertIn("Контрагент не найден", unknown.reply)

    @patch("llm.choose_bank_tool", return_value=None)
    def test_routes_keep_single_primary_source(self, _choose):
        lookup = chat(ChatRequest(message="Найди мой последний платёж Кварталу", conversation_id=uuid4()))
        self.assertEqual(lookup.sources, ["operations"])
        draft = chat(ChatRequest(message="Повтори последний платёж Кварталу", conversation_id=uuid4()))
        self.assertEqual(draft.sources, ["payments"])
        self.assertIsNotNone(draft.pending_payment)
        balance = chat(ChatRequest(message="Какой остаток на счёте?", conversation_id=uuid4()))
        self.assertEqual(balance.sources, ["overview"])

    @patch("llm.choose_bank_tool", return_value=None)
    def test_forecast_combines_overview_and_operations(self, _choose):
        forecast = chat(ChatRequest(message="Хватит ли мне денег до конца месяца?", conversation_id=uuid4()))
        self.assertEqual(forecast.sources, ["overview", "operations"])

    def test_chat_sidebar_shows_four_prompts_and_hides_the_rest(self):
        page = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
        side = page.split('<aside class="panel chat-side">', 1)[1].split("</aside>", 1)[0]
        visible, hidden = side.split('<details class="prompt-more">', 1)
        shown = re.findall(r'class="prompt"[^>]*>([^<]+)<', visible)
        self.assertEqual(len(shown), 4)
        self.assertEqual(len(set(shown)), 4)
        self.assertIn('class="prompt-list"', hidden)
        self.assertIn("<summary>Ещё примеры</summary>", hidden)
        extra = re.findall(r'class="prompt"[^>]*>([^<]+)<', hidden)
        self.assertEqual(len(extra), 12)
        self.assertEqual(len(shown + extra), len(set(shown + extra)))
