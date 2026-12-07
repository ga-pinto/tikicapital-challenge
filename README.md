# TikiCapital

## Arranque rápido

Ejecuta estos comandos desde la raíz del repositorio. Usa Python 3.12 o superior con SQLite 3.46 o superior para ejecutar la suite completa, y Node.js 22.12 o superior.

### 1. Instalar dependencias

En PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -c "import sqlite3; print(sqlite3.sqlite_version)"

npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

En macOS o Linux, sustituye `.\.venv\Scripts\python.exe` por `.venv/bin/python` y `npm.cmd` por `npm`.

### 2. Configurar el entorno local

Crea `.env` si todavía no existe y genera un pepper aleatorio si el valor está vacío. Conserva el mismo `PASSWORD_PEPPER` mientras uses la misma base. El archivo `.env` está excluido de Git.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }

@'
from pathlib import Path
from secrets import token_urlsafe

config = Path(".env")
lines = config.read_text(encoding="utf-8").splitlines()
if "PASSWORD_PEPPER=" in lines:
    index = lines.index("PASSWORD_PEPPER=")
    lines[index] = f"PASSWORD_PEPPER={token_urlsafe(32)}"
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
'@ | .\.venv\Scripts\python.exe -
```

En Bash, usa estos comandos para preparar `.env` y pega el valor generado en `PASSWORD_PEPPER` si está vacío.

```bash
test -f .env || cp .env.example .env
.venv/bin/python -c 'from secrets import token_urlsafe; print(token_urlsafe(32))'
```

### 3. Cargar la demo y arrancar la aplicación

```powershell
.\.venv\Scripts\python.exe -m backend.seed
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --env-file .env --port 3000
```

Abre la [aplicación](http://127.0.0.1:3000/) o la [documentación de la API](http://127.0.0.1:3000/docs). La base del ejemplo se guarda en `data/tikicapital.sqlite3`.

La semilla imprime una sola vez las contraseñas locales de `ana.demo@example.test` y `bruno.demo@example.test`. Vuelve a ejecutarla para comprobar que conserva los datos. En el grupo **Plan de fin de semana**, Bruno puede liquidar a Ana un pago de **COP 3.000,00**.

Las dos cuentas demo se crean como `USER`. Para probar Insights, promueve una cuenta registrada desde la raíz y vuelve a cargar la aplicación.

```powershell
.\.venv\Scripts\python.exe -m backend.manage_admin ana.demo@example.test
```

### 4. Ejecutar las pruebas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Documentos del proyecto: [arquitectura](docs/ARQUITECTURA.md) y [plan de fases](docs/PLAN_FASES.md).

## 01. Decisiones clave

¿Qué decisiones tomé y por qué? ¿Qué alternativas consideré y qué costos acepté?

[POR COMPLETAR EN PRIMERA PERSONA]

## 02. Integridad del dinero

¿Qué puede salir mal? ¿Cómo protege el sistema los saldos y qué pruebas respaldan esas garantías?

[POR COMPLETAR EN PRIMERA PERSONA]

## 03. Alcance

¿Qué dejé fuera y por qué?

[POR COMPLETAR EN PRIMERA PERSONA]

## 04. Qué haría distinto con más tiempo

¿Qué cambiaría o reforzaría con más tiempo? ¿Por dónde empezaría?

[POR COMPLETAR EN PRIMERA PERSONA]

## 05. Qué no sé

¿Qué incertidumbres siguen abiertas y qué evidencia me falta para resolverlas?

[POR COMPLETAR EN PRIMERA PERSONA]

## 06. Supuestos

¿Qué supuestos hice y por qué?

[POR COMPLETAR EN PRIMERA PERSONA]

## 07. Uso de IA

¿Qué herramientas usé, en qué etapas y cómo trabajé con ellas? ¿Qué les pedí y qué decidí yo? ¿Cuándo se equivocó la IA o casi me llevó a un error y cómo me di cuenta?

[POR COMPLETAR EN PRIMERA PERSONA]

## 08. Aprendizajes

¿Qué fue nuevo para mí, qué me sorprendió y qué me llevo?

[POR COMPLETAR EN PRIMERA PERSONA]
