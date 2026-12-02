import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from main import PUBLIC_SESSION_COOKIE, app


class PublicSessions(unittest.TestCase):
    @patch("main.PUBLIC_DEMO", True)
    def test_public_actions_require_same_origin_when_browser_provides_origin(self):
        with TestClient(app, base_url="https://demo.example.test") as client:
            client.get("/")
            action = {"period": "2026-11"}
            self.assertEqual(client.post("/api/actions/payroll", json=action,
                                        headers={"Origin": "https://foreign.example.test"}).status_code, 403)
            self.assertEqual(client.post("/api/actions/payroll", json=action,
                                        headers={"Origin": "https://demo.example.test"}).status_code, 201)

    def test_health_remains_available_with_optional_components_disabled(self):
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "", "VADAROD_ENABLE_VOICE": "0", "VADAROD_ENABLE_OCR": "0"}), TestClient(app) as client:
            response = client.get("/healthz")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {
                "status": "ok", "voice": False, "document": False, "openrouter_configured": False,
            })

    @patch("main.PUBLIC_DEMO", True)
    @patch("llm.choose_bank_tool", return_value=None)
    def test_guest_sessions_isolate_chat_codes_and_ledger(self, _model):
        first = TestClient(app, base_url="https://demo.example.test")
        second = TestClient(app, base_url="https://demo.example.test")
        self.assertEqual(second.get("/api/bank").status_code, 401)
        first_page = first.get("/")
        second.get("/")
        self.assertIn("HttpOnly", first_page.headers["set-cookie"])
        self.assertIn("Secure", first_page.headers["set-cookie"])
        self.assertNotEqual(first.cookies[PUBLIC_SESSION_COOKIE], second.cookies[PUBLIC_SESSION_COOKIE])

        # A caller-supplied header must not share a public session.
        first.headers["X-Demo-Session"] = second.headers["X-Demo-Session"] = "same-test-header"
        conversation = str(uuid4())

        def ask(client, message):
            response = client.post("/api/chat", json={"conversation_id": conversation, "message": message})
            self.assertEqual(response.status_code, 200)
            return response.json()

        first_balance = first.get("/api/bank").json()["account"]["balance_minor"]
        second_bank = second.get("/api/bank").json()
        ask(first, "Покажи все операции в выписке за ноябрь 2026")
        self.assertIn("Сначала попросите", ask(second, "Проведи пятому в списке")["reply"])

        draft = ask(first, "Повтори последний платёж Кварталу")["pending_payment"]
        self.assertNotIn(draft["id"], {row["id"] for row in second_bank["payments"]})
        ask(first, "Нет")
        self.assertEqual(first.get("/api/bank").json()["account"]["balance_minor"], first_balance)
        path = f"/api/payments/{draft['id']}"
        sms = first.post(path + "/sms")
        self.assertEqual(sms.status_code, 200)
        code = sms.json()["code"]
        self.assertEqual(second.post(path + "/confirm", json={"code": code}).status_code, 409)
        confirmed = first.post(path + "/confirm", json={"code": code})
        self.assertEqual(confirmed.json()["status"], "completed")
        first_bank = first.get("/api/bank").json()
        self.assertEqual(first_bank["account"]["balance_minor"], first_balance - draft["amount_minor"])
        self.assertEqual(sum(row.get("payment_id") == draft["id"] for row in first_bank["operations"]), 1)
        self.assertEqual(second.get("/api/bank").json(), second_bank)

        first.post("/api/demo/failure", json={"enabled": True})
        self.assertEqual(first.get("/api/bank").status_code, 500)
        self.assertEqual(second.get("/api/bank").status_code, 200)

    @patch("main.PUBLIC_DEMO", True)
    def test_expired_guest_cookie_requires_new_page_session(self):
        client = TestClient(app, base_url="https://demo.example.test")
        client.cookies.set(PUBLIC_SESSION_COOKIE, "unknown-session")
        self.assertEqual(client.get("/api/bank").status_code, 401)
        self.assertIn("Secure", client.get("/").headers["set-cookie"])
