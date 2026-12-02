import unittest
from unittest.mock import patch
from uuid import uuid4

from audit import SESSION
from bank_mock import PaymentError, _payment_view
from fastapi import HTTPException
from main import ChatRequest, chat, send_code
from sms import CODES, check_code


class ConfirmationTests(unittest.TestCase):
    def test_code_is_bound_to_session_and_absent_from_audit(self):
        token = SESSION.set("test-browser-a")
        try:
            with patch("sms.record") as audit:
                code = send_code("014")["code"]
                self.assertNotIn("code", audit.call_args.kwargs)
            other = SESSION.set("test-browser-b")
            try:
                with self.assertRaises(PaymentError):
                    check_code("014", code)
            finally:
                SESSION.reset(other)
            check_code("014", code)
        finally:
            CODES.pop(("test-browser-a", "014"), None)
            SESSION.reset(token)

    def test_completed_payment_does_not_get_a_code(self):
        with self.assertRaises(HTTPException) as error:
            send_code("013")
        self.assertEqual(error.exception.status_code, 409)

    def test_yes_and_no_do_not_debit_account(self):
        conversation = uuid4()
        def ask(message):
            return chat(ChatRequest(message=message, conversation_id=conversation))

        before = ask("Покажи поручения на подписи").bank_state
        ask("Проведи строку 1")
        yes = ask("Да")
        self.assertEqual(yes.pending_payment["status"], "awaiting")
        self.assertIn("СМС", yes.reply)
        no = ask("Нет")
        self.assertIsNone(no.pending_payment)
        self.assertIn("Платёж не отправлен", no.reply)
        self.assertEqual(before, no.bank_state)

    @patch("bank_mock._bank_date", return_value="2026-12-01")
    def test_recent_identical_debit_warns_before_confirmation(self, _date):
        draft = {"status": "awaiting", "name": "ООО «Квартал»", "amount_minor": 95000}
        self.assertEqual(_payment_view(draft)["similar_payment_date"], "2026-11-28")
        self.assertNotIn("similar_payment_date", _payment_view({**draft, "amount_minor": 1}))

    @patch("llm.choose_bank_tool", return_value="summary")
    def test_open_payment_does_not_consume_cashflow_question(self, _choose):
        conversation = uuid4()
        def ask(message):
            return chat(ChatRequest(message=message, conversation_id=conversation))

        self.assertIn("Кому заплатить", ask("Переведи денег").reply)
        self.assertIn("30.11.2026", ask("Как двигались деньги за ноябрь 2026?").reply)
        self.assertIn("Какую сумму", ask("Принткому").reply)
