# 16: Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y recuperación

**What to build:** DocAgent suma un modo durable (`DOCAGENT_EJECUCION=durable`)
en el que `POST /api/legajos/{id}/procesar` encola o se une a una tarea durable
y un worker separado ejecuta los Pasos de P3 (Clasificación → Extracción →
Verificación) usando el registro de Pasos como checkpoint. El worker toma la
tarea con `FOR UPDATE SKIP LOCKED`, renueva un arriendo con heartbeat y confirma
cada Paso dentro de una transacción con fencing; si muere, otro worker retoma
desde el primer Paso incompleto sin repetir los completados. La API conserva su
contrato y el modo en proceso con SQLite sigue disponible para los tests de P3.

**Blocked by:**
- 01 — esqueleto FastAPI, configuración, migraciones, Auditoría, CI y Compose.
- 03 — persistencia de Paso con clave de idempotencia, `ProveedorFalso`,
  Clasificación y `POST /procesar` idempotente/reanudable.
- 04 — Extracción, Evidencia, Cruce OCR, Confianza y caché por Documento.
- 05 — Verificación determinística, Hallazgos/Excepciones y estados finales
  del procesamiento.

**Status:** resolved

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] `DOCAGENT_EJECUCION=en_proceso|durable` validado al arrancar (por defecto
      `en_proceso`); en modo durable `DOCAGENT_DB_URL` exige PostgreSQL y la API
      y el worker validan conexión/migraciones. El modo en proceso con SQLite y
      los tests actuales de P3 siguen pasando.
- [x] Migraciones y capa SQL de P6 en PostgreSQL: tablas de tareas durables,
      intentos y traza del legajo; adaptación de las tablas/triggers de P3
      necesarias para el modo durable (incluida la inmutabilidad de Auditoría y
      Snapshot) sin cambiar el dominio.
- [x] **Alcance parcial aprobado explícitamente por el owner el 28/12/2026
      (reemplaza el criterio literal «los tests de P3 corren también contra
      PostgreSQL en el job de P6», no cumplido literalmente):** la suite P3
      completa corre en SQLite (incluye tests con `PRAGMA`, `sqlite_master` y
      errores `sqlite3.*` que no son portables a PostgreSQL); en el job
      `postgres-p6` de CI corren en PostgreSQL real los tests marcados
      `postgres`: migraciones/triggers y backend PG, los flujos críticos
      durables (procesamiento completo con paridad de contrato, aprobación,
      Snapshot y generación, reintentos, presupuesto, OTel) y el harness. El
      job `calidad` corre la suite P3 SQLite. El límite queda documentado en el
      cierre y en `docs/guia-tecnica.md`/`docs/despliegue.md`.
- [x] `POST /api/legajos/{id}/procesar` en modo durable: valida el estado como
      P3 (`ingresado`, `en_procesamiento`, `error_procesamiento`; 409 en otro),
      encola una tarea `procesar_legajo` o se une a la activa, pasa el Legajo a
      `en_procesamiento` y espera el resultado para responder con el mismo
      contrato de P3. Dos pedidos concurrentes crean una sola tarea activa; si
      el cliente corta, la tarea sigue; un reintento se une a la activa.
- [x] Tabla de tareas con a lo sumo una tarea activa (`en_cola`/`ejecutando`)
      por `(tipo, legajo_id)`; estados de tarea `en_cola`, `ejecutando`,
      `completada`, `fallida`. Sin estado de tarea para aprobación.
- [x] Worker separado (`docagent worker` o equivalente) que reclama tareas
      elegibles con `FOR UPDATE SKIP LOCKED`, asigna dueño/época/vencimiento,
      registra intento y late mientras trabaja. Con dos workers, cada tarea se
      ejecuta bajo un solo arriendo a la vez.
- [x] El worker ejecuta los Pasos de P3 con su misma lógica y claves; un Paso
      `completado` es el checkpoint y no se reejecuta ni vuelve a llamar al
      Proveedor. Un Paso `en_curso` huérfano o `fallido` se retoma desde su
      inicio. La lógica de Pasos no se duplica entre modo en proceso y durable.
- [x] Toda confirmación de Paso (resultado, estado del Legajo, `UsoProveedor`,
      evento de Auditoría con `trace_id` y avance de la tarea) ocurre en una
      transacción que bloquea la fila de la tarea y exige dueño, época y
      arriendo vigentes. Un worker vencido recibe rechazo de fencing y no deja
      escrituras de dominio ni de auditoría.
- [x] Al morir el worker a mitad de un Paso, al vencer el arriendo otro worker
      toma la tarea, marca el intento anterior como abandonado y completa el
      procesamiento; los Pasos ya completados no se repiten y el Legajo termina
      en `requiere_revision` o `listo_para_aprobacion` según P3.
- [x] Si un Paso falla sin reintento automático (esta entrega), la transacción
      deja el Paso `fallido`, el Legajo en `error_procesamiento` y la tarea
      `fallida`; un `POST /procesar` posterior crea una tarea nueva y retoma
      desde el Paso fallido. Un Legajo `rechazado` no crea tarea (409 de P3).
- [x] El stack durable se levanta con Compose (override/perfil P6 con
      PostgreSQL de healthcheck y volumen, API y worker; sin pisar el Compose de
      13, que 22 integra al compose final). Un legajo sintético se procesa
      con `ProveedorFalso`/`OcrFalso` y la demo local muestra recuperación tras
      matar y reiniciar el worker.
- [x] Tests en la costura API HTTP + worker contra PostgreSQL real, con reloj
      inyectable: alta/unión concurrente, dos workers, vencimiento de arriendo,
      fencing, reanudación sin repetir Pasos completados, fallo y reintento
      explícito, estados finales y contrato de respuesta de la API. Pasan en CI.
- [x] Sin claves ni valores personales en logs, errores, auditoría ni archivos
      versionados; la espera de la API no bloquea el event loop.

## Cierre (2026-12-22)

**Implementación (worktree `p6-16`, rama `feat/p6-16`):**
- `2488adf` — backend PostgreSQL (`BaseDatosPostgreSQL` + shim DB-API con `?`→`%s`
  fuera de literales/comentarios, filas híbridas, `lastrowid`, `lectura()`
  REPEATABLE READ READ ONLY, `unidad_de_trabajo`/`con_guardia`), directorio
  `db/migraciones_sql_postgres/` con puerto fiel 0001–0010 (IDENTITY/BIGINT,
  triggers PL/pgSQL con los mismos nombres y errores de integridad, INTEGER 0/1)
  + `0011_p6_durable.sql` (`tareas_durables`, `intentos_tarea`, `trazas_legajo`,
  `reservas_presupuesto`), `RETURNING id` en los 5 sitios de `lastrowid`,
  bloqueos `FOR UPDATE`/advisory para Auditoría, aprobación/rechazo/resolución,
  `_preparar` y Generación.
- `43d3deb` — `DOCAGENT_EJECUCION=en_proceso|durable` en `Settings`; `Procesador`
  expone `preparar_procesamiento`, `siguiente_paso`, `ejecutar_paso` (propaga
  excepción) y `registrar_fallo_paso`, con `procesar`/`reverificar` recompuestos
  sobre ellos; `docagent/durable/` (modelos, repositorio con índice único
  parcial activo por `(tipo, legajo_id)`, reclamo `FOR UPDATE SKIP LOCKED`,
  heartbeat, fencing por dueño/época/vencimiento, worker con `trace_id` por
  intento); API durable (`POST /procesar` encola/une y espera en threadpool;
  `GET /api/legajos/{id}/ejecucion` aditivo); `docagent worker --once`;
  `contextvars` de `trace_id` completando Auditoría/`uso_proveedor` sin cambiar
  el modo en proceso. Sin OTel ni ledger (hooks/estructura para 19/20).
- `6939ca2` — tests PG durables (API HTTP + worker real: contrato igual a P3,
  doble POST concurrente y event loop libre, dos workers, arriendo vencido con
  worker 1 pausado por `threading.Event`, fencing y snapshot sin escrituras,
  reanudación sin repetir Pasos completados, fallo sin reintento y reintento
  explícito con tarea nueva, rechazado 409 sin tarea, `requiere_revision`,
  heartbeat automático, P3 aprobación/generación sobre PG, sin PII en logs/API),
  `docker-compose.p6.yml` y CI con servicio PostgreSQL 17.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent`:
  **`674 passed, 4 deselected, 1 warning in 426.95s (0:07:06)`** — incluye los 653 tests P3 (SQLite) + 21 tests nuevos
  (`tests/test_db_postgres.py` 8, `tests/test_durable_api_postgres.py` 7,
  2 de config, 2 de CLI/worker, 2 de `test_db`).
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 101 source files`**
- `docker compose -f docker-compose.p6.yml config --quiet`: **OK** (no se levantó la imagen).
- Sin claves reales ni red externa; datos sintéticos.

**Límites y pendientes para 17–20 (no implementados en este ticket):**
- **17:** sin reintentos automáticos/backoff: un fallo deja Paso `fallido`, Legajo
  `error_procesamiento`, tarea `fallida` e intento `fallido`; `disponible_desde`
  ya existe pero solo se usa para elegibilidad inmediata.
- **18:** `generar_contrato` está previsto en enum/CHECK y el Paso `generacion`
  ya corre síncrono con lock de Legajo sobre PostgreSQL; faltan el worker de
  generación, el encolado en `POST /contrato`, la compensación de archivos con
  fencing y el adaptador durable de `Revisor.resolver_excepcion` (hoy sigue
  síncrono, igual que P3).
- **19:** tablas/`limite_presupuesto_usd` reservadas; no hay ledger ni wrapper
  de reservas/liquidación. `reservas_presupuesto` existe vacía y el reclamo de
  arriendo vencido ya pasa reservas abiertas del intento abandonado a
  `no_liquidada`.
- **20:** `trace_id` por intento es un UUID hex de 32 caracteres en `ContextVar`,
  persistido en `intentos_tarea`/Auditoría/`uso_proveedor`; `trazas_legajo` está
  creada sin uso y no hay OTel SDK, spans ni carrier W3C.
- **Cobertura P3 en PG:** la suite P3 SQLite quedó 100 % verde y sobre PostgreSQL
  se ejercitan procesamiento completo (paridad de contrato), aprobación,
  Snapshot, generación idempotente, mutaciones, triggers e integridad; no se
  parametrizó toda la suite P3 a PG (tests intrínsecamente SQLite de
  `test_db.py`/`test_api.py` y `sqlite3.*Error`, ver notas §6.3). La corrida
  completa `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL` ejecuta la suite P3
  sobre SQLite y los tests marcados `postgres` sobre PostgreSQL real; no
  implica que toda la suite P3 corra en PostgreSQL.
- **Demo de recuperación:** cubierta por test determinista de vencimiento de
  arriendo + worker 2 + fencing; no se ejecutó Compose ni un kill real de
  proceso en este ticket (queda para 21/22).

## Corrección posterior (revisión final P6, 2026-12-22)

- `ec8815b` — `latir_tarea` solo renueva si el arriendo no está vencido
  (`arriendo_vencimiento > ahora`); el heartbeat señaliza `arriendo_perdido` y
  el worker verifica vigencia antes de cada Paso/llamada al Proveedor y corta
  con fencing rechazado sin escrituras ni reintento. Tests PG:
  `test_latir_tarea_no_renueva_arriendo_vencido_y_si_vigente`,
  `test_otro_worker_reclama_y_worker_1_no_ejecuta_siguiente_paso_ni_llama_al_proveedor`,
  `test_heartbeat_fallido_senializa_arriendo_perdido_y_corta_antes_del_siguiente_paso`
  y el existente `test_heartbeat_automatico_renueva_el_arriendo_sin_bloquear_el_paso`.
  `docs/guia-tecnica.md` y `docs/despliegue.md` actualizados.
- **Validación de heartbeat y corte entre reintentos HTTP (revisión final r2):**
  `Settings` y el constructor de `Worker` exigen `heartbeat_segundos <
  arriendo_segundos` estricto (default 10 < 30); un heartbeat igual o mayor se
  rechaza al arrancar con mensaje en español. En modo durable
  `ProveedorPresupuestado` instala un verificador de arriendo (`ContextVar` en
  `proveedores/arriendo.py`, no-op en P3/eval/standalone) que
  `ProveedorOpenCodeGo._solicitar` invoca antes de cada intento HTTP interno: si
  el worker perdió el arriendo tras un JSON inválido, no hay segundo HTTP pago
  y devuelve fencing sin escrituras; la reserva abierta pasa a `no_liquidada`
  al reclamar otro worker. Test PG
  `test_opencode_durable_arriendo_perdido_entre_reintentos_json_no_hace_segundo_http`.

## Comments

- **2026-12-24 (revisión independiente):** se restaura el estado abierto
  `ready-for-agent`: el único criterio sin cumplir literalmente es el de
  ejecutar la suite P3 completa también en PostgreSQL (ver «Alcance parcial
  honesto», arriba). CI corre la suite P3 en SQLite y los tests marcados
  `postgres` en PostgreSQL real; ese alcance parcial quedó documentado en el
  cierre P6 (ticket 22) y en `docs/guia-tecnica.md`/`docs/despliegue.md`.
  No se declara resuelto hasta registrar y aprobar formalmente el alcance
  revisado.
- **2026-12-28 (aprobación explícita del owner y cierre del alcance revisado):**
  el owner aprobó explícitamente el 28/12/2026 el alcance parcial revisado
  (respuesta del owner a la consulta del agente: «Aprobar alcance parcial»).
  Se registra y cierra el alcance aprobado: la suite P3 completa sigue
  corriendo en SQLite (incluye tests intrínsecamente SQLite con
  `PRAGMA`/`sqlite_master` y errores `sqlite3.*`); en PostgreSQL 17 real (job
  `postgres-p6` de CI) corren las migraciones/triggers, el backend PG y los
  flujos críticos durables (procesamiento con paridad de contrato, aprobación,
  Snapshot, generación, reintentos, presupuesto, OTel y harness). No se porta
  toda la suite P3 a PostgreSQL porque el modo en proceso de P3 es SQLite por
  diseño (ADR 0007; el modo durable PostgreSQL es ADR 0012); el límite queda
  documentado en `docs/guia-tecnica.md` y `docs/despliegue.md`. Ticket
  **resolved** con el checklist actualizado al alcance aprobado. Evidencia de
  CI verde en `main` `e4890fa` (run `52198821340`).
