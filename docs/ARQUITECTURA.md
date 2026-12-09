# ARQUITECTURA.md — Decisiones técnicas y diseño de TikiCapital

> Consulta este documento antes de diseñar modelos o servicios. Registra en los ADR cualquier cambio de diseño con su justificación y costo, y deja constancia en la bitácora técnica.

## 1. Visión general

TikiCapital es un monolito modular local. FastAPI valida las solicitudes con Pydantic y accede a un archivo SQLite mediante el módulo `sqlite3` de Python. La interfaz React usa TypeScript y Vite. La API organiza el trabajo en autenticación, billetera, grupos y administración bajo `/api/auth`, `/api/accounts`, `/api/transfers`, `/api/groups` y `/api/admin`. [Punto de entrada](../backend/main.py)

~~~mermaid
flowchart LR
    U["Usuario o administrador"] --> UI["React + TypeScript"]
    UI -->|"fetch /api"| APP["FastAPI"]
    APP --> AUTH["Autenticación y roles"]
    APP --> W["Billetera P2P"]
    APP --> G["Grupos y liquidación"]
    APP --> A["Admin e Insights"]
    G -->|"registro de liquidación"| W
    AUTH --> DB["Database · sqlite3"]
    W --> DB
    G --> DB
    A --> DB
    DB --> S["Archivo SQLite WAL y triggers"]
    O["Operador local"] --> CLI["CLI de roles y semilla"]
    CLI --> DB
~~~

## 2. Requerimientos implementados

### Funcionales

- **Núcleo P2P.** Registro con billetera en cero, inicio y cierre de sesión, recarga simulada, transferencia entre cuentas por correo y consulta de saldo e historial con nota y contraparte. [Autenticación](../backend/auth.py) · [Billetera](../backend/wallet.py)
- **Grupos y gastos compartidos.** Crear y consultar grupos, agregar usuarios registrados como creador, registrar un gasto ya pagado, repartirlo de forma equitativa o personalizada, ver balances y confirmar una liquidación desde la billetera. [Grupos](../backend/groups.py)
- **Administración.** El perfil `ADMIN` puede consultar movimientos del sistema, métricas por día u hora y conciliación global. La gestión del rol se hace mediante un comando local. Las consultas administrativas son de solo lectura. [Admin](../backend/admin.py) · [Comando de roles](../backend/manage_admin.py) · [Vista Insights](../frontend/src/Insights.tsx)

### No funcionales

- **Integridad contable.** Montos y saldos en centavos enteros, saldo dentro de sus límites, ledger inmutable mediante triggers y reconciliación de cada billetera con sus movimientos.
- **Atomicidad y concurrencia.** Escritor único de SQLite con `BEGIN IMMEDIATE` antes de validar saldo o deuda. Inserción del movimiento, débito y crédito dentro del mismo `COMMIT`, con `ROLLBACK` si hay un fallo.
- **Credenciales y permisos.** Argon2id con salt aleatorio, HMAC-SHA-256 con pepper del entorno, sesiones Bearer revocables y comprobación del rol vigente y de la membresía en el servidor.
- **Ejecución local.** La aplicación y SQLite funcionan desde la máquina del operador. Las recargas son simuladas y el flujo de dinero prescinde de nube, pasarelas y servicios bancarios. El inicio con contraseña funciona localmente. Habilitar el acceso opcional con Google requiere conexión al proveedor. [Esquema](../backend/schema.sql) · [Transacciones](../backend/db.py) · [Punto de entrada](../backend/main.py)

## 3. Organización y patrones observados

| Ruta | Responsabilidad |
| --- | --- |
| [`backend/`](../backend/) | Punto de entrada y módulos HTTP por dominio: `auth.py`, `wallet.py`, `groups.py` y `admin.py`. Los modelos Pydantic viven junto a sus rutas y las consultas SQL junto a la regla que las usa. |
| [`backend/db.py`](../backend/db.py), [`schema.sql`](../backend/schema.sql) y [`migrations/`](../backend/migrations/) | Conexión, límites de las transacciones, esquema inicial y evolución versionada. |
| [`backend/seed.py`](../backend/seed.py) y [`manage_admin.py`](../backend/manage_admin.py) | Comandos locales para cargar una demo y gestionar roles de cuentas registradas. |
| [`backend/tests/`](../backend/tests/) | Pruebas de esquema, autenticación, billetera, grupos y admin con bases temporales y el cliente de pruebas de FastAPI. |
| [`frontend/src/`](../frontend/src/) | Pantallas de autenticación, billetera, grupos e Insights, componentes compartidos y cliente HTTP. Las vistas cargan y presentan el estado de la API. |
| [`frontend/`](../frontend/) | Entrada web y configuración de TypeScript, Vite y dependencias. |
| [`docs/`](./) | Plan y arquitectura. Las reglas de trabajo siguen en [`AGENTS.md`](../AGENTS.md). |

- **Monolito modular.** Un único punto de entrada monta routers por dominio sobre una base. Es una separación por responsabilidades dentro del mismo despliegue.
- **Inyección de dependencias de FastAPI.** `Depends` resuelve la conexión lógica a la base, la sesión autenticada y el rol administrativo. La factoría `create_app()` permite que las pruebas proporcionen ruta de base y pepper propios. [Servidor](../backend/main.py) · [Dependencias](../backend/auth.py)
- **Gestores de contexto para persistencia.** `Database.read()` y `Database.write()` delimitan lectura y escritura. `record_movement()` es una función de servicio compartida por billetera y grupos, y delega la aplicación de saldos a triggers. [Persistencia](../backend/db.py) · [Registro del ledger](../backend/wallet.py)
- **Composición de componentes y hooks.** React reutiliza `Modal`, el cliente `api()` y, dentro de Insights, el hook `useReport` para cargar reportes. [Modal](../frontend/src/Modal.tsx) · [Cliente](../frontend/src/api.ts) · [Insights](../frontend/src/Insights.tsx)

Patrones ausentes en el código actual: ORM, repositorios por entidad, MVC formal, event sourcing, CQRS con almacenes separados, bus de eventos y outbox. La fila del ledger registra origen y destino del movimiento. No existe un libro mayor de doble entrada con un asiento por lado y un catálogo de cuentas.

## 4. Flujos financieros

### Transferencia P2P

~~~mermaid
sequenceDiagram
    actor P as Persona
    participant UI as Billetera React
    participant API as FastAPI
    participant DB as SQLite
    P->>UI: Ingresa monto, destinatario y nota
    UI->>API: POST /api/transfers con Bearer e Idempotency-Key
    API->>API: Valida sesión, correo y centavos
    API->>DB: BEGIN IMMEDIATE y consulta origen y destino
    alt Destino inválido o misma cuenta
        API->>DB: ROLLBACK
        API-->>UI: Error de destino
    else Billeteras válidas
        API->>DB: Busca referencia y registra el movimiento si es nuevo
        alt Referencia idéntica
            DB-->>API: Movimiento previo
            API->>DB: COMMIT sin cambios al saldo
            API-->>UI: Movimiento original
        else Movimiento nuevo válido
            DB->>DB: Trigger valida fondos y capacidad, aplica débito y crédito
            API->>DB: COMMIT
            API-->>UI: Movimiento confirmado
        else Fondos insuficientes, conflicto de clave u otro fallo
            API->>DB: ROLLBACK
            API-->>UI: Error
        end
    end
~~~

### Gasto de grupo y liquidación

~~~mermaid
flowchart TD
    P["Miembro registra un gasto ya pagado"] --> V["Valida membresía y distribución exacta"]
    V --> W["En una escritura guarda gasto y cuotas"]
    W --> N["Calcula neto por miembro y sugiere liquidaciones"]
    N --> C["Deudor confirma destinatario e importe"]
    C --> B["BEGIN IMMEDIATE"]
    B --> R{"¿Ya existe la referencia?"}
    R -->|Sí| M{"¿Coinciden los parámetros?"}
    M -->|Sí| I["Devuelve el movimiento previo"]
    M -->|No| X["ROLLBACK"]
    R -->|No| S["Revalida deuda y crédito pendientes"]
    S --> T["Inserta GROUP_SETTLEMENT vinculado al grupo"]
    T --> F["Trigger comprueba fondos y aplica ambos saldos"]
    F --> K["COMMIT: historial y netos reflejan el pago"]
    S -->|Error| X
    T -->|Error| X
    F -->|Error| X
~~~

El registro del gasto modifica la deuda del grupo. La liquidación es el paso que mueve saldo de billetera. [Registro y liquidación](../backend/groups.py)

## 5. CRUD, validación y transacciones

| Dominio | Operaciones efectivas y controles |
| --- | --- |
| Usuarios y cuentas | El registro valida correo, nombre y contraseña. Inserta usuario, cuenta en cero y sesión en una escritura. El esquema exige correo único y una cuenta por usuario. El registro público rechaza campos extra, incluido `role`. |
| Sesiones | Iniciar sesión verifica el hash y emite un token opaco. Consultar perfil o una ruta protegida exige digest vigente. Cerrar sesión borra ese digest. |
| Ledger | Las rutas de recarga, transferencia y liquidación anexan movimientos. El monto debe ser positivo y estar dentro del máximo. El `CHECK` distingue recarga, transferencia y liquidación, e impide transferencias a la misma cuenta. Los triggers bloquean edición, borrado y reemplazo vía las conexiones de la aplicación. El historial personal muestra solo movimientos de la billetera autenticada. |
| Grupos | La API permite alta y consulta de grupos, miembros y gastos. Restringe acceso por membresía y altas de miembros por creador. Valida participantes únicos, pertenencia y suma de cuotas en el servicio. Las claves compuestas enlazan pagador, grupo, gasto y miembros. |
| Administración | Las rutas de Insights consultan datos y contrastan saldos. El comando local de roles actualiza el permiso de una cuenta existente mediante SQL parametrizado. |

Los parámetros de usuario se enlazan a consultas SQL. Para campos como el orden del listado administrativo, las opciones se limitan a valores predefinidos. El esquema usa tablas STRICT, claves foráneas, índices únicos y restricciones `CHECK`. `Database.write()` confirma con `COMMIT` tras la operación completa y ejecuta `ROLLBACK` ante una excepción. `Database.read()` abre una transacción con `query_only=ON`; el resumen administrativo usa esa misma instantánea para la métrica y la reconciliación. [Persistencia](../backend/db.py) · [Esquema](../backend/schema.sql) · [Admin](../backend/admin.py)

La API carece de edición o eliminación pública de cuentas, movimientos, gastos y grupos. Tampoco hay una ruta de reversión contable. Cada transferencia se conserva como un registro con ambas cuentas.

## 6. Decisiones arquitectónicas

### ADR-001 — FastAPI y React con TypeScript

Python y FastAPI permiten expresar las reglas de negocio y validar la frontera HTTP con Pydantic, además de generar OpenAPI a partir de las rutas. TypeScript tipa las respuestas que consume el cliente y React separa vistas, formularios y diálogos reutilizables. Vite compila los recursos que sirve FastAPI. Mantener Python y Node añade dos cadenas de herramientas y los tipos del cliente deben mantenerse alineados con el API. Un solo proceso y una base local simplifican la instalación y las pruebas de punta a punta. [Autenticación](../backend/auth.py) · [Billetera](../backend/wallet.py) · [Grupos](../backend/groups.py) · [Cliente HTTP](../frontend/src/api.ts)

### ADR-002 — Persistencia SQLite y concurrencia

- SQLite usa WAL para permitir lecturas mientras hay un escritor. Cada conexión activa `foreign_keys=ON`, `recursive_triggers=ON` y `synchronous=FULL`. Las migraciones pendientes se aplican dentro de una escritura atómica y avanzan `PRAGMA user_version`. [Conexiones y migraciones](../backend/db.py)
- Las escrituras adquieren el bloqueo con `BEGIN IMMEDIATE` antes de consultar saldo o deuda. SQLite permite un escritor a la vez para toda la base. El bloqueo cubre desde las verificaciones hasta el `COMMIT` o `ROLLBACK`. Las consultas usan una transacción de solo lectura para obtener una vista consistente. [Límites de transacción](../backend/db.py)
- El costo de la serialización es la espera bajo contención. La conexión configura un tiempo de espera de diez segundos. Si SQLite devuelve `SQLITE_BUSY`, la API responde HTTP 503 con `Retry-After: 1`. [Manejo de errores](../backend/main.py)

### ADR-003 — Centavos enteros y ledger inmutable

- Se usa COP y cada monto individual se guarda como entero en centavos. Las tablas `STRICT` y los `CHECK` acotan el saldo entre 0 y 9.000.000.000.000 centavos. Ese máximo permite enviar los importes individuales como números enteros exactos en JSON. [Restricciones del esquema](../backend/schema.sql)
- Una fila de `transactions` representa los dos lados de una transferencia. El trigger verifica fondos, capacidad en destino y orden de aplicación antes de actualizar las billeteras. Si falla una actualización, se revierte el movimiento completo. La recarga simulada registra el destino y usa un origen nulo para representar la entrada de fondos al sistema. [Trigger contable](../backend/schema.sql)
- El saldo persistido agiliza la consulta y puede reconciliarse como entradas menos salidas de su cuenta. Cada cambio debe aplicar un movimiento posterior al `last_transaction_id` de la billetera. Los triggers protegen la inmutabilidad del historial y comprueban la correspondencia entre el movimiento y el nuevo saldo. Mantener saldo e historial requiere actualizar ambos dentro de la misma transacción. [Esquema contable](../backend/schema.sql) · [Pruebas de integridad](../backend/tests/test_db.py)

### ADR-004 — Contraseñas y sesiones revocables

- El backend aplica HMAC-SHA-256 a la contraseña con `PASSWORD_PEPPER` del entorno antes de pasarla a Argon2id. Argon2id genera un salt aleatorio por hash. El pepper queda fuera de SQLite y el arranque exige al menos 32 bytes. Para volver a verificar las contraseñas existentes, el backend necesita el mismo pepper con el que se registraron. [Credenciales](../backend/auth.py) · [Configuración de arranque](../backend/main.py)
- El registro crea usuario, billetera en cero y sesión dentro de una transacción. El token Bearer se genera con 32 bytes aleatorios y vence a las ocho horas. SQLite guarda su digest SHA-256. Cada solicitud autenticada consulta el digest y su vencimiento. Cerrar sesión elimina la fila y emitir otra sesión depura las vencidas. Las respuestas de registro, inicio de sesión y perfil usan `Cache-Control: no-store`. La revocación inmediata de solicitudes futuras requiere una consulta por solicitud. El salt evita que dos contraseñas iguales compartan hash. El pepper dificulta verificar contraseñas con una copia aislada de la base. Argon2id impone un costo de memoria y CPU en cada verificación, y conservar el pepper pasa a ser parte de la operación local. [Sesiones](../backend/auth.py) · [Migración](../backend/migrations/002_sessions.sql) · [Pruebas](../backend/tests/test_auth.py)
- Registro y búsquedas de destinatarios comparten la normalización de correo. Las respuestas de validación conservan únicamente la ubicación, el tipo y el mensaje del error para evitar devolver el dato enviado. [Normalización](../backend/auth.py) · [Validación HTTP](../backend/main.py)

### ADR-005 — Gastos y movimientos de billetera

Solo el creador incorpora usuarios registrados a su grupo. Un miembro registra un gasto que declara haber pagado y la aplicación crea sus cuotas en una sola escritura. La declaración modifica el balance neto del grupo. Una liquidación posterior reutiliza el registro de movimientos de la billetera y guarda el `group_id` y una nota en el historial. El vínculo corresponde al grupo porque el neto puede combinar varios gastos. [Flujos de grupo](../backend/groups.py) · [Historial](../backend/wallet.py)

### ADR-006 — Reparto exacto y liquidación por balance neto

- El reparto equitativo usa `divmod(total_cents, cantidad_de_participantes)` y asigna un centavo de residuo por ID ascendente. Una cuota puede ser cero si el gasto tiene menos centavos que participantes. En el reparto personalizado, la API exige participantes únicos del grupo y una suma igual al total. Las claves foráneas compuestas también vinculan pagador, gasto y cuotas con su grupo. [Reparto](../backend/groups.py) · [Claves foráneas](../backend/schema.sql)
- El neto de cada miembro suma gastos pagados y liquidaciones enviadas, y resta cuotas y liquidaciones recibidas. Se calcula a partir de los registros dentro de la transacción con enteros de Python. Como el acumulado puede exceder el rango entero seguro de JavaScript, los netos y los importes sugeridos viajan como cadenas de centavos. Derivarlos de los registros evita mantener un segundo saldo, a cambio de recorrer los movimientos del grupo. [Cálculo de balances](../backend/groups.py)
- Las sugerencias emparejan deudores y acreedores en orden ascendente por ID. El método es reproducible y puede requerir más pagos que un optimizador global. Para una liquidación nueva, la API verifica que el importe esté dentro de la deuda del emisor y del crédito pendiente del destinatario. La verificación y el movimiento de billeteras ocurren en la misma transacción que comprueba fondos y capacidad en destino. [Sugerencias y liquidación](../backend/groups.py) · [Pruebas de grupos](../backend/tests/test_groups.py)

### ADR-007 — Reintentos de operaciones monetarias

Recargas, transferencias y liquidaciones aceptan `Idempotency-Key`. Cuando se envía una clave, la referencia del movimiento se deriva con SHA-256 del ID de usuario y la clave. El alcance es el usuario y abarca los tres tipos de operación. Una repetición con los mismos parámetros devuelve el movimiento registrado, incluso si su estado actual ya impediría ejecutarlo. Reutilizar una clave para una operación distinta da HTTP 409 al comprobar el movimiento previo. Las solicitudes sin clave reciben una referencia nueva. La garantía requiere conservar la clave y reenviar el mismo contenido. [Registro de movimientos](../backend/wallet.py) · [Liquidación](../backend/groups.py) · [Pruebas de reintentos](../backend/tests/test_wallet.py)

### ADR-008 — Cliente local y manejo de datos

- Cuando existe `frontend/dist/index.html`, FastAPI sirve la interfaz en `/` y los archivos compilados en `/assets`, en el mismo origen que la API. El archivo `frontend/public/favicon.ico` se copia durante la compilación y FastAPI lo ofrece en `/favicon.ico` si está presente. En desarrollo, Vite reenvía `/api` a `127.0.0.1:8765`. Esto permite usar una sola configuración de rutas de API en el cliente. [Servidor](../backend/main.py) · [Proxy de desarrollo](../frontend/vite.config.ts)
- El cliente guarda el token Bearer en `sessionStorage`, por lo que una recarga en la misma pestaña conserva la sesión mientras siga vigente. Al recibir HTTP 401 en una solicitud autenticada o al cerrar sesión, elimina el token de esa pestaña. La clave de idempotencia vive en la memoria de la página y se conserva ante errores de red o del servidor para repetir una solicitud idéntica. Una recarga de la página inicia esa memoria de nuevo. [Sesión de la interfaz](../frontend/src/App.tsx) · [Solicitudes HTTP](../frontend/src/api.ts)
- La conversión de importes usa `BigInt` para mantener exactitud entre pesos y centavos. Al liquidar, la interfaz muestra destinatario y monto antes de confirmar. Si una sugerencia supera el máximo por operación, la interfaz propone una liquidación parcial de hasta ese máximo. [Conversión de importes](../frontend/src/api.ts) · [Confirmación de liquidación](../frontend/src/Groups.tsx)

- La vista de billetera consulta saldo y los cinco movimientos recientes al confirmar una operación, al actualizar manualmente y cada cinco segundos mientras la página está visible. Al volver a la pestaña consulta de nuevo. Un contador de lectura impide que una respuesta atrasada sobrescriba datos de una lectura posterior. El historial completo usa un diálogo con páginas de 30 y el cursor `before_id` del endpoint existente. [Billetera](../frontend/src/Wallet.tsx) · [Historial](../frontend/src/WalletHistory.tsx)

### ADR-009 — Acceso administrativo y análisis del ledger

- La migración 003 añade `users.role` con valores `USER` y `ADMIN`, valor predeterminado `USER` y una restricción `CHECK`. Aplica el valor predeterminado a los usuarios existentes y conserva sus saldos, movimientos y sesiones. El registro público rechaza el campo `role`. Solo un operador local con acceso a SQLite cambia el rol mediante el comando de gestión. El costo es que la administración de roles requiere acceso a la máquina. [Migración de roles](../backend/migrations/003_admin.sql) · [Comando local](../backend/manage_admin.py)
- La dependencia del router autentica la sesión y lee el rol vigente de SQLite en cada solicitud. La API devuelve HTTP 401 si falta una sesión válida y 403 si el rol es `USER`. La interfaz muestra Insights a partir del perfil autenticado, mientras que la autorización efectiva vive en el backend. Las respuestas exitosas usan `Cache-Control: no-store`. [Autorización](../backend/auth.py) · [Router](../backend/admin.py)
- Las consultas reutilizan `transactions`. Una transferencia cuenta como una operación y su importe se suma una vez al volumen. Para evitar desbordes de SQLite y de los enteros seguros de JavaScript, Python acumula los montos como enteros y la API devuelve los agregados monetarios como cadenas de centavos. El ticket promedio se redondea al centavo más cercano, con los empates hacia arriba. El volumen y el conteo permiten reconstruir el cociente exacto. Para un grupo de cero operaciones, el ticket es `null`.
- La reconciliación compara cada saldo actual con entradas menos salidas de la billetera en todo el ledger. Sigue siendo global cuando se filtra el resumen. Las métricas y la reconciliación del resumen se calculan bajo la misma vista de lectura de SQLite. Un índice por fecha e ID ayuda al filtrado temporal y a ordenar el listado. Leer los registros y reconciliar bajo demanda mantiene simple la escritura contable, a cambio de recorrer el ledger completo al reconciliar. [Consultas y reconciliación](../backend/admin.py) · [Pruebas administrativas](../backend/tests/test_admin.py)

#### Contrato de consultas administrativas

Los tres endpoints aceptan `date_from` y `date_to` (días ISO inclusivos), `hour_from` y `hour_to` (horas 0–23 inclusivas), `type`, `account_id` (origen o destino), `group_id` y `min_amount_cents` / `max_amount_cents` (límites inclusivos). Las fechas y horas se interpretan en UTC. Una franja con hora inicial superior a la final cruza la medianoche. Los días seleccionados siguen acotando sus extremos. Los tipos válidos son `DEPOSIT`, `TRANSFER` y `GROUP_SETTLEMENT`.

| Endpoint | Resultado |
| --- | --- |
| `GET /api/admin/transactions` | Movimientos en orden `asc` o `desc` por fecha e ID. `limit` de 1 a 100 (predeterminado 30), `offset` desde 0 y `next_offset` para avanzar. Las páginas son lecturas independientes y una escritura intermedia puede desplazar el offset. |
| `GET /api/admin/insights/timeseries` | Buckets no vacíos ordenados en UTC con `granularity=day\|hour`. Cada bucket incluye conteo, volumen, ticket promedio y desglose de los tres tipos. |
| `GET /api/admin/insights/summary` | Conteo, volumen y desglose filtrados, además de una reconciliación global con el número de cuentas verificadas, ambas sumas y detalle de discrepancias. |

Para promover una cuenta previamente registrada, ejecutar `.venv/bin/python -m backend.manage_admin usuario@ejemplo.com` desde la raíz. El comando respeta `DATABASE_PATH` (entorno o `.env`) y acepta `--database PATH` para indicar otro archivo. Usar `--role USER` para revocar el acceso. Las sesiones iniciadas con contraseña respetan el nuevo rol en la siguiente solicitud protegida. Las iniciadas con Google conservan permisos `USER` durante toda la sesión.

### ADR-010 — Semilla local idempotente

La semilla opera en una transacción de escritura y reutiliza el hash de credenciales, el registro de movimientos y el cálculo de cuotas. Una referencia reservada del ledger identifica la carga confirmada. Una ejecución posterior conserva usuarios, deudas y billeteras, incluso si el grupo ya liquidó el gasto. Una colisión de correo revierte toda la carga. El comando imprime contraseñas aleatorias solo al crear las dos cuentas `USER`. Esto evita distribuir credenciales comunes y requiere guardar esa salida para iniciar sesión más adelante. La promoción a `ADMIN` queda en el comando local de roles. [Semilla](../backend/seed.py) · [Gestión de roles](../backend/manage_admin.py)

### ADR-011 — Inicio opcional con Google para billeteras existentes

- La pantalla de inicio ofrece el botón de Google Identity Services cuando se configura el cliente web. Para vincularlo, un usuario `USER` entra primero con su contraseña, abre **Vincular Google** desde la billetera y vuelve a confirmar la contraseña. La migración 004 vincula un `sub` de Google con un `users.id` mediante dos restricciones de unicidad. El dueño puede elegir una cuenta de Google con otro correo. El correo de TikiCapital sigue identificando los destinos de las transferencias. El piloto cubre la vinculación y el acceso a billeteras existentes. El alta con Google y la desvinculación quedan pendientes. [Interfaz](../frontend/src/GoogleSignIn.tsx) · [Migración](../backend/migrations/004_google_sign_in.sql)
- FastAPI exige el origen configurado en las solicitudes de escritura. Emite un desafío de cinco minutos, ligado a una cookie `HttpOnly`, `SameSite=Strict` y `Secure` para HTTPS. SQLite guarda los digests y consume el desafío en una escritura atómica. En la vinculación también exige la misma sesión de contraseña que obtuvo el desafío. La biblioteca `google-auth` verifica la firma, el emisor, la audiencia y el vencimiento del ID token. El servidor comprueba el `nonce`, utiliza el `sub` y revalida la sesión, la contraseña vigente y el rol antes de escribir el vínculo. La consulta a Google ocurre fuera de las escrituras SQLite. [Backend](../backend/google_auth.py) · [Verificación del ID token](https://developers.google.com/identity/gsi/web/guides/verify-google-id-token)
- El acceso con Google emite el mismo tipo de sesión opaca y revocable del ADR-004. SQLite registra el método de acceso, con `PASSWORD` para sesiones anteriores a la migración. Un inicio con Google exige rol `USER`. Una sesión de Google ya emitida mantiene permisos `USER` si el operador promueve al usuario más adelante. Solo el `sub` se conserva como identificación externa. La disponibilidad de Google y el mantenimiento del cliente OAuth son costos de la opción adicional. La sesión de TikiCapital conserva el almacenamiento en el navegador descrito en el ADR-008. [Emisión y autorización](../backend/auth.py) · [Pruebas](../backend/tests/test_google_auth.py)

| Endpoint | Resultado |
| --- | --- |
| `GET /api/auth/google/config` | ID público del cliente si Google está habilitado, o `null`. |
| `POST /api/auth/google/challenge` | Devuelve el `nonce` y establece la cookie del navegador. Con un Bearer de contraseña genera el desafío de vinculación. Sin Bearer genera el de inicio de sesión. |
| `GET /api/auth/google/link` | Consulta si el usuario autenticado tiene una identidad vinculada y si su sesión permite vincularla. |
| `POST /api/auth/google/link` | Consume el `nonce` y vincula la identidad tras verificar el ID token, la sesión de contraseña y la contraseña actual. |
| `POST /api/auth/google/login` | Consume el `nonce` y emite una sesión local para una identidad previamente vinculada. |

#### Activación local

1. En Google Cloud, crea un cliente OAuth de tipo **Aplicación web** y registra el origen de TikiCapital en **Orígenes de JavaScript autorizados**. Para la compilación servida por FastAPI en el puerto 3000, usa `http://localhost:3000`. Si el proyecto limita el acceso a usuarios de prueba, autoriza la cuenta que usarás. El flujo usa el ID público del cliente y un popup. [Configuración de Google](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid)
2. Añade estas variables a `.env`, junto con tu `PASSWORD_PEPPER` actual. Para Vite, usa el origen con el puerto donde el navegador abre el frontend. Un origen de despliegue necesita HTTPS.

   ```dotenv
   GOOGLE_CLIENT_ID=tu-id-de-cliente-web.apps.googleusercontent.com
   GOOGLE_LOGIN_ORIGIN=http://localhost:3000
   ```

3. Desde la raíz, instala la nueva dependencia y compila e inicia el servidor. Abre exactamente `http://localhost:3000` para que coincida con el origen autorizado.

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
   npm --prefix frontend run build
   .\.venv\Scripts\python.exe -m uvicorn backend.main:app --env-file .env --port 3000
   ```

4. Entra con tu contraseña, pulsa **Vincular Google** en la billetera, confirma tu contraseña y elige la cuenta de Google. Cierra sesión y usa **Continuar con Google** en el login. Deja `GOOGLE_CLIENT_ID` vacío para desactivar el acceso con Google.

## 7. Modelo de datos implementado

| Tabla | Datos y restricciones principales |
| --- | --- |
| `users` | ID, correo único normalizado, nombre, hash de contraseña, rol y fecha de registro. |
| `accounts` | ID, usuario único, saldo en centavos, último ID de movimiento aplicado y fecha de actualización. |
| `transactions` | ID, referencia única, cuentas de origen y destino, monto, tipo, nota, grupo opcional y fecha. Los tipos son `DEPOSIT`, `TRANSFER` y `GROUP_SETTLEMENT`. Solo una recarga tiene origen nulo. |
| `shared_groups` | ID, nombre, descripción opcional, creador y fecha. |
| `group_members` | Grupo, usuario y fecha de incorporación. Clave primaria compuesta `(group_id, user_id)`. |
| `group_expenses` | ID, grupo, miembro pagador, descripción, total en centavos y fecha. |
| `expense_splits` | Gasto, grupo, miembro y cuota en centavos. Clave primaria compuesta `(expense_id, user_id)`. |
| `sessions` | Digest del token como clave primaria, usuario, vencimiento como segundos Unix y método de autenticación. |
| `google_identities` | `sub` verificado de Google y usuario local, ambos únicos. |
| `google_login_challenges` | Digest del desafío, digest de la cookie del navegador, vencimiento y digest de la sesión para vincular. |

[Esquema inicial](../backend/schema.sql) · [Migración de sesiones](../backend/migrations/002_sessions.sql) · [Migración de roles](../backend/migrations/003_admin.sql) · [Migración de Google](../backend/migrations/004_google_sign_in.sql)

## 8. Límites y cobertura de integridad

| Qué cubre el código | Límite actual |
| --- | --- |
| Sobregiros, límites de saldo, escrituras concurrentes, rollback tras fallo dentro de una transferencia e inmutabilidad del ledger. [Pruebas de DB](../backend/tests/test_db.py) · [Pruebas de billetera](../backend/tests/test_wallet.py) | SQLite permite un escritor por archivo. Hay espera acotada y respuesta 503 por contención. No se midió la capacidad bajo carga sostenida ni se probaron cortes abruptos de proceso o de energía. |
| Repetición de recarga, transferencia y liquidación con la misma clave de idempotencia. | La clave es opcional en la API y vive en memoria en el navegador. Tras recargar o volver a iniciar sesión puede perderse y duplicar una operación cuyo resultado quedó incierto. Crear un gasto carece de clave idempotente y un reintento puede duplicar una deuda. |
| Cuotas exactas en el servicio y liquidaciones que vuelven a verificar deuda, crédito y fondos. [Pruebas de grupos](../backend/tests/test_groups.py) | Las restricciones SQL validan relaciones y rangos por fila. La suma de cuotas depende del servicio y puede quedar inconsistente si se escribe en la base fuera de ese flujo. |
| La conciliación administrativa detecta descuadres entre ledger y saldos guardados, aun si los descuadres se compensan en el total. [Pruebas de admin](../backend/tests/test_admin.py) | La conciliación se ejecuta a petición. No hay alertas automáticas, verificación de obligaciones de grupo, detección de operaciones duplicadas correctamente asentadas, respaldo/restauración automatizados ni flujo de corrección contable. |
| Separación de credenciales, sesiones y permisos de rol. | El perfil del proyecto es local. El código carece de limitación de intentos de inicio de sesión y de rotación automatizada del pepper. Quien tenga acceso de escritura al archivo SQLite puede cambiar datos fuera de la API. |

El esquema STRICT requiere SQLite 3.37 o superior. La prueba de inmutabilidad usa el literal SQL `3000`, compatible con SQLite anterior a 3.46. [Prueba de inmutabilidad](../backend/tests/test_db.py)

## 9. Bitácora de cambios técnicos

- **Inicialización.** Se definieron el monolito local, las garantías ACID, el uso de salt y pepper y la separación entre gastos y liquidaciones.
- **Fase 1.** Se eligieron SQLite WAL, tablas `STRICT`, centavos enteros y un ledger inmutable. Se verificaron inicialización, sobregiros y rollback.
- **Fase 2.** Se agregaron las sesiones en la segunda migración y las claves de idempotencia para recargas y transferencias. Se acotó el cursor del historial al rango de SQLite y se unificó la normalización de correos.
- **Fase 3.** Se implementaron reparto determinista, netos derivados de los registros y liquidaciones vinculadas al grupo. Una prueba comprobó que dos solicitudes simultáneas con claves distintas solo liquidan una vez la misma deuda.
- **Fase 4.** FastAPI pasó a servir el frontend compilado. El cliente conserva la sesión por pestaña y confirma el destino y monto antes de liquidar. La suite reconcilió cuatro billeteras tras 32 transferencias ejecutadas por tandas concurrentes. Se comprobó la demo en Chromium en escritorio y móvil.
- **Mantenimiento documental.** Se cotejaron los ADR con el esquema, la API, la interfaz y las pruebas. Se documentaron el bloqueo efectivo de SQLite, el alcance de las claves idempotentes, el modelo de sesiones y el cálculo de balances de grupo.
- **Fase 4.5.** Se agregó acceso por rol, un comando local de administración y consultas de solo lectura con agrupación temporal y reconciliación por cuenta. Se probó la migración desde la versión 2, los códigos 401 y 403, el cálculo por encima del límite entero seguro de JavaScript y la detección de diferencias que se anulan en el saldo agregado.
- **Fases 4.6 y 4.7.** Se organizaron los documentos bajo `docs/`, se incorporó el escenario local de demo y se ajustaron navegación, historial y presentación de tablas a pantallas más estrechas. Las tablas mantienen sus encabezados y roles accesibles.
