import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from main import app


class AuditTraceTests(unittest.TestCase):
    @patch("llm.choose_bank_tool", return_value="balance")
    def test_chat_returns_trace_and_audit_is_session_scoped(self, _choose):
        first = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        second = TestClient(app, headers={"X-Demo-Session": uuid4().hex})
        with first:
            response = first.post("/api/chat", json={
                "message": "Какой остаток на счёте?",
                "conversation_id": str(uuid4()),
            })
            self.assertEqual(response.status_code, 200)
            trace = response.json()["trace"]
            self.assertEqual(trace["recognized_intent"]["intent"], "balance")
            self.assertEqual(trace["steps"][0]["tool"], "balance")
            self.assertEqual(trace["steps"][0]["source"], "bank_mock.get_balance")
            entries = first.get("/api/audit").json()["entries"]
            event_types = {entry["type"] for entry in entries}
            self.assertIn("agent.tool_call", event_types)
            self.assertIn("agent.response", event_types)
            self.assertTrue(all(entry["status"] for entry in entries))
        with second:
            self.assertEqual(second.get("/api/audit").json()["entries"], [])


if __name__ == "__main__":
    unittest.main()
