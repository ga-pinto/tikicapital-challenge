"""Asigna o revoca el rol administrador de un usuario registrado."""

import argparse
import os
import sqlite3
from pathlib import Path

from dotenv import dotenv_values

from backend.auth import normalize_email
from backend.db import DEFAULT_DATABASE_PATH, Database


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email", metavar="EMAIL", help="correo del usuario registrado")
    parser.add_argument("--database", type=Path, metavar="PATH", help="ruta al archivo SQLite")
    parser.add_argument("--role", choices=("USER", "ADMIN"), default="ADMIN")
    args = parser.parse_args()

    try:
        email = normalize_email(args.email)
    except ValueError as error:
        parser.error(str(error))

    path = args.database
    if path is None:
        configured_path = os.getenv("DATABASE_PATH")
        if configured_path is None:
            configured_path = dotenv_values(".env").get("DATABASE_PATH")
        path = Path(configured_path if configured_path is not None else DEFAULT_DATABASE_PATH)
    if not path.is_file():
        parser.exit(1, f"No se encontró el archivo de base de datos {path}.\n")

    database = Database(path)
    try:
        database.initialize()
        with database.write() as connection:
            updated = connection.execute(
                "UPDATE users SET role = ? WHERE email = ?", (args.role, email)
            ).rowcount
    except (OSError, RuntimeError, sqlite3.Error) as error:
        parser.exit(1, f"No se pudo actualizar el rol. {error}\n")
    if updated == 0:
        parser.exit(1, "No se encontró un usuario registrado con ese correo.\n")

    print(f"La cuenta {email} tiene el rol {args.role}.")


if __name__ == "__main__":
    main()
