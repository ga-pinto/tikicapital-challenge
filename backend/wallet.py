"""Operaciones de billetera y acceso al historial de movimientos."""

from hashlib import sha256
from sqlite3 import Connection, IntegrityError, Row
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.auth import Email, current_user, get_db
from backend.db import MAX_CENTS, Database

router = APIRouter()
Amount = Annotated[int, Field(strict=True, gt=0, le=MAX_CENTS)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)]
IdempotencyKey = Annotated[
    str | None, Header(min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$")
]


class Deposit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_cents: Amount
    context_note: Note | None = None


class Transfer(Deposit):
    recipient_email: Email


def account_for_user(connection: Connection, user_id: int) -> Row:
    account = connection.execute(
        "SELECT id, balance_cents, updated_at FROM accounts WHERE user_id = ?", (user_id,)
    ).fetchone()
    if account is None:
        raise HTTPException(404, "La billetera no existe.")
    return account


def movement_reference(user_id: int, key: str | None) -> str:
    if key is None:
        return uuid4().hex
    return sha256(f"{user_id}:{key}".encode()).hexdigest()


def record_movement(
    connection: Connection,
    reference_code: str,
    *,
    source_id: int | None,
    destination_id: int,
    amount_cents: int,
    kind: str,
    note: str | None,
    group_id: int | None = None,
) -> dict:
    previous = find_movement(connection, reference_code)
    if previous is not None:
        if (
            previous["from_account_id"],
            previous["to_account_id"],
            previous["amount_cents"],
            previous["type"],
            previous["context_note"],
            previous["group_id"],
        ) != (source_id, destination_id, amount_cents, kind, note, group_id):
            raise HTTPException(409, "La clave de idempotencia ya se usó para otra operación.")
        return previous

    try:
        row = connection.execute(
            """
            INSERT INTO transactions (
                reference_code, from_account_id, to_account_id, amount_cents, type,
                context_note, group_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            RETURNING *
            """,
            (reference_code, source_id, destination_id, amount_cents, kind, note, group_id),
        ).fetchone()
    except IntegrityError as error:
        if str(error) == "insufficient_funds":
            raise HTTPException(409, "Saldo insuficiente.") from error
        if str(error) == "balance_limit":
            raise HTTPException(409, "La billetera de destino superaría el límite de saldo.") from error
        raise
    return dict(row)


def find_movement(connection: Connection, reference_code: str) -> dict | None:
    row = connection.execute(
        "SELECT * FROM transactions WHERE reference_code = ?", (reference_code,)
    ).fetchone()
    return dict(row) if row else None


@router.get("/accounts/me")
def read_account(user=Depends(current_user), db: Database = Depends(get_db)) -> dict:
    with db.read() as connection:
        return dict(account_for_user(connection, user.id))


@router.post("/accounts/deposits", status_code=201)
def deposit(
    body: Deposit,
    idempotency_key: IdempotencyKey = None,
    user=Depends(current_user),
    db: Database = Depends(get_db),
) -> dict:
    with db.write() as connection:
        account = account_for_user(connection, user.id)
        return record_movement(
            connection,
            movement_reference(user.id, idempotency_key),
            source_id=None,
            destination_id=account["id"],
            amount_cents=body.amount_cents,
            kind="DEPOSIT",
            note=body.context_note,
        )


@router.post("/transfers", status_code=201)
def transfer(
    body: Transfer,
    idempotency_key: IdempotencyKey = None,
    user=Depends(current_user),
    db: Database = Depends(get_db),
) -> dict:
    with db.write() as connection:
        source = account_for_user(connection, user.id)
        reference_code = movement_reference(user.id, idempotency_key)
        recipient = connection.execute(
            """
            SELECT accounts.id FROM users JOIN accounts ON accounts.user_id = users.id
             WHERE users.email = ?
            """,
            (body.recipient_email,),
        ).fetchone()
        if recipient is None or recipient["id"] == source["id"]:
            if find_movement(connection, reference_code) is not None:
                raise HTTPException(409, "La clave de idempotencia ya se usó para otra operación.")
            if recipient is None:
                raise HTTPException(404, "La billetera de destino no existe.")
            raise HTTPException(422, "Elige una billetera diferente de la tuya.")
        return record_movement(
            connection,
            reference_code,
            source_id=source["id"],
            destination_id=recipient["id"],
            amount_cents=body.amount_cents,
            kind="TRANSFER",
            note=body.context_note,
        )


@router.get("/accounts/me/transactions")
def history(
    before_id: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    user=Depends(current_user),
    db: Database = Depends(get_db),
) -> dict:
    with db.read() as connection:
        account_id = account_for_user(connection, user.id)["id"]
        rows = connection.execute(
            """
            WITH account_history AS (
                SELECT *, 'OUT' AS direction, to_account_id AS counterparty_id
                  FROM transactions
                 WHERE from_account_id = :account_id AND (:before IS NULL OR id < :before)
                UNION ALL
                SELECT *, 'IN' AS direction, from_account_id AS counterparty_id
                  FROM transactions
                 WHERE to_account_id = :account_id AND (:before IS NULL OR id < :before)
            )
            SELECT tx.id, tx.reference_code, tx.type, tx.amount_cents, tx.context_note,
                   tx.group_id, tx.created_at, tx.direction, counterpart.email AS counterparty_email
              FROM account_history AS tx
              LEFT JOIN accounts AS other ON other.id = tx.counterparty_id
              LEFT JOIN users AS counterpart ON counterpart.id = other.user_id
             ORDER BY tx.id DESC LIMIT :limit
            """,
            {"account_id": account_id, "before": before_id, "limit": limit + 1},
        ).fetchall()
    items = [dict(row) for row in rows[:limit]]
    return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}
