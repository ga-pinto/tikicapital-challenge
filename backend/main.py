import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend import admin, auth, google_auth, groups, wallet
from backend.db import DEFAULT_DATABASE_PATH, Database


def create_app(
    database_path: str | Path | None = None, password_pepper: str | None = None
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        pepper = password_pepper if password_pepper is not None else os.getenv("PASSWORD_PEPPER")
        if not pepper or len(pepper.encode()) < 32:
            raise RuntimeError("Configura PASSWORD_PEPPER con al menos 32 bytes.")
        app.state.password_pepper = pepper
        app.state.google_settings = google_auth.load_google_settings()
        path = database_path if database_path is not None else os.getenv(
            "DATABASE_PATH", DEFAULT_DATABASE_PATH
        )
        app.state.db = Database(path)
        app.state.db.initialize()
        yield

    app = FastAPI(title="TikiCapital", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        # Los errores nunca regresan el valor recibido (puede ser una contraseña).
        errors = [
            {key: item[key] for key in ("loc", "type", "msg")}
            for item in error.errors()
        ]
        return JSONResponse({"detail": errors}, status_code=422)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request: Request, error: sqlite3.OperationalError):
        if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
            return JSONResponse(
                {"detail": "La base de datos está ocupada. Intenta de nuevo."},
                status_code=503,
                headers={"Retry-After": "1"},
            )
        raise error

    app.include_router(auth.router, prefix="/api")
    app.include_router(google_auth.router, prefix="/api")
    app.include_router(wallet.router, prefix="/api")
    app.include_router(groups.router, prefix="/api")
    app.include_router(admin.router, prefix="/api")
    frontend = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if (frontend / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        def web_client():
            return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-cache"})

        favicon = frontend / "favicon.ico"
        if favicon.is_file():
            @app.get("/favicon.ico", include_in_schema=False)
            def web_icon():
                return FileResponse(favicon, media_type="image/vnd.microsoft.icon")

    return app


app = create_app()
