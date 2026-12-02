import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from bank_mock import find_bank_session
from main import app


class PayrollActionsTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, headers={"x-demo-session": str(uuid4())})
        self.addCleanup(self.client.close)
        self.baseline = self.snapshot()

    def snapshot(self):
        return self.client.get("/api/bank").json()

    def prepare(self):
        return self.client.post("/api/actions/payroll", json={"period": "2026-11"})

    def action(self, action_id, endpoint, body=None):
        return self.client.post(f"/api/actions/{action_id}/{endpoint}", json=body)

    def test_chat_clarifies_period_then_produces_the_same_preview_as_the_form(self):
        conversation_id = str(uuid4())
        first = self.client.post("/api/chat", json={"conversation_id": conversation_id,
                                "message": "Нужно выплатить зарплату всем сотрудникам."}).json()
        self.assertIn("За какой месяц", first["reply"])
        self.assertIsNone(first["pending_action"])
        answer = self.client.post("/api/chat", json={"conversation_id": conversation_id,
                                 "message": "За ноябрь 2026"}).json()
        self.assertIn("payroll", answer["sources"])
        manual = self.prepare().json()
        for field in ("period", "lines", "amount_minor", "balance_after_minor", "reserve_minor"):
            self.assertEqual(manual[field], answer["pending_action"][field])
        self.assertEqual(self.baseline, self.snapshot())
        yes = self.client.post("/api/chat", json={"conversation_id": conversation_id, "message": "Подтверждаю"})
        self.assertEqual(yes.status_code, 200)
        self.assertIn("Получите код из СМС", yes.json()["reply"])
        cancelled = self.client.post("/api/chat", json={"conversation_id": conversation_id, "message": "Нет"}).json()
        self.assertEqual(cancelled["cancelled_action_id"], answer["pending_action"]["id"])
        self.assertEqual(self.action(cancelled["cancelled_action_id"], "sms").status_code, 404)
        self.assertEqual(self.baseline, self.snapshot())

    def test_parallel_confirmations_post_the_group_once(self):
        action = self.prepare().json()
        action_id = action["id"]
        missing_code = self.action(action_id, "confirm", {"code": "0000"})
        self.assertEqual(missing_code.status_code, 409)
        code = self.action(action_id, "sms").json()["code"]
        wrong_code = "0000" if code != "0000" else "0001"
        self.assertEqual(self.action(action_id, "confirm", {"code": wrong_code}).status_code, 401)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = tuple(pool.map(lambda _: self.action(action_id, "confirm", {"code": code}), range(2)))
        self.assertEqual(sorted(result.status_code for result in results), [200, 404])
        bank = self.snapshot()
        self.assertEqual(bank["account"]["balance_minor"], action["balance_after_minor"])
        rows = [row for row in bank["operations"] if row.get("action_id") == action_id]
        self.assertEqual(len(rows), len(action["lines"]))
        self.assertEqual(sum(row["amount_minor"] for row in rows), -action["amount_minor"])
        self.assertEqual(bank["payroll"]["history"][0]["id"], action_id)
        self.assertEqual(self.prepare().status_code, 409)

    def test_approval_is_isolated_and_cancel_invalidates_the_code(self):
        action_id = self.prepare().json()["id"]
        code = self.action(action_id, "sms").json()["code"]
        with TestClient(app, headers={"x-demo-session": str(uuid4())}) as unrelated:
            self.assertEqual(unrelated.post(f"/api/actions/{action_id}/confirm", json={"code": code}).status_code, 404)
        self.assertEqual(self.action(action_id, "cancel").status_code, 200)
        self.assertEqual(self.action(action_id, "confirm", {"code": code}).status_code, 404)
        self.assertEqual(self.baseline, self.snapshot())

    def test_changed_balance_requires_new_preview_and_reserve_blocks_preparation(self):
        action = self.prepare().json()
        action_id = action["id"]
        code = self.action(action_id, "sms").json()["code"]
        bank = find_bank_session(self.client.headers["x-demo-session"])
        bank.account["balance_minor"] -= 1
        response = self.action(action_id, "confirm", {"code": code})
        self.assertEqual(response.status_code, 409)
        self.assertIn("новый предпросмотр", response.json()["detail"])
        bank.account["balance_minor"] = action["amount_minor"] + 100
        with patch("bank_actions.scheduled_debits", return_value=([{"amount_minor": 200}], "2026-12-31")):
            response = self.prepare()
        self.assertEqual(response.status_code, 409)
        self.assertIn("резерв", response.json()["detail"])
        self.assertEqual(self.snapshot()["operations"], self.baseline["operations"])

    def test_expired_preview_cannot_issue_code(self):
        action_id = self.prepare().json()["id"]
        with patch("bank_actions.datetime") as clock:
            clock.now.return_value = datetime(2099, 1, 1, tzinfo=timezone.utc)
            self.assertEqual(self.action(action_id, "sms").status_code, 410)

    def test_product_forms_and_chat_use_the_same_plan_and_execute_only_after_confirmation(self):
        examples = (
            ("Купи 500 EUR", "exchange", "EUR", 50000, "buy"),
            ("Переведи 500 BYN с расчётного счёта на карточный", "transfer", "BYN", 50000, "to_card"),
            ("Погаси кредит CR-2026-014 на 150 BYN", "loan_repayment", "CR-2026-014", 15000, ""),
            ("Открой депозит Накопительный на 600 BYN", "deposit_opening", "savings", 60000, ""),
            ("Заблокируй карту •• 4815", "card_status", "card-4815", 0, "block"),
        )
        for message, kind, target, amount, direction in examples:
            with self.subTest(kind=kind):
                before = self.snapshot()
                response = self.client.post("/api/chat", json={"message": message})
                self.assertEqual(response.status_code, 200)
                action = response.json()["pending_action"]
                result = self.client.post("/api/actions/product", json={
                    "type": kind, "target": target, "amount_minor": amount, "direction": direction,
                })
                self.assertEqual(result.status_code, 201)
                for field in ("type", "title", "details", "movements", "reserve_minor"):
                    self.assertEqual(action[field], result.json()[field])
                self.assertEqual(before, self.snapshot())
                code = self.action(action["id"], "sms").json()["code"]
                done = self.action(action["id"], "confirm", {"code": code})
                self.assertEqual(done.status_code, 200, done.json())
                self.assertEqual(self.action(action["id"], "confirm", {"code": code}).status_code, 404)
                after = self.snapshot()
                for move in action["movements"]:
                    row = next(item for item in after["accounts"] if item["reference"] == move["account"])
                    self.assertEqual(row["balance_minor"], move["balance_before_minor"] + move["change_minor"])
                    ledger = after["operations"] if move["account"] == after["account"]["reference"] else after["other_operations"][move["account"]]
                    self.assertEqual(ledger[0]["amount_minor"], move["change_minor"])
                    self.assertEqual(ledger[0]["action_id"], action["id"])
        bank = self.snapshot()
        self.assertEqual(bank["credits"][0]["outstanding_minor"], self.baseline["credits"][0]["outstanding_minor"] - 15000)
        self.assertEqual(bank["deposits"][0]["amount_minor"], 60000)
        self.assertEqual(bank["deposits"][0]["interest_minor"], 3540)
        self.assertEqual(bank["cards"][0]["status"], "Заблокирована")

    def test_deposit_amount_clarification_and_exchange_rate_units(self):
        conversation_id = str(uuid4())
        first = self.client.post("/api/chat", json={"conversation_id": conversation_id,
                                 "message": "Открой депозит Накопительный"}).json()
        self.assertIn("сумму", first["reply"])
        second = self.client.post("/api/chat", json={"conversation_id": conversation_id, "message": "600 BYN"}).json()
        self.assertEqual(second["pending_action"]["movements"][0]["change_minor"], -60000)
        rubles = self.client.post("/api/actions/product", json={
            "type": "exchange", "target": "RUB", "amount_minor": 50000, "direction": "sell",
        }).json()
        self.assertEqual(rubles["movements"][0]["change_minor"], 1750)
        self.assertEqual(rubles["movements"][1]["change_minor"], -50000)
        self.assertEqual(self.baseline, self.snapshot())

    def test_payment_control_builds_from_statement_and_checks_reserve_again(self):
        balance = self.baseline["account"]["balance_minor"]
        blocked = self.client.post("/api/chat", json={
            "message": "Найди последний платёж за упаковку. Подготовь новый на 120 BYN, если останется хотя бы 12 400 BYN.",
        }).json()
        self.assertIn("Поручение не подготовлено", blocked["reply"])
        self.assertIsNone(blocked["pending_payment"])
        self.assertEqual(self.baseline, self.snapshot())
        ready = self.client.post("/api/chat", json={
            "message": "Подготовь платёж Принткому на 120 BYN за упаковку, если на счёте после оплаты останется хотя бы 12 300 BYN.",
        }).json()
        payment = ready["pending_payment"]
        self.assertEqual(payment["minimum_remaining"], 1230000)
        path = f"/api/payments/{payment['id']}"
        code = self.client.post(path + "/sms").json()["code"]
        ledger = find_bank_session(self.client.headers["x-demo-session"])
        ledger.account["balance_minor"] = balance - 10000
        confirm = self.client.post(path + "/confirm", json={"code": code})
        self.assertEqual(confirm.status_code, 409)
        self.assertIn("резерв", confirm.json()["detail"])
        self.assertEqual(self.baseline["operations"], self.snapshot()["operations"])

    def test_account_reserve_is_confirmed_and_shared_by_payment_and_payroll(self):
        response = self.client.post("/api/chat", json={"message": "Установи минимальный остаток 12 400 BYN"}).json()
        action_id = response["pending_action"]["id"]
        self.assertEqual(self.baseline, self.snapshot())
        code = self.action(action_id, "sms").json()["code"]
        self.assertEqual(self.action(action_id, "confirm", {"code": code}).status_code, 200)
        bank = self.snapshot()
        self.assertEqual(bank["minimum_balance_minor"], 1240000)
        self.assertEqual(bank["account"], self.baseline["account"])
        self.assertEqual(self.prepare().status_code, 409)
        payment = {"recipient": "принтком", "amount_minor": 10000, "purpose": "Оплата", "awaiting": True}
        self.assertEqual(self.client.post("/api/payments", json=payment).status_code, 409)

    def test_explicit_unsupported_conditions_are_never_dropped(self):
        examples = (
            "Выплати зарплату всем сотрудникам за ноябрь 2026, но оставь деньги на аренду и налоги",
            "Купи 500 EUR, если после обмена останется 12 400 BYN",
        )
        for message in examples:
            reply = self.client.post("/api/chat", json={"message": message}).json()
            self.assertIsNone(reply["pending_action"])
            self.assertIsNone(reply["pending_payment"])
            self.assertIn("минимальный остаток", reply["reply"].casefold())
        self.assertEqual(self.baseline, self.snapshot())

    def test_negative_amount_does_not_become_a_positive_preview(self):
        for message in ("Купи − 500 EUR", "Открой депозит Накопительный на -1 600 BYN"):
            reply = self.client.post("/api/chat", json={"message": message}).json()
            self.assertIsNone(reply["pending_action"])
        self.assertEqual(self.baseline, self.snapshot())
