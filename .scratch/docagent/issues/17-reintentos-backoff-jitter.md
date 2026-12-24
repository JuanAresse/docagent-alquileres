# 17: Reintentos con backoff y jitter, errores tipados y espera persistida

**What to build:** El worker de P6 clasifica los errores del Proveedor y
reintenta los transitorios (timeout, conexión, 429, 5xx) con backoff
exponencial y Full Jitter sin retener el worker ni marcar el Paso como fallido
mientras queden intentos. La espera vive en `disponible_desde`; un `Retry-After`
del proveedor actúa como piso. Un error permanente o agotar el máximo de
intentos deja el Paso `fallido`, el Legajo en `error_procesamiento` y la tarea
`fallida`; un reintento explícito de P3 retoma desde el Paso fallido. Los
reintentos de reparación de JSON inválido de P3 siguen ocurriendo dentro del
Paso, cada uno como llamada paga observable.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 10 — Proveedor OpenCode Go con prompts, errores de Paso mapeados, uso/costo
  y `trace_id` reservado; servidor HTTP falso para contrato.

**Status:** resolved

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] Los errores tipados del Proveedor de 10 (`codigo`, `transitorio`,
      `cobro_confirmado`) se clasifican en transitorios (timeout, conexión, 429,
      5xx), permanentes (validación, 4xx no reintentables, JSON inválido tras
      los reintentos de P3) y presupuesto denegado. El mapeo usa los códigos
      estables y no depende de texto libre.
- [x] El adaptador del Proveedor no reintenta errores de transporte por su
      cuenta: el worker es la única capa que reintenta timeouts/429/5xx. Los
      reintentos de JSON inválido de P3 (hasta 2) pertenecen a la misma
      ejecución del Paso y se contabilizan como una sola llamada lógica para
      presupuesto y traza (una reserva/span GenAI y un `UsoProveedor` agregado
      con cota × `MAX_INTENTOS_JSON`; ver nota de desviación al final). Un test
      con servidor HTTP falso verifica que no hay reintentos ocultos.
- [x] Ante error transitorio con intentos disponibles: se cierra el intento con
      resultado `error_transitorio`, se calcula el próximo `disponible_desde`
      con backoff exponencial y Full Jitter (base/tope configurables, azar y
      reloj inyectables), se respeta `Retry-After` como piso dentro del tope, se
      libera el arriendo y la tarea vuelve a `en_cola`. El worker no duerme ni
      retiene la tarea; mientras espera puede tomar otras.
- [x] Durante la ventana de reintento el Paso sigue `en_curso` y el Legajo en
      `en_procesamiento`; no se persisten resultados parciales del Paso. Al
      reintentar, el Paso se ejecuta desde su inicio y al completarse confirma
      exactamente un resultado.
- [x] El estado de espera sobrevive reinicios de API y worker: una tarea no se
      toma antes de `disponible_desde`; un crash durante la espera no pierde el
      plazo ni adelanta el reintento.
- [x] Los intentos abandonados por vencimiento de arriendo cuentan para el
      máximo de intentos del Paso; al agotarlo, la tarea pasa a `fallida` con
      causa `intentos_agotados`, el Paso a `fallido` y el Legajo a
      `error_procesamiento`, con error saneado y evento de Auditoría.
- [x] Un error permanente no se reintenta: la misma transacción de fallo deja
      Paso `fallido`, Legajo `error_procesamiento` y tarea `fallida`, sin datos
      parciales ni reintento automático.
- [x] Un `POST /procesar` explícito desde `error_procesamiento` crea una tarea
      nueva que retoma desde el Paso fallido (incrementando su intento según
      P3), sin reejecutar Pasos completados; el contrato de respuesta de la API
      se conserva.
- [x] La API de ejecución (o el detalle aditivo) lista los intentos de la tarea
      con número, resultado, código de error, `disponible_en`, duración y
      referencia al Paso; la lectura no expone PII ni claves.
- [x] Tests deterministas con `ProveedorFalso` configurable y reloj/azar
      inyectados: timeout y luego éxito, 429 con `Retry-After`, 5xx hasta agotar,
      error permanente sin reintento, crash durante backoff, dos tareas donde
      una espera y la otra avanza, dos workers sin doble confirmación. Pasan en
      CI contra PostgreSQL real.

## Cierre (2026-12-22)

**Implementación (worktree `p6-17`, rama `feat/p6-17`, base `feat/docagent-p6` 6a8cccb):**
- `2fe12d8` — `ErrorProveedor.retry_after_segundos` aditivo (sin tocar `a_dict()`);
  `ProveedorOpenCodeGo` parsea `Retry-After` en 429/5xx (segundos numéricos o fecha
  HTTP a segundos, saneado no negativo) sin reintentos de transporte; `ProveedorFalso`
  con `errores` guionados (secuencias o permanentes, por hash o `(operación, hash)`);
  servidor HTTP falso con headers; tests de contrato (429/5xx, fecha HTTP, sin
  reintentos ocultos).
- `e0f600a` — `DOCAGENT_DURABLE_MAX_INTENTOS_PASO=5`,
  `DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS=1`,
  `DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS=60` con validaciones positivas,
  `.env.example` y tests; módulo puro `docagent.durable.reintentos` (Full Jitter
  exponencial con reloj/azar inyectables y `Retry-After` como piso dentro del tope).
- `8e2ee20` — alcance por operación de los errores guionados de `ProveedorFalso`
  y saneo de tipado.
- `4b6633a` — migración PG `0012_p6_reintentos_backoff.sql` (estado de tarea
  `presupuesto_agotado`, `causa`, y en intentos `resultado`, `paso`,
  `disponible_en`, `codigo_error`); worker con reintentos: intentos contados por
  `Paso.intento`, transitorios con `error_transitorio` + `disponible_desde`
  persistido y auditoría `reintento_programado` vía Auditoría P3, permanentes /
  agotamiento con `fallida` + causa (`intentos_agotados` o código), presupuesto con
  `presupuesto_agotado`, arriendo vencido con abandono y fallo sin reejecutar si el
  Paso ya agotó intentos; API `/ejecucion` ampliada con `resultado`,
  `disponible_en`, `duracion_segundos`, `paso`, `causa`; tests PG deterministas
  (timeout→éxito, 429 con `Retry-After`, 5xx agotado, permanente/dominio/JSON
  inválido sin retry, backoff persistente con worker reiniciado, dos tareas donde
  una espera y otra avanza, abandonado cuenta para máximo con fencing, presupuesto
  agotado sin retry, `ErrorOcr` transitorio) y actualización mínima de tests 16.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`, PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent`:
  **`717 passed, 4 deselected, 1 warning in 545.50s (0:09:05)`** — suite P3 SQLite
  intacta + tests PostgreSQL (incluye 11 tests nuevos en
  `tests/test_durable_reintentos_postgres.py`).
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**

**Límites y pendientes para 19/20:**
- **19:** el ledger de reservas/liquidación y el wrapper de presupuesto aún no están
  implementados; `limite_presupuesto_usd` se registra en la tarea pero no se usa y
  `reservas_presupuesto` sigue vacía. El camino `presupuesto_excedido` →
  `presupuesto_agotado` ya queda listo y probado.
- **20:** el `trace_id` sigue siendo un UUID hex por intento en `ContextVar`
  persistido en `intentos_tarea`/Auditoría/`uso_proveedor`; no hay OTel SDK, carrier
  W3C ni spans, y `trazas_legajo` sigue sin uso. El evento `reintento_programado`
  ya pasa por el hook de `trace_id`.
- `Retry-After` en fecha HTTP se calcula contra el reloj de pared del adaptador (la
  función de parseo acepta `ahora` inyectable para tests unitarios); el worker usa
  el reloj inyectado para `disponible_desde`.
- `Paso.intento` es por Paso y persiste entre tareas nuevas; un `POST /procesar`
  explícito ejecuta una vez el Paso fallido aunque ya haya alcanzado el máximo, y si
  vuelve a fallar transitoriamente ya no programa reintentos automáticos.

## Corrección post-revisión Codex (2026-12-22)

Revisión independiente confirmada en `workstreams/p6-long-running/notes/codex-review-17.md`:
- **P2 (ventana de crash entre asociación e incremento):** se agregó la migración
  append-only `0013_p6_paso_iniciado.sql` (`intentos_tarea.paso_iniciado`).
  `marcar_paso_intento` asocia el Paso y resetea la marca; `Procesador.ejecutar_paso`
  acepta `al_iniciar`, invocado dentro de la misma transacción de `_marcar_en_curso`
  que incrementa `Paso.intento`, y el worker lo usa para marcar `paso_iniciado=true`
  atómicamente. Al reclamar un arriendo vencido, si el intento abandonado tiene Paso
  asociado y `paso_iniciado=false`, se incrementa `pasos.intento` en la misma
  transacción del reclamo (una sola vez); los intentos abandonados normales ya
  contabilizados no se cuentan doble. `_paso_agotado` considera Pasos `pendiente` o
  `en_curso`. Test determinista con crash simulado antes de iniciar el Paso, dos
  crashes consecutivos con máximo 2 y tercer reclamo que falla sin reejecutar; la
  recuperación normal verifica `clasificacion.intento=1` y `extraccion.intento=2`.
- **P3 (fecha HTTP de `Retry-After` fuera de rango):** `parsear_retry_after` captura
  `OverflowError`/`OSError`/`ValueError` en la conversión a UTC y devuelve `None`;
  en 429/5xx se sigue lanzando el `ErrorProveedor` transitorio sin reintentos.
  Tests unitario y de contrato HTTP con `Fri, 31 Dec 9999 23:59:59 -0100`.

**Commit:** `579987b` — `fix(durable): hallazgos codex ticket 17`.

**Evidencia de la corrección (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- `pytest -q tests/test_durable_reintentos_postgres.py tests/test_durable_api_postgres.py tests/test_db_postgres.py tests/test_proveedor_opencode.py tests/test_reintentos.py tests/test_proveedor_falso.py tests/test_pipeline.py tests/test_extraccion_pipeline.py`:
  **`145 passed, 1 warning in 199.78s (0:03:19)`** (incluye los 3 archivos pedidos y
  los tests afectados por worker/migración/Procesador).
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**

## Nota de decisión de diseño (revisión final, 2026-12-22)

- **Reintentos internos de reparación JSON de OpenCode:** se contabilizan y
  estiman como **una sola llamada lógica** (`clasificar`/`extraer`): una
  reserva de presupuesto, un span `gen_ai.client.inference` y un
  `UsoProveedor` agregado (la estimación máxima ya multiplica por
  `MAX_INTENTOS_JSON` y el uso acumula los intentos JSON previos). No se abren
  reservas ni spans individuales por cada intento HTTP.
- **Tensión con la spec (`spec.md:473-475`):** la spec pedía que cada reintento
  de JSON inválido tuviera «su reserva, uso y span propios»; se acepta como
  **desviación de diseño/limitación documentada** para mantener una sola
  llamada lógica observable, compatible con la interfaz P3 del Proveedor y con
  la instrumentación GenAI. El adaptador no reintenta timeouts/429/5xx por su
  cuenta; los reintentos de transporte siguen siendo responsabilidad del
  worker.

## Comments

- **2026-12-24 — Cierre registrado (merge del PR #1, 2026-12-22).**
  Ticket 17 (`feat/p6-17`) mergeado en `feat/docagent-p6`/PR #1: head del PR
  `ac169fd`, merge a `main` `b309137` (22/12/2026). Commits de implementación
  `4b6633a`, `cb22c44` y fixes Codex `579987b`, `3d6752d`. Evidencia de cierre
  en `## Cierre` y correcciones: suite completa PG
  (`DOCAGENT_TEST_POSTGRES_URL`) `717 passed, 4 deselected`, suite dirigida
  `145 passed`, `ruff check .` OK. CI del PR (`51142338076`) y post-merge en
  `main` (`51144902220`): verde en los 3 jobs.
