"""Registro, credenciales y sesiones locales."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from typing import Annotated, Literal

from argon2 import PasswordHasher, Type
from argon2.exceptions import VerifyMismatchError
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from .db import Database

router = APIRouter(prefix="/auth", tags=["auth"])
SESSION_TTL_SECONDS = 8 * 60 * 60
PASSWORD_HASHER = PasswordHasher(type=Type.ID)
DUMMY_HASH = PASSWORD_HASHER.hash(secrets.token_bytes(32))
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")


def normalize_email(value: str) -> str:
    try:
        email = validate_email(value.strip(), check_deliverability=False, test_environment=True)
    except EmailNotValidError as error:
        raise ValueError("Escribe un correo electrónico válido.") from error
    return email.normalized.casefold()


Email = Annotated[str, StringConstraints(max_length=320), AfterValidator(normalize_email)]
FullName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Credentials(BaseModel):
    email: Email
    password: SecretStr = Field(min_length=1, max_length=128)


class Registration(Credentials):
    model_config = ConfigDict(extra="forbid")

    full_name: FullName
    password: SecretStr = Field(min_length=8, max_length=128)


class User(BaseModel):
    id: int
    email: str
    full_name: str
    role: Literal["USER", "ADMIN"]


class Session(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    user: User


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_password_pepper(request: Request) -> str:
    return request.app.state.password_pepper


Db = Annotated[Database, Depends(get_db)]
Pepper = Annotated[str, Depends(get_password_pepper)]
BearerCredentials = Annotated[
    HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
]


def unauthorized(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=message,
        headers={"WWW-Authenticate": "Bearer"},
    )


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def get_token_hash(credentials: BearerCredentials) -> str:
    if credentials is None or not TOKEN_PATTERN.fullmatch(credentials.credentials):
        raise unauthorized("Inicia sesión para continuar.")
    return token_hash(credentials.credentials)


TokenHash = Annotated[str, Depends(get_token_hash)]


def password_material(password: SecretStr, pepper: str) -> bytes:
    return hmac.digest(pepper.encode("utf-8"), password.get_secret_value().encode("utf-8"), "sha256")


def verify_password(password: SecretStr, pepper: str, hashed: str) -> bool:
    try:
        return PASSWORD_HASHER.verify(hashed, password_material(password, pepper))
    except VerifyMismatchError:
        return False


def issue_session(
    connection: sqlite3.Connection, user: User, *, method: Literal["PASSWORD", "GOOGLE"] = "PASSWORD"
) -> Session:
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    connection.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at, auth_method) VALUES (?, ?, ?, ?)",
        (token_hash(token), user.id, now + SESSION_TTL_SECONDS, method),
    )
    return Session(access_token=token, user=user)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(data: Registration, database: Db, pepper: Pepper, response: Response) -> Session:
    hashed = PASSWORD_HASHER.hash(password_material(data.password, pepper))
    with database.write() as connection:
        row = connection.execute(
            """
            INSERT INTO users (email, full_name, password_hash) VALUES (?, ?, ?)
            ON CONFLICT(email) DO NOTHING RETURNING id, email, full_name, role
            """,
            (data.email, data.full_name, hashed),
        ).fetchone()
        if row is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Ese correo ya está registrado.")
        user = User.model_validate(dict(row))
        connection.execute("INSERT INTO accounts (user_id) VALUES (?)", (user.id,))
        session = issue_session(connection, user)
    response.headers["Cache-Control"] = "no-store"
    return session


@router.post("/login")
def login(data: Credentials, database: Db, pepper: Pepper, response: Response) -> Session:
    with database.read() as connection:
        row = connection.execute(
            "SELECT id, password_hash FROM users WHERE email = ?", (data.email,)
        ).fetchone()
    hashed = row["password_hash"] if row is not None else DUMMY_HASH
    if not verify_password(data.password, pepper, hashed) or row is None:
        raise unauthorized("Correo o contraseña incorrectos.")
    with database.write() as connection:
        profile = connection.execute(
            "SELECT id, email, full_name, role FROM users WHERE id = ? AND password_hash = ?",
            (row["id"], hashed),
        ).fetchone()
        if profile is None:
            raise unauthorized("Correo o contraseña incorrectos.")
        user = User.model_validate(dict(profile))
        session = issue_session(connection, user)
    response.headers["Cache-Control"] = "no-store"
    return session


def current_user(database: Db, hashed: TokenHash) -> User:
    with database.read() as connection:
        row = connection.execute(
            """
            SELECT users.id, users.email, users.full_name,
                   CASE sessions.auth_method WHEN 'GOOGLE' THEN 'USER' ELSE users.role END AS role
              FROM sessions JOIN users ON users.id = sessions.user_id
             WHERE sessions.token_hash = ? AND sessions.expires_at > ?
            """,
            (hashed, int(time.time())),
        ).fetchone()
    if row is None:
        raise unauthorized("La sesión venció o ya no es válida.")
    return User.model_validate(dict(row))


AuthenticatedUser = Annotated[User, Depends(current_user)]


def require_admin(user: AuthenticatedUser) -> User:
    if user.role != "ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Se requiere acceso de administrador.")
    return user


@router.get("/me")
def me(user: AuthenticatedUser, response: Response) -> User:
    response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(database: Db, hashed: TokenHash) -> Response:
    with database.write() as connection:
        result = connection.execute(
            "DELETE FROM sessions WHERE token_hash = ? AND expires_at > ?",
            (hashed, int(time.time())),
        )
        if result.rowcount == 0:
            raise unauthorized("La sesión venció o ya no es válida.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
