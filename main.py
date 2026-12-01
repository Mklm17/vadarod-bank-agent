from pathlib import Path
from typing import Annotated

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from llm import reply_to

app = FastAPI(title="VADAROD Bank Agent")


class ChatRequest(BaseModel):
    message: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class ChatResponse(BaseModel):
    reply: str


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    return ChatResponse(reply=reply_to(request.message))


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
