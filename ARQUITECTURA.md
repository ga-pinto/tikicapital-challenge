# ARQUITECTURA.md — Decisiones técnicas y diseño de TikiCapital

> Consulta este documento antes de diseñar modelos o servicios. Registra en los ADR cualquier cambio de diseño con su justificación y costo, y deja constancia en la bitácora técnica.

## 1. Visión general

TikiCapital es un monolito modular local. FastAPI valida las solicitudes con Pydantic y accede a un archivo SQLite mediante el módulo `sqlite3` de Python. La interfaz React usa TypeScript y Vite. La API organiza el trabajo en autenticación, billetera y grupos bajo `/api/auth`, `/api/accounts`, `/api/transfers` y `/api/groups`. [Punto de entrada](backend/main.py)

## 2. Decisiones arquitectónicas

### ADR-001 — FastAPI y React con TypeScript

Un solo proceso de aplicación y una base local simplifican la ejecución del reto y las pruebas de punta a punta. Los módulos de backend comparten la misma persistencia y la misma lógica para registrar movimientos. El tipado estricto de Pydantic valida los montos recibidos y TypeScript describe las respuestas que usa la interfaz. Esta estructura escala como una sola aplicación. [Autenticación](backend/auth.py) · [Billetera](backend/wallet.py) · [Grupos](backend/groups.py) · [Cliente HTTP](frontend/src/api.ts)

### ADR-002 — Persistencia SQLite y concurrencia

- SQLite usa WAL para permitir lecturas mientras hay un escritor. Cada conexión activa `foreign_keys=ON`, `recursive_triggers=ON` y `synchronous=FULL`. Las migraciones pendientes se aplican dentro de una escritura atómica y avanzan `PRAGMA user_version`. [Conexiones y migraciones](backend/db.py)
- Las escrituras adquieren el bloqueo con `BEGIN IMMEDIATE` antes de consultar saldo o deuda. SQLite permite un escritor a la vez para toda la base. El bloqueo cubre desde las verificaciones hasta el `COMMIT` o `ROLLBACK`. Las consultas usan una transacción de solo lectura para obtener una vista consistente. [Límites de transacción](backend/db.py)
- El costo de la serialización es la espera bajo contención. La conexión configura un tiempo de espera de diez segundos. Si SQLite devuelve `SQLITE_BUSY`, la API responde HTTP 503 con `Retry-After: 1`. [Manejo de errores](backend/main.py)

### ADR-003 — Centavos enteros y ledger inmutable

- Se usa COP y cada monto individual se guarda como entero en centavos. Las tablas `STRICT` y los `CHECK` acotan el saldo entre 0 y 9.000.000.000.000 centavos. Ese máximo permite enviar los importes individuales como números enteros exactos en JSON. [Restricciones del esquema](backend/schema.sql)
- Una fila de `transactions` representa los dos lados de una transferencia. El trigger verifica fondos, capacidad en destino y orden de aplicación antes de actualizar las billeteras. Si falla una actualización, se revierte el movimiento completo. La recarga simulada registra el destino y usa un origen nulo para representar la entrada de fondos al sistema. [Trigger contable](backend/schema.sql)
- El saldo persistido agiliza la consulta y puede reconciliarse como entradas menos salidas de su cuenta. Cada cambio debe aplicar un movimiento posterior al `last_transaction_id` de la billetera. Los triggers protegen la inmutabilidad del historial y comprueban la correspondencia entre el movimiento y el nuevo saldo. Mantener saldo e historial requiere actualizar ambos dentro de la misma transacción. [Esquema contable](backend/schema.sql) · [Pruebas de integridad](backend/tests/test_db.py)

### ADR-004 — Contraseñas y sesiones revocables

- El backend aplica HMAC-SHA-256 a la contraseña con `PASSWORD_PEPPER` del entorno antes de pasarla a Argon2id. Argon2id genera un salt aleatorio por hash. El pepper queda fuera de SQLite y el arranque exige al menos 32 bytes. Para volver a verificar las contraseñas existentes, el backend necesita el mismo pepper con el que se registraron. [Credenciales](backend/auth.py) · [Configuración de arranque](backend/main.py)
- El registro crea usuario, billetera en cero y sesión dentro de una transacción. El token Bearer se genera con 32 bytes aleatorios y vence a las ocho horas. SQLite guarda su digest SHA-256. Cada solicitud autenticada consulta el digest y su vencimiento. Cerrar sesión elimina la fila y emitir otra sesión depura las vencidas. Las respuestas de registro, inicio de sesión y perfil usan `Cache-Control: no-store`. La revocación inmediata de solicitudes futuras requiere una consulta por solicitud. [Sesiones](backend/auth.py) · [Migración](backend/migrations/002_sessions.sql) · [Pruebas](backend/tests/test_auth.py)
- Registro y búsquedas de destinatarios comparten la normalización de correo. Las respuestas de validación conservan únicamente la ubicación, el tipo y el mensaje del error para evitar devolver el dato enviado. [Normalización](backend/auth.py) · [Validación HTTP](backend/main.py)

### ADR-005 — Gastos y movimientos de billetera

Solo el creador incorpora usuarios registrados a su grupo. Un miembro registra un gasto que declara haber pagado y la aplicación crea sus cuotas en una sola escritura. La declaración modifica el balance neto del grupo. Una liquidación posterior reutiliza el registro de movimientos de la billetera y guarda el `group_id` y una nota en el historial. El vínculo corresponde al grupo porque el neto puede combinar varios gastos. [Flujos de grupo](backend/groups.py) · [Historial](backend/wallet.py)

### ADR-006 — Reparto exacto y liquidación por balance neto

- El reparto equitativo usa `divmod(total_cents, cantidad_de_participantes)` y asigna un centavo de residuo por ID ascendente. Una cuota puede ser cero si el gasto tiene menos centavos que participantes. En el reparto personalizado, la API exige participantes únicos del grupo y una suma igual al total. Las claves foráneas compuestas también vinculan pagador, gasto y cuotas con su grupo. [Reparto](backend/groups.py) · [Claves foráneas](backend/schema.sql)
- El neto de cada miembro suma gastos pagados y liquidaciones enviadas, y resta cuotas y liquidaciones recibidas. Se calcula a partir de los registros dentro de la transacción con enteros de Python. Como el acumulado puede exceder el rango entero seguro de JavaScript, los netos y los importes sugeridos viajan como cadenas de centavos. Derivarlos de los registros evita mantener un segundo saldo, a cambio de recorrer los movimientos del grupo. [Cálculo de balances](backend/groups.py)
- Las sugerencias emparejan deudores y acreedores en orden ascendente por ID. El método es reproducible y puede requerir más pagos que un optimizador global. Para una liquidación nueva, la API verifica que el importe esté dentro de la deuda del emisor y del crédito pendiente del destinatario. La verificación y el movimiento de billeteras ocurren en la misma transacción que comprueba fondos y capacidad en destino. [Sugerencias y liquidación](backend/groups.py) · [Pruebas de grupos](backend/tests/test_groups.py)

### ADR-007 — Reintentos de operaciones monetarias

Recargas, transferencias y liquidaciones aceptan `Idempotency-Key`. Cuando se envía una clave, la referencia del movimiento se deriva con SHA-256 del ID de usuario y la clave. El alcance es el usuario y abarca los tres tipos de operación. Una repetición con los mismos parámetros devuelve el movimiento registrado, incluso si su estado actual ya impediría ejecutarlo. Reutilizar una clave para una operación distinta da HTTP 409 al comprobar el movimiento previo. Las solicitudes sin clave reciben una referencia nueva. La garantía requiere conservar la clave y reenviar el mismo contenido. [Registro de movimientos](backend/wallet.py) · [Liquidación](backend/groups.py) · [Pruebas de reintentos](backend/tests/test_wallet.py)

### ADR-008 — Cliente local y manejo de datos

- Cuando existe `frontend/dist/index.html`, FastAPI sirve la interfaz en `/` y los archivos compilados en `/assets`, en el mismo origen que la API. En desarrollo, Vite reenvía `/api` a `127.0.0.1:8765`. Esto permite usar una sola configuración de rutas de API en el cliente. [Servidor](backend/main.py) · [Proxy de desarrollo](frontend/vite.config.ts)
- El cliente guarda el token Bearer en `sessionStorage`, por lo que una recarga en la misma pestaña conserva la sesión mientras siga vigente. Al recibir HTTP 401 en una solicitud autenticada o al cerrar sesión, elimina el token de esa pestaña. La clave de idempotencia vive en la memoria de la página y se conserva ante errores de red o del servidor para repetir una solicitud idéntica. Una recarga de la página inicia esa memoria de nuevo. [Sesión de la interfaz](frontend/src/App.tsx) · [Solicitudes HTTP](frontend/src/api.ts)
- La conversión de importes usa `BigInt` para mantener exactitud entre pesos y centavos. Al liquidar, la interfaz muestra destinatario y monto antes de confirmar. Si una sugerencia supera el máximo por operación, la interfaz propone una liquidación parcial de hasta ese máximo. [Conversión de importes](frontend/src/api.ts) · [Confirmación de liquidación](frontend/src/Groups.tsx)

## 3. Modelo de datos implementado

| Tabla | Datos y restricciones principales |
| --- | --- |
| `users` | ID, correo único normalizado, nombre, hash de contraseña y fecha de registro. |
| `accounts` | ID, usuario único, saldo en centavos, último ID de movimiento aplicado y fecha de actualización. |
| `transactions` | ID, referencia única, cuentas de origen y destino, monto, tipo, nota, grupo opcional y fecha. Los tipos son `DEPOSIT`, `TRANSFER` y `GROUP_SETTLEMENT`. Solo una recarga tiene origen nulo. |
| `shared_groups` | ID, nombre, descripción opcional, creador y fecha. |
| `group_members` | Grupo, usuario y fecha de incorporación. Clave primaria compuesta `(group_id, user_id)`. |
| `group_expenses` | ID, grupo, miembro pagador, descripción, total en centavos y fecha. |
| `expense_splits` | Gasto, grupo, miembro y cuota en centavos. Clave primaria compuesta `(expense_id, user_id)`. |
| `sessions` | Digest del token como clave primaria, usuario y vencimiento como segundos Unix. |

[Esquema inicial](backend/schema.sql) · [Migración de sesiones](backend/migrations/002_sessions.sql)

## 4. Bitácora de cambios técnicos

- **Inicialización.** Se definieron el monolito local, las garantías ACID, el uso de salt y pepper y la separación entre gastos y liquidaciones.
- **Fase 1.** Se eligieron SQLite WAL, tablas `STRICT`, centavos enteros y un ledger inmutable. Se verificaron inicialización, sobregiros y rollback.
- **Fase 2.** Se agregaron las sesiones en la segunda migración y las claves de idempotencia para recargas y transferencias. Se acotó el cursor del historial al rango de SQLite y se unificó la normalización de correos.
- **Fase 3.** Se implementaron reparto determinista, netos derivados de los registros y liquidaciones vinculadas al grupo. Una prueba comprobó que dos solicitudes simultáneas con claves distintas solo liquidan una vez la misma deuda.
- **Fase 4.** FastAPI pasó a servir el frontend compilado. El cliente conserva la sesión por pestaña y confirma el destino y monto antes de liquidar. La suite reconcilió cuatro billeteras tras 32 transferencias ejecutadas por tandas concurrentes. Se comprobó la demo en Chromium en escritorio y móvil.
- **Mantenimiento documental.** Se cotejaron los ADR con el esquema, la API, la interfaz y las pruebas. Se documentaron el bloqueo efectivo de SQLite, el alcance de las claves idempotentes, el modelo de sesiones y el cálculo de balances de grupo.
