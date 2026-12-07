import hashlib
import hmac
import secrets

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from backend.main import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(
        database_path=tmp_path / "auth.sqlite3",
        password_pepper=secrets.token_urlsafe(32),
    )
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def register(client, email="Alicia@example.test", password="frase-segura-de-prueba"):
    return client.post(
        "/api/auth/register",
        json={"email": email, "full_name": " Alicia Pérez ", "password": password},
    )


def bearer(access_token):
    return {"Authorization": f"Bearer {access_token}"}


def test_registration_creates_zero_balance_wallet_and_stores_hashed_credentials(client):
    password = "frase-segura-de-prueba"
    response = register(client, password=password)
    duplicate = register(client, "  ALICIA@example.TEST  ", password)
    second = register(client, "benito@example.test", password)

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    assert duplicate.status_code == 409
    assert second.status_code == 201
    session = response.json()
    assert session["token_type"] == "bearer"
    assert session["user"] == {
        "id": 1,
        "email": "alicia@example.test",
        "full_name": "Alicia Pérez",
        "role": "USER",
    }

    with client.app.state.db.read() as connection:
        password_hashes = connection.execute("SELECT password_hash FROM users ORDER BY id").fetchall()
        balances = connection.execute("SELECT balance_cents FROM accounts ORDER BY id").fetchall()
        session_hashes = {row[0] for row in connection.execute("SELECT token_hash FROM sessions")}

    first_hash, second_hash = (row[0] for row in password_hashes)
    assert first_hash.startswith("$argon2id$")
    assert second_hash.startswith("$argon2id$")
    assert first_hash.split("$")[4] != second_hash.split("$")[4]
    peppered = hmac.digest(client.app.state.password_pepper.encode(), password.encode(), "sha256")
    assert PasswordHasher().verify(first_hash, peppered)
    assert [row[0] for row in balances] == [0, 0]
    assert len(session_hashes) == 2
    assert hashlib.sha256(session["access_token"].encode()).hexdigest() in session_hashes


def test_login_profile_and_logout(client):
    original_headers = bearer(register(client).json()["access_token"])
    credentials = {"email": "ALICIA@example.test", "password": "frase-segura-de-prueba"}

    assert client.get("/api/auth/me").status_code == 401
    invalid_password = client.post("/api/auth/login", json={**credentials, "password": "incorrecta"})
    unknown_account = client.post("/api/auth/login", json={**credentials, "email": "nadie@example.test"})
    assert invalid_password.status_code == unknown_account.status_code == 401
    assert invalid_password.json() == unknown_account.json()

    login = client.post("/api/auth/login", json=credentials)
    assert login.status_code == 200
    new_headers = bearer(login.json()["access_token"])
    assert original_headers != new_headers
    assert client.get("/api/auth/me", headers=new_headers).json() == login.json()["user"]
    assert client.post("/api/auth/logout", headers=new_headers).status_code == 204
    assert client.get("/api/auth/me", headers=new_headers).status_code == 401
    assert client.get("/api/auth/me", headers=original_headers).status_code == 200


def test_expired_sessions_are_rejected_and_removed_on_login(client):
    headers = bearer(register(client).json()["access_token"])
    with client.app.state.db.write() as connection:
        connection.execute("UPDATE sessions SET expires_at = 1")

    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.post("/api/auth/logout", headers=headers).status_code == 401
    login = client.post(
        "/api/auth/login",
        json={"email": "alicia@example.test", "password": "frase-segura-de-prueba"},
    )
    assert login.status_code == 200
    with client.app.state.db.read() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_registration_rolls_back_user_and_wallet_when_session_cannot_be_saved(client):
    with client.app.state.db.write() as connection:
        connection.execute("""
            CREATE TRIGGER reject_session BEFORE INSERT ON sessions
            BEGIN SELECT RAISE(ABORT, 'test_session_failure'); END
        """)

    assert register(client).status_code == 500
    with client.app.state.db.read() as connection:
        assert connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0


def test_invalid_registration_never_echoes_password(client):
    password = "frase-privada-de-prueba"
    response = client.post(
        "/api/auth/register", json={"email": "sin-arroba", "password": password}
    )

    assert response.status_code == 422
    assert password not in response.text
