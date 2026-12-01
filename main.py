from pathlib import Path
from typing import Annotated

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from bank_mock import get_bank_state
from llm import reply_to

app = FastAPI(title="VADAROD Bank Agent")


class ChatRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class ChatResponse(BaseModel):
    reply: str
    steps: list[str]


@app.get("/api/bank")
def bank() -> dict:
    return get_bank_state()


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    reply, steps = reply_to(request.message)
    return ChatResponse(reply=reply, steps=steps)


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
