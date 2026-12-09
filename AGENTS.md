# AGENTS.md — Instrucciones Globales y Contexto para Codex

Este archivo define el contexto maestro del proyecto **TikiCapital**, las reglas estrictas de negocio y el protocolo sobre cómo debes leer, ejecutar y actualizar los archivos `docs/PLAN_FASES.md` y `docs/ARQUITECTURA.md` durante todo el desarrollo.

---

## 1. Contexto Global del Proyecto
- **Proyecto:** TikiCapital (Reto Técnico Practicantes 2027 - HabiCapital).
- **Objetivo:** Construir un sistema P2P para mover dinero entre personas de forma rápida, con contexto y sin pasar por fricciones bancarias tradicionales, resolviendo tanto el núcleo transaccional como un módulo diferencial tipo *Tricount* (cuentas y gastos compartidos en grupo).
- **Filosofía técnica (Regla no negociable):** **"Esto es plata. Tu sistema no puede perder un peso."** Toda operación financiera debe garantizar atomicidad, consistencia, aislamiento y durabilidad (ACID), trazabilidad inmutable (ledger/movimientos) y manejo seguro de concurrencia.
- **Entorno de ejecución:** Aplicación y base locales, con recargas simuladas. La opción de inicio con Google usa un proveedor externo y se habilita por configuración.
- **Stack vigente**
  - Backend en Python con FastAPI y el módulo estándar `sqlite3`. Frontend en React/TypeScript con Vite.
  - SQLite local en WAL, claves foráneas activas, tablas STRICT y migraciones por `PRAGMA user_version`.
  - Moneda COP con montos y saldos en centavos enteros. Los balances acumulados de grupo cruzan la API como cadenas de centavos y el cliente usa `BigInt`.
  - Argon2id con salt por hash y HMAC-SHA-256 con `PASSWORD_PEPPER` antes del hash. Sesiones Bearer opacas y revocables con digest en SQLite.

### Aprendizajes que guían cambios futuros

- Iniciar `BEGIN IMMEDIATE` antes de leer saldo, deuda o crédito para autorizar una escritura. Reutilizar el servicio de movimientos y los triggers para modificar saldos y registrar el historial en la misma transacción.
- Mantener separadas las cuotas de un gasto y la liquidación. Las cuotas crean deuda de grupo. La liquidación revalida deuda y crédito bajo el mismo bloqueo de escritura que protege el débito y crédito de billetera.
- Usar `Idempotency-Key` en recargas, transferencias y liquidaciones reintentadas. La interfaz conserva la clave ante una respuesta incierta mientras permanece abierta la misma página.
- Normalizar correos con el mismo validador en registro y búsquedas. Validar el rango de los identificadores que llegan a SQLite antes de ejecutar consultas. Omitir los valores recibidos al devolver errores de autenticación o validación que puedan exponer credenciales.
- Proteger las consultas administrativas con el rol vigente en SQLite. Mantenerlas de solo lectura y distinguir las métricas filtradas de la reconciliación global contra saldos actuales.
- Vincular Google por el `sub` verificado, con contraseña y sesión local vigente. Consumir el desafío de un solo uso ligado al navegador y a la sesión que inicia una vinculación. La sesión local emitida tras autenticar con Google conserva permisos efectivos `USER`, aunque después se promueva la cuenta en SQLite.
- Al agregar reportes, mantener los acumulados monetarios en enteros Python y enviarlos como cadenas de centavos. Usar UTC para límites y buckets temporales.
- Cargar datos de prueba con `python -m backend.seed`. La semilla reutiliza el ledger, conserva las operaciones posteriores y crea cuentas `USER`. Gestionar el rol de administración con `backend.manage_admin`.

---

## 2. Protocolo de Uso de los Documentos de Control

Desde la raíz, revisar este archivo, `docs/PLAN_FASES.md` y `docs/ARQUITECTURA.md` antes de editar. Contrastar modelos, rutas, SQL, cliente y pruebas con los archivos reales. Al cerrar cada iteración, actualizar el plan con el avance verificado y los pendientes, registrar la evidencia en la bitácora local e incorporar aquí los aprendizajes que cambien cómo trabajar en sesiones futuras.

### A. `docs/PLAN_FASES.md` (Hoja de ruta y estado del progreso)
- **Propósito:** Divide el desarrollo en fases secuenciales (Fase 1: Cimientos y Modelo Financiero -> Fase 2: Núcleo y Seguridad -> Fase 3: Módulo Tricount -> Fase 4: Pruebas de Estrés, README y Entregables).
- **Cómo usarlo:**
  1. **Antes de escribir código:** Lee `docs/PLAN_FASES.md` para identificar cuál es la fase activa y las tareas pendientes (`[ ]`). No saltes de fase sin completar los criterios de aceptación de la fase actual.
  2. **Al completar una tarea o fase:** Actualiza las casillas de `[ ]` a `[x]` inmediatamente y registra brevemente cualquier hallazgo o bloqueo superado.
  3. **Foco:** Implementa una fase o sub-tarea limpia a la vez, asegurando que las pruebas pasen antes de avanzar.

### B. `docs/ARQUITECTURA.md` (Decisiones técnicas y registro de implementación)
- **Propósito:** Documenta el diseño del sistema, esquema de base de datos, modelo de doble entrada / ledger, estrategia de concurrencia, seguridad (salt & pepper) y las decisiones arquitectónicas tomadas (ADR - Architecture Decision Records).
- **Cómo usarlo:**
  1. **Consulta obligatoria:** Antes de crear modelos, endpoints o lógica de negocio, verifica las convenciones definidas en `docs/ARQUITECTURA.md` (tipos de datos para dinero, estructura de tablas, manejo de errores, flujo de autenticación).
  2. **Actualización continua:** Cada vez que tomes una decisión técnica relevante (ej. elegir SQLite vs. PostgreSQL, definir el algoritmo de división de gastos en Tricount, resolver una condición de carrera), documéntala en `docs/ARQUITECTURA.md` explicando **qué se decidió, por qué y qué tradeoffs tiene**. Esto servirá como insumo directo para responder los 8 puntos obligatorios del `README.md` final y defender el código en la entrevista técnica.

### C. `BITACORA_DEV.md` (Registro local del desarrollo)

El autor redacta las respuestas y conclusiones de `README.md` en primera persona. Conserva su contenido y edita la plantilla técnica solo cuando el autor lo pida explícitamente. Registrar en `BITACORA_DEV.md` los avances de cada fase, archivos, instrucciones de ejecución y pruebas, decisiones, límites, supuestos e incidencias. Mantener este archivo en `.gitignore` para que siga siendo local.

---

## 3. Reglas de Oro para el Agente (Codex)
1. **Cero pérdida de dinero:** Usar centavos enteros para los saldos y montos. Ejecutar toda transferencia o liquidación en una transacción atómica de SQLite mediante `Database.write()`, que abre `BEGIN IMMEDIATE`.
2. **Inmutabilidad del historial:** Nunca edites ni borres registros de movimientos/transacciones pasadas; cualquier ajuste debe quedar registrado como un nuevo movimiento auditado.
3. **Seguridad sin quemar secretos:** Nunca escribas el `pepper` ni claves secretas en el código fuente. Léelos siempre desde variables de entorno (`os.getenv`).
4. **Código limpio y testeable:** Cada regla financiera crítica (transferencias concurrentes, fondos insuficientes, división exacta con redondeo de centavos en Tricount) debe tener su prueba automatizada correspondiente.
