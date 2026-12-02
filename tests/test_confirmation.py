import unittest
from unittest.mock import patch
from uuid import uuid4

from audit import SESSION
from bank_mock import PaymentError, _payment_view, create_payment_draft, register_bank_session
from fastapi import HTTPException
from fastapi.testclient import TestClient
from main import ChatRequest, app, chat, send_code
from sms import CODES, check_code


class ConfirmationTests(unittest.TestCase):
    def test_stale_bank_revision_cannot_request_or_use_sms_for_reused_id(self):
        first = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        second = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        old_revision = first.get("/api/bank").json()["revision"]
        second_revision = second.get("/api/bank").json()["revision"]
        path = "/api/payments/014"
        stale = second.post(path + "/sms", headers={"X-Demo-Bank-Revision": old_revision})
        self.assertEqual(stale.status_code, 412)
        self.assertNotIn("code", stale.json())
        current = second.post(path + "/sms", headers={"X-Demo-Bank-Revision": second_revision})
        self.assertEqual(current.status_code, 200)
        rejected = second.post(path + "/confirm", headers={"X-Demo-Bank-Revision": old_revision},
                               json={"code": current.json()["code"]})
        self.assertEqual(rejected.status_code, 412)
        payment = next(item for item in second.get("/api/bank").json()["payments"] if item["id"] == "014")
        self.assertEqual(payment["status"], "awaiting")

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

    def test_payment_draft_and_sms_request_do_not_debit_the_account(self):
        client = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        before = client.get("/api/bank").json()
        response = client.post("/api/payments", json={
            "recipient": "ООО «Квартал»",
            "amount_minor": 1000,
            "purpose": "Проверка подтверждения",
        })
        self.assertEqual(response.status_code, 201)
        payment = response.json()
        self.assertEqual(payment["status"], "draft")

        submit_response = client.post(f"/api/payments/{payment['id']}/submit")
        self.assertEqual(submit_response.status_code, 200)
        payment = submit_response.json()
        self.assertEqual(payment["status"], "awaiting")

        code_response = client.post(f"/api/payments/{payment['id']}/sms")
        self.assertEqual(code_response.status_code, 200)
        after = client.get("/api/bank").json()
        self.assertEqual(after["account"]["balance_minor"], before["account"]["balance_minor"])
        self.assertEqual(
            next(item for item in after["payments"] if item["id"] == payment["id"])["status"],
            "awaiting",
        )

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

    @patch("bank_mock._bank_date", return_value="2026-12-01")
    def test_payment_risk_shield_warns_for_duplicate_anomaly_and_liquidity(self, _date):
        session = uuid4().hex
        token = SESSION.set(session)
        try:
            bank = register_bank_session(session)
            counterparty = next(iter(bank.counterparties.values()))
            bank.operations = [
                {"date": "2026-11-29", "name": counterparty["name"], "amount_minor": -100000},
                {"date": "2026-11-20", "name": counterparty["name"], "amount_minor": -20000},
                {"date": "2026-11-20", "name": counterparty["name"], "amount_minor": -20000},
            ]
            starting_balance = bank.account["balance_minor"]
            payment, _ = create_payment_draft(counterparty, 100000, "Оплата счёта", awaiting=False)
            self.assertEqual(payment["status"], "draft")
            self.assertTrue(any("дубль" in warning for warning in payment["risk_warnings"]))
            self.assertTrue(any("среднего платежа" in warning for warning in payment["risk_warnings"]))

            payment, _ = create_payment_draft(counterparty, 1000000, "Оплата оборудования", awaiting=False)
            self.assertTrue(any("обязательных списаний" in warning for warning in payment["risk_warnings"]))
            self.assertEqual(bank.account["balance_minor"], starting_balance)
        finally:
            SESSION.reset(token)

    @patch("llm.choose_bank_tool", return_value="summary")
    def test_open_payment_does_not_consume_cashflow_question(self, _choose):
        conversation = uuid4()
        def ask(message):
            return chat(ChatRequest(message=message, conversation_id=conversation))

        self.assertIn("Кому заплатить", ask("Переведи денег").reply)
        self.assertIn("30.11.2026", ask("Как двигались деньги за ноябрь 2026?").reply)
        self.assertIn("Какую сумму", ask("Принткому").reply)
