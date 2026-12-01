import logging
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Annotated
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from audit import REQUEST, SESSION
from assistant_data import MONTHS, PERIOD_MISSING, query_amount, statement_period
from bank_mock import (
    BankUnavailable,
    PaymentError,
    cancel_payment,
    confirm_payment,
    counterparty_in_message,
    create_payment_draft,
    failure_mode,
    find_counterparty,
    get_bank_state,
    repeat_payment,
    set_failure_mode,
    submit_payment,
    verify_payment,
)
from llm import GENERIC_RECIPIENT, HISTORY_PATTERN, reply_to
from openrouter_intent import MODEL_STATUS, begin_model_request, phrase_answer
from reconcile import DOCUMENT, MONTH_WORD, STATUS_QUERY, reconcile_payment
from sms import check_code, consume, request_code


@dataclass(frozen=True)
class ChatContext:
    steps: tuple[str, ...] = ()
    lookup: str | None = None
    statement: str | None = None
    payment_choice: bool = False
    reconciliation: str | None = None


logger = logging.getLogger("vadarod")
app = FastAPI(title="VADAROD Bank Agent")
CHAT_CONTEXT: OrderedDict[UUID, ChatContext] = OrderedDict()
CHAT_LOCK = Lock()

SESSION_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MONTH_FOLLOWUP = re.compile(r"^(?:" + "|".join(MONTHS) + ")")


@app.middleware("http")
async def audit_context(request: Request, call_next):
    raw = request.headers.get("x-demo-session", "")
    session = raw if SESSION_PATTERN.fullmatch(raw) else "anonymous"
    session_token = SESSION.set(session)
    request_token = REQUEST.set(uuid.uuid4().hex[:12])
    try:
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response
    finally:
        SESSION.reset(session_token)
        REQUEST.reset(request_token)


ERROR_CODES = {
    400: "bad_request", 401: "invalid_code", 404: "not_found", 405: "method_not_allowed",
    409: "conflict", 410: "expired", 422: "validation_error", 429: "too_many_attempts",
    500: "bank_unavailable",
}


def error_response(status: int, detail: str, **extra) -> JSONResponse:
    """Единый формат ошибки: строковый ``detail`` (его читает фронтенд) + машинный ``error``."""
    body = {"detail": detail, "error": {"code": ERROR_CODES.get(status, "error"), "status": status}}
    body.update(extra)
    return JSONResponse(status_code=status, content=body)


@app.exception_handler(PaymentError)
async def payment_error_handler(request: Request, error: PaymentError) -> JSONResponse:
    return error_response(error.status_code, str(error))


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, error: StarletteHTTPException) -> JSONResponse:
    detail = error.detail if isinstance(error.detail, str) else "Ошибка запроса."
    return error_response(error.status_code, detail)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, error: RequestValidationError) -> JSONResponse:
    fields = [".".join(str(part) for part in item["loc"] if part != "body") for item in error.errors()]
    detail = "Проверьте поля запроса: " + ", ".join(dict.fromkeys(f for f in fields if f)) + "." if any(fields) else "Некорректный запрос."
    errors = [{"field": f, "message": item["msg"]} for f, item in zip(fields, error.errors())]
    return error_response(422, detail, errors=errors)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, error: Exception) -> JSONResponse:
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Внутренняя ошибка сервиса. Повторите попытку позже.",
                 "error": {"code": "internal_error", "status": 500}},
    )


class ChatRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    conversation_id: UUID | None = None


class ChatResponse(BaseModel):
    reply: str
    steps: list[str]
    pending_payment: dict | None = None
    bank_state: dict
    sources: list[str] = Field(default_factory=list)
    openrouter_status: str


class ManualRecipient(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    unp: Annotated[str, StringConstraints(pattern=r"^DEMO-UNP-[0-9]{3,9}$")]
    reference: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    bic: Annotated[str, StringConstraints(pattern=r"^DEMO-[A-Z0-9]{3,12}$")]


class PaymentRequest(BaseModel):
    recipient: str | ManualRecipient
    amount_minor: Annotated[int, Field(gt=0, le=99999999999)]
    purpose: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
    awaiting: bool = False


class ConfirmRequest(BaseModel):
    code: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}$")]


class FailureRequest(BaseModel):
    enabled: bool


def payment_recipient(recipient: str | ManualRecipient) -> dict:
    if isinstance(recipient, ManualRecipient):
        return {**recipient.model_dump(), "category": "Другие списания"}
    counterparty = find_counterparty(recipient)
    if counterparty is None:
        raise HTTPException(status_code=422, detail="Выберите получателя из справочника.")
    return counterparty


@app.get("/api/bank")
def bank() -> dict:
    return get_bank_state()


@app.get("/api/demo/failure")
def failure_state() -> dict:
    return {"enabled": failure_mode()}


@app.post("/api/demo/failure")
def failure_toggle(request: FailureRequest) -> dict:
    return {"enabled": set_failure_mode(request.enabled)}


@app.post("/api/payments/check")
def check_payment(request: PaymentRequest) -> dict:
    payment_recipient(request.recipient)
    verify_payment(request.amount_minor, request.purpose)
    return {"ok": True}


@app.post("/api/payments", status_code=201)
def create_payment(request: PaymentRequest) -> dict:
    recipient = payment_recipient(request.recipient)
    payment, _ = create_payment_draft(
        recipient, request.amount_minor, request.purpose, awaiting=request.awaiting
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


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    begin_model_request()
    message = request.message
    conversation = request.conversation_id
    with CHAT_LOCK:
        context = CHAT_CONTEXT.get(conversation, ChatContext())
    explanation = bool(re.match(r"^(?:а\s+)?(?:почему\b|откуда\b|как (?:ты|это|получ)|объясни)", message.casefold()))
    reconciliation = False
    if explanation:
        steps = list(context.steps)
        reply = "\n".join(f"• {step}" for step in steps) if steps else (
            "В этом чате пока нет ответа с расчётом. Задайте вопрос о счёте, выписке или платеже."
        )
        pending = None
    else:
        resolved = message
        history = HISTORY_PATTERN.fullmatch(message)
        lookup = None
        statement = None
        payment_choice = False
        reconciliation_query = message if STATUS_QUERY.search(message) else None
        clarification = ""
        if not reconciliation_query and context.reconciliation and (
            DOCUMENT.search(message)
            or query_amount(message.casefold()) is not None
            or re.fullmatch(r"(?:это\s+)?(?:ооо\s+)?[\w«»\"-]+[.?!]?", message, re.IGNORECASE)
            and counterparty_in_message(message)
            or re.match(r"^(?:за|с|в)\s|^20\d{2}-", message.casefold())
            or MONTH_WORD.fullmatch(message.casefold().rstrip(".?!"))
        ):
            reconciliation_query, clarification = context.reconciliation, message
        if reconciliation_query:
            reconciliation = True
            reply, steps, needs_clarification = reconcile_payment(reconciliation_query, clarification)
            pending = None
            if not needs_clarification:
                reconciliation_query = None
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
        if not reconciliation:
            if lookup and not history:
                reply, steps, pending = "Не нашёл такого контрагента. Попробуйте точное название или УНП.", [], None
            else:
                reply, steps, pending = reply_to(resolved)
        if PERIOD_MISSING.search(resolved.casefold()) and "За какой период" in reply:
            statement = PERIOD_MISSING.sub("", resolved.casefold()).strip()
        elif context.statement and resolved.startswith(context.statement) and not steps:
            statement = context.statement
        payment_choice = reply.startswith("Что посмотреть: проведённые операции")
        if conversation:
            with CHAT_LOCK:
                CHAT_CONTEXT[conversation] = ChatContext(
                    tuple(steps) or context.steps, lookup, statement, payment_choice, reconciliation_query
                )
                CHAT_CONTEXT.move_to_end(conversation)
                if len(CHAT_CONTEXT) > 256:
                    CHAT_CONTEXT.popitem(last=False)

    sources = []
    evidence = " ".join(steps).casefold()
    for route, keywords in (
        ("overview", ("остаток", "счета")),
        ("operations", ("выписк", "операци", "списани")),
        ("payments", ("поручени", "черновик")),
        ("services", ("контрагент", "справочник", "курсы")),
    ):
        if any(keyword in evidence for keyword in keywords):
            sources.append(route)
    if steps and pending is None and not reconciliation:
        topic = "объяснение прошлого ответа" if explanation else "сведения из демоаккаунта"
        reply = phrase_answer(message, topic, reply)
    return ChatResponse(
        reply=reply, steps=steps, pending_payment=pending, bank_state=get_bank_state(),
        sources=sources, openrouter_status=MODEL_STATUS.get(),
    )


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
