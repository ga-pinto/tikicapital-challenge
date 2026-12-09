import json
import secrets
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Barrier
from time import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from google.auth import crypt, jwt
from google.auth.exceptions import GoogleAuthError

from backend import google_auth
from backend.main import create_app


GOOGLE = "/api/auth/google"
CLIENT_ID = "test-google-client.apps.googleusercontent.com"
ORIGIN = "http://testserver"
PASSWORD = "frase-local-para-prueba-42"
EMAIL = "persona@example.test"
SUBJECT = "test-google-subject"


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_LOGIN_ORIGIN", raising=False)
    return create_app(database_path=tmp_path / "test.sqlite3", password_pepper=secrets.token_urlsafe(32))


@pytest.fixture
def client(app):
    with TestClient(app) as http:
        yield http


@pytest.fixture
def google_settings(app):
    settings = google_auth.GoogleSettings(client_id=CLIENT_ID, origin=ORIGIN)
    app.dependency_overrides[google_auth.get_google_settings] = lambda: settings


@pytest.fixture
def credentials(google_settings, monkeypatch):
    claims = {}

    def verify(credential, client_id):
        assert client_id == CLIENT_ID
        if credential not in claims:
            raise ValueError("Credencial de prueba inválida")
        return claims[credential]

    monkeypatch.setattr(google_auth, "verify_google_credential", verify)
    return claims


def generate_signing_key():
    # Existing google-auth releases use cryptography or depend on python-rsa.
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
    except ImportError:
        import rsa

        public_key, private_key = rsa.newkeys(2048)
        return crypt.RSASigner.from_string(private_key.save_pkcs1()), public_key.save_pkcs1().decode()

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return crypt.RSASigner.from_string(private_pem), public_pem.decode()


@pytest.fixture(scope="module")
def signing_key():
    return generate_signing_key()


def sign_google_token(signer, nonce, **claims):
    now = int(time())
    payload = {
        "sub": SUBJECT,
        "nonce": nonce,
        "aud": CLIENT_ID,
        "iss": "https://accounts.google.com",
        "iat": now - 60,
        "exp": now + 60,
        **claims,
    }
    return jwt.encode(signer, payload, key_id="ephemeral-google-test-key").decode()


def bearer(session):
    return {"Authorization": f"Bearer {session['access_token']}"}


def register(client, email=EMAIL):
    response = client.post(
        "/api/auth/register",
        json={"email": email, "full_name": "Persona de prueba", "password": PASSWORD},
    )
    assert response.status_code == 201, response.text
    return response.json()


def mint_test_credential(client, credentials, *, sub=SUBJECT, email=EMAIL, token_nonce=None, session=None):
    headers = {"Origin": ORIGIN}
    if session is not None:
        headers.update(bearer(session))
    starts_without_cookie = not client.cookies
    response = client.post(f"{GOOGLE}/challenge", headers=headers, json={})
    assert response.status_code == 200, response.text
    if starts_without_cookie:
        assert "httponly" in response.headers["set-cookie"].lower()
    nonce = response.json()["nonce"]
    assert isinstance(nonce, str) and nonce
    credential = secrets.token_urlsafe(32)
    credentials[credential] = {
        "sub": sub,
        "nonce": nonce if token_nonce is None else token_nonce,
        "email": email,
        "email_verified": True,
        "aud": CLIENT_ID,
        "iss": "https://accounts.google.com",
    }
    return {"credential": credential, "nonce": nonce}


def link(client, credentials, session, *, password=PASSWORD, sub=SUBJECT):
    attempt = mint_test_credential(client, credentials, sub=sub, session=session)
    return client.post(
        f"{GOOGLE}/link",
        headers={**bearer(session), "Origin": ORIGIN},
        json={**attempt, "password": password},
    )


def google_login(client, credentials, **claims):
    return client.post(
        f"{GOOGLE}/login",
        headers={"Origin": ORIGIN},
        json=mint_test_credential(client, credentials, **claims),
    )


def promote(client, session):
    with client.app.state.db.write() as connection:
        connection.execute("UPDATE users SET role = 'ADMIN' WHERE id = ?", (session["user"]["id"],))


def test_password_registration_and_login_work_with_google_disabled(client):
    config = client.get(f"{GOOGLE}/config")
    assert config.status_code == 200
    assert config.json() == {"client_id": None}
    original = register(client)
    login = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert login.status_code == 200
    assert login.json()["user"] == original["user"]
    assert login.json()["access_token"] != original["access_token"]


def test_linked_google_subject_logs_into_existing_wallet_and_can_log_out(client, credentials):
    assert client.get(f"{GOOGLE}/config").json() == {"client_id": CLIENT_ID}
    original = register(client)
    profile = client.get(f"{GOOGLE}/link", headers=bearer(original))
    assert profile.json() == {"linked": False, "can_link": True}
    deposit = client.post("/api/accounts/deposits", headers=bearer(original), json={"amount_cents": 501})
    assert deposit.status_code == 201, deposit.text
    linked = link(client, credentials, original)
    assert linked.status_code == 204, linked.text
    assert client.get(f"{GOOGLE}/link", headers=bearer(original)).json()["linked"] is True

    response = google_login(client, credentials, email="cambio-correo@example.test")
    assert response.status_code == 200, response.text
    session = response.json()
    assert session["user"] == original["user"]
    assert session["token_type"] == "bearer"
    assert session["access_token"] != original["access_token"]
    headers = bearer(session)
    assert client.get("/api/accounts/me", headers=headers).json()["balance_cents"] == 501
    assert client.post("/api/auth/logout", headers=headers).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/auth/me", headers=bearer(original)).status_code == 200


def test_google_login_does_not_link_by_email_or_create_local_users(client, credentials):
    register(client)
    assert google_login(client, credentials).status_code == 401
    assert google_login(client, credentials, email="sin-registro@example.test").status_code == 401
    with client.app.state.db.read() as connection:
        assert connection.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1


def test_link_requires_local_password_and_google_subject_has_one_owner(client, credentials):
    original = register(client)
    second = register(client, "segunda@example.test")
    nonce = mint_test_credential(client, credentials)
    anonymous = client.post(f"{GOOGLE}/link", headers={"Origin": ORIGIN}, json={**nonce, "password": PASSWORD})
    assert anonymous.status_code == 401
    denied = link(client, credentials, original, password="clave-incorrecta")
    assert denied.status_code == 400, denied.text
    assert google_login(client, credentials).status_code == 401

    assert link(client, credentials, original).status_code == 204
    assert link(client, credentials, original).status_code == 204
    assert link(client, credentials, original, sub="other-subject").status_code == 409
    conflict = link(client, credentials, second)
    assert conflict.status_code == 409, conflict.text
    assert google_login(client, credentials).json()["user"]["id"] == original["user"]["id"]


def test_google_sessions_never_grant_admin_after_local_promotion(client, credentials):
    password_session = register(client)
    assert link(client, credentials, password_session).status_code == 204
    response = google_login(client, credentials)
    assert response.status_code == 200, response.text
    google_session = response.json()
    assert client.get(f"{GOOGLE}/link", headers=bearer(google_session)).json() == {
        "linked": True,
        "can_link": False,
    }
    pending_link = mint_test_credential(client, credentials, sub="another-subject", session=password_session)

    promote(client, password_session)
    google_profile = client.get("/api/auth/me", headers=bearer(google_session))
    assert google_profile.status_code == 200, google_profile.text
    assert google_profile.json()["role"] == "USER"
    assert client.get("/api/admin/transactions", headers=bearer(google_session)).status_code == 403
    assert client.get("/api/admin/transactions", headers=bearer(password_session)).status_code == 200
    denied_link = client.post(
        f"{GOOGLE}/link",
        headers={**bearer(password_session), "Origin": ORIGIN},
        json={**pending_link, "password": PASSWORD},
    )
    assert denied_link.status_code == 403, denied_link.text
    assert google_login(client, credentials).status_code == 403


def test_google_requests_require_matching_origin(client, credentials):
    original = register(client)
    assert client.post(f"{GOOGLE}/challenge", json={}).status_code == 403
    assert client.post(
        f"{GOOGLE}/challenge", headers={"Origin": "http://different.example.test"}, json={}
    ).status_code == 403
    assert client.post(
        f"{GOOGLE}/challenge", headers={"Origin": ORIGIN, "Authorization": "Bearer invalido"}, json={},
    ).status_code == 401
    attempt = mint_test_credential(client, credentials)
    assert client.post(f"{GOOGLE}/login", json=attempt).status_code == 403
    assert client.post(
        f"{GOOGLE}/link",
        headers={**bearer(original), "Origin": "http://different.example.test"},
        json={**attempt, "password": PASSWORD},
    ).status_code == 403


def test_google_token_must_be_valid_and_its_nonce_match_the_challenge(client, credentials):
    original = register(client)
    assert link(client, credentials, original).status_code == 204
    wrong_nonce = mint_test_credential(client, credentials, token_nonce=secrets.token_urlsafe(32))
    headers = {"Origin": ORIGIN}
    response = client.post(f"{GOOGLE}/login", headers=headers, json=wrong_nonce)
    assert response.status_code == 400, response.text

    invalid_token = mint_test_credential(client, credentials)
    invalid_token["credential"] = secrets.token_urlsafe(32)
    response = client.post(f"{GOOGLE}/login", headers=headers, json=invalid_token)
    assert response.status_code == 400, response.text
    assert invalid_token["credential"] not in response.text


@pytest.mark.parametrize("invalid", [None, "signature", "audience", "issuer", "expiry"])
def test_google_auth_verifies_signed_id_token(invalid, signing_key, monkeypatch):
    signer, public_key = signing_key
    certificate_body = json.dumps({"ephemeral-google-test-key": public_key}).encode()

    def fetch_certificates(request, url, method, **options):
        assert url.startswith("https://www.googleapis.com/")
        assert method == "GET"
        return SimpleNamespace(status=200, data=certificate_body)

    monkeypatch.setattr(google_auth.google_requests.Request, "__call__", fetch_certificates)
    claims = {}
    if invalid == "signature":
        signer, _ = generate_signing_key()
    if invalid == "audience":
        claims["aud"] = "another-google-client.apps.googleusercontent.com"
    if invalid == "issuer":
        claims["iss"] = "https://unrelated.example.test"
    if invalid == "expiry":
        claims["exp"] = int(time()) - 1
    nonce = secrets.token_urlsafe(32)
    credential = sign_google_token(signer, nonce, **claims)

    if invalid is None:
        decoded = google_auth.verify_google_credential(credential, CLIENT_ID)
        assert (decoded["sub"], decoded["nonce"]) == (SUBJECT, nonce)
    else:
        with pytest.raises((ValueError, GoogleAuthError)):
            google_auth.verify_google_credential(credential, CLIENT_ID)


def test_google_certificate_outage_leaves_password_login_available(client, google_settings, signing_key, monkeypatch):
    signer, _ = signing_key

    def unavailable_certificates(request, url, method, **options):
        return SimpleNamespace(status=503)

    monkeypatch.setattr(google_auth.google_requests.Request, "__call__", unavailable_certificates)
    original = register(client)
    headers = {"Origin": ORIGIN}
    challenge = client.post(f"{GOOGLE}/challenge", headers=headers, json={})
    assert challenge.status_code == 200, challenge.text
    nonce = challenge.json()["nonce"]
    response = client.post(
        f"{GOOGLE}/login", headers=headers, json={"nonce": nonce, "credential": sign_google_token(signer, nonce)},
    )
    assert response.status_code == 503, response.text
    local = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert local.status_code == 200, local.text
    assert local.json()["user"] == original["user"]


def test_expired_google_challenge_is_rejected(client, credentials):
    original = register(client)
    assert link(client, credentials, original).status_code == 204
    attempt = mint_test_credential(client, credentials)
    with client.app.state.db.write() as connection:
        connection.execute("UPDATE google_login_challenges SET expires_at = 1")
    response = client.post(f"{GOOGLE}/login", headers={"Origin": ORIGIN}, json=attempt)
    assert response.status_code == 400, response.text


def test_google_challenge_is_bound_to_login_or_specific_link_session(client, credentials):
    original = register(client)
    secondary = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).json()
    origin = {"Origin": ORIGIN}

    for_login = mint_test_credential(client, credentials)
    wrong_action = client.post(
        f"{GOOGLE}/link", headers={**origin, **bearer(original)}, json={**for_login, "password": PASSWORD},
    )
    assert wrong_action.status_code == 400, wrong_action.text

    for_link = mint_test_credential(client, credentials, session=original)
    wrong_action = client.post(f"{GOOGLE}/login", headers=origin, json=for_link)
    assert wrong_action.status_code == 400, wrong_action.text

    for_link = mint_test_credential(client, credentials, session=original)
    wrong_session = client.post(
        f"{GOOGLE}/link", headers={**origin, **bearer(secondary)}, json={**for_link, "password": PASSWORD},
    )
    assert wrong_session.status_code == 400, wrong_session.text
    assert client.get(f"{GOOGLE}/link", headers=bearer(original)).json()["linked"] is False
    assert link(client, credentials, original).status_code == 204


def test_google_nonce_is_bound_to_browser_and_only_accepted_once(client, credentials):
    original = register(client)
    assert link(client, credentials, original).status_code == 204
    attempt = mint_test_credential(client, credentials)
    headers = {"Origin": ORIGIN}
    with closing(TestClient(client.app)) as second_browser:
        elsewhere = second_browser.post(f"{GOOGLE}/login", headers=headers, json=attempt)
    assert elsewhere.status_code == 400, elsewhere.text
    assert client.post(f"{GOOGLE}/login", headers=headers, json=attempt).status_code == 200
    assert client.post(f"{GOOGLE}/login", headers=headers, json=attempt).status_code == 400


def test_concurrent_google_login_creates_one_session_for_one_nonce(client, credentials):
    original = register(client)
    assert link(client, credentials, original).status_code == 204
    attempt = mint_test_credential(client, credentials)
    request = client.build_request("POST", f"{GOOGLE}/login")
    headers = {"Origin": ORIGIN, "Cookie": request.headers["cookie"]}
    ready = Barrier(2, timeout=10)

    def concurrent_login():
        ready.wait()
        return client.post(f"{GOOGLE}/login", headers=headers, json=attempt)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [pool.submit(concurrent_login) for _ in range(2)]
        assert sorted(result.result().status_code for result in (first, second)) == [200, 400]
    with client.app.state.db.read() as connection:
        assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 2


def test_google_migration_preserves_legacy_admin_session_and_wallet(tmp_path):
    path = tmp_path / "before-google.sqlite3"
    backend = Path(__file__).resolve().parents[1]
    token = secrets.token_urlsafe(32)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        for name in ("schema.sql", "migrations/002_sessions.sql", "migrations/003_admin.sql"):
            connection.executescript((backend / name).read_text(encoding="utf-8"))
        connection.execute("PRAGMA user_version = 3")
        connection.execute(
            "INSERT INTO users (id, email, full_name, password_hash, role) VALUES (7, ?, 'Existente', 'hash', 'ADMIN')",
            (EMAIL,),
        )
        connection.execute("INSERT INTO accounts (id, user_id) VALUES (11, 7)")
        connection.execute(
            """
            INSERT INTO transactions (reference_code, to_account_id, amount_cents, type)
            VALUES ('migracion-google', 11, 333, 'DEPOSIT')
            """
        )
        connection.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, 7, ?)",
            (sha256(token.encode("ascii")).hexdigest(), int(time()) + 600),
        )

    app = create_app(database_path=path, password_pepper=secrets.token_urlsafe(32))
    with TestClient(app) as client:
        with client.app.state.db.read() as connection:
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
        headers = bearer({"access_token": token})
        assert client.get("/api/auth/me", headers=headers).json()["role"] == "ADMIN"
        assert client.get("/api/accounts/me", headers=headers).json()["balance_cents"] == 333
        ledger = client.get("/api/admin/transactions", headers=headers)
        assert ledger.status_code == 200, ledger.text
        assert [row["reference_code"] for row in ledger.json()["items"]] == ["migracion-google"]
