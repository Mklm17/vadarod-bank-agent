from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from bank_mock import PaymentError, cancel_payment, confirm_payment, get_bank_state, repeat_payment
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


@app.get("/api/bank")
def bank() -> dict:
    return get_bank_state()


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
