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
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from audit import REQUEST, SESSION
from assistant_data import (
    AMOUNT_FOLLOWUP, DATE_HELP, DEBT_QUERY, MONTHS, OPERATION_QUESTION, PERIOD_MISSING, SUMMARY_QUERY, ListedBankItem,
    query_amount, read_account_data, statement_period, statement_summary, supplier_payment_evidence,
)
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
from llm import (
    GENERIC_RECIPIENT, HISTORY_PATTERN, PaymentInput, banking_turn, listed_payment_turn, payment_conversation,
)
from knowledge_base import (
    answer as knowledge_answer, section_of as knowledge_section, snapshot as knowledge_snapshot,
)
from openrouter_intent import MODEL_STATUS, begin_model_request
from reconcile import DOCUMENT, MONTH_WORD, STATUS_QUERY, reconcile_payment
from sms import check_code, consume, request_code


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


load_dotenv(Path(__file__).with_name(".env"), override=False)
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
        raise HTTPException(422, "Выберите получателя из справочника.")
    return counterparty


@app.get("/api/bank")
def bank() -> dict:
    return get_bank_state()


@app.get("/api/knowledge")
def knowledge() -> dict:
    return knowledge_snapshot()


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
    history = None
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
        payment_input = None
        approval_id = None
        operation = None
        debt = None
        listed_items: list[ListedBankItem] = []
        query = message.casefold()
        date_help = bool(DATE_HELP.search(query))
        date_followup = bool(
            MONTH_FOLLOWUP.match(query) or re.match(r"^(?:(?:а )?(?:за|с|в)\s|20\d{2}-)", query)
        )
        debt_query = (query if DEBT_QUERY.search(query) else
                      context.debt if date_help or date_followup else None)
        approval_requested = context.approval_id and re.fullmatch(
            r"(?:да,?\s+)?(?:подтверждаю|подтверди(?: плат[её]ж)?|согласен|согласна)[.?!]?",
            message.casefold(),
        )
        reconciliation_query = message if STATUS_QUERY.search(message) else None
        clarification = ""
        if not reconciliation_query and context.reconciliation and (
            date_help
            or DOCUMENT.search(message)
            or query_amount(message.casefold()) is not None
            or re.fullmatch(r"(?:это\s+)?(?:ооо\s+)?[\w«»\"-]+[.?!]?", message, re.IGNORECASE)
            and counterparty_in_message(message)
            or re.match(r"^(?:за|с|в)\s|^20\d{2}-", message.casefold())
            or MONTH_WORD.fullmatch(message.casefold().rstrip(".?!"))
        ):
            reconciliation_query, clarification = context.reconciliation, "" if date_help else message
        summary = SUMMARY_QUERY.search(message.casefold()) or (
            context.statement in ("сводка", "уточнение расходов")
            and (MONTH_FOLLOWUP.match(message.casefold()) or re.match(r"^(?:(?:а )?(?:за|с|в)\s|20\d{2}-)", message.casefold()))
        )
        list_turn = listed_payment_turn(message, context.listed_items)
        payment_turn = (None if summary or debt_query or date_help or list_turn is not None
                        else payment_conversation(message, context.payment_input))
        guided_reply = None
        if approval_requested:
            pending = next((item for item in get_bank_state()["payments"]
                            if item["id"] == context.approval_id and item["status"] == "awaiting"), None)
            reply = ("Нажмите «Подтвердить по СМС» на карточке и введите код."
                     if pending else "Это поручение уже не ожидает подтверждения. Проверьте его статус в «Расчётах».")
            steps = []
            reconciliation_query = None
        elif list_turn is not None:
            reply, steps, pending = list_turn
            reconciliation_query = None
        elif payment_turn is not None:
            reply, steps, pending, payment_input = payment_turn
            reconciliation_query = None
        elif debt_query:
            clarification = query if debt_query != query and not date_help else ""
            guided_reply = supplier_payment_evidence(debt_query, clarification, suggest_dates=date_help)
            debt = debt_query
            reconciliation_query = None
        elif reconciliation_query:
            reconciliation = True
            reply, steps, needs_clarification = reconcile_payment(reconciliation_query, clarification)
            pending = None
            if not needs_clarification:
                reconciliation_query = None
        elif summary:
            reply, steps = statement_summary(message.casefold())
            if reply.startswith("За какой период собрать сводку?"):
                totals = knowledge_answer(message.casefold())
                if totals:
                    reply, steps = totals
            pending = None
            statement = "сводка"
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
                    "find_payment" if context.lookup else None
                )
                reply, steps, pending, new_payment_input = banking_turn(resolved, context_tool, listed_items)
                payment_input = new_payment_input or context.payment_input
        elif payment_turn is None:
            payment_input = context.payment_input
        if PERIOD_MISSING.search(resolved.casefold()) and "За какой период" in reply:
            statement = PERIOD_MISSING.sub("", resolved.casefold()).strip()
        elif context.statement and resolved.startswith(context.statement) and not steps:
            statement = context.statement
        if reply.startswith(("За какой период собрать сводку?", "Сводка с ")):
            statement = "сводка"
        if reply.startswith(("На какую сумму была операция?", "Есть несколько совпадений по сумме.")):
            operation = resolved
        elif reply.startswith("Ищем конкретное списание или считаем расходы за период?"):
            operation = "Покажи списание в выписке"
            statement = "уточнение расходов"
        payment_choice = reply.startswith("Что посмотреть: проведённые операции")
        if pending and pending["status"] == "awaiting":
            approval_id = pending["id"]
        if conversation:
            with CHAT_LOCK:
                CHAT_CONTEXT[conversation] = ChatContext(
                    steps=tuple(steps) or context.steps, lookup=lookup, statement=statement,
                    payment_choice=payment_choice, reconciliation=reconciliation_query,
                    payment_input=payment_input, approval_id=approval_id, operation=operation, debt=debt,
                    listed_items=context.listed_items if list_turn is not None else tuple(listed_items),
                )
                CHAT_CONTEXT.move_to_end(conversation)
                if len(CHAT_CONTEXT) > 256:
                    CHAT_CONTEXT.popitem(last=False)

    sources = []
    kb_section = knowledge_section(steps[0]) if steps else None
    if kb_section:
        sources.append(kb_section)
    elif pending is not None:
        sources.append("payments")
    elif history and steps:
        sources.append("operations")
    else:
        evidence = " ".join(steps).casefold()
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
    return ChatResponse(
        reply=reply, steps=steps, pending_payment=pending, bank_state=get_bank_state(),
        sources=sources, openrouter_status=MODEL_STATUS.get(),
    )


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
