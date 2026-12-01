import re
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from audit import REQUEST, SESSION
from bank_mock import (
    BankUnavailable,
    PaymentError,
    cancel_payment,
    confirm_payment,
    create_payment_draft,
    failure_mode,
    find_counterparty,
    get_bank_state,
    repeat_payment,
    set_failure_mode,
    submit_payment,
    verify_payment,
)
from llm import reply_to
from sms import check_code, consume, request_code

app = FastAPI(title="VADAROD Bank Agent")

SESSION_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")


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


@app.exception_handler(PaymentError)
async def payment_error_handler(request: Request, error: PaymentError) -> JSONResponse:
    return JSONResponse(status_code=error.status_code, content={"detail": str(error)})


class ChatRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class ChatResponse(BaseModel):
    reply: str
    steps: list[str]
    pending_payment: dict | None = None
    bank_state: dict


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
        raise HTTPException(422, "Выберите получателя из справочника.")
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
    reply, steps, pending = reply_to(request.message)
    return ChatResponse(reply=reply, steps=steps, pending_payment=pending, bank_state=get_bank_state())


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
