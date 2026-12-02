import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from llm import _agent_final, _text_tool_calls
from main import app
from openrouter_intent import AGENT_TOOLS, validate_agent_arguments


def tool_response(name, arguments, call_id="call-1"):
    return {
        "tool_calls": [{
            "id": call_id,
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }],
    }


class UniversalAgentTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, headers={"x-demo-session": str(uuid4())})
        self.addCleanup(self.client.close)

    def test_tool_registry_is_closed_and_text_tool_calls_are_not_shown(self):
        names = {item["function"]["name"] for item in AGENT_TOOLS}
        self.assertTrue({
            "get_accounts_and_rates", "get_operations_analytics", "get_forecast",
            "get_payroll_info", "get_products_and_partners", "propose_payment",
            "propose_transfer", "propose_payroll_change", "propose_card_action",
            "propose_credit_or_deposit", "propose_directory_or_certificate",
        } <= names)
        self.assertTrue(validate_agent_arguments("get_accounts_and_rates", {}))
        self.assertFalse(validate_agent_arguments("get_accounts_and_rates", {"unknown": True}))
        xml = '<tool_call>{"name":"get_counterparty_details","arguments":{"counterparty_id":"DEMO-BYN-3921"}}</tool_call>'
        calls = _text_tool_calls(xml, 0)
        self.assertEqual(calls[0]["function"]["name"], "get_products_and_partners")
        self.assertEqual(json.loads(calls[0]["function"]["arguments"]), {"section": "partners"})
        self.assertNotIn("<tool_call>", _agent_final({"content": xml})[0])

    @patch("llm.model_configured", return_value=True)
    @patch("llm.complete_agent")
    def test_chat_runs_read_tool_then_returns_grounded_answer(self, complete, _configured):
        complete.side_effect = [
            tool_response("get_accounts_and_rates", {}),
            {"content": json.dumps({
                "reply": "Проверил счета и курсы в кабинете.",
                "steps": ["Остатки получены из текущего состояния."],
            })},
        ]
        response = self.client.post("/api/chat", json={"message": "Покажи счета и курсы"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["reply"], "Проверил счета и курсы в кабинете.")
        self.assertTrue(any("get_accounts_and_rates" in step for step in body["steps"]))
        self.assertEqual(body["sources"], ["overview"])
        self.assertEqual(complete.call_count, 2)

    @patch("llm.model_configured", return_value=True)
    @patch("llm.complete_agent")
    def test_chat_handles_text_encoded_tool_call_without_showing_markup(self, complete, _configured):
        complete.side_effect = [
            {"content": '<tool_call>{"name":"get_counterparty_details","arguments":{"counterparty_id":"DEMO-BYN-3921"}}</tool_call>'},
            {"content": json.dumps({"reply": "Нашёл справочник контрагентов.", "steps": ["Проверены данные справочника."]})},
        ]
        response = self.client.post("/api/chat", json={"message": "Покажи контрагента"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertNotIn("<tool_call>", body["reply"])
        self.assertEqual(body["reply"], "Нашёл справочник контрагентов.")
        self.assertIn("services", body["sources"])

    @patch("llm.model_configured", return_value=True)
    @patch("llm.complete_agent")
    def test_write_tool_creates_sms_action_and_updates_bank_only_after_confirmation(self, complete, _configured):
        complete.side_effect = [
            tool_response("propose_card_action", {"operation": "block", "card": "card-4815"}),
            {"content": json.dumps({
                "reply": "Подготовил блокировку карты. Проверьте карточку действия.",
                "steps": ["Проверены карта и её текущий статус."],
            })},
        ]
        response = self.client.post("/api/chat", json={"message": "Заблокируй корпоративную карту 4815"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        action = body["pending_action"]
        self.assertTrue(action["requires_sms"])
        self.assertIn("Операция не выполнена", body["reply"])
        self.assertEqual(body["bank_state"]["cards"][0]["status"], "Активна")
        self.assertEqual(complete.call_count, 1)

        action_url = f"/api/actions/{action['id']}"
        code = self.client.post(action_url + "/sms").json()["code"]
        confirmed = self.client.post(action_url + "/confirm", json={"code": code})
        self.assertEqual(confirmed.status_code, 200, confirmed.json())
        self.assertEqual(confirmed.json()["bank_state"]["cards"][0]["status"], "Заблокирована")

    @patch("llm.model_configured", return_value=True)
    @patch("llm.complete_agent")
    def test_non_sms_action_confirms_without_a_code_and_returns_bank_state(self, complete, _configured):
        complete.return_value = tool_response(
            "propose_directory_or_certificate",
            {"operation": "order_certificate", "kind": "tax"},
        )
        before = self.client.get("/api/bank").json()
        response = self.client.post("/api/chat", json={"message": "Закажи налоговую справку"})
        self.assertEqual(response.status_code, 200)
        action = response.json()["pending_action"]
        self.assertFalse(action["requires_sms"])
        confirmed = self.client.post(f"/api/actions/{action['id']}/confirm")
        self.assertEqual(confirmed.status_code, 200, confirmed.json())
        self.assertEqual(len(confirmed.json()["bank_state"]["payroll"]["certificates"]),
                         len(before["payroll"]["certificates"]) + 1)


if __name__ == "__main__":
    unittest.main()
