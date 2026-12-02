"""Подготовка и подтверждение действий над синтетическим банком."""

import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from audit import record
from bank_mock import (
    LOCK, PaymentError, _bank_date, _guard, _session_bank,
    format_amount, scheduled_debits,
)
from product_actions import ProductOrder, ProductPlan, apply_product_plan, build_product_plan
from sms import check_code, consume, request_code

PREVIEW_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class PayrollLine:
    name: str
    payout_account: str
    amount_minor: int


@dataclass(frozen=True)
class PayrollPreview:
    id: str
    period: str
    registry: str
    account: str
    currency: str
    lines: tuple[PayrollLine, ...]
    amount_minor: int
    balance_before_minor: int
    balance_after_minor: int
    reserve_minor: int
    reserve_for_obligations: bool
    expires_at: datetime
    type: str = "payroll"


@dataclass(frozen=True)
class ProductPreview:
    id: str
    order: ProductOrder
    plan: ProductPlan
    expires_at: datetime

    @property
    def type(self) -> str:
        return self.order.type


ActionPreview = PayrollPreview | ProductPreview


def _event(event: str, action: ActionPreview, status: str) -> None:
    record(event, action_id=action.id, tool_name=f"prepare_{action.type}", execution_status=status,
           validation_result="passed", confirmation_result="verified" if status == "completed" else "pending_or_cancelled")


def _store(action: ActionPreview, now: datetime) -> None:
    previews = _session_bank().action_previews
    for key in [key for key, preview in previews.items() if now >= preview.expires_at]:
        del previews[key]
        consume(key)
    if len(previews) >= 20:
        raise PaymentError(429, "Открыто слишком много предпросмотров. Отмените ненужные и попробуйте снова.")
    _event("action.prepared", action, "awaiting_confirmation")
    previews[action.id] = action


def prepare_product_action(order: ProductOrder) -> dict:
    with LOCK:
        _guard()
        plan = build_product_plan(_session_bank(), order, date.fromisoformat(_bank_date()))
        now = datetime.now(timezone.utc)
        action = ProductPreview(uuid4().hex, order, plan, now + PREVIEW_TTL)
        _store(action, now)
        return {"id": action.id, "type": action.type, "expires_at": action.expires_at, "status": "awaiting_confirmation",
                "title": plan.title, "details": plan.details,
                "movements": [asdict(move) for move in plan.movements], "reserve_minor": plan.reserve_minor,
                "input": asdict(order)}


def _reserve(enabled: bool) -> int:
    scheduled, _ = scheduled_debits()
    known = sum(row["amount_minor"] for row in scheduled) if enabled else 0
    return max(known, _session_bank().minimum_balance_minor)


def _validate_funds(balance: int, amount: int, reserve: int) -> None:
    if amount > balance:
        raise PaymentError(409, f"Для реестра нужно {format_amount(amount)}. Доступно {format_amount(balance)}.")
    if balance - amount < reserve:
        raise PaymentError(409, f"Выплата оставит {format_amount(balance - amount)}. "
                                f"Нужно сохранить резерв {format_amount(reserve)}.")


def prepare_payroll(
    period: str,
    reserve_for_obligations: bool = True,
    employee_ids: list[str] | None = None,
) -> dict:
    if not re.fullmatch(r"20\d{2}-(?:0[1-9]|1[0-2])", period) or period > _bank_date()[:7]:
        raise PaymentError(422, "Укажите прошедший или текущий месяц зарплаты.")
    with LOCK:
        _guard()
        bank = _session_bank()
        if period in bank.payroll_history:
            raise PaymentError(409, f"Реестр за {period} уже выплачен. Проверьте историю в разделе «Зарплата».")
        selected_ids = set(employee_ids) if employee_ids is not None else None
        if selected_ids is not None:
            known_ids = {row["id"] for row in bank.payroll["employees"]}
            if not selected_ids or not selected_ids.issubset(known_ids):
                raise PaymentError(422, "Выберите одного или нескольких сотрудников из реестра.")
        lines = tuple(
            PayrollLine(row["name"], row["payout_account"], row["amount_minor"])
            for row in bank.payroll["employees"]
            if row.get("included", True) and (selected_ids is None or row["id"] in selected_ids)
        )
        if (not lines or len({row.payout_account for row in lines}) != len(lines)
                or any(row.amount_minor <= 0
                       or not re.fullmatch(r"(?:•• \d{4}|DEMO-BYN-\d{4})", row.payout_account)
                       for row in lines)):
            raise PaymentError(422, "Проверьте суммы и реквизиты всех сотрудников в реестре.")
        now = datetime.now(timezone.utc)
        balance = bank.account["balance_minor"]
        total = sum(row.amount_minor for row in lines)
        reserve = _reserve(reserve_for_obligations)
        _validate_funds(balance, total, reserve)
        action = PayrollPreview(
            id=uuid4().hex, period=period, registry=bank.payroll["registry"], account=bank.account["reference"],
            currency=bank.account["currency"], lines=lines, amount_minor=total, balance_before_minor=balance,
            balance_after_minor=balance - total, reserve_minor=reserve,
            reserve_for_obligations=reserve_for_obligations, expires_at=now + PREVIEW_TTL,
        )
        _store(action, now)
        return {**asdict(action), "status": "awaiting_confirmation"}


def _pending(action_id: str) -> ActionPreview:
    _guard()
    action = _session_bank().action_previews.get(action_id)
    if action is None:
        raise PaymentError(404, "Предпросмотр недоступен. Подготовьте новый.")
    if datetime.now(timezone.utc) >= action.expires_at:
        raise PaymentError(410, "Предпросмотр истёк. Подготовьте новый.")
    return action


def _revalidate(action: ActionPreview, today: date) -> None:
    bank = _session_bank()
    if isinstance(action, ProductPreview):
        if build_product_plan(bank, action.order, today) != action.plan:
            raise PaymentError(409, "Условия изменились. Подготовьте новый предпросмотр.")
        return
    if action.period in bank.payroll_history:
        raise PaymentError(409, "Реестр за этот месяц уже выплачен.")
    balance = bank.account["balance_minor"]
    reserve = _reserve(action.reserve_for_obligations)
    _validate_funds(balance, action.amount_minor, reserve)
    if balance != action.balance_before_minor or reserve != action.reserve_minor:
        raise PaymentError(409, "Остаток или резерв изменился. Подготовьте новый предпросмотр.")


def send_action_code(action_id: str) -> dict:
    with LOCK:
        action = _pending(action_id)
        _revalidate(action, date.fromisoformat(_bank_date()))
        return request_code(action_id)


def cancel_action(action_id: str) -> dict:
    with LOCK:
        action = _pending(action_id)
        _event("action.cancelled", action, "cancelled")
        del _session_bank().action_previews[action_id]
        consume(action_id)
        return {"id": action_id, "status": "cancelled"}


def confirm_action(action_id: str, code: str) -> dict:
    with LOCK:
        action = _pending(action_id)
        check_code(action_id, code)
        today = date.fromisoformat(_bank_date())
        _revalidate(action, today)
        bank = _session_bank()
        _event("action.completed", action, "completed")
        if isinstance(action, ProductPreview):
            apply_product_plan(bank, action.order, action.plan, action.id, today)
            result = {"id": action.id, "status": "completed", "title": action.plan.title}
        else:
            result = _apply_payroll(action, today.isoformat())
        del bank.action_previews[action_id]
        consume(action_id)
        return result.copy()


def _apply_payroll(action: PayrollPreview, today: str) -> dict:
    bank = _session_bank()
    operations = [
        {"date": today, "name": line.name, "purpose": f"Зарплата за {action.period}",
         "category": "Зарплата", "amount_minor": -line.amount_minor, "action_id": action.id}
        for line in action.lines
    ]
    result = {"id": action.id, "period": action.period, "date": today, "status": "completed",
              "amount_minor": action.amount_minor, "employee_count": len(action.lines)}
    bank.account["balance_minor"] -= action.amount_minor
    bank.operations[0:0] = operations
    bank.payroll_history[action.period] = result
    return result
