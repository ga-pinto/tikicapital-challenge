import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.db import MAX_CENTS, Database
from backend.main import create_app


ADMIN = "/api/admin"


@pytest.fixture
def client(tmp_path):
    app = create_app(
        database_path=tmp_path / "admin.sqlite3",
        password_pepper=secrets.token_urlsafe(32),
    )
    with TestClient(app) as http:
        yield http


def register(client, email, **fields):
    return client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": "Persona de prueba",
            "password": "frase-local-de-prueba-42",
            **fields,
        },
    )


def bearer(session):
    return {"Authorization": f"Bearer {session['access_token']}"}


@pytest.fixture
def admin_headers(client):
    response = register(client, "admin@example.test")
    assert response.status_code == 201, response.text
    with client.app.state.db.write() as connection:
        connection.execute("UPDATE users SET role = 'ADMIN' WHERE email = 'admin@example.test'")
    return bearer(response.json())


def create_account(connection, email):
    user_id = connection.execute(
        "INSERT INTO users (email, full_name, password_hash) VALUES (?, 'Prueba', 'unused')",
        (email,),
    ).lastrowid
    account_id = connection.execute(
        "INSERT INTO accounts (user_id) VALUES (?)", (user_id,)
    ).lastrowid
    return user_id, account_id


def record(connection, movements):
    connection.executemany(
        """
        INSERT INTO transactions (
            reference_code, from_account_id, to_account_id, amount_cents, type, group_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        movements,
    )


@pytest.fixture
def ledger(client, admin_headers):
    with client.app.state.db.write() as connection:
        owner_id, alice = create_account(connection, "alicia@example.test")
        _, benito = create_account(connection, "benito@example.test")
        _, carla = create_account(connection, "carla@example.test")
        group = connection.execute(
            "INSERT INTO shared_groups (name, created_by) VALUES ('Cena', ?)", (owner_id,)
        ).lastrowid
        record(connection, [
            ("previous", None, benito, 4_001, "DEPOSIT", None, "2026-02-09T23:59:59.999Z"),
            ("first", None, alice, 300, "DEPOSIT", None, "2026-02-10T00:00:00.000Z"),
            ("second", None, alice, 301, "DEPOSIT", None, "2026-02-10T00:00:00.000Z"),
            ("settlement", benito, alice, 101, "GROUP_SETTLEMENT", group, "2026-02-10T23:00:00.000Z"),
            ("daytime", alice, benito, 100, "TRANSFER", None, "2026-02-10T13:59:59.999Z"),
            ("midnight", alice, benito, 150, "TRANSFER", None, "2026-02-11T00:00:00.000Z"),
            ("overnight", benito, carla, 200, "TRANSFER", None, "2026-02-11T01:59:59.999Z"),
            ("noon", None, benito, 799, "DEPOSIT", None, "2026-02-11T12:00:00.000Z"),
            ("end-of-day", None, carla, 333, "DEPOSIT", None, "2026-02-11T23:59:59.999Z"),
            ("next-day", None, carla, 1_000, "DEPOSIT", None, "2026-02-12T00:00:00.000Z"),
        ])
    return alice, benito, group


def query(client, path, headers, **params):
    response = client.get(f"{ADMIN}{path}", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def metrics(count, total, average):
    return {
        "count": count,
        "total_amount_cents": str(total),
        "average_ticket_cents": None if average is None else str(average),
    }


def check_metrics(body, count, total, average):
    expected = metrics(count, total, average)
    assert {field: body[field] for field in expected} == expected


def test_admin_routes_require_authenticated_administrator(client, admin_headers):
    escalated = register(client, "admin-intento@example.test", role="ADMIN")
    assert escalated.status_code == 422
    normal = register(client, "admin-intento@example.test")
    assert normal.status_code == 201
    assert normal.json()["user"]["role"] == "USER"
    user_headers = bearer(normal.json())
    invalid_headers = {"Authorization": f"Bearer {'a' * 43}"}

    for path in ("/transactions", "/insights/timeseries", "/insights/summary"):
        url = f"{ADMIN}{path}"
        assert client.get(url).status_code == 401
        assert client.get(url, headers=invalid_headers).status_code == 401
        assert client.get(url, headers=user_headers).status_code == 403
        assert client.get(url, headers=admin_headers).status_code == 200


def test_transactions_combine_utc_filters_and_search_either_account_side(client, admin_headers, ledger):
    _, benito, group = ledger
    result = query(
        client, "/transactions", admin_headers,
        date_from="2026-02-10", date_to="2026-02-11",
        hour_from=23, hour_to=1, type="TRANSFER", account_id=benito,
        min_amount_cents=150, max_amount_cents=200, order="asc",
    )
    assert [item["reference_code"] for item in result["items"]] == ["midnight", "overnight"]
    assert result["next_offset"] is None

    result = query(
        client, "/transactions", admin_headers,
        group_id=group, type="GROUP_SETTLEMENT", account_id=benito,
        min_amount_cents=101, max_amount_cents=101,
        date_from="2026-02-10", date_to="2026-02-10", hour_from=23, hour_to=23,
    )
    [movement] = result["items"]
    assert movement["reference_code"] == "settlement"
    assert movement["group_id"] == group
    assert movement["from_account_id"] == benito


def test_transactions_paginate_timestamp_ties_in_both_directions(client, admin_headers, ledger):
    selected_day = {"date_from": "2026-02-10", "date_to": "2026-02-10"}
    first = query(client, "/transactions", admin_headers, **selected_day, order="asc", limit=1)
    assert [item["reference_code"] for item in first["items"]] == ["first"]
    assert first["next_offset"] == 1
    second = query(
        client, "/transactions", admin_headers, **selected_day, order="asc", limit=3,
        offset=first["next_offset"],
    )
    assert [item["reference_code"] for item in second["items"]] == ["second", "daytime", "settlement"]
    assert second["next_offset"] is None
    reverse = query(client, "/transactions", admin_headers, **selected_day, order="desc")
    assert [item["reference_code"] for item in reverse["items"]] == [
        "settlement", "daytime", "second", "first",
    ]


def test_insights_buckets_have_exact_daily_and_hourly_totals(client, admin_headers, ledger):
    dates = {"date_from": "2026-02-10", "date_to": "2026-02-11"}
    day = query(client, "/insights/timeseries", admin_headers, granularity="day", **dates)
    assert day["granularity"] == "day"
    assert [bucket["bucket"] for bucket in day["buckets"]] == ["2026-02-10", "2026-02-11"]
    first, second = day["buckets"]
    check_metrics(first, 4, 802, 201)
    assert first["by_type"]["DEPOSIT"] == metrics(2, 601, 301)
    assert first["by_type"]["TRANSFER"] == metrics(1, 100, 100)
    assert first["by_type"]["GROUP_SETTLEMENT"] == metrics(1, 101, 101)
    check_metrics(second, 4, 1_482, 371)

    hour = query(
        client, "/insights/timeseries", admin_headers, granularity="hour",
        hour_from=23, hour_to=0, **dates,
    )
    assert hour["granularity"] == "hour"
    assert [(entry["bucket"], entry["count"], entry["total_amount_cents"]) for entry in hour["buckets"]] == [
        ("2026-02-10T00:00:00Z", 2, "601"),
        ("2026-02-10T23:00:00Z", 1, "101"),
        ("2026-02-11T00:00:00Z", 1, "150"),
        ("2026-02-11T23:00:00Z", 1, "333"),
    ]
    assert hour["buckets"][0]["by_type"]["DEPOSIT"] == metrics(2, 601, 301)
    empty = query(client, "/insights/timeseries", admin_headers, granularity="hour", date_to="2026-02-08")
    assert empty["buckets"] == []


def test_summary_filters_metrics_but_reconciles_every_wallet(client, admin_headers, ledger):
    alice, benito, _ = ledger
    filters = {"date_from": "2026-02-10", "date_to": "2026-02-11", "type": "TRANSFER"}
    summary = query(client, "/insights/summary", admin_headers, **filters)
    check_metrics(summary, 3, 450, 150)
    assert summary["by_type"]["TRANSFER"] == metrics(3, 450, 150)
    reconciliation = summary["reconciliation"]
    assert reconciliation == {
        "scope": "all_ledger",
        "is_consistent": True,
        "accounts_checked": 4,
        "mismatch_count": 0,
        "mismatches": [],
        "total_account_balance_cents": "6734",
        "total_ledger_balance_cents": "6734",
    }

    # Simulate out-of-band corruption in this isolated database, with net zero drift.
    with client.app.state.db.write() as connection:
        connection.execute("DROP TRIGGER accounts_require_transaction")
        connection.execute("UPDATE accounts SET balance_cents = balance_cents + 7 WHERE id = ?", (alice,))
        connection.execute("UPDATE accounts SET balance_cents = balance_cents - 7 WHERE id = ?", (benito,))
    empty = query(client, "/insights/summary", admin_headers, date_to="2026-02-08")
    check_metrics(empty, 0, 0, None)
    reconciliation = empty["reconciliation"]
    assert reconciliation["scope"] == "all_ledger"
    assert reconciliation["is_consistent"] is False
    assert reconciliation["accounts_checked"] == 4
    assert reconciliation["mismatch_count"] == 2
    assert reconciliation["total_account_balance_cents"] == reconciliation["total_ledger_balance_cents"] == "6734"
    assert {item["account_id"]: item for item in reconciliation["mismatches"]} == {
        alice: {"account_id": alice, "actual_balance_cents": "459", "expected_balance_cents": "452"},
        benito: {"account_id": benito, "actual_balance_cents": "4742", "expected_balance_cents": "4749"},
    }


@pytest.mark.parametrize("params", [
    {"date_from": "2026-02-29"},
    {"date_from": "2026-02-11", "date_to": "2026-02-10"},
    {"hour_from": 24},
    {"hour_to": -1},
    {"type": "UNKNOWN"},
    {"account_id": 2**63},
    {"group_id": 0},
    {"min_amount_cents": 101, "max_amount_cents": 100},
    {"limit": 101},
    {"offset": -1},
    {"order": "invalid"},
])
def test_admin_rejects_invalid_transaction_filters(client, admin_headers, params):
    result = client.get(f"{ADMIN}/transactions", headers=admin_headers, params=params)
    assert result.status_code == 422, result.text


def test_summary_preserves_portfolio_turnover_beyond_javascript_integer_precision(client, admin_headers):
    amount = MAX_CENTS - 1
    transfer_count = 1_001
    moved_at = "2026-02-11T00:00:00.000Z"
    with client.app.state.db.write() as connection:
        _, source = create_account(connection, "origen@example.test")
        _, destination = create_account(connection, "destino@example.test")
        accounts = (source, destination)
        record(connection, [("initial", None, source, amount, "DEPOSIT", None, moved_at)])
        record(connection, (
            (f"cycle-{index}", accounts[index % 2], accounts[(index + 1) % 2], amount, "TRANSFER", None, moved_at)
            for index in range(transfer_count)
        ))
    total = transfer_count * amount
    assert total > 2**53
    summary = query(client, "/insights/summary", admin_headers, type="TRANSFER")
    check_metrics(summary, transfer_count, total, amount)
    [bucket] = query(client, "/insights/timeseries", admin_headers, type="TRANSFER")["buckets"]
    check_metrics(bucket, transfer_count, total, amount)
    assert summary["reconciliation"]["total_ledger_balance_cents"] == str(amount)
    assert summary["reconciliation"]["is_consistent"] is True


def test_admin_migration_preserves_existing_account_and_movements(tmp_path):
    path = tmp_path / "version-two.sqlite3"
    backend = Path(__file__).resolve().parents[1]
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript((backend / "schema.sql").read_text(encoding="utf-8"))
        connection.executescript((backend / "migrations/002_sessions.sql").read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 2")
        _, account_id = create_account(connection, "existente@example.test")
        record(connection, [("before-migration", None, account_id, 125, "DEPOSIT", None, "2026-02-11T00:00:00.000Z")])

    database = Database(path)
    database.initialize()
    database.initialize()
    with database.read() as connection:
        assert connection.execute("SELECT role FROM users").fetchone()[0] == "USER"
        assert connection.execute("SELECT balance_cents FROM accounts").fetchone()[0] == 125
        assert connection.execute("SELECT reference_code FROM transactions").fetchone()[0] == "before-migration"
