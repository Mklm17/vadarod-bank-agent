import os
import re
import secrets
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Annotated
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from audit import REQUEST, SESSION, recent_events, record
from bank_actions import cancel_action, confirm_action, prepare_payroll, prepare_product_action, send_action_code
from assistant_data import (
    AMOUNT_FOLLOWUP, AVAILABLE_MONTHS_QUERY, COMPARE_QUERY, DATE_HELP, DEBT_QUERY, MONTHS, OPERATION_QUESTION, PERIOD_MISSING,
    SUMMARY_QUERY, TOP_SPENDING_QUERY, ListedBankItem, OperationFilters, compare_statement_periods,
    analytics_year_prompt, analytics_year_result, available_operation_months, operation_followup,
    query_amount, read_account_data, statement_expense_breakdown, statement_period, statement_summary,
    supplier_payment_evidence, top_statement_expenses,
)
from bank_mock import (
    ACTIVE_BANK,
    BankUnavailable,
    PaymentError,
    add_monthly_obligation,
    add_counterparty,
    add_employee,
    cancel_payment,
    confirm_payment,
    counterparty_in_message,
    create_deposit,
    create_payment_draft,
    failure_mode,
    find_counterparty,
    find_bank_session,
    get_bank_state,
    get_monthly_forecast_data,
    get_pending_action,
    format_amount,
    repeat_payment,
    register_bank_session,
    order_payroll_certificate,
    cancel_pending_action,
    confirm_pending_action,
    pay_credit,
    send_pending_action_code,
    set_failure_mode,
    submit_payroll_registry,
    submit_payment,
    toggle_card,
    transfer_between_accounts,
    update_card_limit,
    update_employee,
    verify_payment,
)
from llm import (
    GENERIC_RECIPIENT, HISTORY_PATTERN, PaymentInput, banking_turn, clear_tool_call, last_tool_call,
    last_tool_calls, listed_payment_turn, payment_control_turn, payment_conversation,
    universal_agent_turn,
)
from knowledge_base import (
    answer as knowledge_answer, answer_expenses, answer_payroll_registry,
    section_of as knowledge_section, snapshot as knowledge_snapshot,
)
from openrouter_intent import MODEL_STATUS, begin_model_request
from product_actions import ProductKind, ProductOrder
from product_intents import product_intent
from reconcile import DOCUMENT, MONTH_WORD, STATUS_QUERY, reconcile_payment
from sms import check_code, consume, request_code
from voice import AUDIO_FORMATS, MAX_AUDIO_BYTES, VoiceError, transcribe_voice, voice_ready
from document_ocr import IMAGE_FORMATS, MAX_IMAGE_BYTES, DocumentError, document_ready, recognize_document


@dataclass(frozen=True)
class ChatContext:
    steps: tuple[str, ...] = ()
    lookup: str | None = None
    statement: str | None = None
    payment_choice: bool = False
    reconciliation: str | None = None
    payment_input: PaymentInput | None = None
    approval_id: str | None = None
    operation: str | None = None
    debt: str | None = None
    listed_items: tuple[ListedBankItem, ...] = ()
    operation_filters: OperationFilters | None = None
    payroll: bool = False
    payroll_period_needed: bool = False
    product_question: str | None = None
    bank_action_id: str | None = None
    history: tuple[tuple[str, str], ...] = ()
    session_state: tuple[tuple[str, object], ...] = ()
    trace: dict = field(default_factory=dict)


def _payroll_employee_selection(message: str, employees: list[dict]) -> list[str] | None:
    normalized = message.casefold().replace("ё", "е")
    if re.search(r"\b(?:всем|все|всех|весь\s+список|весь\s+реестр)\b", normalized):
        return [row["id"] for row in employees if row.get("included", True)]
    numbers = re.fullmatch(r"\s*(?:сотрудник(?:и)?\s*)?(\d+(?:\s*[,и]\s*\d+)*)\s*[.!]?\s*", normalized)
    if numbers:
        selected = {int(value) for value in re.findall(r"\d+", numbers[1])}
        if selected and selected.issubset({row["number"] for row in employees}):
            return [row["id"] for row in employees if row["number"] in selected]
        return None
    selected = []
    for row in employees:
        name = row["name"].casefold().replace("ё", "е")
        tokens = [token for token in re.findall(r"[а-яё-]+", name) if len(token) > 3]
        if any(token in normalized for token in tokens):
            selected.append(row["id"])
    return selected or None


def _payroll_employee_options(employees: list[dict]) -> str:
    return "\n".join(
        f"{row['number']}. {row['name']} — {format_amount(row['amount_minor'])}"
        for row in employees if row.get("included", True)
    )


load_dotenv(Path(__file__).with_name(".env"), override=False)
app = FastAPI(title="VADAROD Bank Agent")
CHAT_CONTEXT: OrderedDict[tuple[str, UUID], ChatContext] = OrderedDict()
CHAT_LOCK = Lock()


def _clear_chat_action(action_id: str) -> None:
    with CHAT_LOCK:
        for key, context in tuple(CHAT_CONTEXT.items()):
            if context.bank_action_id != action_id:
                continue
            session_state = dict(context.session_state)
            session_state.pop("pending_action", None)
            CHAT_CONTEXT[key] = replace(
                context,
                bank_action_id=None,
                session_state=tuple(session_state.items()),
            )


SESSION_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")
PUBLIC_DEMO = os.environ.get("VADAROD_PUBLIC") == "1"
PUBLIC_SESSION_COOKIE = "__Host-vadarod-session"
MONTH_FOLLOWUP = re.compile(r"^(?:" + "|".join(MONTHS) + ")")


@app.middleware("http")
async def audit_context(request: Request, call_next):
    path = request.url.path
    origin = request.headers.get("origin")
    if PUBLIC_DEMO and path.startswith("/api/") and request.method == "POST" and (
        request.headers.get("sec-fetch-site") == "cross-site"
        or origin is not None and origin != f"https://{request.headers.get('host')}"
    ):
        return JSONResponse(status_code=403, content={"detail": "Откройте банковский кабинет в исходной вкладке."},
                            headers={"Cache-Control": "no-store"})
    raw = request.headers.get("x-demo-session", "")
    session = raw if SESSION_PATTERN.fullmatch(raw) else "anonymous"
    issued_session = False
    active_bank = None
    if PUBLIC_DEMO:
        if path.startswith("/api/") or path in ("/", "/index.html"):
            session = request.cookies.get(PUBLIC_SESSION_COOKIE, "")
            active_bank = find_bank_session(session)
            if active_bank is None and path.startswith("/api/"):
                return JSONResponse(
                    status_code=401, content={"detail": "Сессия истекла. Обновите страницу."},
                    headers={"Cache-Control": "no-store"},
                )
            if active_bank is None:
                session = secrets.token_urlsafe(32)
                active_bank = register_bank_session(session)
                issued_session = True
        else:
            session = "anonymous"
    elif path.startswith("/api/"):
        active_bank = register_bank_session(session)
    expected_revision = request.headers.get("x-demo-bank-revision")
    if (expected_revision and active_bank and request.method == "POST"
            and path.startswith("/api/payments/") and expected_revision != active_bank.revision):
        return JSONResponse(
            status_code=412, content={"detail": "Данные обновились. Откройте актуальное поручение в «Расчётах»."},
            headers={"Cache-Control": "no-store"},
        )
    bank_token = ACTIVE_BANK.set(active_bank)
    session_token = SESSION.set(session)
    request_token = REQUEST.set(uuid.uuid4().hex[:12])
    try:
        started = perf_counter()
        response = await call_next(request)
        if path.startswith("/api/actions/"):
            record("action.api", http_status=response.status_code,
                   processing_duration_ms=round((perf_counter() - started) * 1000))
        response.headers.setdefault("Cache-Control", "no-store" if path.startswith("/api/") or issued_session else "no-cache")
        if issued_session:
            response.set_cookie(PUBLIC_SESSION_COOKIE, session, httponly=True, secure=True, samesite="strict", path="/")
        return response
    finally:
        ACTIVE_BANK.reset(bank_token)
        SESSION.reset(session_token)
        REQUEST.reset(request_token)


@app.exception_handler(PaymentError)
async def payment_error_handler(request: Request, error: PaymentError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


class ChatRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    conversation_id: UUID | None = None


class ChatResponse(BaseModel):
    reply: str
    steps: list[str]
    trace: dict = Field(default_factory=dict)
    pending_payment: dict | None = None
    pending_action: dict | None = None
    forecast: dict | None = None
    cancelled_action_id: str | None = None
    bank_state: dict
    expense_breakdown: dict | None = None
    expense_breakdown_error: str | None = None
    sources: list[str] = Field(default_factory=list)
    openrouter_status: str


class ManualRecipient(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    unp: Annotated[str, StringConstraints(pattern=r"^DEMO-UNP-[0-9]{3,9}$")]
    reference: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    bic: Annotated[str, StringConstraints(pattern=r"^DEMO-[A-Z0-9]{3,12}$")]


class PaymentRequest(BaseModel):
    recipient: str | ManualRecipient
    amount_minor: Annotated[int, Field(ge=-99999999999, le=99999999999)]
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
    awaiting: bool = False
    minimum_remaining: Annotated[int, Field(strict=True, ge=0, le=99999999999)] = 0


class ForecastObligationRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    amount_minor: Annotated[int, Field(strict=True, ge=1, le=99999999999)]
    due_day: Annotated[int, Field(strict=True, ge=1, le=31)]


class ConfirmRequest(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")]


class ActionConfirmRequest(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")] | None = None


class FailureRequest(BaseModel):
    enabled: bool


class PayrollRequest(BaseModel):
    period: Annotated[str, StringConstraints(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")]


class ProductRequest(BaseModel):
    type: ProductKind
    target: Annotated[str, StringConstraints(max_length=32)]
    amount_minor: Annotated[int, Field(strict=True, ge=0, le=99999999999)] = 0
    direction: Annotated[str, StringConstraints(max_length=12)] = ""


class TransferRequest(BaseModel):
    from_reference: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    to_reference: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    amount_minor: Annotated[int, Field(strict=True, gt=0, le=99999999999)]


class EmployeeCreateRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    position: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    department: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    hire_date: Annotated[str, StringConstraints(pattern=r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}$")]
    payout_account: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    pay_type: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    base_minor: Annotated[int, Field(strict=True, ge=0, le=99999999999)]
    bonus_minor: Annotated[int, Field(strict=True, ge=0, le=99999999999)]
    deduction_minor: Annotated[int, Field(strict=True, ge=0, le=99999999999)]
    note: Annotated[str, StringConstraints(max_length=140)] = ""
    included: bool = True


class EmployeePatchRequest(BaseModel):
    base_minor: Annotated[int | None, Field(strict=True, ge=0, le=99999999999)] = None
    bonus_minor: Annotated[int | None, Field(strict=True, ge=0, le=99999999999)] = None
    deduction_minor: Annotated[int | None, Field(strict=True, ge=0, le=99999999999)] = None
    pay_type: Annotated[str | None, StringConstraints(min_length=1, max_length=80)] = None
    note: Annotated[str | None, StringConstraints(max_length=140)] = None
    included: bool | None = None


class CertificateRequest(BaseModel):
    kind: Annotated[str, StringConstraints(pattern=r"^(?:tax|fund)$")]


class CounterpartyCreateRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    unp: Annotated[str, StringConstraints(pattern=r"^DEMO-UNP-[0-9]{3,9}$")]
    reference: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    bic: Annotated[str, StringConstraints(pattern=r"^DEMO-[A-Z0-9]{3,12}$")]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    contact: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""


class CardLimitRequest(BaseModel):
    limit_minor: Annotated[int, Field(strict=True, ge=0, le=99999999999)]


class CreditPaymentRequest(BaseModel):
    amount_minor: Annotated[int, Field(strict=True, gt=0, le=99999999999)]


class DepositRequest(BaseModel):
    offer_id: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    amount_minor: Annotated[int, Field(strict=True, gt=0, le=99999999999)]


def payment_recipient(recipient: str | ManualRecipient) -> dict:
    if isinstance(recipient, ManualRecipient):
        return {**recipient.model_dump(), "category": "Другие списания"}
    counterparty = find_counterparty(recipient)
    if counterparty is None:
        raise HTTPException(422, "Выберите получателя из справочника.")
    return counterparty


@app.get("/api/bank")
def bank() -> dict:
    return get_bank_state()


@app.get("/api/knowledge")
def knowledge() -> dict:
    return knowledge_snapshot()


@app.get("/api/audit")
def audit_log(limit: Annotated[int, Field(ge=1, le=100)] = 30) -> dict:
    return {"entries": recent_events(limit)}


@app.get("/api/demo/failure")
def failure_state() -> dict:
    return {"enabled": failure_mode()}


@app.post("/api/demo/failure")
def failure_toggle(request: FailureRequest) -> dict:
    return {"enabled": set_failure_mode(request.enabled)}


@app.post("/api/transfers")
def transfer(request: TransferRequest) -> dict:
    return transfer_between_accounts(request.from_reference, request.to_reference, request.amount_minor)


@app.post("/api/payroll/employees", status_code=201)
def create_payroll_employee(request: EmployeeCreateRequest) -> dict:
    fields = request.model_dump()
    try:
        date.fromisoformat(fields["hire_date"])
    except ValueError as error:
        raise HTTPException(422, "Укажите корректную дату приёма.") from error
    if fields["base_minor"] + fields["bonus_minor"] - fields["deduction_minor"] <= 0:
        raise HTTPException(422, "Итоговая сумма к выплате должна быть положительной.")
    return add_employee(fields)


@app.patch("/api/payroll/employees/{employee_id}")
def patch_payroll_employee(employee_id: str, request: EmployeePatchRequest) -> dict:
    fields = request.model_dump(exclude_unset=True)
    if not fields:
        raise HTTPException(422, "Укажите поля для изменения сотрудника.")
    if any(value is None for value in fields.values()):
        raise HTTPException(422, "Поля сотрудника не могут быть пустыми.")
    current = next((item for item in get_bank_state()["payroll"]["employees"]
                    if item["id"] == employee_id), None)
    if current is None:
        raise PaymentError(404, "Сотрудник не найден.")
    total = current["base_minor"] + current["bonus_minor"] - current["deduction_minor"]
    total += fields.get("base_minor", current["base_minor"]) - current["base_minor"]
    total += fields.get("bonus_minor", current["bonus_minor"]) - current["bonus_minor"]
    total -= fields.get("deduction_minor", current["deduction_minor"]) - current["deduction_minor"]
    if total < 0:
        raise HTTPException(422, "Удержания не могут превышать оклад и премию.")
    return update_employee(employee_id, fields)


@app.post("/api/payroll/registry/submit")
def submit_registry() -> dict:
    return submit_payroll_registry()


@app.post("/api/payroll/certificates", status_code=201)
def create_certificate(request: CertificateRequest) -> dict:
    return order_payroll_certificate(request.kind)


@app.post("/api/counterparties", status_code=201)
def create_counterparty(request: CounterpartyCreateRequest) -> dict:
    return add_counterparty(request.model_dump())


@app.post("/api/cards/{card_id}/toggle")
def card_toggle(card_id: str) -> dict:
    return toggle_card(card_id)


@app.patch("/api/cards/{card_id}/limit")
def card_limit(card_id: str, request: CardLimitRequest) -> dict:
    return update_card_limit(card_id, request.limit_minor)


@app.post("/api/credits/{credit_id}/pay")
def credit_payment(credit_id: str, request: CreditPaymentRequest | None = None) -> dict:
    return pay_credit(credit_id, request.amount_minor if request else None)


@app.post("/api/deposits", status_code=201)
def open_deposit(request: DepositRequest) -> dict:
    return create_deposit(request.offer_id, request.amount_minor)


@app.post("/api/payments/check")
def check_payment(request: PaymentRequest) -> dict:
    payment_recipient(request.recipient)
    verify_payment(request.amount_minor, request.purpose, request.minimum_remaining)
    return {"ok": True}


@app.post("/api/payments", status_code=201)
def create_payment(request: PaymentRequest) -> dict:
    recipient = payment_recipient(request.recipient)
    payment, _ = create_payment_draft(
        recipient, request.amount_minor, request.purpose, awaiting=request.awaiting,
        minimum_remaining=request.minimum_remaining,
    )
    return payment


@app.post("/api/payments/{payment_id}/submit")
def submit(payment_id: str) -> dict:
    return submit_payment(payment_id)


@app.post("/api/payments/{payment_id}/repeat")
def repeat(payment_id: str) -> dict:
    return repeat_payment(payment_id)


@app.post("/api/payments/{payment_id}/sms")
def send_code(payment_id: str) -> dict:
    payment = next((item for item in get_bank_state()["payments"] if item["id"] == payment_id), None)
    if payment is None:
        raise HTTPException(404, "Поручение не найдено.")
    if payment["status"] != "awaiting":
        raise HTTPException(409, "Код можно запросить только для поручения на подписи.")
    return request_code(payment_id)


@app.post("/api/payments/{payment_id}/confirm")
def confirm(payment_id: str, request: ConfirmRequest) -> dict:
    check_code(payment_id, request.code)
    payment = confirm_payment(payment_id)
    consume(payment_id)
    return payment


@app.post("/api/payments/{payment_id}/cancel")
def cancel(payment_id: str) -> dict:
    return cancel_payment(payment_id)


@app.post("/api/actions/payroll", status_code=201)
def preview_payroll(request: PayrollRequest) -> dict:
    return prepare_payroll(request.period)


@app.post("/api/forecast/obligations", status_code=201)
def create_forecast_obligation(request: ForecastObligationRequest) -> dict:
    obligation = add_monthly_obligation(request.name, request.amount_minor, request.due_day)
    return {
        "obligation": obligation,
        "forecast": get_monthly_forecast_data(),
        "bank_state": get_bank_state(),
    }


@app.post("/api/actions/product", status_code=201)
def preview_product(request: ProductRequest) -> dict:
    return prepare_product_action(ProductOrder(**request.model_dump()))


@app.post("/api/actions/{action_id}/sms")
def action_sms(action_id: str) -> dict:
    if get_pending_action(action_id) is not None:
        return send_pending_action_code(action_id)
    return send_action_code(action_id)


@app.post("/api/actions/{action_id}/confirm")
def action_confirm(action_id: str, request: ActionConfirmRequest | None = None) -> dict:
    code = request.code if request else None
    if get_pending_action(action_id) is not None:
        result = confirm_pending_action(action_id, code)
        _clear_chat_action(action_id)
        return {**result, "bank_state": get_bank_state()}
    if code is None:
        raise HTTPException(422, "Для этого действия нужен код из СМС.")
    return confirm_action(action_id, code)


@app.post("/api/actions/{action_id}/cancel")
def action_cancel(action_id: str) -> dict:
    if get_pending_action(action_id) is not None:
        result = cancel_pending_action(action_id)
        _clear_chat_action(action_id)
        return result
    return cancel_action(action_id)


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    begin_model_request()
    clear_tool_call()
    message = request.message
    conversation = (SESSION.get(), request.conversation_id) if request.conversation_id else None
    with CHAT_LOCK:
        context = CHAT_CONTEXT.get(conversation, ChatContext())
    recent_messages = [
        {"role": role, "content": content} for role, content in context.history
    ]
    session_params = dict(context.session_state)
    payroll_dialog = session_params.get("payroll_dialog")
    analytics_year_flow = session_params.get("analytics_year_flow")
    payroll_command = bool(
        re.search(r"\b(?:зарплат\w*|оплат\w*\s+труда)\b", message.casefold())
        and re.search(r"\b(?:выплат\w*|перечисл\w*|отправ\w*|подготов\w*)\b", message.casefold())
    )
    live_pending_action = get_pending_action(context.bank_action_id) if context.bank_action_id else None
    if live_pending_action:
        session_params["pending_action"] = live_pending_action
    else:
        session_params.pop("pending_action", None)
    direct_analytics_reply = None
    numeric_choice = bool(re.fullmatch(r"\s*\d{1,4}\s*[.!]?\s*", message))
    if analytics_year_flow and numeric_choice:
        direct_analytics_reply = analytics_year_result(analytics_year_flow, message)
        analytics_year_flow = direct_analytics_reply[2]
        agent_result = (direct_analytics_reply[0], direct_analytics_reply[1], None)
    else:
        if analytics_year_flow:
            analytics_year_flow = None
            session_params.pop("analytics_year_flow", None)
        new_flow, prompt_result = analytics_year_prompt(message)
        if new_flow is not None or prompt_result is not None:
            analytics_year_flow = new_flow
            direct_analytics_reply = prompt_result
            agent_result = (prompt_result[0], prompt_result[1], None)
        else:
            expense_reply = answer_expenses(message)
            agent_result = (*expense_reply, None) if expense_reply else None
    resolved = message
    tool_call = None
    explanation = bool(re.match(r"^(?:а\s+)?(?:почему\b|откуда\b|как (?:ты|это|получ)|объясни)", message.casefold()))
    action_reply = bool(
        (context.bank_action_id or context.approval_id or payroll_dialog)
        and re.fullmatch(
            r"(?:да|нет|(?:да,?\s+)?(?:подтверждаю|подтверди(?: плат[её]ж)?|согласен|согласна)|"
            r"нет,?\s+не надо|не подтверждаю|не отправляй|отмени действие)[.?!]?",
            message.casefold(),
        )
    )
    if not explanation and not action_reply and not payroll_dialog and not payroll_command and agent_result is None:
        agent_result = universal_agent_turn(message, recent_messages, session_params)
    if agent_result is not None:
        tool_call = last_tool_call()
    history = None
    reconciliation = False
    pending_action = None
    action_source = None
    cancelled_action_id = None
    if explanation:
        steps = list(context.steps)
        reply = "\n".join(f"• {step}" for step in steps) if steps else (
            "В этом чате пока нет ответа с расчётом. Задайте вопрос о счёте, выписке или платеже."
        )
        pending = None
        if conversation:
            with CHAT_LOCK:
                CHAT_CONTEXT[conversation] = replace(
                    context,
                    history=(*context.history, ("user", message), ("assistant", reply))[-10:],
                )
    else:
        resolved = message
        history = HISTORY_PATTERN.fullmatch(message)
        lookup = None
        statement = None
        payment_choice = False
        payment_input = None
        approval_id = None
        bank_action_id = None
        operation = None
        debt = None
        listed_items: list[ListedBankItem] = []
        operation_state: list[OperationFilters] = []
        query = message.casefold()
        followup_query = re.sub(r"^(?:а\s+)?(?:теперь|давай)\s+", "", query)
        date_help = bool(DATE_HELP.search(query))
        asks_months = bool(AVAILABLE_MONTHS_QUERY.search(query))
        date_followup = bool(
            MONTH_FOLLOWUP.match(followup_query)
            or re.match(r"^(?:(?:а )?(?:за|с|в)\s+)?(?:20\d{2}-\d{2}-\d{2}|(?:прошлый|этот|текущий)\s+месяц)", followup_query)
            or re.match(r"^(?:а )?(?:за|в)\s+(?:" + "|".join(MONTHS) + r")[а-яё]*\b", followup_query)
        )
        filters = None
        filters_error = None
        if context.operation_filters:
            try:
                filters = operation_followup(query, context.operation_filters)
            except ValueError as error:
                filters_error = str(error)
        payroll_details = bool(context.payroll and re.fullmatch(r"(?:открой\s+)?(?:зарплатный\s+)?реестр[?.!]?", query))
        payroll_to_payment = bool(context.payroll and re.fullmatch(r"(?:оформи\s+)?обычн\w*\s+(?:поручение|плат[её]ж)[?.!]?", query))
        payroll_dialog = session_params.get("payroll_dialog")
        payroll = bool(re.search(r"\bзарплат\w*|\bоплат\w*\s+труда\b", query)) or payroll_details or bool(payroll_dialog)
        payroll_command = bool(
            payroll and re.search(r"\b(?:выплат\w*|перечисл\w*|отправ\w*|подготов\w*)\b", query)
        )
        payroll_batch = (payroll or context.payroll) and bool(re.search(
            r"\b(?:(?:всем|всех)\s+(?:сотрудник\w*|работник\w*)|весь\s+(?:штат|реестр)\b)", query,
        ))
        payroll_request = (
            payroll_batch and bool(re.search(r"\b(?:выплат\w*|перечисл\w*|переведи\w*|отправ\w*|подготов\w*)\b", query))
            or context.payroll_period_needed and date_followup
            or payroll_command
            or bool(payroll_dialog)
        )
        payroll_period_needed = False
        payroll_batch = payroll_batch or payroll_request
        payroll = payroll or payroll_batch
        product_question = None
        product_query = query
        if context.product_question and (
            AMOUNT_FOLLOWUP.fullmatch(query) or re.fullmatch(r"(?:cr-20\d{2}-\d{3}|\d{4}|накопительный|стабильный|eur|rub|евро)[.!?]?", query)
        ):
            product_query = f"{context.product_question} {query}"
        product = product_intent(product_query)
        debt_query = (query if DEBT_QUERY.search(query) else
                      context.debt if date_help or date_followup else None)
        compare = bool(COMPARE_QUERY.search(query) or context.statement == "сравнение" and date_followup)
        top = bool(TOP_SPENDING_QUERY.search(query) or
                   context.statement in ("крупнейшие по получателям", "крупнейшие по категориям") and date_followup)
        approval_requested = (context.approval_id or context.bank_action_id) and re.fullmatch(
            r"(?:да|(?:да,?\s+)?(?:подтверждаю|подтверди(?: плат[её]ж)?|согласен|согласна))[.?!]?",
            message.casefold(),
        )
        declined = (context.approval_id or context.bank_action_id) and re.fullmatch(
            r"(?:нет(?:,?\s+не надо)?|не подтверждаю|не отправляй|отмени действие)[.?!]?", query
        )
        aggregate_paid = re.search(r"\bсколько\s+(?:(?:всего|уже|было)\s+)*оплачено\b", query)
        reconciliation_query = message if not aggregate_paid and STATUS_QUERY.search(message) else None
        clarification = ""
        if not reconciliation_query and not aggregate_paid and context.reconciliation and (
            date_help
            or DOCUMENT.search(message)
            or query_amount(message.casefold()) is not None
            or re.fullmatch(r"(?:это\s+)?(?:ооо\s+)?[\w«»\"-]+[.?!]?", message, re.IGNORECASE)
            and counterparty_in_message(message)
            or re.match(r"^(?:за|с|в)\s|^20\d{2}-", message.casefold())
            or MONTH_WORD.fullmatch(message.casefold().rstrip(".?!"))
        ):
            reconciliation_query, clarification = context.reconciliation, "" if date_help else message
        broad_expense_question = bool(re.search(
            r"\b(?:расход\w*|трат\w*|потрат\w*|списан\w*|ушл\w*)", query
        ))
        summary = (
            SUMMARY_QUERY.search(message.casefold())
            and not counterparty_in_message(message)
            and not broad_expense_question
        ) or (
            context.statement in ("сводка", "уточнение расходов")
            and date_followup
            and session_params.get("last_intent") != "transactions"
        )
        list_turn = listed_payment_turn(message, context.listed_items)
        controlled_payment = payment_control_turn(message, context.payment_input) if not (payroll or product) else None
        payment_turn = (controlled_payment if controlled_payment is not None else
                        None if asks_months or summary or compare or top or debt_query or date_help or list_turn is not None
                        or payroll or payroll_to_payment or product or filters or filters_error
                        else payment_conversation(message, context.payment_input))
        guided_reply = None
        if declined and context.bank_action_id:
            try:
                cancelled = (
                    cancel_pending_action(context.bank_action_id)
                    if live_pending_action else cancel_action(context.bank_action_id)
                )
                cancelled_action_id = cancelled["id"]
                guided_reply = ("Предпросмотр отменён. Изменений нет.", [])
            except PaymentError as error:
                guided_reply = (str(error), [])
            reconciliation_query = None
        elif approval_requested and context.bank_action_id:
            bank_action_id = context.bank_action_id
            guided_reply = ("Получите код из СМС и подтвердите действие в его карточке.", [])
            reconciliation_query = None
        elif agent_result is not None:
            reply, steps, pending_action = agent_result
            guided_reply = (reply, steps)
            action_source = {
                "payment": "payments", "transfer": "overview",
                "payroll": "payroll", "payroll_change": "payroll",
                "card_action": "products", "credit_or_deposit": "products",
                "directory_or_certificate": "services",
            }.get(pending_action["type"]) if pending_action else None
            reconciliation_query = None
        elif declined:
            consume(context.approval_id)
            record("chat.payment_declined", payment_id=context.approval_id)
            guided_reply = ("Платёж не отправлен. Поручение можно закрыть или отменить в разделе «Расчёты».",
                            ["Пользователь отказался от отправки. Списания по этому запросу не было."])
            reconciliation_query = None
        elif approval_requested:
            pending = next((item for item in get_bank_state()["payments"]
                            if item["id"] == context.approval_id and item["status"] == "awaiting"), None)
            reply = ("Нажмите «Подтвердить по СМС» на карточке и введите код."
                     if pending else "Это поручение уже не ожидает подтверждения. Проверьте его статус в «Расчётах».")
            steps = []
            reconciliation_query = None
        elif list_turn is not None:
            reply, steps, pending = list_turn
            reconciliation_query = None
        elif product:
            reconciliation_query = None
            if re.search(r"\bесли\b|\b(?:но\s+)?оставь\b", product_query):
                guided_reply = ("Сформулируйте условие отдельно. Минимальный остаток для расчётного счёта можно настроить "
                                "в разделе «Деньги и события», затем повторить запрос на операцию.", [])
            elif product.order is None:
                product_question = product_query[-600:]
                guided_reply = (product.question, [])
            else:
                action_source = {
                    "exchange": "services", "transfer": "overview", "minimum_balance": "overview",
                }.get(product.order.type, "products")
                try:
                    pending_action = prepare_product_action(product.order)
                    guided_reply = ("Предпросмотр готов. Проверьте условия и подтвердите действие в карточке.",
                                    ["Проверены параметры и рассчитаны последствия. Изменений пока нет."])
                except PaymentError as error:
                    guided_reply = (str(error), [])
        elif payroll_to_payment:
            payment_turn = ("Кому подготовить обычное поручение? Укажите контрагента из справочника или его УНП.",
                            ["Обычное поручение оформляется отдельно от зарплатного реестра."], None, PaymentInput())
            reply, steps, pending, payment_input = payment_turn
            reconciliation_query = None
        elif payroll_batch or payroll_details or payroll_dialog:
            text, payroll_steps = answer_payroll_registry(get_bank_state(), query)
            if payroll_request and re.search(r"\bесли\b|\b(?:но\s+)?оставь\b", query):
                text = ("Автоматическая проверка учитывает только обязательства из календаря платежей. "
                        "Установите нужный минимальный остаток в разделе «Деньги и события», "
                        "затем запросите зарплату за нужный месяц.")
            elif payroll_request:
                try:
                    employees = get_bank_state()["payroll"]["employees"]
                    dialog = payroll_dialog or {}
                    if dialog.get("stage") == "confirm_preview":
                        if re.fullmatch(r"(?:да|подготовь|подготовить|готовь)[.!?]?", query):
                            pending_action = prepare_payroll(
                                dialog["period"], employee_ids=dialog["employee_ids"],
                            )
                            payroll_dialog = None
                            text = "Подготовил предпросмотр. Проверьте выбранных сотрудников, суммы и остаток; выплата произойдёт только после СМС-подтверждения."
                            payroll_steps.append("Проверены период, выбранные сотрудники, реквизиты, итоговая сумма, остаток и известные обязательства.")
                        elif re.fullmatch(r"(?:нет|не надо|отмена|отмени)[.!?]?", query):
                            payroll_dialog = None
                            text = "Хорошо, предпросмотр зарплаты не создавал."
                        else:
                            payroll_dialog = dialog
                            text = "Подготовить предпросмотр зарплаты? Ответьте «да» или «нет»."
                    else:
                        try:
                            selected_period = statement_period(query)
                        except ValueError:
                            selected_period = None
                        period_key = (
                            selected_period[0].strftime("%Y-%m")
                            if selected_period and selected_period[0].day == 1
                            and selected_period[0].strftime("%Y-%m") == selected_period[1].strftime("%Y-%m")
                            else dialog.get("period")
                        )
                        employee_ids = _payroll_employee_selection(query, employees) or dialog.get("employee_ids")
                        if not period_key:
                            payroll_dialog = {"stage": "collect", "employee_ids": employee_ids}
                            text = "За какой месяц подготовить зарплату и каким сотрудникам? Можно ответить, например: «за ноябрь 2026, всем»."
                            payroll_period_needed = True
                        elif not employee_ids:
                            payroll_dialog = {"stage": "collect", "period": period_key}
                            text = (
                                f"За {period_key} выберите сотрудников по номерам или фамилиям, либо ответьте «всем»:\n"
                                + _payroll_employee_options(employees)
                            )
                            payroll_period_needed = True
                        else:
                            selected_rows = [row for row in employees if row["id"] in employee_ids]
                            total_minor = sum(row["amount_minor"] for row in selected_rows)
                            payroll_dialog = {
                                "stage": "confirm_preview", "period": period_key,
                                "employee_ids": [row["id"] for row in selected_rows],
                            }
                            text = (
                                f"Реестр за {period_key}: сотрудников — {len(selected_rows)}, "
                                f"итого — {format_amount(total_minor)}.\n"
                                "Подготовить предпросмотр? Само списание потребует отдельного подтверждения по СМС."
                            )
                            payroll_steps.append("Сумма рассчитана по выбранным строкам зарплатного реестра; выплата пока не создана.")
                except (PaymentError, ValueError) as error:
                    text = str(error)
                    payroll_period_needed = True
            else:
                text += " Список сотрудников и суммы можно проверить в разделе «Зарплата»."
            guided_reply = (text, payroll_steps)
            reconciliation_query = None
        elif payroll:
            guided_reply = (
                "Понял, речь о зарплате. В кабинете доступен зарплатный реестр. "
                "Открыть реестр или подготовить обычное поручение известному получателю?",
                ["Запрос относится к зарплатному реестру."],
            )
            reconciliation_query = None
        elif payment_turn is not None:
            reply, steps, pending, payment_input = payment_turn
            reconciliation_query = None
        elif asks_months:
            guided_reply = available_operation_months(query)
            statement = "сводка" if guided_reply[0].endswith("Хотите сводку за один из них?") else None
            reconciliation_query = None
        elif debt_query:
            clarification = query if debt_query != query and not date_help else ""
            guided_reply = supplier_payment_evidence(debt_query, clarification, suggest_dates=date_help)
            debt = debt_query
            reconciliation_query = None
        elif compare:
            guided_reply = compare_statement_periods(query)
            statement = "сравнение" if not guided_reply[1] else None
            reconciliation_query = None
        elif top:
            by_recipient = bool(re.search(r"кому|контрагент|поставщик", query)
                                or date_followup and context.statement == "крупнейшие по получателям")
            guided_reply = top_statement_expenses(("кому " if by_recipient else "") + query)
            statement = "крупнейшие по получателям" if by_recipient else "крупнейшие по категориям"
            reconciliation_query = None
        elif reconciliation_query:
            reconciliation = True
            reply, steps, needs_clarification = reconcile_payment(reconciliation_query, clarification)
            pending = None
            if not needs_clarification:
                reconciliation_query = None
        elif summary:
            reply, steps = statement_summary(followup_query)
            if reply.startswith("За какой период собрать сводку?"):
                totals = knowledge_answer(message.casefold())
                if totals:
                    reply, steps = totals
            pending = None
            statement = "сводка"
        elif filters_error:
            guided_reply = (filters_error, ["Проверены границы периода в запросе."])
            operation_state.append(context.operation_filters)
        elif filters:
            guided_reply = read_account_data("", "operations", operation_filters=filters,
                                             operation_state=operation_state, listed_items=listed_items)
        elif context.operation and date_help:
            guided_reply = read_account_data(context.operation, suggest_dates=True)
            operation = context.operation
        elif context.operation and (
            (query_amount(context.operation.casefold()) is None and AMOUNT_FOLLOWUP.fullmatch(message.casefold()))
            or re.match(r"^(?:(?:а )?(?:за|с|от)\s|20\d{2}-)", message.casefold())
        ):
            suffix = message
            if AMOUNT_FOLLOWUP.fullmatch(message.casefold()) and not re.match(r"^на\s", message.casefold()):
                suffix = "на сумму " + message
            resolved = f"{context.operation} {suffix}"
            if not OPERATION_QUESTION.search(context.operation.casefold()):
                resolved = "Покажи операцию в выписке: " + resolved
        elif history and (not history[2] or GENERIC_RECIPIENT.fullmatch(history[2].strip())):
            lookup = history[1]
        elif context.lookup and re.fullmatch(r"(?:это\s+)?(?:ооо\s+)?[\w«»\"-]+[.?!]?", message, re.IGNORECASE):
            recipient = counterparty_in_message(message)
            resolved = f"{context.lookup} последний платёж {recipient}" if recipient else message
            lookup = None if recipient else context.lookup
        elif context.statement and (MONTH_FOLLOWUP.match(message.casefold()) or re.match(r"^(?:за|с|в)\s|^20\d{2}-", message.casefold())):
            try:
                has_period = statement_period(message.casefold()) is not None
            except ValueError:
                has_period = True  # Повторный разбор покажет, что исправить в дате.
            resolved = f"{context.statement} {message}"
            if MONTH_FOLLOWUP.match(message.casefold()):
                resolved = f"{context.statement} за {message}"
            if not has_period:
                resolved = f"{context.statement} за период"
        elif context.payment_choice and re.fullmatch(r"статус\w*|поручени\w*|документ\w*|выписк\w*|операци\w*|провед[её]нн\w*", message.casefold().rstrip(".?!")):
            resolved = "Статусы платёжных поручений" if re.search(r"статус|поруч|документ", message.casefold()) else "Последние операции в выписке"
        else:
            currency = re.fullmatch(r"(?:а\s+)?в\s+(евро|долларах|рублях|eur|usd|rub|byn)[?.!]*", message.casefold())
            if currency and context.steps:
                previous = " ".join(context.steps).casefold()
                subject = "Курс" if "курс" in previous else "Выписка" if "операции" in previous else "Остаток"
                code = "RUB" if currency[1] == "рублях" else currency[1]
                resolved = f"{subject} в {code}"
        if guided_reply is not None:
            reply, steps = guided_reply
            pending = None
            payment_input = context.payment_input
        elif not (approval_requested or list_turn is not None or payment_turn is not None or reconciliation or summary):
            if lookup and not history:
                reply, steps, pending = "Не нашёл такого контрагента. Попробуйте точное название или УНП.", [], None
            else:
                context_tool = (
                    "summary" if context.statement == "сводка" else
                    "operation_lookup" if context.operation else
                    "statement" if context.operation_filters else
                    "find_payment" if context.lookup else None
                )
                reply, steps, pending, new_payment_input = banking_turn(
                    resolved, context_tool, listed_items, operation_state=operation_state,
                    history=recent_messages, session_state=session_params,
                )
                tool_call = last_tool_call()
                payment_input = new_payment_input or context.payment_input
        elif payment_turn is None:
            payment_input = context.payment_input
        if PERIOD_MISSING.search(resolved.casefold()) and "За какой период" in reply:
            statement = PERIOD_MISSING.sub("", resolved.casefold()).strip()
        elif context.statement and resolved.startswith(context.statement) and not steps:
            statement = context.statement
        if reply.startswith(("За какой период собрать сводку?", "Сводка с ")) and (
            session_params.get("last_intent") != "transactions"
        ):
            statement = "сводка"
        elif reply.startswith("Какие два периода сравнить?"):
            statement = "сравнение"
        elif reply.startswith(("За какой период посмотреть крупнейшие расходы?", "Крупнейшие расходы с ")):
            statement = (statement if statement and statement.startswith("крупнейшие") else
                         "крупнейшие по получателям" if re.search(r"кому|контрагент|поставщик", query) else
                         "крупнейшие по категориям")
        if reply.startswith(("На какую сумму была операция?", "Есть несколько совпадений по сумме.")):
            operation = resolved
        elif reply.startswith("Ищем конкретное списание или считаем расходы за период?"):
            operation = "Покажи списание в выписке"
            statement = "уточнение расходов"
        payment_choice = reply.startswith("Что посмотреть: проведённые операции")
        if pending and pending["status"] == "awaiting":
            approval_id = pending["id"]
        if pending_action:
            bank_action_id = pending_action["id"]
        if conversation:
            next_state = session_params.copy()
            if payroll_dialog:
                next_state["payroll_dialog"] = payroll_dialog
            else:
                next_state.pop("payroll_dialog", None)
            if analytics_year_flow:
                next_state["analytics_year_flow"] = analytics_year_flow
            else:
                next_state.pop("analytics_year_flow", None)
            if pending_action:
                next_state["pending_action"] = pending_action
            elif cancelled_action_id:
                next_state.pop("pending_action", None)
            normalized_query = query.replace("ё", "е")
            transaction_question = bool(
                re.search(r"выписк|операци|транзакц|расход|трат|списан|поступлен|оборот|движен", normalized_query)
                or context.operation_filters
            )
            if transaction_question:
                next_state["last_intent"] = "transactions"
                try:
                    selected_period = statement_period(message)
                except ValueError:
                    selected_period = None
                if selected_period:
                    next_state["last_period"] = " ".join(day.isoformat() for day in selected_period)
                elif operation_state and operation_state[-1].period:
                    next_state["last_period"] = " ".join(
                        day.isoformat() for day in operation_state[-1].period
                    )
                if operation_state:
                    active_filters = operation_state[-1]
                    if active_filters.categories:
                        next_state["last_category"] = next(iter(active_filters.categories))
                    if active_filters.counterparty:
                        next_state["last_counterparty"] = active_filters.counterparty
                    if active_filters.direction in ("incoming", "outgoing"):
                        next_state["last_tx_type"] = active_filters.direction
                if pending and pending.get("id"):
                    next_state["last_draft_id"] = pending["id"]
            elif payroll:
                next_state["last_intent"] = "payroll"
            elif any(word in normalized_query for word in ("баланс", "остаток", "денег на")):
                next_state["last_intent"] = "balance"
            if approval_id:
                next_state["last_draft_id"] = approval_id
            new_history = (*context.history, ("user", message), ("assistant", reply))[-10:]
            with CHAT_LOCK:
                CHAT_CONTEXT[conversation] = ChatContext(
                    steps=tuple(steps), lookup=lookup, statement=statement,
                    payment_choice=payment_choice, reconciliation=reconciliation_query,
                    payment_input=payment_input, approval_id=approval_id, operation=operation, debt=debt,
                    listed_items=context.listed_items if list_turn is not None else tuple(listed_items),
                    operation_filters=operation_state[-1] if operation_state else None, payroll=payroll,
                    payroll_period_needed=payroll_period_needed,
                    product_question=product_question, bank_action_id=bank_action_id,
                    history=new_history, session_state=tuple(next_state.items()),
                )
                CHAT_CONTEXT.move_to_end(conversation)
                if len(CHAT_CONTEXT) > 256:
                    CHAT_CONTEXT.popitem(last=False)

    sources = []
    agent_calls = [
        item for item in last_tool_calls()
        if item["status"] in ("completed", "error", "invalid")
    ] if agent_result is not None else []
    if agent_result is not None:
        routes = {
            "get_accounts_and_rates": "overview",
            "get_operations_analytics": "operations",
            "get_forecast": "overview",
            "get_payroll_info": "payroll",
            "get_products_and_partners": "products",
            "propose_payment": "payments",
            "propose_transfer": "overview",
            "propose_payroll_change": "payroll",
            "propose_card_action": "products",
            "propose_credit_or_deposit": "products",
            "propose_directory_or_certificate": "services",
        }
        source_routes = []
        for item in agent_calls:
            if item["name"] not in routes:
                continue
            route = (
                "services" if item["name"] == "get_products_and_partners"
                and item["arguments"].get("section") == "partners"
                else routes[item["name"]]
            )
            source_routes.append(route)
        sources.extend(dict.fromkeys(source_routes))
    kb_section = knowledge_section(steps[0]) if steps else None
    if action_source:
        sources.append(action_source)
    elif kb_section:
        sources.append(kb_section)
    elif pending is not None:
        sources.append("payments")
    elif history and steps:
        sources.append("operations")
    else:
        evidence = " ".join(
            step for step in steps
            if not re.match(r"^\s*(?:допущение|предположение)\s*:", step, re.IGNORECASE)
        ).casefold()
        for route, keywords in (
            ("overview", ("остатк", "доступные счета")),
            ("operations", ("выписк", "операци", "списани")),
            ("payments", ("поручени", "черновик", "подтвержд", "api/payments")),
            ("payroll", ("зарплат", "реестр", "сотрудник", "справк", "справок")),
            ("products", ("продукт", "кредит", "депозит", "карт")),
            ("services", ("контрагент", "справочник", "курс")),
            ("settings", ("настройк", "сбой", "скрыва")),
            ("other", ("профил", "реквизит организации")),
        ):
            if any(keyword in evidence for keyword in keywords):
                sources.append(route)
    sources = list(dict.fromkeys(sources))
    if explanation:
        trace = context.trace or {
            "recognized_intent": {"intent": "explain_previous_answer", "parameters": {}, "context_used": True},
            "steps": [],
            "checks": [],
            "assumptions": [],
        }
    else:
        parameters = (
            dict(agent_calls[-1]["arguments"]) if agent_calls else
            dict(tool_call.get("arguments", {})) if tool_call else {}
        )
        for state_key, parameter_key in (
            ("last_period", "period"),
            ("last_counterparty", "counterparty"),
            ("last_category", "category"),
            ("last_tx_type", "tx_type"),
            ("last_draft_id", "draft_id"),
        ):
            if session_params.get(state_key):
                parameters.setdefault(parameter_key, session_params[state_key])
        intent = (
            agent_calls[-1]["name"] if agent_calls else
            tool_call["name"] if tool_call else
            "payment_draft" if pending else
            "bank_action" if pending_action else
            action_source or (sources[0] if sources else session_params.get("last_intent", "banking_question"))
        )
        clarification = not tool_call and not action_source and not sources and reply.startswith(
            ("Не понял запрос", "Уточните", "Что показать", "Кому заплатить")
        )
        if clarification:
            intent = "clarify"
            parameters.setdefault("focus", "task")
        data_source = (
            agent_calls[-1].get("source") if agent_calls else
            tool_call.get("source") if tool_call else
            action_source or (sources[0] if sources else "банковский кабинет, данные текущей сессии")
        )
        trace_steps = []
        if agent_calls:
            trace_steps.extend({
                "tool": item["name"],
                "arguments": item["arguments"],
                "source": item["source"],
                "status": item["status"],
            } for item in agent_calls)
        elif tool_call:
            trace_steps.append({
                "tool": tool_call["name"],
                "arguments": tool_call["arguments"],
                "source": tool_call["source"],
                "status": tool_call["status"],
            })
        trace_steps.extend(
            {"action": step, "source": data_source, "status": "completed"} for step in steps
        )
        if clarification and not trace_steps:
            trace_steps.append({
                "action": "Запрос передан в режим уточнения; банковские данные не запрашивались.",
                "source": "локальный маршрутизатор",
                "status": "clarification",
            })
        checks = [
            step for step in steps
            if re.search(r"провер|свер|совпад|достаточ|резерв|предупрежд|безопасн", step, re.IGNORECASE)
        ]
        if pending:
            checks.extend(f"Финансовый щит: {warning}" for warning in pending.get("risk_warnings", []))
        if pending or pending_action:
            checks.append("Деньги не списаны: операция ожидает отдельного подтверждения.")
        assumptions = [
            step for step in steps
            if re.search(r"допущ|предполож|не учт|не указ|не задан", step, re.IGNORECASE)
        ]
        trace = {
            "recognized_intent": {
                "intent": intent,
                "parameters": parameters,
                "context_used": bool(resolved != message or tool_call and session_params),
            },
            "steps": trace_steps,
            "checks": checks,
            "assumptions": assumptions,
        }
    record("agent.response", status="completed",
           recognized_intent=trace.get("recognized_intent", {}), trace=trace)
    if conversation:
        with CHAT_LOCK:
            stored_context = CHAT_CONTEXT.get(conversation)
            if stored_context:
                CHAT_CONTEXT[conversation] = replace(stored_context, trace=trace)
    bank_state = get_bank_state()
    intent = trace.get("recognized_intent", {}).get("intent")
    forecast_info = None
    if intent in ("scenario_forecast", "get_forecast", "forecast"):
        forecast_info = {
            "month": bank_state["forecast_month"],
            "obligations_configured": bool(bank_state["monthly_obligations"]),
            "obligations": bank_state["monthly_obligations"],
        }
    expense_breakdown = None
    expense_breakdown_error = None
    if re.search(r"расход|траты|потрат", message.casefold()):
        try:
            expense_breakdown = statement_expense_breakdown(message)
        except ValueError as error:
            expense_breakdown_error = str(error)
        except PaymentError as error:
            expense_breakdown_error = str(error)
    return ChatResponse(
        reply=reply, steps=steps, trace=trace, pending_payment=pending, pending_action=pending_action,
        forecast=forecast_info, cancelled_action_id=cancelled_action_id, bank_state=bank_state,
        expense_breakdown=expense_breakdown, expense_breakdown_error=expense_breakdown_error,
        sources=sources, openrouter_status=MODEL_STATUS.get(),
    )


@app.get("/api/voice")
def voice_status() -> dict:
    return {"available": voice_ready()}


@app.post("/api/voice")
async def transcribe(request: Request) -> dict:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in AUDIO_FORMATS:
        raise HTTPException(415, "Этот формат аудиозаписи не поддерживается.")
    audio = bytearray()
    async for chunk in request.stream():
        if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
            raise HTTPException(413, "Аудиозапись слишком большая. Запишите до 30 секунд.")
        audio.extend(chunk)
    if not audio:
        raise HTTPException(422, "Аудиозапись пуста.")
    try:
        text = await run_in_threadpool(transcribe_voice, bytes(audio), media_type)
    except VoiceError as error:
        raise HTTPException(error.status_code, str(error)) from error
    return {"text": text}


@app.get("/api/document")
def document_status() -> dict:
    return {"available": document_ready()}


@app.post("/api/document")
async def scan_document(request: Request) -> dict:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type not in IMAGE_FORMATS:
        raise HTTPException(415, "Выберите фотографию JPEG, PNG или WebP.")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "Размер фотографии превышает 8 МБ.")
        payload.extend(chunk)
    if not payload:
        raise HTTPException(422, "Файл пуст.")
    try:
        return await run_in_threadpool(recognize_document, bytes(payload), media_type)
    except DocumentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@app.get("/healthz")
def health() -> JSONResponse:
    status = {
        "status": "ok",
        "voice": voice_ready(),
        "document": document_ready(),
        "openrouter_configured": bool(os.environ.get("OPENROUTER_API_KEY", "").strip()),
    }
    return JSONResponse(status, headers={"Cache-Control": "no-store"})


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
