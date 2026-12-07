# TikiCapital
[![CI](https://github.com/ga-pinto/tikicapital-challenge/actions/workflows/main.yml/badge.svg?branch=main)](https://github.com/ga-pinto/tikicapital-challenge/actions/workflows/main.yml)
[Video demo](https://youtu.be/ibSQ4iqLaWE)
## Arranque rápido

Ejecutar estos comandos desde la raíz del repositorio. Usando Python 3.12 o superior con SQLite 3.46 o superior para ejecutar la suite completa, y Node.js 22.12 o superior.

### 1. Instalar dependencias

En PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
.\.venv\Scripts\python.exe -c "import sqlite3; print(sqlite3.sqlite_version)"

npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
```

En macOS o Linux: `.\.venv\Scripts\python.exe` por `.venv/bin/python` y `npm.cmd` por `npm`.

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

La semilla imprime una sola vez las contraseñas locales de `ana.demo@example.test` y `bruno.demo@example.test`. Conserva los datos. En el grupo **Plan de fin de semana**, Bruno puede liquidar a Ana un pago de **COP 3.000,00**.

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

Primero definí el alcance, la arquitectura y el plan por fases. Quería trabajar con un enfoque AI-first, así que dejé por escrito qué tenía que respetar la IA y cómo íbamos a comprobar cada avance. Eso implicó dedicar tiempo a mantener el plan al día y a revisar lo que se iba generando. [Plan de fases](docs/PLAN_FASES.md)

Elegí un monolito modular con FastAPI en el backend y React con TypeScript en el frontend. Para el tamaño del reto, me permitía mantener separados los módulos de billetera, grupos y administración y probarlos en una sola aplicación. El stack tenía documentación y ejemplos que podía usar para revisar las sugerencias de la IA. FastAPI también me dio la documentación OpenAPI para probar las rutas desde /docs. [Arquitectura](docs/ARQUITECTURA.md)

Elegí SQLite para poder ejecutar todo en local sin configurar otro servidor. PostgreSQL habría añadido preparación y operación. Note que SQLite admite un solo escritor por archivo y que las escrituras se ponen en fila cuando coinciden. [Conexiones y transacciones](backend/db.py)

## 02. Integridad del dinero

Guardé el dinero como centavos enteros para evitar errores de punto flotante (sobretodo en este reto). Al transferir, el backend abre una transacción con BEGIN IMMEDIATE antes de consultar las billeteras. Un trigger comprueba los fondos y aplica el débito y el crédito al insertar el movimiento. Si falla un paso, el `ROLLBACK` revierte la operación completa. El historial queda protegido contra cambios y borrados. [Esquema contable](backend/schema.sql) y [Transacciones](backend/db.py)

Un envío también puede quedar confirmado aunque el cliente pierda la respuesta. Si el cliente reintenta con la misma `Idempotency-Key` y los mismos datos, recibe el movimiento original. Si reutiliza la clave con datos distintos, la API responde 409. Esa protección depende de que el cliente conserve la clave. En el navegador actual queda en memoria mientras la página siga abierta. [Registro de movimientos](backend/wallet.py) y [Cliente HTTP](frontend/src/api.ts)

Probé el flujo en la aplicación, revisé /docs y ejecuté las 43 pruebas. La suite cubre dos transferencias que compiten por el mismo saldo, un fallo después del débito, reintentos y la suma exacta de cuotas en un gasto de grupo. Pydantic valida tipos y rangos en la API. Las consultas enlazan los datos como parámetros de SQLite, separados del texto SQL. [Pruebas de billetera](backend/tests/test_wallet.py) y [Pruebas de grupos](backend/tests/test_groups.py)

## 03. Alcance

Dejé fuera los pagos reales, la conexión a servicios bancarios y el despliegue en la nube. Quería concentrarme en los movimientos internos y en poder probarlos en mi máquina. El ledger guarda una fila por movimiento con la cuenta de origen y la de destino. Un libro contable formal con cuentas contables y asientos separados quedó fuera del alcance. [Arquitectura](docs/ARQUITECTURA.md)

La aplicación usa sesiones de ocho horas que se pueden revocar al cerrar sesión. Distingue los roles USER y ADMIN, y la promoción se hace localmente. Dejé fuera la separación obligatoria entre cuentas administrativas y de uso diario, así como la delegación de permisos dentro de un grupo. Hoy quien crea el grupo es quien puede añadir participantes. [Gestión de roles](backend/manage_admin.py) y [Grupos](backend/groups.py)

## 04. Qué haría distinto con más tiempo

Empezaría por medir cómo responde SQLite cuando aumenta la concurrencia y por ampliar las pruebas de casos borde. Si la espera por el bloqueo se vuelve un límite, evaluaría PostgreSQL y repetiría las pruebas de sobregiro, reintento y reversión sobre esa base.

También separaría las cuentas de administración de las cuentas de uso diario y permitiría al creador del grupo delegar tareas concretas, como añadir participantes. Cada persona seguiría confirmando los pagos que salen de su propia billetera.

## 05. Qué no sé

Todavía no sé cómo diseñaría y probaría una integración con una pasarela real. Me falta entender cómo confirmar el pago con el proveedor y cómo cuadrar el saldo si la respuesta se pierde o llega más de una vez. Tampoco sé cuánta carga concurrente sostenida aguanta esta implementación. Las pruebas me dan evidencia de integridad en escenarios concretos y me falta medir la capacidad.

## 06. Supuestos

- Trabajé con una sola moneda, COP, y con recargas simuladas. Eso me permitió probar los flujos completos con cuentas de prueba.
- Para enviar dinero asumí que el destinatario ya está registrado y que su correo basta para identificarlo dentro de la app. Las transferencias a la propia cuenta y los saldos negativos se rechazan como reglas de negocio.
- En los grupos asumí que quien registra un gasto ya lo pagó. El registro refleja una deuda entre los participantes y el dinero se mueve cuando alguien confirma la liquidación.
- Partí de un uso local con poca concurrencia. Con esa premisa elegí SQLite y dejé la medición de carga sostenida para más adelante.
- Un ADMIN tiene acceso de lectura a todo el componente de insights, sin restricciones.
- 
## 07. Uso de IA

Usé Gemini durante la planeación para ordenar los lineamientos del reto. Yo decidí las funcionalidades, el alcance y cómo quería organizar el proyecto. Con Codex fui implementando y probando por fases en un entorno separado. La IA generó buena parte del código y yo revisé el comportamiento, probé la app y pedí correcciones cuando algo quedaba distinto de lo que esperaba.

Un error concreto fue que Codex dejó 3_000 dentro de un SELECT en la prueba de inmutabilidad del historial. Detecté el literal en la consulta y pedí cambiarlo a 3000. El separador es válido en Python. SQLite lo acepta en SQL desde la versión 3.46. En una versión anterior, la prueba se detiene antes de llegar al trigger. Después del cambio pasaron las 43 pruebas y comprobamos los tres casos de inmutabilidad con SQLite 3.44.2. [Prueba de inmutabilidad](backend/tests/test_db.py) y [Registro de compatibilidad](docs/PLAN_FASES.md)

## 08. Aprendizajes

Aprendí cómo combinar un salt distinto por cada hash de contraseña con un pepper secreto guardado fuera de la base. También entendí por qué conviene probar las migraciones con datos existentes. Al migrar una base anterior puedo comprobar que se conservan las cuentas, los saldos y el historial. [Autenticación](backend/auth.py) y [Migraciones](backend/db.py)

Me llevo la utilidad de trabajar en un entorno separado y por fases. El caso de 3_000 me mostró que una prueba puede fallar por el entorno antes de llegar a la regla que quiero verificar. Quiero seguir practicando cómo diseñar casos borde y comprobar que las pruebas fallan por la razón que espero.
