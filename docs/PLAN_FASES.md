# PLAN_FASES.md — Hoja de Ruta y Seguimiento del Proyecto

> **Instrucción para Codex:** Revisa este archivo al inicio de cada sesión. Trabaja estrictamente sobre la fase activa, marca con `[x]` cada tarea completada y valida los criterios de aceptación antes de pasar a la siguiente fase.

---

## Estado actual · 7 de diciembre de 2026

| Fase | Estado | Evidencia o pendiente |
| --- | --- | --- |
| 1 · Cimientos | Validada | Esquema, migraciones e integridad financiera con 10 pruebas acumuladas al cierre. |
| 2 · Núcleo P2P | Validada | Registro, autenticación y operaciones de billetera con pruebas de concurrencia y reintentos. |
| 3 · Grupos | Validada | Reparto exacto y liquidación atómica con 24 pruebas acumuladas al cierre. |
| 4 · Entrega | Activa | Aplicación, recorrido de demo e Insights verificados. La tarea 4.3 permanece abierta para la redacción personal del postulante. |

Última verificación técnica registrada: 43 pruebas de backend, semilla comprobada y compilación de TypeScript/Vite correctas. La demo se verificó en Chromium con dos cuentas en escritorio y móvil. La base del reto, Insights, la semilla y los ajustes de documentación e interfaz quedan en `main`. La grabación del video y el envío de la postulación se siguen en la lista de entrega externa.

## Fase 1: Cimientos, Persistencia e Integridad Financiera
**Objetivo:** Configurar la estructura del proyecto, la base de datos local y el motor contable garantizando que no se pierda ni un solo peso.

- [x] **1.1 Estructura del repositorio:** Inicializar carpetas `/backend` (Python) y `/frontend` (JS/TS), configurar entornos virtuales, `.gitignore` y variables de entorno (`.env.example`).
- [x] **1.2 Diseño del esquema de datos:** Definir tablas para `users`, `accounts`, `transactions`, `shared_groups`, `group_members`, `group_expenses` y `expense_splits`.
- [x] **1.3 Motor de integridad financiera:** Implementar centavos enteros, restricciones de saldo en la base de datos y manejo de transacciones ACID.
- [x] **Criterio de aceptación Fase 1:** Esquema creado, migraciones/inicialización funcional en local y pruebas unitarias básicas que impidan saldos negativos o descuadres contables.

---

## Fase 2: Núcleo Transaccional y Autenticación Segura
**Objetivo:** Implementar los 5 requerimientos obligatorios del reto más un sistema de registro/login robusto.

- [x] **2.1 Seguridad y Autenticación:**
  - Registro e inicio de sesión de usuarios.
  - Hashing de contraseñas con Argon2id, salt por hash y HMAC-SHA-256 con pepper del entorno.
  - Emisión de tokens Bearer opacos y revocables para proteger endpoints.
- [x] **2.2 Crear cuenta (Núcleo 01):** Creación automática de billetera/cuenta asociada al usuario con saldo inicial `0`.
- [x] **2.3 Cargar saldo simulado (Núcleo 02):** Endpoint y lógica para recargar saldo a una cuenta registrando el movimiento en el historial.
- [x] **2.4 Transferir saldo P2P (Núcleo 03):** Transferencia atómica entre cuentas del sistema (validando existencia de destino, fondos suficientes, prevención de auto-transferencia y bloqueos contra concurrencia).
- [x] **2.5 Consultar saldo e historial (Núcleo 04 y 05):** Endpoints para obtener saldo actual en tiempo real e historial cronológico detallado de movimientos (entradas, salidas, contexto).
- [x] **Criterio de aceptación Fase 2:** Flujo completo de usuario (registro -> recarga -> transferencia -> consulta) funcionando con pruebas de concurrencia que demuestren cero pérdida/duplicación de dinero.

---

## Fase 3: Módulo Diferencial — Cuentas Compartidas (Estilo Tricount)
**Objetivo:** Construir encima del núcleo una funcionalidad de grupos para dividir gastos y liquidar deudas directamente dentro de la app.

- [x] **3.1 Gestión de grupos (Cuentas compartidas):** Crear un grupo (ej. "Cena cumpleaños", "Roommates") y agregar participantes registrados en el sistema.
- [x] **3.2 Registro y división de gastos:**
  - Permitir que un miembro registre un gasto pagado por él y lo divida entre los participantes (división equitativa o por montos específicos).
  - Manejar correctamente el redondeo de centavos para que la suma de las partes sea exactamente igual al total del gasto.
- [x] **3.3 Cálculo de balances del grupo:** Calcular cuánto debe o le deben a cada participante dentro del grupo en tiempo real.
- [x] **3.4 Liquidación directa (Settlement):** Permitir que un deudor confirme la liquidación desde el grupo y ejecute una transferencia atómica entre billeteras vinculada al grupo en el historial.
- [x] **Criterio de aceptación Fase 3:** Un grupo puede registrar múltiples gastos, calcular balances netos exactos y saldar cuentas moviendo dinero real entre las billeteras del sistema.

---

## Fase 4: Frontend, Pruebas de Estrés y Entregables del Reto
**Objetivo:** Conectar una interfaz clara en JS/TS, blindar el sistema con pruebas y preparar la documentación final.

- [x] **4.1 Frontend en JS/TS:** Interfaz funcional e intuitiva para login/registro, billetera personal (recargar, transferir, historial) y vista de grupos Tricount (crear grupo, añadir gasto, liquidar).
- [x] **4.2 Suite de pruebas de integridad:** Tests automatizados simulando transferencias simultáneas, intentos de sobregiro, fallos a mitad de transacción y redondeos en grupos.
- [ ] **4.3 Documentación final (`README.md`, a cargo del postulante):** Redactar las ocho respuestas en primera persona y con voz propia. La bitácora local contiene insumos técnicos, comandos y resultados de pruebas.
- [x] **4.4 Preparación del Video Demo (< 5 min):** Verificar flujo end-to-end listo para grabar sin script.
- [x] **4.5 Admin & Financial Insights:** Migrar roles, permitir promoción local, proteger las consultas del ledger y exponer la vista administrativa con pruebas de acceso y exactitud.
- [x] **4.6 Documentación y demo reproducible:** Reubicar los documentos de control, documentar el diseño real y sus límites, validar una semilla idempotente y preparar la plantilla de ocho respuestas.
- [x] **4.7 Adaptación del dashboard:** Billetera, navegación y tablas verificadas en Chromium a 1280 y 1366 px, al ancho efectivo de zoom 125% y a 320, 360 y 390 px.
- [x] **4.8 Inicio de sesión compacto:** Ajustar el panel de presentación a la altura de la ventana, validar el formulario sin desplazamiento inicial y servir el favicon.
- [x] **4.9 Historial de billetera:** Actualizar saldo y movimientos sin navegar y permitir consultar el historial completo en una ventana paginada.
- [x] **4.10 Configuración de integración continua:** Preparar GitHub Actions para ejecutar pytest y compilar el frontend en pushes y pull requests a `main`.
- [x] **4.11 Inicio opcional con Google:** Implementar vinculación con contraseña, acceso a la billetera existente y restricciones de sesión, con pruebas automatizadas.
- [ ] **Validación con Google real:** Configurar un cliente web y completar el flujo con una cuenta real desde un origen autorizado y con acceso a Google.

---

## Registro de Avances y Notas de Sesión
- Fase 1 validada con 10 pruebas. La inicialización es repetible y SQLite aplica los movimientos al saldo dentro de la misma transacción. Se verificaron sobregiros, inmutabilidad y rollback.
- Fase 2 validada con el flujo de registro, inicio de sesión, recarga, transferencia e historial. Las pruebas concurrentes verificaron conservación de saldo e idempotencia al repetir la misma solicitud. Se verificó que cerrar sesión revoca el token.
- Fase 3 validada con 24 pruebas acumuladas. Se comprobaron reparto con residuo, cuotas personalizadas, permisos, conservación exacta al liquidar y dos intentos simultáneos sobre la misma deuda.
- Fase 4: la compilación TypeScript/Vite y la aplicación servida desde FastAPI pasaron la comprobación en Chromium, con dos usuarios en escritorio y móvil. La suite acumulada verifica 32 transferencias concurrentes por tandas y reconcilia cada billetera con el historial.
- Se cotejaron los documentos de control con la implementación y se actualizó el estado de las fases y la arquitectura.
- La convocatoria se cotejó con el alcance técnico. La autoría del README final queda a cargo del postulante y el registro técnico de Codex se mantiene en `BITACORA_DEV.md`.
- Fase 4.5: roles migrados, promoción local, listado, agrupación temporal y reconciliación administrativa completados. En Chromium se comprobaron el flujo administrativo en escritorio y móvil y la ausencia del menú para una cuenta común.

- Fases 4.6 y 4.7: arquitectura y plan reubicados, semilla y arranque limpio comprobados, y dashboard validado en 21 combinaciones de vista y tamaño con datos de prueba. Se conservó intacta la prueba SQL con el literal `3_000`.

- Compatibilidad: se corrigió el literal SQL de la prueba de inmutabilidad de `3_000` a `3000`. Pasaron las 43 pruebas en el entorno habitual y los tres casos de inmutabilidad en SQLite 3.44.2.

- Fase 4.8: login y registro ajustados al espacio disponible. Chromium confirmó que el formulario de login cabe al ancho efectivo de zoom 125% y en móvil desde 320 × 568 px. El favicon compilado responde HTTP 200. Pasaron las 43 pruebas y la compilación.

- Fase 4.9: Chromium verificó recarga, envío y recepción entre dos cuentas sin cambiar de vista, actualización manual, descarte de una lectura atrasada y 37 movimientos paginados sin duplicados. La ventana se comprobó a 320 px. Pasaron las 43 pruebas y la compilación.

- Fase 4.10: se validó el workflow con actionlint. En copias limpias pasaron las 43 pruebas sin variables secretas y la compilación con Node 22. El workflow publicado en `main` completó ambos trabajos en GitHub Actions.

- Fase 4.11: pasaron 61 pruebas y compiló el frontend. Se verificaron la migración desde la versión 3, la protección contra desafíos repetidos o ajenos y los permisos tras promoción. El verificador real de Google se probó con tokens firmados por una clave de prueba. En Chromium a 1280 × 720 y 320 × 568 se probó el login compacto, la vinculación, el regreso a la misma billetera y la entrada con contraseña con el proveedor caído. Se simuló el proveedor porque la red de esta máquina bloquea su script y sus certificados públicos.

## Entrega externa según la convocatoria

- [x] Publicar la implementación y los documentos de control en la rama `main` del repositorio público de GitHub.
- [ ] Grabar y subir un video de máximo cinco minutos con la demo funcionando y las decisiones explicadas en voz alta.
- [ ] Enviar el correo de postulación con nombre, enlaces al repositorio y al video, CV y enlace al portafolio o GitHub personal.
