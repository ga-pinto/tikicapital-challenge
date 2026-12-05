import sqlite3

import pytest

from backend.db import MAX_CENTS, Database


@pytest.fixture
def database(tmp_path):
    db = Database(tmp_path / "test.sqlite3")
    db.initialize()
    return db


def create_account(connection, email):
    user_id = connection.execute(
        "INSERT INTO users (email, full_name, password_hash) VALUES (?, ?, ?)",
        (email, "Persona de prueba", "unused-password-hash"),
    ).lastrowid
    return connection.execute(
        "INSERT INTO accounts (user_id) VALUES (?)", (user_id,)
    ).lastrowid


def post_transaction(connection, reference, sender, recipient, amount, kind):
    connection.execute(
        """
        INSERT INTO transactions (
            reference_code, from_account_id, to_account_id, amount_cents, type
        ) VALUES (?, ?, ?, ?, ?)
        """,
        (reference, sender, recipient, amount, kind),
    )


def balances(connection):
    return [
        row[0]
        for row in connection.execute("SELECT balance_cents FROM accounts ORDER BY id")
    ]


@pytest.fixture
def funded_accounts(database):
    with database.write() as connection:
        sender = create_account(connection, "sender@example.com")
        recipient = create_account(connection, "recipient@example.com")
        post_transaction(connection, "deposit", None, sender, 2_000, "DEPOSIT")
    return sender, recipient


def test_initialization_is_repeatable(database, funded_accounts):
    database.initialize()

    with database.read() as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert balances(connection) == [2_000, 0]

    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        connection.execute("INSERT INTO accounts (user_id) VALUES (999)")


def test_ledger_updates_both_balances_in_exact_cents(database, funded_accounts):
    sender, recipient = funded_accounts
    with database.write() as connection:
        post_transaction(connection, "payment", sender, recipient, 1_451, "TRANSFER")

    with database.read() as connection:
        assert balances(connection) == [549, 1_451]
        ledger = connection.execute(
            "SELECT amount_cents, typeof(amount_cents) FROM transactions ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in ledger] == [(2_000, "integer"), (1_451, "integer")]


def test_overdraft_leaves_balances_and_ledger_intact(database, funded_accounts):
    sender, recipient = funded_accounts
    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        post_transaction(connection, "overdraft", sender, recipient, 2_001, "TRANSFER")

    with database.read() as connection:
        assert balances(connection) == [2_000, 0]
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1


def test_destination_limit_leaves_sender_balance_intact(database, funded_accounts):
    sender, recipient = funded_accounts
    with database.write() as connection:
        post_transaction(connection, "full-recipient", None, recipient, MAX_CENTS, "DEPOSIT")
    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        post_transaction(connection, "overflow", sender, recipient, 1, "TRANSFER")

    with database.read() as connection:
        assert balances(connection) == [2_000, MAX_CENTS]
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 2


def test_database_rejects_negative_balance(database, funded_accounts):
    sender, _ = funded_accounts
    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        connection.execute("UPDATE accounts SET balance_cents = -1 WHERE id = ?", (sender,))


def test_database_rejects_fractional_cents(database, funded_accounts):
    _, recipient = funded_accounts
    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        connection.execute(
            """
            INSERT INTO transactions (reference_code, to_account_id, amount_cents, type)
            VALUES ('fractional', ?, 0.5, 'DEPOSIT')
            """,
            (recipient,),
        )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE transactions SET context_note = 'edit'",
        "DELETE FROM transactions",
        """INSERT OR REPLACE INTO transactions
        (reference_code, to_account_id, amount_cents, type)
        SELECT reference_code, to_account_id, 3_000, type FROM transactions""",
    ],
)
def test_ledger_is_immutable(database, funded_accounts, statement):
    with pytest.raises(sqlite3.IntegrityError), database.write() as connection:
        connection.execute(statement)

    with database.read() as connection:
        assert balances(connection) == [2_000, 0]
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1


def test_rollback_removes_ledger_entry_and_both_balance_updates(database, funded_accounts):
    sender, recipient = funded_accounts
    with pytest.raises(RuntimeError, match="simulated failure"), database.write() as connection:
        post_transaction(connection, "payment", sender, recipient, 1_451, "TRANSFER")
        assert balances(connection) == [549, 1_451]
        raise RuntimeError("simulated failure")

    with database.read() as connection:
        assert balances(connection) == [2_000, 0]
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 1
