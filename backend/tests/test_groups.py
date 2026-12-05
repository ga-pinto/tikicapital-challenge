from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import NamedTuple

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app


class Participant(NamedTuple):
    id: int
    email: str
    headers: dict[str, str]


@pytest.fixture
def client(tmp_path):
    app = create_app(
        database_path=tmp_path / "groups.sqlite3",
        password_pepper="phase-three-test-pepper-with-no-production-use",
    )
    with TestClient(app) as http:
        yield http


def register(client, name):
    email = f"{name.lower()}@example.com"
    response = client.post(
        "/api/auth/register",
        json={"email": email, "full_name": name, "password": "test-password-local-only!52"},
    )
    assert response.status_code == 201, response.text
    registration = response.json()
    return Participant(
        registration["user"]["id"],
        email,
        {"Authorization": f"Bearer {registration['access_token']}"},
    )


def create_group(client, owner, *members):
    response = client.post(
        "/api/groups",
        headers=owner.headers,
        json={"name": "Cena", "description": "Gastos del sábado"},
    )
    assert response.status_code == 201, response.text
    path = f"/api/groups/{response.json()['id']}"
    for member in members:
        invited = client.post(f"{path}/members", headers=owner.headers, json={"email": member.email})
        assert invited.status_code == 201, invited.text
    return path


def detail(client, group_path, participant):
    response = client.get(group_path, headers=participant.headers)
    assert response.status_code == 200, response.text
    return response.json()


def wallet_balance(client, participant):
    response = client.get("/api/accounts/me", headers=participant.headers)
    assert response.status_code == 200, response.text
    return response.json()["balance_cents"]


def fund_wallet(client, participant, amount):
    response = client.post(
        "/api/accounts/deposits", headers=participant.headers, json={"amount_cents": amount}
    )
    assert response.status_code == 201, response.text


def settle(client, group_path, debtor, creditor, amount, key):
    return client.post(
        f"{group_path}/settlements",
        headers={**debtor.headers, "Idempotency-Key": key},
        json={"recipient_id": creditor.id, "amount_cents": amount},
    )


def add_equal_expense(client, group_path, payer, amount):
    return client.post(
        f"{group_path}/expenses",
        headers=payer.headers,
        json={"description": "Compra compartida", "mode": "equal", "total_cents": amount},
    )


def test_group_splits_exact_cents_and_settles_through_wallet(client):
    alice = register(client, "Alice")
    bob = register(client, "Bob")
    carla = register(client, "Carla")
    group_path = create_group(client, alice, bob, carla)

    equal = add_equal_expense(client, group_path, alice, 100)
    assert equal.status_code == 201, equal.text
    assert {split["user_id"]: split["amount_cents"] for split in equal.json()["splits"]} == {
        alice.id: 34,
        bob.id: 33,
        carla.id: 33,
    }

    custom = client.post(
        f"{group_path}/expenses",
        headers=bob.headers,
        json={
            "description": "Postre",
            "mode": "custom",
            "total_cents": 50,
            "splits": [
                {"user_id": alice.id, "amount_cents": 25},
                {"user_id": bob.id, "amount_cents": 1},
                {"user_id": carla.id, "amount_cents": 24},
            ],
        },
    )
    assert custom.status_code == 201, custom.text
    assert [wallet_balance(client, person) for person in (alice, bob, carla)] == [0, 0, 0]

    group = detail(client, group_path, carla)
    assert {expense["id"] for expense in group["expenses"]} == {equal.json()["id"], custom.json()["id"]}
    assert {member["id"]: member["net_cents"] for member in group["members"]} == {
        alice.id: "41",
        bob.id: "16",
        carla.id: "-57",
    }
    assert {
        (item["from_user_id"], item["to_user_id"]): item["amount_cents"] for item in group["settlements"]
    } == {(carla.id, alice.id): "41", (carla.id, bob.id): "16"}

    shortfall = settle(client, group_path, carla, alice, 41, "pay-alice")
    assert shortfall.status_code == 409, shortfall.text
    assert detail(client, group_path, carla)["settlements"] == group["settlements"]
    fund_wallet(client, carla, 200)
    wrong_amount = settle(client, group_path, carla, alice, 42, "wrong-amount")
    assert wrong_amount.status_code == 409, wrong_amount.text
    paid_alice = settle(client, group_path, carla, alice, 41, "pay-alice")
    paid_bob = settle(client, group_path, carla, bob, 16, "pay-bob")
    assert paid_alice.status_code == paid_bob.status_code == 201
    replay = settle(client, group_path, carla, alice, 41, "pay-alice")
    assert replay.status_code == 201, replay.text
    assert replay.json() == paid_alice.json()
    assert [wallet_balance(client, person) for person in (alice, bob, carla)] == [41, 16, 143]

    settled_group = detail(client, group_path, carla)
    assert all(member["net_cents"] == "0" for member in settled_group["members"])
    assert settled_group["settlements"] == []
    for creditor, amount in ((alice, 41), (bob, 16)):
        response = client.get("/api/accounts/me/transactions", headers=creditor.headers)
        assert response.status_code == 200, response.text
        [movement] = response.json()["items"]
        assert movement["group_id"] == group["id"]
        assert movement["type"] == "GROUP_SETTLEMENT"
        assert movement["direction"] == "IN"
        assert movement["counterparty_email"] == carla.email
        assert movement["amount_cents"] == amount


def test_group_permissions_and_invalid_splits(client):
    owner = register(client, "Owner")
    participant = register(client, "Participant")
    outsider = register(client, "Outsider")
    group_path = create_group(client, owner, participant)

    assert client.get(group_path).status_code == 401
    assert client.get(group_path, headers=outsider.headers).status_code == 404
    assert add_equal_expense(client, group_path, outsider, 100).status_code == 404
    assert settle(client, group_path, outsider, participant, 100, "unauthorized").status_code == 404
    assert client.get("/api/groups", headers=outsider.headers).json() == []
    shared_groups = client.get("/api/groups", headers=participant.headers).json()
    assert [item["id"] for item in shared_groups] == [detail(client, group_path, owner)["id"]]

    member_url = f"{group_path}/members"
    denied = client.post(member_url, headers=participant.headers, json={"email": outsider.email})
    duplicate = client.post(member_url, headers=owner.headers, json={"email": participant.email})
    assert denied.status_code == 403, denied.text
    assert duplicate.status_code == 409, duplicate.text

    invalid_allocations = [
        {"mode": "equal", "participant_ids": [owner.id, owner.id]},
        {"mode": "equal", "participant_ids": [outsider.id]},
        {"mode": "custom", "splits": [{"user_id": participant.id, "amount_cents": 99}]},
        {"mode": "custom", "splits": [{"user_id": participant.id, "amount_cents": -1}]},
    ]
    for allocation in invalid_allocations:
        response = client.post(
            f"{group_path}/expenses",
            headers=owner.headers,
            json={"description": "Rechazar gasto", "total_cents": 100, **allocation},
        )
        assert response.status_code == 422, response.text

    group = detail(client, group_path, owner)
    assert group["expenses"] == []
    assert group["settlements"] == []
    assert {item["id"] for item in group["members"]} == {owner.id, participant.id}


def test_concurrent_settlements_execute_only_once_even_with_different_keys(client):
    creditor = register(client, "Creditor")
    debtor = register(client, "Debtor")
    group_path = create_group(client, creditor, debtor)
    assert add_equal_expense(client, group_path, creditor, 100).status_code == 201
    fund_wallet(client, debtor, 200)
    barrier = Barrier(2, timeout=10)

    def competing_settlement(key):
        barrier.wait()
        return settle(client, group_path, debtor, creditor, 50, key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(competing_settlement, ("first-attempt", "second-attempt")))
    assert sorted(result.status_code for result in responses) == [201, 409]
    assert detail(client, group_path, debtor)["settlements"] == []
    assert wallet_balance(client, creditor) == 50
    assert wallet_balance(client, debtor) == 150
