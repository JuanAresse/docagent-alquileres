# 20: Propagación de contexto OTel entre API, worker, reintentos, aprobación y generación

**What to build:** Un Legajo conserva su contexto de traza W3C desde el primer
`POST /procesar` durable hasta la Generación posterior a la aprobación. Cada
intento de tarea, cada Paso y cada llamada al Proveedor abren spans nuevos en
esa misma traza, enlazados cuando corresponde, aunque el worker esté en otro
proceso o hayan pasado horas. Los campos `trace_id` de `UsoProveedor` y
Auditoría de P3 se completan. Nada de PII, prompts ni respuestas en spans o
logs.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 18 — Compuerta de aprobación durable de P3 y Generación como tarea
  durable.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] Al encolar la primera tarea de procesamiento, dentro del span activo de la
      API se inyecta el contexto W3C y se persisten en la traza del Legajo solo
      `traceparent` y, si existe, `tracestate`; se descarta `baggage`. Al
      aprobar con una traza activa se guarda el carrier de esa decisión; al
      pedir el contrato se registra el carrier de esa solicitud.
- [x] Todos los intentos de procesamiento (primer intento, reintentos tras
      error, tomas tras arriendo vencido) y de Generación comparten el mismo
      `trace_id` del Legajo, aunque el worker arranque sin contexto en memoria.
      Cada intento abre un span nuevo con `span_id` nuevo, usando el contexto
      persistido como padre; nunca se reutiliza un span terminado ni se depende
      de `contextvars` entre procesos.
- [x] Los spans de intentos posteriores agregan links (al crearse) al intento
      anterior; la Generación agrega además un link al span de la decisión de
      aprobación cuando existe (aunque esté en otra traza; los links no fusionan
      trazas). Cada Paso ejecutado abre un span hijo
      `docagent.paso.<clasificacion|extraccion|verificacion|generacion>`.
      Ningún span de intento queda abierto durante backoff, espera de
      aprobación o entre tareas.
- [x] Cada llamada al Proveedor abre un span hijo `CLIENT`
      `gen_ai.client.inference` con las convenciones GenAI v0.1.0 fijadas
      (publicada el 21/11/2026, estado Development): atributos requeridos
      `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`;
      recomendados de tokens (`gen_ai.usage.input_tokens`,
      `gen_ai.usage.output_tokens`), respuesta y `error.type` en fallos. La
      captura de prompts/mensajes/respuestas queda deshabilitada
      (`NO_CONTENT`). Atributos propios con prefijo `docagent.*` (legajo, tarea,
      paso, intento, checkpoint, arriendo, presupuesto). No se finge
      conformidad con semconv de mensajería ni se usa `gen_ai.conversation.id`
      con un UUID de relleno.
- [x] El `trace_id` actual se propaga a `UsoProveedor.trace_id` y a los eventos
      de Auditoría de P3 (a través de las interfaces de P3, sin escribir tablas
      directamente); la cadena de hashes de Auditoría sigue siendo válida.
      Tests de P3 que ya verifican campos `trace_id` reservados siguen pasando.
- [x] Prueba de privacidad: spans, logs, errores, eventos de auditoría y
      `UsoProveedor` no contienen valores de campos personales, texto de
      documentos, prompts, respuestas ni claves; solo IDs, hashes, conteos,
      costos, duraciones, códigos y metadatos de modelo.
- [x] En pruebas se usa un `TracerProvider` aislado con `SimpleSpanProcessor` e
      `InMemorySpanExporter`: se verifica un mismo `trace_id` a través de
      reintento, reinicio de worker en otro proceso, aprobación y generación;
      `span_id` distintos por intento; links correctos; spans GenAI con
      atributos y sin contenido; `trace_id` en P3.
- [x] Si el exportador OTel falla o no hay colector, la tarea completa igual y
      el resultado de dominio no cambia. La suite no usa las trazas como prueba
      de completitud.
- [x] En Compose, un servicio colector OTel opcional (perfil de
      observabilidad) recibe OTLP con `service.name` distinto para API y worker;
      el flujo por defecto sigue funcionando sin él.

**Evidencia de cierre (2026-12-22, Windows, `.venv` principal,
`PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`):**

- **Commits tickets 20** (rama `feat/p6-20`, worktree `.worktrees/p6-20`):
  - `67e5646` — `feat(otel): trazador W3C inyectable, settings y dependencias OTel`
  - `61d223a` — `feat(otel): carrier W3C persistido por legajo, spans por intento y Paso`
  - `bc5a428` — `feat(otel): spans GenAI CLIENT gen_ai.client.inference con uso y error.type`
  - `99d9f5f` — `fix(otel): renumerar migración PG a 0017 y reservar 0016 para ticket 19`
  - `8abdc53` — `feat(compose): colector OTel opcional en perfil observabilidad`
  - `8f68a88` — `test(otel): flujo durable, links, fallback, privacidad y exportador caído`
  - `c581505` — `test(otel): simular reinicio con conexión, auditoría, procesador, worker y provider nuevos`
  - `74644f6` — `test(otel): limpieza de helpers y datos sintéticos en pruebas`
  - `96d774d` — `feat(otel): inyección de TracerProvider también en Worker y helper de tests`
  - `8c9bbbe` — `fix(otel): tolerar fallas del propagador sin romper el dominio`
  - `1beaa6a` — `merge: feat/p6-19 (presupuesto) preservando OTel del ticket 20`
- **Integración con 19:** `feat/docagent-p6` seguía en `60c7dab` al cerrar; se
  integró `feat/p6-19` (tip `130f194`, con `ProveedorPresupuestado`, migraciones
  PG `0015`/`0016` y fixes de costo conocido) y se resolvieron conflictos en
  `durable/repositorio.py`, `durable/worker.py` y `tests/test_db_postgres.py`
  preservando presupuesto 19 + OTel 20 (migración nueva `0017`, sin editar
  `0011`–`0016`). `git merge feat/docagent-p6` respondió `Already up to date.`;
  si la integración avanza luego con 19, el re-merge parte del mismo tip ya
  incluido.
- **Validación focalizada post-merge:**
  `pytest tests/test_otel_durable_postgres.py tests/test_observabilidad.py
  tests/test_compose_otel.py
  tests/test_db_postgres.py::test_migraciones_postgres_aplican_todo_y_son_idempotentes`
  → **`24 passed, 1 warning in 82.25s`** (con el wrapper de presupuesto de 19
  activo en el camino durable).
- **Suite completa post-merge** (`DOCAGENT_TEST_POSTGRES_URL=... pytest -q`):
  **`805 passed, 1 failed, 5 deselected, 3 warnings in 1085.03s (0:18:05)`**. El
  único fallo fue transitorio de entorno Windows en
  `test_abandonado_por_arriendo_cuenta_para_el_maximo_y_no_reejecuta`:
  `psycopg.OperationalError ... Address already in use (0x00002740/10048)` al
  conectar; rerun aislado: **`1 passed, 1 warning in 10.72s`** → **`806 passed
  efectivos, 5 deselected`**. Pre-merge, la suite de la rama 20 sobre
  `60c7dab` había dado **`770 passed, 5 deselected, 1 warning in 868.02s`**.
- **Calidad:** `ruff check .` → **`All checks passed!`**; `mypy` (strict, `src`)
  → **`Success: no issues found in 105 source files`**.
- **Compose/colector:** `docker compose -f docker-compose.p6.yml config
  --quiet` → exit `0`; `--profile observabilidad config --quiet` → exit `0`;
  `docker run --rm ... otel/opentelemetry-collector-contrib:0.115.1 validate
  --config=...` → exit `0` (imagen fijada, config
  `deploy/otel-collector-config.yaml`, exportador `debug` local, perfil
  opcional; flujo por defecto sin colector).

**Decisiones y límites documentados:**
- Un span GenAI lógico (`CLIENT`, `gen_ai.client.inference`) por invocación
  `clasificar`/`extraer`; en OpenCode Go los reintentos HTTP internos de JSON
  inválido se agregan en el `UsoProveedor` de esa llamada lógica (criterio en
  `proveedores/instrumentacion.py`), con `NO_CONTENT`, atributos requeridos
  GenAI v0.1.0 (`Development`), recomendados de tokens/respuesta y `error.type`
  sin mensajes ni contenido; sin `gen_ai.conversation.id` ni semconv de
  mensajería.
- El carrier canónico del Legajo es la primera traza válida de origen
  `procesar`; `aprobar` y `contrato` se persisten con su origen; Generación
  mantiene la traza del Legajo y enlaza la decisión de aprobación aunque esté
  en otra traza (links no fusionan trazas). Sin carrier o inválido, el worker
  abre una traza nueva válida (`otel_carrier_invalido_fallback`).
- El override explícito `generador_trace_id` se conserva para tests 16–18 sin
  OTel; por defecto el worker usa el `trace_id`/`span_id` reales del span OTel y
  `trace_id_actual()` alimenta `UsoProveedor` y Auditoría vía interfaces P3.
- Fallo del exportador/colector ausente no bloquea ni cambia dominio; las
  trazas no se usan como prueba de completitud. Límite conocido: los tests PG
  completos en Windows pueden sufrir `WSAEADDRINUSE` transitorio bajo carga
  (documentado con rerun aislado). Pendiente para 21/22: harness/eval,
  documentación de cierre y CI/cobertura.

**Evidencia post-merge final de 19 en `feat/docagent-p6` (2026-12-22):**
- `feat/docagent-p6` avanzó a `5c4e186` (merge de ticket 19 con fixes Codex
  r2/r3 `2c01a5a`, `f98b978`, `e89e74b`, `69b17ba`). Sobre `feat/p6-20`
  (`c1eb874`), `git merge feat/docagent-p6` fue **limpio, sin conflictos**
  (estrategia `ort`; commit de merge `ff0307e`), porque la integración previa
  de `feat/p6-19` (`1beaa6a`) ya había resuelto los conflictos de
  `durable/{repositorio,worker}.py` y `tests/test_db_postgres.py` preservando
  ambos tickets.
- Verificado tras el merge: migraciones PG `0001..0017` contiguas (`0015` y
  `0016` de 19 + `0017` de 20), `tests/test_db_postgres.py` espera
  `list(range(1, 18))` y columnas `costo_conocido`/`span_id`;
  `durable/presupuesto.py` conserva los fixes r3 (`costo_conocido`, anomalía
  con cargo previo conocido y `remanente_incierto`);
  `ProveedorConSpans` delega propiedades y `estimar_costo_maximo` al adaptador
  y envuelve la llamada lógica dentro de `ProveedorPresupuestado` final.
- Tests focalizados OTel+presupuesto con
  `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent`
  (`tests/test_otel_durable_postgres.py`, `tests/test_observabilidad.py`,
  `tests/test_compose_otel.py`, `tests/test_durable_presupuesto_postgres.py`,
  `tests/test_presupuesto_adaptador.py`, `tests/test_db_postgres.py`):
  **`77 passed, 2 warnings in 300.34s (0:05:00)`** (sin fallos transitorios).
- `ruff check .` → **`All checks passed!`**; `mypy` (strict, `src`) →
  **`Success: no issues found in 105 source files`**.
