"""Consultas administrativas de solo lectura sobre el ledger."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from sqlite3 import Connection
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field, model_validator

from backend.auth import Db, User, require_admin
from backend.db import MAX_CENTS

MovementType = Literal["DEPOSIT", "TRANSFER", "GROUP_SETTLEMENT"]
MOVEMENT_TYPES = ("DEPOSIT", "TRANSFER", "GROUP_SETTLEMENT")
SQLITE_MAX_INT = 2**63 - 1
HOUR_SQL = "CAST(substr(created_at, 12, 2) AS INTEGER)"


def private_response(response: Response, _admin: Annotated[User, Depends(require_admin)]) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(private_response)])


class LedgerFilters(BaseModel):
    date_from: date | None = Field(default=None, description="Primer día UTC, inclusive.")
    date_to: date | None = Field(default=None, description="Último día UTC, inclusive.")
    hour_from: int | None = Field(default=None, ge=0, le=23)
    hour_to: int | None = Field(default=None, ge=0, le=23)
    type: MovementType | None = None
    account_id: int | None = Field(default=None, gt=0, le=SQLITE_MAX_INT)
    group_id: int | None = Field(default=None, gt=0, le=SQLITE_MAX_INT)
    min_amount_cents: int | None = Field(default=None, ge=0, le=MAX_CENTS)
    max_amount_cents: int | None = Field(default=None, ge=0, le=MAX_CENTS)

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        if self.date_from is not None and self.date_to is not None and self.date_from > self.date_to:
            raise ValueError("La fecha inicial debe ser anterior o igual a la final.")
        if (
            self.min_amount_cents is not None and self.max_amount_cents is not None
            and self.min_amount_cents > self.max_amount_cents
        ):
            raise ValueError("El monto mínimo debe ser menor o igual al máximo.")
        return self


class TransactionQuery(LedgerFilters):
    order: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=SQLITE_MAX_INT)


class SeriesQuery(LedgerFilters):
    granularity: Literal["day", "hour"] = "day"


class Transaction(BaseModel):
    id: int
    reference_code: str
    from_account_id: int | None
    to_account_id: int
    amount_cents: int
    type: MovementType
    context_note: str | None
    group_id: int | None
    created_at: str


class TransactionPage(BaseModel):
    items: list[Transaction]
    next_offset: int | None


class AmountMetrics(BaseModel):
    count: int
    total_amount_cents: str
    average_ticket_cents: str | None


class LedgerMetrics(AmountMetrics):
    by_type: dict[MovementType, AmountMetrics]


class Bucket(LedgerMetrics):
    bucket: str


class Timeseries(BaseModel):
    granularity: Literal["day", "hour"]
    buckets: list[Bucket]


class BalanceMismatch(BaseModel):
    account_id: int
    actual_balance_cents: str | None
    expected_balance_cents: str


class Reconciliation(BaseModel):
    scope: Literal["all_ledger"] = "all_ledger"
    is_consistent: bool
    accounts_checked: int
    mismatch_count: int
    mismatches: list[BalanceMismatch]
    total_account_balance_cents: str
    total_ledger_balance_cents: str


class Summary(LedgerMetrics):
    reconciliation: Reconciliation


def ledger_where(filters: LedgerFilters) -> tuple[str, dict[str, str | int]]:
    clauses = []
    parameters: dict[str, str | int] = {}
    if filters.date_from is not None:
        clauses.append("created_at >= :date_from")
        parameters["date_from"] = filters.date_from.isoformat()
    if filters.date_to is not None and filters.date_to < date.max:
        clauses.append("created_at < :date_end")
        parameters["date_end"] = (filters.date_to + timedelta(days=1)).isoformat()

    hour_start, hour_end = filters.hour_from, filters.hour_to
    if hour_start is not None and hour_end is not None and hour_start > hour_end:
        clauses.append(f"({HOUR_SQL} >= :hour_from OR {HOUR_SQL} <= :hour_to)")
        parameters.update(hour_from=hour_start, hour_to=hour_end)
    else:
        if hour_start is not None:
            clauses.append(f"{HOUR_SQL} >= :hour_from")
            parameters["hour_from"] = hour_start
        if hour_end is not None:
            clauses.append(f"{HOUR_SQL} <= :hour_to")
            parameters["hour_to"] = hour_end

    for key, clause in (
        ("type", "type = :type"),
        ("account_id", "(from_account_id = :account_id OR to_account_id = :account_id)"),
        ("group_id", "group_id = :group_id"),
        ("min_amount_cents", "amount_cents >= :min_amount_cents"),
        ("max_amount_cents", "amount_cents <= :max_amount_cents"),
    ):
        value = getattr(filters, key)
        if value is not None:
            clauses.append(clause)
            parameters[key] = value

    return "WHERE " + " AND ".join(clauses) if clauses else "", parameters


@dataclass
class Totals:
    count: int = 0
    amount: int = 0

    def add(self, amount_cents: int) -> None:
        self.count += 1
        self.amount += amount_cents

    def response(self) -> AmountMetrics:
        # Para un resultado positivo, sumar medio denominador redondea half-up.
        average = (self.amount + self.count // 2) // self.count if self.count else None
        return AmountMetrics(
            count=self.count,
            total_amount_cents=str(self.amount),
            average_ticket_cents=str(average) if average is not None else None,
        )


def totals_by_type() -> dict[MovementType, Totals]:
    return {kind: Totals() for kind in MOVEMENT_TYPES}


def ledger_metrics(by_type: dict[MovementType, Totals]) -> LedgerMetrics:
    combined = Totals(
        count=sum(stat.count for stat in by_type.values()),
        amount=sum(stat.amount for stat in by_type.values()),
    )
    return LedgerMetrics(
        **combined.response().model_dump(),
        by_type={kind: stat.response() for kind, stat in by_type.items()},
    )


def reconcile(connection: Connection) -> Reconciliation:
    expected: dict[int, int] = defaultdict(int)
    for transaction in connection.execute(
        "SELECT from_account_id, to_account_id, amount_cents FROM transactions"
    ):
        amount = transaction["amount_cents"]
        expected[transaction["to_account_id"]] += amount
        if transaction["from_account_id"] is not None:
            expected[transaction["from_account_id"]] -= amount

    total_ledger = sum(expected.values())
    accounts_checked = 0
    total_account_balance = 0
    mismatches = []
    for account in connection.execute("SELECT id, balance_cents FROM accounts ORDER BY id"):
        account_id, balance = account["id"], account["balance_cents"]
        expected_balance = expected.pop(account_id, 0)
        accounts_checked += 1
        total_account_balance += balance
        if balance != expected_balance:
            mismatches.append(BalanceMismatch(
                account_id=account_id,
                actual_balance_cents=str(balance),
                expected_balance_cents=str(expected_balance),
            ))
    for missing_id, expected_balance in sorted(expected.items()):
        mismatches.append(BalanceMismatch(
            account_id=missing_id,
            actual_balance_cents=None,
            expected_balance_cents=str(expected_balance),
        ))
    return Reconciliation(
        is_consistent=not mismatches,
        accounts_checked=accounts_checked,
        mismatch_count=len(mismatches),
        mismatches=mismatches,
        total_account_balance_cents=str(total_account_balance),
        total_ledger_balance_cents=str(total_ledger),
    )


@router.get("/transactions")
def transactions(filters: Annotated[TransactionQuery, Query()], database: Db) -> TransactionPage:
    where, parameters = ledger_where(filters)
    direction = "ASC" if filters.order == "asc" else "DESC"
    with database.read() as connection:
        rows = connection.execute(
            f"""
            SELECT id, reference_code, from_account_id, to_account_id, amount_cents,
                   type, context_note, group_id, created_at
              FROM transactions {where}
             ORDER BY created_at {direction}, id {direction}
             LIMIT :limit OFFSET :offset
            """,
            {**parameters, "limit": filters.limit + 1, "offset": filters.offset},
        ).fetchall()
    return TransactionPage(
        items=[Transaction.model_validate(dict(row)) for row in rows[:filters.limit]],
        next_offset=filters.offset + filters.limit if len(rows) > filters.limit else None,
    )


@router.get("/insights/timeseries")
def timeseries(filters: Annotated[SeriesQuery, Query()], database: Db) -> Timeseries:
    where, parameters = ledger_where(filters)
    bucket_size = 10 if filters.granularity == "day" else 13
    suffix = "" if filters.granularity == "day" else ":00:00Z"
    grouped = defaultdict(totals_by_type)
    with database.read() as connection:
        for row in connection.execute(
            f"SELECT created_at, type, amount_cents FROM transactions {where}", parameters,
        ):
            bucket = row["created_at"][:bucket_size] + suffix
            grouped[bucket][row["type"]].add(row["amount_cents"])
    return Timeseries(
        granularity=filters.granularity,
        buckets=[
            Bucket(bucket=bucket, **ledger_metrics(totals).model_dump())
            for bucket, totals in sorted(grouped.items())
        ],
    )


@router.get("/insights/summary")
def summary(filters: Annotated[LedgerFilters, Query()], database: Db) -> Summary:
    where, parameters = ledger_where(filters)
    totals = totals_by_type()
    with database.read() as connection:
        for row in connection.execute(
            f"SELECT type, amount_cents FROM transactions {where}", parameters,
        ):
            totals[row["type"]].add(row["amount_cents"])
        reconciliation = reconcile(connection)
    return Summary(**ledger_metrics(totals).model_dump(), reconciliation=reconciliation)
