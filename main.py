from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from bank_mock import (
    PaymentError,
    cancel_payment,
    confirm_payment,
    create_payment_draft,
    find_counterparty,
    get_bank_state,
    repeat_payment,
    submit_payment,
    verify_payment,
)
from llm import reply_to

app = FastAPI(title="VADAROD Bank Agent")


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


@app.post("/api/payments/check")
def check_payment(request: PaymentRequest) -> dict:
    payment_recipient(request.recipient)
    try:
        verify_payment(request.amount_minor, request.purpose)
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error
    return {"ok": True}


@app.post("/api/payments", status_code=201)
def create_payment(request: PaymentRequest) -> dict:
    recipient = payment_recipient(request.recipient)
    try:
        payment, _ = create_payment_draft(
            recipient, request.amount_minor, request.purpose, awaiting=request.awaiting
        )
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error
    return payment


@app.post("/api/payments/{payment_id}/submit")
def submit(payment_id: str) -> dict:
    try:
        return submit_payment(payment_id)
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@app.post("/api/payments/{payment_id}/repeat")
def repeat(payment_id: str) -> dict:
    try:
        return repeat_payment(payment_id)
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@app.post("/api/payments/{payment_id}/confirm")
def confirm(payment_id: str) -> dict:
    try:
        return confirm_payment(payment_id)
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@app.post("/api/payments/{payment_id}/cancel")
def cancel(payment_id: str) -> dict:
    try:
        return cancel_payment(payment_id)
    except PaymentError as error:
        raise HTTPException(error.status_code, str(error)) from error


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    reply, steps, pending = reply_to(request.message)
    return ChatResponse(reply=reply, steps=steps, pending_payment=pending, bank_state=get_bank_state())


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
