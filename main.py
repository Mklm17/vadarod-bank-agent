import os
import re
import secrets
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal
from uuid import UUID

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from audit import REQUEST, SESSION, record
from assistant_data import (
    AMOUNT_FOLLOWUP, COMPARE_QUERY, DATE_HELP, DEBT_QUERY, MONTHS, OPERATION_QUESTION, PERIOD_MISSING,
    SUMMARY_QUERY, TOP_SPENDING_QUERY, ListedBankItem, OperationFilters, compare_statement_periods,
    operation_followup, query_amount, read_account_data, statement_period, statement_summary,
    supplier_payment_evidence, top_statement_expenses,
)
from bank_mock import (
    ACTIVE_BANK,
    BankUnavailable,
    PaymentError,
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
    repeat_payment,
    register_bank_session,
    order_payroll_certificate,
    pay_credit,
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
    GENERIC_RECIPIENT, HISTORY_PATTERN, PaymentInput, banking_turn, listed_payment_turn, payment_conversation,
)
from knowledge_base import (
    answer as knowledge_answer, section_of as knowledge_section, snapshot as knowledge_snapshot,
)
from openrouter_intent import MODEL_STATUS, begin_model_request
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


load_dotenv(Path(__file__).with_name(".env"), override=False)
app = FastAPI(title="VADAROD Bank Agent")
CHAT_CONTEXT: OrderedDict[tuple[str, UUID], ChatContext] = OrderedDict()
CHAT_LOCK = Lock()

SESSION_PATTERN = re.compile(r"^[A-Za-z0-9-]{8,64}$")
PUBLIC_DEMO = os.environ.get("VADAROD_PUBLIC") == "1"
PUBLIC_SESSION_COOKIE = "__Host-vadarod-session"
MONTH_FOLLOWUP = re.compile(r"^(?:" + "|".join(MONTHS) + ")")


@app.middleware("http")
async def audit_context(request: Request, call_next):
    path = request.url.path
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
                    status_code=401, content={"detail": "Демосессия закончилась. Обновите страницу."},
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
    bank_token = ACTIVE_BANK.set(active_bank)
    session_token = SESSION.set(session)
    request_token = REQUEST.set(uuid.uuid4().hex[:12])
    try:
        response = await call_next(request)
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


class TransferRequest(BaseModel):
    from_reference: Annotated[str, StringConstraints(pattern=r"^DEMO-(?:BYN|RUB|EUR)-[0-9]{4,12}$")]
    to_reference: Annotated[str, StringConstraints(pattern=r"^DEMO-(?:BYN|RUB|EUR)-[0-9]{4,12}$")]
    amount_minor: Annotated[int, Field(gt=0, le=99999999999)]


class EmployeeCreateRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=100)]
    position: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    department: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    hire_date: Annotated[str, StringConstraints(pattern=r"^20\d{2}-\d{2}-\d{2}$")]
    payout_account: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    pay_type: Literal["Оклад", "Оклад + премия", "Аванс + основная часть", "Почасовая", "Сдельная / проектная"]
    base_minor: Annotated[int, Field(ge=0, le=99999999999)]
    bonus_minor: Annotated[int, Field(ge=0, le=99999999999)] = 0
    deduction_minor: Annotated[int, Field(ge=0, le=99999999999)] = 0
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] = ""
    included: bool = True


class EmployeePatchRequest(BaseModel):
    pay_type: Literal["Оклад", "Оклад + премия", "Аванс + основная часть", "Почасовая", "Сдельная / проектная"] | None = None
    base_minor: Annotated[int, Field(ge=0, le=99999999999)] | None = None
    bonus_minor: Annotated[int, Field(ge=0, le=99999999999)] | None = None
    deduction_minor: Annotated[int, Field(ge=0, le=99999999999)] | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=160)] | None = None
    included: bool | None = None


class CertificateRequest(BaseModel):
    kind: Literal["tax", "fund"]


class CounterpartyCreateRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=80)]
    unp: Annotated[str, StringConstraints(pattern=r"^DEMO-UNP-[0-9]{3,9}$")]
    reference: Annotated[str, StringConstraints(pattern=r"^DEMO-BYN-[0-9]{4,12}$")]
    bic: Annotated[str, StringConstraints(pattern=r"^DEMO-[A-Z0-9]{3,12}$")]
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40)] = "Поставщики"
    contact: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = "Контактное лицо DEMO"
    phone: Annotated[str, StringConstraints(strip_whitespace=True, max_length=32)] = "+375 (17) 200-00-00"
    address: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] = "г. Минск, ул. Демонстрационная, 1"
    contract: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = "Договор DEMO"


class CardLimitRequest(BaseModel):
    limit_minor: Annotated[int, Field(ge=0, le=99999999999)]


class CreditPaymentRequest(BaseModel):
    amount_minor: Annotated[int, Field(gt=0, le=99999999999)] | None = None


class DepositRequest(BaseModel):
    offer_id: Annotated[str, StringConstraints(pattern=r"^(?:stable|flexible|partner|savings)$")]
    amount_minor: Annotated[int, Field(gt=0, le=99999999999)]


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


@app.post("/api/chat")
def chat(request: ChatRequest) -> ChatResponse:
    begin_model_request()
    message = request.message
    conversation = (SESSION.get(), request.conversation_id) if request.conversation_id else None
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
        operation_state: list[OperationFilters] = []
        query = message.casefold()
        followup_query = re.sub(r"^(?:а\s+)?(?:теперь|давай)\s+", "", query)
        date_help = bool(DATE_HELP.search(query))
        date_followup = bool(
            MONTH_FOLLOWUP.match(followup_query)
            or re.match(r"^(?:(?:а )?(?:за|с|в)\s|20\d{2}-)", followup_query)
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
        payroll = bool(re.search(r"\bзарплат\w*|\bоплат\w*\s+труда\b", query)) or payroll_details
        debt_query = (query if DEBT_QUERY.search(query) else
                      context.debt if date_help or date_followup else None)
        compare = bool(COMPARE_QUERY.search(query) or context.statement == "сравнение" and date_followup)
        top = bool(TOP_SPENDING_QUERY.search(query) or
                   context.statement in ("крупнейшие по получателям", "крупнейшие по категориям") and date_followup)
        approval_requested = context.approval_id and re.fullmatch(
            r"(?:да|(?:да,?\s+)?(?:подтверждаю|подтверди(?: плат[её]ж)?|согласен|согласна))[.?!]?",
            message.casefold(),
        )
        declined = context.approval_id and re.fullmatch(
            r"(?:нет(?:,?\s+не надо)?|не подтверждаю|не отправляй)[.?!]?", query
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
        summary = SUMMARY_QUERY.search(message.casefold()) or (
            context.statement in ("сводка", "уточнение расходов")
            and date_followup
        )
        list_turn = listed_payment_turn(message, context.listed_items)
        payment_turn = (None if summary or compare or top or debt_query or date_help or list_turn is not None
                        or payroll or payroll_to_payment or filters or filters_error
                        else payment_conversation(message, context.payment_input))
        guided_reply = None
        if declined:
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
        elif payroll_to_payment:
            payment_turn = ("Кому подготовить обычное поручение? Укажите контрагента из справочника или его УНП.",
                            ["Обычное поручение оформляется отдельно от зарплатного реестра."], None, PaymentInput())
            reply, steps, pending, payment_input = payment_turn
            reconciliation_query = None
        elif payroll:
            text = ("В разделе «Зарплата» можно посмотреть демореестр и список сотрудников."
                    if payroll_details else
                    "Понял, речь о зарплате. В демо можно посмотреть зарплатный реестр. "
                    "Открыть реестр или подготовить обычное поручение известному получателю?")
            guided_reply = (text, ["Запрос относится к зарплатному реестру."])
            reconciliation_query = None
        elif payment_turn is not None:
            reply, steps, pending, payment_input = payment_turn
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
                )
                payment_input = new_payment_input or context.payment_input
        elif payment_turn is None:
            payment_input = context.payment_input
        if PERIOD_MISSING.search(resolved.casefold()) and "За какой период" in reply:
            statement = PERIOD_MISSING.sub("", resolved.casefold()).strip()
        elif context.statement and resolved.startswith(context.statement) and not steps:
            statement = context.statement
        if reply.startswith(("За какой период собрать сводку?", "Сводка с ")):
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
        if conversation:
            with CHAT_LOCK:
                CHAT_CONTEXT[conversation] = ChatContext(
                    steps=tuple(steps) or context.steps, lookup=lookup, statement=statement,
                    payment_choice=payment_choice, reconciliation=reconciliation_query,
                    payment_input=payment_input, approval_id=approval_id, operation=operation, debt=debt,
                    listed_items=context.listed_items if list_turn is not None else tuple(listed_items),
                    operation_filters=operation_state[-1] if operation_state else None, payroll=payroll,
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
        "voice": voice_ready(),
        "document": document_ready(),
        "openrouter_configured": bool(os.environ.get("OPENROUTER_API_KEY", "").strip()),
    }
    return JSONResponse(status, status_code=200 if all(status.values()) else 503,
                        headers={"Cache-Control": "no-store"})


app.mount(
    "/", StaticFiles(directory=Path(__file__).with_name("static"), html=True), name="static"
)
