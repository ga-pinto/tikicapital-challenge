from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from backend.db import Database
from backend.main import create_app


@pytest.fixture
def database_path(tmp_path):
    return tmp_path / "wallet.sqlite3"


@pytest.fixture
def client(database_path):
    app = create_app(
        database_path=database_path,
        password_pepper="phase-two-test-pepper-with-no-production-use",
    )
    with TestClient(app, raise_server_exceptions=False) as http:
        yield http


def register(client, email):
    response = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "full_name": email.split("@")[0].title(),
            "password": "unique-local-test-password!52",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def account(client, headers):
    response = client.get("/api/accounts/me", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def history(client, headers, **params):
    response = client.get("/api/accounts/me/transactions", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def deposit(client, headers, amount):
    response = client.post(
        "/api/accounts/deposits", headers=headers, json={"amount_cents": amount}
    )
    assert response.status_code == 201, response.text


def transfer(client, headers, email, amount, note=None):
    return client.post(
        "/api/transfers",
        headers=headers,
        json={"recipient_email": email, "amount_cents": amount, "context_note": note},
    )


def test_registration_deposit_transfer_balance_and_history(client):
    sender = register(client, "sender@example.com")
    recipient = register(client, "recipient@example.com")
    assert account(client, sender)["balance_cents"] == 0
    assert account(client, recipient)["balance_cents"] == 0

    deposit(client, sender, 10_000)
    response = transfer(client, sender, "recipient@example.com", 1_451, "Café")
    assert response.status_code == 201, response.text
    assert account(client, sender)["balance_cents"] == 8_549
    assert account(client, recipient)["balance_cents"] == 1_451

    sender_page = history(client, sender, limit=1)
    sent = sender_page["items"][0]
    assert sent["type"] == "TRANSFER"
    assert sent["direction"] == "OUT"
    assert sent["context_note"] == "Café"
    assert sent["counterparty_email"] == "recipient@example.com"
    assert sent["amount_cents"] == 1_451
    assert sender_page["next_before_id"] == sent["id"]

    [received] = history(client, recipient)["items"]
    assert received["direction"] == "IN"
    assert received["counterparty_email"] == "sender@example.com"
    assert received["amount_cents"] == sent["amount_cents"]
    assert received["reference_code"] == sent["reference_code"]

    deposits_page = history(client, sender, limit=1, before_id=sender_page["next_before_id"])
    [credited] = deposits_page["items"]
    assert credited["id"] < sent["id"]
    assert credited["type"] == "DEPOSIT"
    assert credited["direction"] == "IN"
    assert deposits_page["next_before_id"] is None


def test_invalid_money_and_rejected_transfers_do_not_change_balances(client):
    sender = register(client, "sender@example.com")
    recipient = register(client, "recipient@example.com")
    deposit(client, sender, 50)

    for amount in (0, -100, 0.5, "100", True):
        response = client.post(
            "/api/accounts/deposits", headers=sender, json={"amount_cents": amount}
        )
        assert response.status_code == 422, response.text

    assert transfer(client, sender, "sender@example.com", 1).status_code == 422
    assert transfer(client, sender, "missing@example.com", 1).status_code == 404
    assert transfer(client, sender, "recipient@example.com", 51).status_code == 409
    assert account(client, sender)["balance_cents"] == 50
    assert account(client, recipient)["balance_cents"] == 0
    assert len(history(client, sender)["items"]) == 1
    assert history(client, recipient)["items"] == []


def test_concurrent_transfers_only_spend_available_funds(client):
    sender = register(client, "sender@example.com")
    first = register(client, "first@example.com")
    second = register(client, "second@example.com")
    deposit(client, sender, 100)
    ready = Barrier(2, timeout=10)

    def transfer_after_barrier(email):
        ready.wait()
        return transfer(client, sender, email, 75)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(transfer_after_barrier, ("first@example.com", "second@example.com")))

    assert sorted(response.status_code for response in responses) == [201, 409]
    actual_balances = [account(client, headers)["balance_cents"] for headers in (sender, first, second)]
    assert actual_balances[0] == 25
    assert sorted(actual_balances[1:]) == [0, 75]
    assert sum(actual_balances) == 100
    assert len(history(client, sender)["items"]) == 2


def test_concurrent_transfers_reconcile_each_wallet_with_ledger(client, database_path):
    emails = [f"wallet-{number}@example.com" for number in range(4)]
    wallets = [register(client, email) for email in emails]
    opening_balance = 500
    for wallet in wallets:
        deposit(client, wallet, opening_balance)

    payments = [
        (source, 20 + source * 3 + installment)
        for installment in range(8)
        for source in range(len(wallets))
    ]
    ready = Barrier(8, timeout=10)

    def send_payment(payment):
        source, amount = payment
        ready.wait()
        return transfer(client, wallets[source], emails[(source + 1) % len(wallets)], amount)

    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(send_payment, payments))
    assert all(response.status_code == 201 for response in responses)
    assert len({response.json()["reference_code"] for response in responses}) == len(payments)

    expected = [opening_balance] * len(wallets)
    for source, amount in payments:
        expected[source] -= amount
        expected[(source + 1) % len(wallets)] += amount

    database = Database(database_path)
    with database.read() as connection:
        balances = connection.execute(
            """
            SELECT account.balance_cents,
                   COALESCE((SELECT SUM(amount_cents) FROM transactions
                              WHERE to_account_id = account.id), 0)
                 - COALESCE((SELECT SUM(amount_cents) FROM transactions
                              WHERE from_account_id = account.id), 0) AS ledger_cents
              FROM accounts AS account ORDER BY account.id
            """
        ).fetchall()
        assert [tuple(row) for row in balances] == [(balance, balance) for balance in expected]
        assert connection.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == (
            len(wallets) + len(payments)
        )
    assert [account(client, wallet)["balance_cents"] for wallet in wallets] == expected
    assert sum(expected) == opening_balance * len(wallets)


def test_concurrent_deposit_retries_share_one_ledger_entry(client):
    owner = register(client, "owner@example.com")
    headers = {**owner, "Idempotency-Key": "deposit-same-request"}
    ready = Barrier(2, timeout=10)

    def retry_after_barrier():
        ready.wait()
        return client.post("/api/accounts/deposits", headers=headers, json={"amount_cents": 100})

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(retry_after_barrier) for _ in range(2)]
        original = first.result()
        retried = second.result()

    assert original.status_code == retried.status_code == 201
    assert original.json() == retried.json()
    mismatch = client.post("/api/accounts/deposits", headers=headers, json={"amount_cents": 101})
    assert mismatch.status_code == 409, mismatch.text
    assert account(client, owner)["balance_cents"] == 100
    assert len(history(client, owner)["items"]) == 1


def test_transfer_retry_uses_original_transfer(client):
    sender = register(client, "sender@example.com")
    recipient = register(client, "recipient@example.com")
    deposit(client, sender, 90)
    headers = {**sender, "Idempotency-Key": "transfer-same-request"}

    original = transfer(client, headers, "recipient@example.com", 90)
    retried = transfer(client, headers, "recipient@example.com", 90)
    mismatch = transfer(client, headers, "recipient@example.com", 90, "Otra nota")

    assert original.status_code == retried.status_code == 201
    assert original.json() == retried.json()
    assert mismatch.status_code == 409, mismatch.text
    assert account(client, sender)["balance_cents"] == 0
    assert account(client, recipient)["balance_cents"] == 90
    assert len(history(client, recipient)["items"]) == 1


def test_database_failure_rolls_back_every_part_of_transfer(client, database_path):
    sender = register(client, "sender@example.com")
    recipient = register(client, "recipient@example.com")
    deposit(client, sender, 100)
    database = Database(database_path)
    with database.write() as connection:
        connection.execute(
            """
            CREATE TRIGGER fail_after_debit
            AFTER UPDATE OF balance_cents ON accounts
            WHEN NEW.balance_cents < OLD.balance_cents
            BEGIN
                SELECT RAISE(ABORT, 'test failure after debit');
            END
            """
        )

    headers = {**sender, "Idempotency-Key": "transfer-retry-after-error"}
    failure = transfer(client, headers, "recipient@example.com", 30)
    assert failure.status_code == 500, failure.text
    assert account(client, sender)["balance_cents"] == 100
    assert account(client, recipient)["balance_cents"] == 0
    assert len(history(client, sender)["items"]) == 1
    assert history(client, recipient)["items"] == []

    with database.write() as connection:
        connection.execute("DROP TRIGGER fail_after_debit")

    retried = transfer(client, headers, "recipient@example.com", 30)
    assert retried.status_code == 201, retried.text
    assert account(client, sender)["balance_cents"] == 70
    assert account(client, recipient)["balance_cents"] == 30
