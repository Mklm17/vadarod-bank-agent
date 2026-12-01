"""Unit-тесты: баланс, платёжный поток, СМС, интенты, обработка ошибок."""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import audit  # noqa: E402
import bank_mock  # noqa: E402
import llm  # noqa: E402
import openrouter_intent  # noqa: E402
import sms  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Каждый тест работает с копией демоданных и без сети/OpenRouter."""
    monkeypatch.setattr(audit, "AUDIT_PATH", tmp_path / "audit.jsonl")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(bank_mock, "ACCOUNT", copy.deepcopy(bank_mock.ACCOUNT))
    monkeypatch.setattr(bank_mock, "OPERATIONS", copy.deepcopy(bank_mock.OPERATIONS))
    monkeypatch.setattr(bank_mock, "PAYMENTS", copy.deepcopy(bank_mock.PAYMENTS))
    monkeypatch.setattr(bank_mock, "FAILURE", {"enabled": False})
    monkeypatch.setattr(sms, "CODES", {})


@pytest.fixture
def client():
    import main
    return TestClient(main.app, raise_server_exceptions=False)


# --- balance ---------------------------------------------------------------

def test_format_amount():
    assert bank_mock.format_amount(1248060) == "12 480,60 BYN"
    assert bank_mock.format_amount(-5) == "0,05 BYN"


def test_balance_reply_uses_demo_account():
    reply, steps, pending = llm.reply_to("Какой остаток?")
    assert "12 480,60 BYN" in reply and pending is None
    assert any("GET /api/bank" in step for step in steps)


def test_bank_state_keeps_demo_prefixes():
    state = bank_mock.get_bank_state()
    assert all(item["reference"].startswith("DEMO-") for item in state["accounts"])
    assert all(item["unp"].startswith("DEMO-UNP-") for item in state["counterparties"])


# --- compound intents ------------------------------------------------------

@pytest.mark.parametrize("message, expected", [
    ("Какой баланс и сколько ушло на аренду?", ["12 480,60", "«Аренда»"]),
    ("Покажи выписку и баланс", ["12 480,60", "Операции в демовыписке"]),
    ("Какие счета у меня есть и сколько потратил на доставку?", ["DEMO-EUR-4814", "«Доставка»"]),
    ("Какой баланс и какой курс евро?", ["12 480,60", "1 EUR"]),
    ("Хватит ли денег до конца месяца и сколько ушло на аренду?", ["Ожидаемый остаток", "«Аренда»"]),
])
def test_compound_requests_return_all_parts(message, expected):
    reply, _, _ = llm.reply_to(message)
    for fragment in expected:
        assert fragment in reply


def test_balance_not_duplicated_when_accounts_listed():
    reply, _, _ = llm.reply_to("Сколько денег на счёте в евро?")
    assert "DEMO-EUR-4814" in reply and "На расчётном счёте доступно" not in reply


# --- intent classification (mocked LLM) ------------------------------------

def test_normalize_intents_expands_legacy_and_filters():
    assert openrouter_intent.normalize_intents(["balance_and_rent", "balance", "bogus"]) == (
        "balance", "rent_expenses")
    assert openrouter_intent.normalize_intents(["unknown"]) == ()
    assert openrouter_intent.normalize_intents(None) == ()


def test_classify_intent_backward_compatible(monkeypatch):
    monkeypatch.setattr(openrouter_intent, "_complete",
                        lambda *a, **k: {"intents": ["balance", "rent_expenses"]})
    assert openrouter_intent.classify_intent("сколько деньги аренда") == "balance_and_rent"
    assert openrouter_intent.classify_intents("сколько деньги аренда") == ("balance", "rent_expenses")


def test_classify_without_key_returns_empty():
    assert openrouter_intent.classify_intents("сколько средств") == ()
    assert openrouter_intent.classify_intent("сколько средств") is None


def test_system_prompt_lists_all_intents():
    for name in openrouter_intent.INTENTS:
        if name != "balance_and_rent":
            assert name in openrouter_intent.SYSTEM_PROMPT


def test_model_compound_intents_used_in_reply(monkeypatch):
    monkeypatch.setattr(llm, "classify_intents", lambda message: ("balance", "statement"))
    reply, steps, _ = llm.reply_to("сколько средств и что по движению")
    assert "12 480,60" in reply and "Операции в демовыписке" in reply
    assert steps[0].startswith("По обезличенным признакам")


def test_model_unknown_falls_back_to_help(monkeypatch):
    monkeypatch.setattr(llm, "classify_intents", lambda message: ())
    reply, steps, pending = llm.reply_to("расскажи анекдот")
    assert reply.startswith("Могу посмотреть") and steps == [] and pending is None


# --- payment flow ----------------------------------------------------------

def test_prepare_payment_from_chat_creates_awaiting_draft():
    reply, steps, draft = llm.reply_to("Подготовь платёж Принтком на 320,50 BYN за упаковку")
    assert draft["status"] == "awaiting" and draft["amount_minor"] == 32050
    assert draft["unp"] == "DEMO-UNP-001"


def test_prepare_payment_insufficient_funds():
    reply, _, draft = llm.reply_to("Подготовь платёж Принтком на 99999 BYN за упаковку")
    assert draft is None and "недостаточно средств" in reply


def test_confirm_payment_debits_balance():
    counterparty = bank_mock.find_counterparty("Квартал")
    draft, _ = bank_mock.create_payment_draft(counterparty, 10000, "Аренда за декабрь")
    payment = bank_mock.confirm_payment(draft["id"])
    assert payment["status"] == "completed"
    assert bank_mock.ACCOUNT["balance_minor"] == 1248060 - 10000
    assert bank_mock.OPERATIONS[0]["amount_minor"] == -10000


def test_cancel_completed_payment_conflict():
    with pytest.raises(bank_mock.PaymentError) as error:
        bank_mock.cancel_payment("013")
    assert error.value.status_code == 409


def test_failure_mode_raises_500():
    bank_mock.set_failure_mode(True)
    with pytest.raises(bank_mock.BankUnavailable):
        bank_mock.get_bank_state()


# --- SMS -------------------------------------------------------------------

def test_sms_flow_success_and_wrong_code():
    code = sms.request_code("014")["code"]
    wrong = "0000" if code != "0000" else "1111"
    with pytest.raises(bank_mock.PaymentError) as error:
        sms.check_code("014", wrong)
    assert error.value.status_code == 401
    sms.check_code("014", code)


def test_sms_resend_cooldown_and_missing_code():
    with pytest.raises(bank_mock.PaymentError) as error:
        sms.check_code("014", "1234")
    assert error.value.status_code == 409
    sms.request_code("014")
    with pytest.raises(bank_mock.PaymentError) as error:
        sms.request_code("014")
    assert error.value.status_code == 429


# --- API & error handling --------------------------------------------------

def test_api_confirm_with_sms(client):
    code = client.post("/api/payments/014/sms").json()["code"]
    response = client.post("/api/payments/014/confirm", json={"code": code})
    assert response.status_code == 200 and response.json()["status"] == "completed"


def test_api_errors_are_structured(client):
    response = client.post("/api/payments/999/cancel")
    assert response.status_code == 404
    body = response.json()
    assert body["detail"] == "Платёжное поручение не найдено."
    assert body["error"] == {"code": "not_found", "status": 404}


def test_api_validation_error_has_string_detail(client):
    response = client.post("/api/chat", json={"message": ""})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], str)
    assert response.json()["errors"][0]["field"] == "message"


def test_api_unknown_recipient(client):
    response = client.post("/api/payments", json={"recipient": "Неизвестный", "amount_minor": 100, "purpose": "x"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "validation_error"


def test_api_bank_failure_mode(client):
    client.post("/api/demo/failure", json={"enabled": True})
    response = client.get("/api/bank")
    assert response.status_code == 500 and response.json()["error"]["code"] == "bank_unavailable"


def test_api_unhandled_exception(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "get_bank_state", lambda: 1 / 0)
    response = client.get("/api/bank")
    assert response.status_code == 500 and response.json()["error"]["code"] == "internal_error"


def test_api_chat_compound(client):
    response = client.post("/api/chat", json={"message": "Покажи выписку и баланс"})
    body = response.json()
    assert response.status_code == 200
    assert "12 480,60" in body["reply"] and "operations" in body["sources"]
