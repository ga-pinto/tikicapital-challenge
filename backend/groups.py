"""Gastos compartidos, balances netos y liquidación entre billeteras."""

from sqlite3 import Connection, Row
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from backend.auth import Db, Email, User, current_user
from backend.db import MAX_CENTS
from backend.wallet import (
    Amount,
    IdempotencyKey,
    account_for_user,
    find_movement,
    movement_reference,
    record_movement,
)

router = APIRouter(prefix="/groups", tags=["groups"])
SQLITE_MAX_ID = 2**63 - 1
GroupId = Annotated[int, Path(gt=0, le=SQLITE_MAX_ID)]
UserId = Annotated[int, Field(strict=True, gt=0, le=SQLITE_MAX_ID)]
Member = Annotated[User, Depends(current_user)]


class GroupData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=240)] | None = None


class NewMember(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: Email


class ExpenseData(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    total_cents: Amount


class EqualExpense(ExpenseData):
    mode: Literal["equal"]
    participant_ids: list[UserId] | None = Field(default=None, min_length=1)


class Split(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UserId
    amount_cents: Annotated[int, Field(strict=True, ge=0, le=MAX_CENTS)]


class CustomExpense(ExpenseData):
    mode: Literal["custom"]
    splits: list[Split] = Field(min_length=1)


NewExpense = Annotated[EqualExpense | CustomExpense, Field(discriminator="mode")]


class Settlement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recipient_id: UserId
    amount_cents: Amount


def require_group_member(connection: Connection, group_id: int, user_id: int) -> Row:
    group = connection.execute(
        """
        SELECT groups.id, groups.name, groups.description, groups.created_by
          FROM shared_groups AS groups
          JOIN group_members AS member ON member.group_id = groups.id
         WHERE groups.id = ? AND member.user_id = ?
        """,
        (group_id, user_id),
    ).fetchone()
    if group is None:
        raise HTTPException(404, "El grupo no existe o no tienes acceso.")
    return group


def group_members(connection: Connection, group_id: int) -> list[Row]:
    return connection.execute(
        """
        SELECT users.id, users.full_name, users.email
          FROM group_members AS member JOIN users ON member.user_id = users.id
         WHERE member.group_id = ?
         ORDER BY users.id
        """,
        (group_id,),
    ).fetchall()


def group_balances(
    connection: Connection, group_id: int, member_ids: list[int]
) -> dict[int, int]:
    balances = dict.fromkeys(member_ids, 0)
    # Acumular en Python conserva precisión al superar el máximo de SUM() en SQLite.
    for row in connection.execute(
        """
        SELECT paid_by_user_id AS user_id, total_cents AS delta
          FROM group_expenses WHERE group_id = :group_id
        UNION ALL
        SELECT splits.user_id, -splits.amount_cents
          FROM group_expenses AS expense JOIN expense_splits AS splits ON splits.expense_id = expense.id
         WHERE expense.group_id = :group_id
        UNION ALL
        SELECT source.user_id, movement.amount_cents
          FROM transactions AS movement JOIN accounts AS source ON movement.from_account_id = source.id
         WHERE movement.group_id = :group_id AND movement.type = 'GROUP_SETTLEMENT'
        UNION ALL
        SELECT destination.user_id, -movement.amount_cents
          FROM transactions AS movement JOIN accounts AS destination ON movement.to_account_id = destination.id
         WHERE movement.group_id = :group_id AND movement.type = 'GROUP_SETTLEMENT'
        """,
        {"group_id": group_id},
    ):
        balances[row["user_id"]] += row["delta"]
    return balances


def suggested_settlements(balances: dict[int, int]) -> list[dict]:
    debtors = iter((user_id, -amount) for user_id, amount in sorted(balances.items()) if amount < 0)
    creditors = iter((user_id, amount) for user_id, amount in sorted(balances.items()) if amount > 0)
    debtor = next(debtors, None)
    creditor = next(creditors, None)
    suggestions = []
    while debtor and creditor:
        debtor_id, debt = debtor
        creditor_id, credit = creditor
        amount_cents = min(debt, credit)
        suggestions.append(
            {"from_user_id": debtor_id, "to_user_id": creditor_id, "amount_cents": str(amount_cents)}
        )
        debtor = (debtor_id, debt - amount_cents) if debt > amount_cents else next(debtors, None)
        creditor = (creditor_id, credit - amount_cents) if credit > amount_cents else next(creditors, None)
    return suggestions


def expense_details(connection: Connection, group_id: int) -> list[dict]:
    expenses: dict[int, dict] = {}
    for row in connection.execute(
        """
        SELECT expense.id, expense.paid_by_user_id, expense.description,
               expense.total_cents, expense.created_at, split.user_id, split.amount_cents
          FROM group_expenses AS expense
          JOIN expense_splits AS split ON expense.id = split.expense_id
         WHERE expense.group_id = ?
         ORDER BY expense.id DESC, split.user_id
        """,
        (group_id,),
    ):
        expense = expenses.get(row["id"])
        if expense is None:
            expense = {
                key: row[key]
                for key in ("id", "paid_by_user_id", "description", "total_cents", "created_at")
            }
            expense["splits"] = []
            expenses[row["id"]] = expense
        expense["splits"].append({"user_id": row["user_id"], "amount_cents": row["amount_cents"]})
    return list(expenses.values())


@router.get("")
def list_groups(user: Member, database: Db) -> list[dict]:
    with database.read() as connection:
        rows = connection.execute(
            """
            SELECT groups.id, groups.name, groups.description, groups.created_by,
                   (SELECT COUNT(*) FROM group_members WHERE group_id = groups.id) AS member_count
              FROM group_members AS member
              JOIN shared_groups AS groups ON member.group_id = groups.id
             WHERE member.user_id = ?
             ORDER BY groups.id DESC
            """,
            (user.id,),
        ).fetchall()
    return [dict(row) for row in rows]


@router.post("", status_code=201)
def create_group(data: GroupData, user: Member, database: Db) -> dict:
    with database.write() as connection:
        group = connection.execute(
            """
            INSERT INTO shared_groups (name, description, created_by) VALUES (?, ?, ?)
            RETURNING id, name, description, created_by
            """,
            (data.name, data.description, user.id),
        ).fetchone()
        connection.execute(
            "INSERT INTO group_members (group_id, user_id) VALUES (?, ?)", (group["id"], user.id)
        )
    return {**dict(group), "member_count": 1}


@router.get("/{group_id}")
def group_detail(group_id: GroupId, user: Member, database: Db) -> dict:
    with database.read() as connection:
        group = require_group_member(connection, group_id, user.id)
        members = group_members(connection, group_id)
        balances = group_balances(connection, group_id, [member["id"] for member in members])
        expenses = expense_details(connection, group_id)
    return {
        **dict(group),
        "members": [{**dict(member), "net_cents": str(balances[member["id"]])} for member in members],
        "expenses": expenses,
        "settlements": suggested_settlements(balances),
    }


@router.post("/{group_id}/members", status_code=201)
def add_member(group_id: GroupId, data: NewMember, user: Member, database: Db) -> dict:
    with database.write() as connection:
        group = require_group_member(connection, group_id, user.id)
        if group["created_by"] != user.id:
            raise HTTPException(403, "Solo quien creó el grupo puede añadir participantes.")
        member = connection.execute(
            "SELECT id, full_name, email FROM users WHERE email = ?", (data.email,)
        ).fetchone()
        if member is None:
            raise HTTPException(404, "No encontramos una persona registrada con ese correo.")
        result = connection.execute(
            """
            INSERT INTO group_members (group_id, user_id) VALUES (?, ?)
            ON CONFLICT (group_id, user_id) DO NOTHING
            """,
            (group_id, member["id"]),
        )
        if result.rowcount == 0:
            raise HTTPException(409, "Esta persona ya pertenece al grupo.")
    return dict(member)


def allocate_expense(data: NewExpense, member_ids: list[int]) -> list[tuple[int, int]]:
    if isinstance(data, EqualExpense):
        participant_ids = data.participant_ids or member_ids
    else:
        participant_ids = [split.user_id for split in data.splits]
    if len(set(participant_ids)) != len(participant_ids):
        raise HTTPException(422, "Cada participante puede aparecer una sola vez.")
    if not set(participant_ids).issubset(member_ids):
        raise HTTPException(422, "Cada participante debe pertenecer al grupo.")
    if isinstance(data, EqualExpense):
        quotient, remainder = divmod(data.total_cents, len(participant_ids))
        return [
            (user_id, quotient + (index < remainder))
            for index, user_id in enumerate(sorted(participant_ids))
        ]
    if sum(split.amount_cents for split in data.splits) != data.total_cents:
        raise HTTPException(422, "Las participaciones deben sumar el total del gasto.")
    return sorted((split.user_id, split.amount_cents) for split in data.splits)


@router.post("/{group_id}/expenses", status_code=201)
def add_expense(group_id: GroupId, data: NewExpense, user: Member, database: Db) -> dict:
    with database.write() as connection:
        require_group_member(connection, group_id, user.id)
        members = group_members(connection, group_id)
        splits = allocate_expense(data, [member["id"] for member in members])
        expense = connection.execute(
            """
            INSERT INTO group_expenses (group_id, paid_by_user_id, description, total_cents)
            VALUES (?, ?, ?, ?)
            RETURNING id, paid_by_user_id, description, total_cents, created_at
            """,
            (group_id, user.id, data.description, data.total_cents),
        ).fetchone()
        connection.executemany(
            "INSERT INTO expense_splits (expense_id, group_id, user_id, amount_cents) VALUES (?, ?, ?, ?)",
            [(expense["id"], group_id, user_id, amount_cents) for user_id, amount_cents in splits],
        )
    return {
        **dict(expense),
        "splits": [{"user_id": user_id, "amount_cents": amount_cents} for user_id, amount_cents in splits],
    }


@router.post("/{group_id}/settlements", status_code=201)
def settle_debt(
    group_id: GroupId, data: Settlement, user: Member, database: Db,
    idempotency_key: IdempotencyKey = None,
) -> dict:
    with database.write() as connection:
        group = require_group_member(connection, group_id, user.id)
        reference_code = movement_reference(user.id, idempotency_key)
        previous = find_movement(connection, reference_code)
        members = group_members(connection, group_id)
        member_ids = [member["id"] for member in members]
        if data.recipient_id == user.id or data.recipient_id not in member_ids:
            if previous is not None:
                raise HTTPException(409, "La clave de idempotencia ya se usó para otra operación.")
            if data.recipient_id == user.id:
                raise HTTPException(422, "Elige otra persona para liquidar la deuda.")
            raise HTTPException(404, "La persona no pertenece al grupo.")
        if previous is None:
            balances = group_balances(connection, group_id, member_ids)
            available = min(-balances[user.id], balances[data.recipient_id])
            if data.amount_cents > available:
                raise HTTPException(409, "El importe supera la deuda o el crédito pendiente del grupo.")
        source = account_for_user(connection, user.id)
        destination = account_for_user(connection, data.recipient_id)
        return record_movement(
            connection,
            reference_code,
            source_id=source["id"],
            destination_id=destination["id"],
            amount_cents=data.amount_cents,
            kind="GROUP_SETTLEMENT",
            note=f"Liquidación de {group['name']}",
            group_id=group_id,
        )
