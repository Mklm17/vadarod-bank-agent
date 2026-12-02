import unittest
from uuid import uuid4

from fastapi.testclient import TestClient

from main import app


class FailureAndValidationTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        self.counterparty = "ООО «Квартал»"

    def test_api_500_is_returned_as_a_safe_message_and_can_be_recovered(self):
        enabled = self.client.post("/api/demo/failure", json={"enabled": True})
        self.assertEqual(enabled.status_code, 200)
        response = self.client.post("/api/chat", json={"message": "Какой остаток на счёте?"})
        self.assertEqual(response.status_code, 500)
        self.assertIn("Банковский сервис временно недоступен", response.json()["detail"])
        self.assertNotIn("Traceback", response.text)

        disabled = self.client.post("/api/demo/failure", json={"enabled": False})
        self.assertEqual(disabled.status_code, 200)
        self.assertEqual(self.client.get("/api/bank").status_code, 200)

    def test_invalid_payments_return_clear_errors_without_creating_documents(self):
        for amount in (0, -100):
            with self.subTest(amount=amount):
                response = self.client.post("/api/payments/check", json={
                    "recipient": self.counterparty,
                    "amount_minor": amount,
                    "purpose": "Проверка суммы",
                })
                self.assertEqual(response.status_code, 422)
                self.assertIn("положительную сумму", response.json()["detail"])

        unknown = self.client.post("/api/payments/check", json={
            "recipient": "DEMO-UNP-999",
            "amount_minor": 1000,
            "purpose": "Проверка получателя",
        })
        self.assertEqual(unknown.status_code, 422)
        self.assertIn("получателя из справочника", unknown.json()["detail"])

        insufficient = self.client.post("/api/payments/check", json={
            "recipient": self.counterparty,
            "amount_minor": 2_000_000,
            "purpose": "Проверка остатка",
        })
        self.assertEqual(insufficient.status_code, 409)
        self.assertIn("Проверьте другой счёт", insufficient.json()["detail"])

        bank = self.client.get("/api/bank").json()
        self.assertFalse(any(item["purpose"] == "Проверка суммы" for item in bank["payments"]))
