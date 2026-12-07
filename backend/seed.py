"""Carga una demo local con dos usuarios, movimientos y un gasto compartido."""

import argparse
import os
import secrets
import sqlite3
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException
from pydantic import SecretStr

from backend.auth import PASSWORD_HASHER, normalize_email, password_material
from backend.db import DEFAULT_DATABASE_PATH, Database
from backend.groups import EqualExpense, allocate_expense
from backend.wallet import find_movement, record_movement

ANA_EMAIL = "ana.demo@example.test"
BRUNO_EMAIL = "bruno.demo@example.test"
ANA_DEPOSIT_REF = "demo-v1-deposit-ana"
DEMO_USERS = (
    (ANA_EMAIL, "Ana Torres", 1_000_000, ANA_DEPOSIT_REF),
    (BRUNO_EMAIL, "Bruno Díaz", 100_000, "demo-v1-deposit-bruno"),
)
GROUP_NAME = "Plan de fin de semana"
EXPENSE_NAME = "Compras del fin de semana"


def seed_demo(database: Database, password_pepper: str) -> dict[str, str] | None:
    """Devuelve las contraseñas nuevas después de confirmar la carga completa."""
    if len(password_pepper.encode()) < 32:
        raise ValueError("Configura el mismo PASSWORD_PEPPER del servidor con al menos 32 bytes.")

    passwords = {email: secrets.token_urlsafe(24) for email, _, _, _ in DEMO_USERS}
    password_hashes = {
        email: PASSWORD_HASHER.hash(password_material(SecretStr(password), password_pepper))
        for email, password in passwords.items()
    }
    database.initialize()
    with database.write() as connection:
        # Las referencias emitidas por la API son hexadecimales. Esta identifica
        # una carga que confirmó todos sus registros en la misma transacción.
        if find_movement(connection, ANA_DEPOSIT_REF) is not None:
            return None

        users: dict[str, int] = {}
        accounts: dict[str, int] = {}
        for email, full_name, deposit_cents, reference in DEMO_USERS:
            row = connection.execute(
                """
                INSERT INTO users (email, full_name, password_hash) VALUES (?, ?, ?)
                ON CONFLICT(email) DO NOTHING RETURNING id
                """,
                (normalize_email(email), full_name, password_hashes[email]),
            ).fetchone()
            if row is None:
                raise RuntimeError(f"La cuenta {email} ya existe y no pertenece a esta carga.")
            users[email] = row["id"]
            account = connection.execute(
                "INSERT INTO accounts (user_id) VALUES (?) RETURNING id", (row["id"],)
            ).fetchone()
            accounts[email] = account["id"]
            record_movement(
                connection,
                reference,
                source_id=None,
                destination_id=account["id"],
                amount_cents=deposit_cents,
                kind="DEPOSIT",
                note="Recarga inicial de demo",
            )

        record_movement(
            connection,
            "demo-v1-transfer-ana-bruno",
            source_id=accounts[ANA_EMAIL],
            destination_id=accounts[BRUNO_EMAIL],
            amount_cents=500_000,
            kind="TRANSFER",
            note="Transferencia de demo",
        )

        group = connection.execute(
            """
            INSERT INTO shared_groups (name, description, created_by) VALUES (?, ?, ?)
            RETURNING id
            """,
            (GROUP_NAME, "Gastos compartidos de Ana y Bruno", users[ANA_EMAIL]),
        ).fetchone()
        group_id = group["id"]
        member_ids = list(users.values())
        connection.executemany(
            "INSERT INTO group_members (group_id, user_id) VALUES (?, ?)",
            [(group_id, user_id) for user_id in member_ids],
        )

        expense = EqualExpense(mode="equal", description=EXPENSE_NAME, total_cents=600_001)
        row = connection.execute(
            """
            INSERT INTO group_expenses (group_id, paid_by_user_id, description, total_cents)
            VALUES (?, ?, ?, ?) RETURNING id
            """,
            (group_id, users[ANA_EMAIL], expense.description, expense.total_cents),
        ).fetchone()
        splits = allocate_expense(expense, member_ids)
        connection.executemany(
            "INSERT INTO expense_splits (expense_id, group_id, user_id, amount_cents) VALUES (?, ?, ?, ?)",
            [(row["id"], group_id, user_id, cents) for user_id, cents in splits],
        )

    return passwords


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, metavar="PATH", help="ruta al archivo SQLite")
    args = parser.parse_args()

    load_dotenv(".env")
    database_path = args.database if args.database is not None else os.getenv(
        "DATABASE_PATH", DEFAULT_DATABASE_PATH
    )
    database = Database(database_path)
    try:
        passwords = seed_demo(database, os.getenv("PASSWORD_PEPPER", ""))
    except HTTPException as error:
        parser.exit(1, f"No se cargó la demo. {error.detail}\n")
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"No se cargó la demo. {error}\n")

    if passwords is None:
        print(f"La demo ya está cargada en {database.path}. Se mantienen las cuentas {ANA_EMAIL} y {BRUNO_EMAIL}.")
        return

    print(f"Demo cargada en {database.path}. Guarda las contraseñas, se muestran solo en esta ejecución.")
    for email, password in passwords.items():
        print(f"{email}  {password}")


if __name__ == "__main__":
    main()
