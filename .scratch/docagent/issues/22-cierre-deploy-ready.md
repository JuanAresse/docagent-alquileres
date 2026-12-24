# 22: Cierre deploy-ready de P6 integrado en DocAgent

**What to build:** P6 queda listo para desplegar dentro de DocAgent y para ser
entendido en cinco minutos: demo en un comando con `docker compose up` en modo
durable, reporte de durabilidad con resultados, N, condiciones y límites arriba,
ADRs y glosario integrados sin colisión con P3, runbook operativo, CI verde y
`/code-review` aprobado. No se activa ningún servicio pago ni se publica nada
sin OK del owner.

**Blocked by:**
- 21 — Harness de inyección de fallas, métricas de durabilidad y no regresión.
- 13 — Demo en un comando y runbook de despliegue deploy-ready de P3.
- 14 — Cierre documental, README con resultados, video, ADRs y checklist.

**Status:** resolved

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] README de DocAgent actualizado (ES + resumen EN si corresponde): qué
      aporta P6, resultados medidos con N/condiciones, límites honestos
      (at-least-once, posibles llamadas duplicadas al Proveedor, N chico,
      overhead local, no es SLA), y comandos para demo durable, harness,
      pruebas y smoke real opcional. Los resultados de P3 (extracción,
      verificación, straight-through, contrato) siguen en su lugar y enlazados.
      Ver evidencia E1 y E4.
- [x] ADRs de P6 renumerados e integrados en `docs/adr/` de DocAgent a
      continuación de los de P3 (hoy 0001–0011), sin colisionar; términos de
      `glossary.md` agregados a `GLOSSARY.md` en una sección de durabilidad;
      diagrama de arquitectura con API, PostgreSQL (tablas P6 + dominio P3),
      worker, colector opcional y los flujos de procesamiento, compuerta humana
      y generación. Ver evidencia E4 y E5.
- [x] Runbook actualizado (`docs/despliegue.md` y/o sección P6): diferencia
      entre `DOCAGENT_EJECUCION=durable` (PostgreSQL + worker, demo P6) y
      `en_proceso` (SQLite, sin garantías P6); variables; volumen/backup de
      PostgreSQL; cómo ver una tarea, matar/reiniciar worker, interpretar
      tareas `fallida`/`presupuesto_agotado`, reservas no liquidadas y reintento
      explícito; cómo habilitar el colector OTel; qué comando queda pendiente
      si no hay `OPENCODE_API_KEY`. Ver evidencia E4 y E6.
- [x] Compose de DocAgent en modo durable: `db` (PostgreSQL con versión fijada,
      healthcheck y volumen), `api` y `worker` sanos, colector OTel opcional por
      perfil. `docker compose up` + `make seed` (o comandos equivalentes)
      permiten recorrer un legajo sintético: carga → procesamiento →
      excepción → resolución → aprobación → contrato → descarga, y matar el
      worker a mitad de un Paso para ver la recuperación. Guion operativo de
      demo de 2–3 minutos en
      [`docs/demo-p6.md`](../../../docs/demo-p6.md) (la grabación del video
      sigue pendiente de decisión/grabación del owner; no se tocó
      `docs/guion-video.md`). Ver evidencia E2, E3 y E6.
- [x] `.env.example` documenta todas las variables P6 sin secretos; no hay
      claves, PII real ni datos de clientes versionados; logs y errores
      saneados. Ver evidencia E2 y E4.
- [x] CI con PostgreSQL real: suite P3 existente (SQLite) + suite P6 (fallas
      deterministas, muerte real con `SIGKILL`, no regresión, privacidad OTel),
      `ruff`, `mypy` y reporte reproducible; cobertura de módulos nuevos ≥80 %
      o justificación explícita. Ver evidencia E5, E6 y E7.
- [x] `/code-review` de Estándares y Spec sin hallazgos abiertos (se ejecuta en
      la integración final de la rama; ver E8). **Revisión final (22/12/2026):**
      `/code-review` Estándares + Spec y revisiones Codex (r1–r3) ejecutados;
      hallazgos confirmados corregidos en `fix/p6-final-a/b/c/d` y mergeados en
      `feat/docagent-p6` (`d0da32e`, `7898658`, `25ef0b4`, `ee6e1db` + nota de
      revisión final al final); mergeados a `main` vía PR #1 (`b309137`,
      22/12/2026) con CI remoto verde.
- [x] El cierre declara explícitamente lo que P6 no demuestra: no es
      exactly-once de Proveedor, no es un SLA de producción ni alta
      disponibilidad, no reemplaza las Evaluaciones de calidad de P3; los
      defaults de presupuesto/reglas de demo no son valores de cliente real.
      Ver evidencia E1, E4 y E8.

## Evidencia real (22/12/2026)

Host Windows + Docker Desktop 29.1.3 (Docker Compose v2.40.3, contenedores
Linux), Python 3.12 en la imagen y `.venv` Python 3.13 en el host; worktree
`docagent-alquileres/.worktrees/p6-22`, rama `feat/p6-22` sobre `85883c7`.
PostgreSQL de pruebas local `p6-pg-test` (`postgres:17-alpine`, puerto
`127.0.0.1:55432`) para la suite PG. Sin claves reales ni PII: solo datos
sintéticos y credenciales demo `docagent:docagent`.

**Commits lógicos de la rama:**
- `bac8e2d` `fix(db): serializa migraciones PostgreSQL concurrentes con advisory lock`
  (`src/docagent/db/migraciones.py`, `tests/test_db_postgres.py`).
- `b87963d` `feat(deploy): compose durable por defecto con PostgreSQL 17 + worker y alternativa SQLite`
  (`docker-compose.yml`, `docker-compose.sqlite.yml` nuevo, eliminación de
  `docker-compose.p6.yml`, `Makefile`, `.env.example`,
  `deploy/otel-collector-config.yaml`, `.dockerignore`, `tests/test_compose_otel.py`).
- `0cf8a14` `ci: valida compose y separa suite P3 SQLite, suite PG P6 y harness Linux`
  (`.github/workflows/ci.yml`).
- `ad5dda4` `docs: README ES/EN, guía técnica, runbook, glosario y estado P6 de ADRs`
  (README.md, README.en.md, GLOSSARY.md, docs/guia-tecnica.md,
  docs/despliegue.md, docs/verificacion-anexo-a.md, ADRs 0006/0012–0016,
  tests/test_documentacion.py).

### E1 — README, resumen EN, guía, glosario, runbook y ADRs

- `README.md`: 311 líneas (rango 200–320), ES; conserva todas las cifras P3
  verificadas contra `docs/evaluacion-docagent.md` y agrega la tabla P6 generada
  desde `docs/evaluacion-durabilidad-p6.md`/`docs/eval/durabilidad-p6.json`
  (75/75 = 100.0 %, IC 95 % 95.1–100.0 %; 6/6 SIGKILL = 100.0 %, IC 95 %
  61.0–100.0 %; no regresión 30/30; duplicados 0/0/0/0; llamadas duplicadas 6 en
  2 escenarios; benchmark 771.9 / 3325.7 / 3658.2 ms; N=3 y condiciones),
  secciones «Qué aporta P6», «Límites de P6» (at-least-once, no exactly-once,
  N chico, ProveedorFalso, overhead local no SLA, sin alta disponibilidad,
  SIGKILL solo Linux/POSIX, defaults demo, no reemplaza calidad P3), quickstart
  durable (`docker compose up --build -d`, `make seed`, `make smoke`), modo
  SQLite (`docker-compose.sqlite.yml`), colector OTel opcional, harness/reporte/
  smoke real opcional, diagrama Mermaid (API, PostgreSQL dominio+P6, worker,
  colector opcional, compuerta humana y generación) y enlaces a ADRs
  0001–0018, reportes, runbook y guía. No toca `docs/post.md`,
  `docs/post.en.md` ni `docs/guion-video.md`; el video sigue «pendiente de
  decisión/grabación del owner».
- `README.en.md`: 395 palabras (`.split()`, rango 250–400), resumen EN con P6,
  resultados y límites; conserva `549/582 = 94.3%`, `542/582 = 93.1%`,
  `USD 0.07246586` y `pending owner decision/recording`.
- `GLOSSARY.md`: sección «Durabilidad (P6)» con Tarea durable, Modo durable,
  Modo en proceso, Checkpoint, Intento, Arriendo, Época de arriendo, Compuerta
  de aprobación, Presupuesto por legajo, Reserva de presupuesto, Liquidación,
  Reserva no liquidada, Reserva liberada, Efecto idempotente y Contexto de traza
  del legajo.
- `docs/guia-tecnica.md`: sección «Extensión P6» (modos, PostgreSQL único,
  migraciones 0011–0017, `GET /api/legajos/{id}/ejecucion`, worker/arriendo/
  época/heartbeat/fencing, checkpoints=Pasos P3, reintentos Full Jitter/
  `Retry-After`, generación como tarea durable con `fecha_emision` y
  `_normalizar_pdf`, ledger `NUMERIC(12,6)` con reservas/liquidación/no
  liquidada, OTel W3C/GenAI v0.1.0 `NO_CONTENT`, harness/escenarios/límites,
  justificación de cobertura) y actualización de las afirmaciones obsoletas de
  SQLite/PostgreSQL, Compose, estructura y CI.
- `docs/despliegue.md`: arquitectura PG 17 + api + worker + colector opcional,
  modos durable/en proceso, variables, healthchecks (db `pg_isready`, api
  `healthcheck`, worker sin healthcheck HTTP), volúmenes `docagent_pg`/
  `docagent_var`, backup/restore PostgreSQL (`pg_dump -Fc`/`pg_restore`) +
  volumen, runbook (tareas/`/ejecucion`, matar/reiniciar worker y recuperación
  por arriendo, `fallida`/`presupuesto_agotado`, reservas `no_liquidada`,
  reintento explícito `POST /procesar`/`POST /contrato`, perfil
  `observabilidad`, alternativa SQLite, smoke real opcional pendiente de clave,
  checklist de activación no ejecutada). Se eliminaron las afirmaciones «P6 no
  implementado».
- `docs/verificacion-anexo-a.md`: estado P6 implementado en ADRs 0012–0016,
  filas de revisión 0006/0007/0012–0016 actualizadas, decisión pendiente de
  deploy durable; ítem de video sigue `[ ]` y sin cambios de post/guion.
- `docs/demo-p6.md` (revisión final): guion operativo de demo P6 de 2–3 minutos
  (preparación, recorrido sintético, matar/reiniciar worker y recuperación,
  perfil OTel opcional, modo SQLite alternativo, límites/avisos demo), enlazado
  desde `README.md`, `docs/despliegue.md` y `docs/guia-tecnica.md`; no toca
  `docs/post.md`, `docs/post.en.md` ni `docs/guion-video.md`.
- ADRs 0012–0016: estado «implementado en P6 (tickets 16–22, 22/12/2026)»;
  numeración y enlaces intactos. ADR 0006 actualizado (PostgreSQL ya no es
  decisión pendiente).

### E2 — Compose final y `.env.example`

- `docker-compose.yml` (`name: docagent`): `db` `postgres:17-alpine` con
  healthcheck `pg_isready -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"`, volumen
  `docagent_pg`, credenciales demo por entorno
  (`DOCAGENT_DB_NAME/USER/PASSWORD`, defaults `docagent`); `api` con
  `DOCAGENT_EJECUCION=durable`, componentes `DOCAGENT_DB_HOST=db`,
  `DOCAGENT_DB_PORT=5432` y `DOCAGENT_DB_NAME/USER/PASSWORD` con los mismos
  defaults que `db` (`Settings` construye la URL percent-encodeando
  credenciales; ver «Revisión final»), volumen `docagent_var:/app/var`,
  `depends_on db healthy`, healthcheck, `restart: unless-stopped`, puerto 8000,
  `OPENCODE_API_KEY` vacía; `worker`
  misma imagen/build, `command: ["docagent", "worker"]`, mismas variables y
  volumen, `depends_on db healthy`, `restart: unless-stopped` y healthcheck
  heredado desactivado (`disable: true`) porque no expone HTTP; `otel-collector`
  con `profiles: ["observabilidad"]`, imagen fijada
  `otel/opentelemetry-collector-contrib:0.115.1`, config versionada
  `deploy/otel-collector-config.yaml`, OTLP HTTP, puertos solo en loopback.
- `docker-compose.sqlite.yml` (`name: docagent-sqlite`): servicio `app` con
  `DOCAGENT_EJECUCION=en_proceso`, SQLite en `sqlite:////app/var/docagent.db`,
  volumen propio `docagent_var`, puerto 8000, healthcheck y sin PostgreSQL ni
  worker. `docker-compose.p6.yml` eliminado (su contenido quedó integrado en el
  compose default) y sin referencias en docs/tests/Makefile/.env.example.
- `docker compose config --quiet`: exit 0 para default, `--profile
  observabilidad` y `-f docker-compose.sqlite.yml`.
- `Makefile`: `up/down/seed/smoke/demo` apuntan al stack durable (`api`);
  `up-sqlite/down-sqlite/seed-sqlite/smoke-sqlite/demo-sqlite` a SQLite; se
  mantienen `test`, `eval`, `eval-real`, `harness-p6`, `harness-p6-reporte`,
  `smoke-real-p6` y `test-integracion`/`test-real`.
- `.env.example`: todas las variables de `Settings` más
  `DOCAGENT_DB_NAME`/`DOCAGENT_DB_USER`/`DOCAGENT_DB_PASSWORD` (solo Compose,
  defaults demo), durables/backoff/presupuesto/fixtures/OTel documentadas;
  `OPENCODE_API_KEY=` vacía; sin secretos.
- `tests/test_compose_otel.py` actualizado y ampliado (durable, SQLite,
  eliminación de p6, OTel, variables P6, config del colector); verde.

### E3 — Verificación real en Docker

- **Arranque durable:** `docker compose up --build -d` → `db` (`healthy`),
  `api` (`healthy`), `worker` `Up` (sin healthcheck HTTP). El primer arranque
  detectó una carrera real de migraciones concurrentes entre API y worker
  (`ErrorMigracion` en `api`); se corrigió con `pg_advisory_lock` en
  `aplicar_migraciones_postgres` (commit `bac8e2d`, test de concurrencia de 4
  hilos en `test_db_postgres.py`). Con `down -v` + `up --build -d` el arranque
  quedó limpio: `api` registró `migraciones_aplicadas` sin error y
  `/api/health`/`/api/ready` respondieron 200.
- **Seed:** `docker compose run --rm api docagent seed` → exit 0; 79
  Documentos con fixture; 4 Legajos semilla (`demo-limpio`
  `listo_para_aprobacion` 0 Excepciones; `demo-discrepancia`
  `requiere_revision` 1; `demo-regla-negocio` 3; `demo-documento-otro` 4).
- **SIGKILL real de worker a mitad de Extracción:** con el worker normal
  detenido se ejecutó `scripts/p6_worker_lento.py` en un contenedor
  (`worker-lento`) contra el PostgreSQL del Compose; se subió un Legajo con
  `dev-003` (`98262a168c7f4ee9b71babe7026d568e`) y se encoló su procesamiento.
  La marca del wrapper confirmó el bloqueo (`{"pid": 1, "fase": "extraer",
  "operacion": "extraer", "sha256": "a49dc82d..."}`) y se mató con
  `docker kill worker-lento` (SIGKILL); se reinició el worker normal. En
  PostgreSQL: tarea 1 `procesar_legajo` `completada` (época 2); intento 1
  `abandonado` (dueño `worker-sigkill-1`, época 1, paso `extraccion`,
  15:10:33.784→15:10:52.565 UTC), intento 2 `completado` (dueño
  `worker-17d66d4a`, época 2, paso `verificacion`, 15:10:52.565→15:10:56.946
  UTC); ambos intentos con el mismo `trace_id`
  `7cda7b6d2566b828b11945396bb15710`. `GET /api/legajos/<id>/ejecucion`:
  límite 0.250000, liquidado 0.040000, no liquidado 0.010000, reservas
  abiertas 0, liberado 0, comprometido 0.050000, disponible 0.200000,
  anomalías 0 (la reserva abierta del intento abandonado pasó a no liquidada);
  Pasos completados (clasificación y extracción en intento 2 sin repetir
  clasificación ya confirmada, verificación intento 1, 1 Excepción).
- **Tarea en cola + `docker compose kill worker` + reinicio:** con el worker
  pausado (`docker compose pause worker`), se subió `dev-005`
  (`e44da2eb90bd47b58c2770692fd98ed7`) y se lanzó `POST /procesar`; 2 s después
  la tarea 6 estaba `en_cola` (época 0, sin dueño). `docker compose kill
  worker` (exit 0) + `docker compose start worker`: el worker la reclamó, la
  API respondió HTTP 200 y el Legajo quedó `listo_para_aprobacion` con los 4
  Pasos completados, 0 Excepciones y tarea `completada` (época 1).
- **Smoke E2E durable:** `scripts/smoke_e2e.py --url http://localhost:8000`
  → exit 0; `dev-003` → `a37b7cedb41c46f1bfe86a076ae25d72` y `dev-004` →
  `e4be72753b7b407283b8993b353c2687`, ambos `contrato_generado` con DOCX/PDF
  descargados y verificados por Content-Type, bytes mágicos, tamaño y SHA-256
  (37531/41344 y 37525/40830 bytes), Auditoría íntegra (29 y 24 eventos). El
  `/ejecucion` del primer Legajo mostró tareas 2 `procesar_legajo` completada y
  3 `generar_contrato` completada (época 1), mismo `trace_id`
  `370fe4f5715050ecbbb1cfa13abca606`.
- **Colector OTel (perfil `observabilidad`):** `DOCAGENT_OTEL_HABILITADO=true
  docker compose --profile observabilidad up -d` levantó `otel-collector`
  (0.115.1); se subió y procesó `dev-006`
  (`53dac4201910479ea51b4fa99eef3190`, HTTP 200,
  `listo_para_aprobacion`) y los logs del colector registraron exportaciones
  `Traces ... "spans": 1/4/2/3/5` con resource spans de API y worker
  (exportador `debug`), sin bloquear el pipeline.
- **Stack SQLite:** `docker compose -f docker-compose.sqlite.yml up --build -d`
  (proyecto `docagent-sqlite`, volumen `docagent-sqlite_docagent_var`) →
  `app` `healthy`; `run --rm app docagent seed` → 4 Legajos; smoke E2E exit 0
  (`3c2fde17...` y `bb50dca7...`, ambos `contrato_generado`, integridad true,
  28/23 eventos). `down -v` de ambos stacks eliminó contenedores, redes y
  volúmenes `docagent_*`/`docagent-sqlite_*`.
- **Harness/reporte:** `scripts/harness_durabilidad.py --solo reporte` desde
  `docs/eval/durabilidad-p6.json` regeneró `docs/evaluacion-durabilidad-p6.md`
  con contenido idéntico (hash distinto solo por CRLF/LF de Windows; en
  Linux/CI es byte-idéntico). `scripts/smoke_real_p6.py` sin
  `OPENCODE_API_KEY` → `{"estado": "pendiente de clave OpenCode Go", ...}`,
  exit 0, sin red.

### E4 — Revisión de documentación y seguridad

- `tests/test_documentacion.py` conserva todos los checks de P3 (cifras,
  tablas, post, guion, video, ADRs, enlaces, rutas locales, sin claves) y suma
  validación P6: cifras del README contra `docs/evaluacion-durabilidad-p6.md`
  y contra el JSON crudo (estructura, condiciones, 25 escenarios, 75
  completadas, no regresión 30/30, SIGKILL 6/6, 3 brazos de benchmark, smoke
  real pendiente), tokens numéricos de la tabla P6, glosario, guía, runbook,
  ADRs implementados, y ausencia de secretos/credenciales no demo en
  docs/compose/env.
- Se verificó que `docs/post.md`, `docs/post.en.md` y `docs/guion-video.md` no
  fueron modificados; el video sigue pendiente del owner.

### E5 — CI

- `.github/workflows/ci.yml` (YAML validado): job `calidad` (ruff, mypy,
  `docker compose config --quiet` default/perfil/SQLite, `pytest -m "not
  postgres and not integracion and not real"`), job `postgres-p6`
  (`postgres:17-alpine`, `DOCAGENT_TEST_POSTGRES_URL`, `pytest -q -m "postgres
  and not integracion and not real"`), job `harness-p6` (Linux:
  `scripts/harness_durabilidad.py` con `--n-escenarios 3 --n-sigkill 1
  --repeticiones-benchmark 1 --warmup-benchmark 1`, artefactos JSON/reporte).
- No se agregaron dependencias (`pyproject.toml` sin cambios).

### E6 — Cobertura de módulos nuevos (justificación explícita)

`coverage` y `pytest-cov` no están instalados en `.venv` ni declarados en
`[dev]` (`importlib.util.find_spec` → `None`; `pytest --help` sin `--cov`). No
se agregaron dependencias. La cobertura de `durable/`,
`proveedores/instrumentacion.py` y `harness/` es cualitativa y se respalda en:
`test_durable_api_postgres.py`, `test_durable_contrato_postgres.py`,
`test_durable_presupuesto_postgres.py`, `test_durable_reintentos_postgres.py`,
`test_otel_durable_postgres.py`, `test_db_postgres.py`, `test_observabilidad.py`,
`test_reintentos.py`, `test_presupuesto_adaptador.py` y
`test_harness_escenarios.py`, `test_harness_no_regresion.py`,
`test_harness_benchmark.py`, `test_harness_sigkill.py`,
`test_harness_reporte.py`, `test_harness_cli_validacion.py`,
`test_harness_dataset_completo.py`; el job `harness-p6` de CI ejecuta el
harness completo en Linux (incluido SIGKILL real). Misma justificación en
`docs/guia-tecnica.md`.

### E7 — Tests, lint y verificación local

- `ruff check .` → `All checks passed!`
- `mypy` (strict, `src`) → `Success: no issues found in 115 source files`.
- Suite no-PG (calidad, sin `DOCAGENT_TEST_POSTGRES_URL`):
  `pytest -q -m "not postgres and not integracion and not real"` →
  **760 passed, 1 skipped, 105 deselected** (0 fallos; 5:53). El skip era
  `tests/test_cli.py::test_worker_once_en_postgres_sin_tareas_termina_limpio`
  (requiere `DOCAGENT_TEST_POSTGRES_URL`); se le agregó `@pytest.mark.postgres`
  para que corra en el job `postgres-p6` (antes quedaba siempre skip/deselected
  en CI). Re-verificado: `tests/test_cli.py` sin PG y con
  `-m "not postgres..."` → 8 passed, 1 deselected; con PG y `-m "postgres..."`
  → 1 passed, 8 deselected.
- Suite PostgreSQL (con `DOCAGENT_TEST_POSTGRES_URL` al `p6-pg-test`, 4 shards
  en paralelo; shards individuales con `-m "postgres and not integracion and
  not real"`):
  - s1 `test_harness_no_regresion.py` → 2 passed (38.7 s).
  - s2 `test_harness_benchmark.py` + `test_harness_sigkill.py` → 1 passed,
    1 skipped (SIGKILL real no-POSIX), 1 deselected (test no-PG
    `test_sigkill_se_marca_omitido_fuera_de_posix`, cubierto en la suite no-PG);
    35.3 s.
  - s3 `test_durable_contrato_postgres.py` (23) + `test_durable_presupuesto_postgres.py`
    (29): la corrida conjunta en paralelo con s4 en Windows se colgó tras 27
    tests sin avanzar (se mató el proceso tras ~32 min); reruneados aislados:
    contrato **23 passed** (4:55) y presupuesto **29 passed** (3:30). Sin fallos
    ni deadlock reproducible aislado; se atribuye a contención/teardown de
    Windows al correr shards PG en paralelo (no se tocó código de producción).
  - s4 `test_durable_api_postgres.py` + `test_durable_reintentos_postgres.py` +
    `test_otel_durable_postgres.py` + `test_db_postgres.py` +
    `test_harness_escenarios.py` → 44 passed (6:53).
  - Total PG: **99 passed + 1 skipped + 1 deselected**; más el test de
    `test_cli.py` marcado y verificado con PG → **100 passed**. Con la suite
    no-PG, todos los tests no `integracion`/`real` quedan cubiertos (860 passed
    entre ambas corridas).
- `tests/test_documentacion.py tests/test_compose_otel.py tests/test_config.py tests/test_evals_cli.py` → 24 passed (re-verificación tras el ajuste del README).
- `test_db_postgres.py` (incluye el nuevo test de migraciones concurrentes) →
  9 passed.
- `docker compose config --quiet` (default, perfil `observabilidad`, SQLite) →
  exit 0 en los tres.

### E8 — Límites declarados y pendientes

- **Límites de P6:** at-least-once (no exactly-once de Proveedor; un crash
  entre llamada paga y checkpoint puede repetir la llamada; 6 llamadas
  duplicadas medidas en 2 escenarios); N=3 por escenario y repetición (IC
  Wilson anchos, mediana/máximo); `ProveedorFalso`/`OcrFalso` no miden calidad,
  costo ni latencia de un LLM real; benchmark y tiempos SIGKILL son medición
  local que no es SLA; PostgreSQL y worker únicos (sin alta disponibilidad ni
  failover); SIGKILL real solo Linux/POSIX (en Windows se omite); presupuesto
  (0.25 USD/Legajo, 3.00 USD/corrida) y reglas son defaults de demo, no de un
  cliente real; no reemplaza las Evaluaciones de calidad de P3; smoke real P6
  pagado queda pendiente de clave OpenCode Go (el smoke sin clave termina con
  estado pendiente y exit 0).
- **Pendientes antes de mergear a `main`:** merge de esta rama a
  `feat/docagent-p6`, `/code-review` final (Estándares + Spec) y revisión
  independiente con Codex (si está disponible; regla del hub) antes del merge;
  ejecución remota del workflow de CI al publicar (no se hizo push desde este
  ticket). Deploy real, credenciales productivas, backups y activación de OTel o
  del Proveedor real quedan bajo decisión del owner; el video sigue pendiente de
  decisión/grabación del owner y el post pendiente de OK.
- **Riesgos/notas:** `harness-p6` completo no se re-ejecutó en este ticket (se
  usó el reporte del ticket 21 y se verificó la regeneración desde el JSON); la
  suite PG de harness en Windows omite la rama SIGKILL (se corre real en
  Linux/CI/Docker). El primer arranque Compose expuso la carrera de migraciones
  ya corregida; los tests Windows de la suite PG pueden ser lentos y el shard
  s3 en paralelo con s4 se colgó en teardown (reruneado aislado sin fallos);
  conviene correr los shards PG con menos paralelismo o en Linux/CI.

## Revisión final (/code-review Estándares + Spec + Codex) — 22/12/2026

Revisión final sobre la integración `feat/docagent-p6` (`a80dcfb`, tickets
16–22). Correcciones aplicadas en la rama `fix/p6-final-b` (worktree
`.worktrees/p6-fix-b`), sin push ni cambios remotos de PR/CI:

- `01b6de2` — `fix(config): arma la URL PostgreSQL desde componentes percent-encodedas`
- `907e275` — `docs(p6): guion de demo, presupuesto honesto, liquidación y credenciales Compose`
- `97c211e` — `docs(tickets): honestidad de checkboxes, reintentos JSON y alcance del smoke real`

### Hallazgos confirmados y corregidos

1. **[P2 Codex] Credenciales PostgreSQL en Compose y URL.** `docker-compose.yml`
   interpolaba `${DOCAGENT_DB_USER}:${DOCAGENT_DB_PASSWORD}` crudo dentro de
   `DOCAGENT_DB_URL`: una contraseña válida con `/`, `%`, `@` o `:` rompía la
   URL o cambiaba credenciales. Corregido: el Compose pasa componentes
   (`DOCAGENT_DB_HOST=db`, `DOCAGENT_DB_PORT=5432`,
   `DOCAGENT_DB_NAME/USER/PASSWORD` con los mismos defaults que `db`) y ya no
   concatena URL; `Settings` construye `DOCAGENT_DB_URL` con
   `urllib.parse.quote` para usuario, contraseña y base cuando `DOCAGENT_DB_URL`
   no está definida (si está definida, tiene prioridad; tests P3 de URL
   intactos). `DOCAGENT_DB_PASSWORD` es `SecretStr` y se redacta en logs si no
   es la demo; `db_url` resultante es parseable por `urlsplit` y decodificable
   por `psycopg.conninfo` (`tests/test_config.py` con `p@ss/w%rd:x`). El
   healthcheck de `db` usa `$$POSTGRES_USER`/`$$POSTGRES_DB` del contenedor.
   Actualizados `.env.example`, `docs/despliegue.md`, `docs/guia-tecnica.md` y
   tests de Compose/config.
2. **[Spec H4] Sobreafirmación «nunca se supera el límite».** Corregido en
   `README.md`, `README.en.md`, `docs/guia-tecnica.md`, `docs/despliegue.md`,
   `GLOSSARY.md`, ADR 0015 y ticket 19: antes de llamar se garantiza
   `liquidado + reservado_abierto + no_liquidado + estimado ≤ límite`; un costo
   real mayor a la estimación se detecta como anomalía de contrato
   (`anomalia_contrato_presupuesto`), se registra/loguea/audita/expone, se
   liquida al costo real y corta la tarea sin reintento automático ni llamadas
   posteriores; `comprometido` puede superar el límite por ese cargo conocido y
   queda visible en `/ejecucion`; nunca se continúa gastando en silencio.
3. **[Spec H5] Ubicación de la liquidación.** Docs, glosario, ADR 0015 y ticket
   19 ahora describen la transacción fenced atómica de caché + uso + reserva
   por Documento (`Procesador._clasificar`/`_extraer` →
   `ProveedorPresupuestado.confirmar_uso_en_transaccion`); la confirmación del
   Paso ocurre al final en su propia transacción fenced y los fallos resuelven
   la reserva en una transacción fenced antes de propagar el error.
4. **[Spec H2/H3] Honestidad de checkboxes/tickets.**
   - Ticket 16: el ítem «Los tests de P3 corren también contra PostgreSQL en el
     job de P6» quedó `[ ]` con **alcance parcial honesto**: la suite P3
     completa corre en SQLite (`PRAGMA`, `sqlite_master`, `sqlite3.*Error`); en
     PostgreSQL real corren los tests marcados `postgres` (migraciones/triggers,
     backend PG, flujos críticos durables, reintentos, presupuesto, OTel) y el
     harness; CI separa `calidad` (suite P3 SQLite) y `postgres-p6`.
   - Tickets 17/19/20: nota explícita de que los reintentos internos de
     reparación JSON de OpenCode se contabilizan/estiman como **una sola
     llamada lógica** (una reserva/span `gen_ai.client.inference`/`UsoProveedor`
     agregado con cota × `MAX_INTENTOS_JSON`), no reservas/spans individuales
     por intento HTTP; tensión con `spec.md:473-475` documentada como
     desviación aceptada/limitación.
   - Tickets 21/22 y `docs/demo-p6.md`: `smoke_real_p6.py` (no ejecutado con
     clave; solo rama sin clave «pendiente de clave OpenCode Go») corre el
     arnés P3 en SQLite en proceso, no el stack durable; limitación conocida
     del smoke real opcional.
5. **[Spec H9] Guion de demo P6 faltante.** Creado `docs/demo-p6.md` (guion
   operativo de 2–3 minutos: preparación `docker compose up --build -d` +
   `make seed`, recorrido sintético carga/procesar → excepción → resolver →
   aprobar → contrato → descarga, matar/reiniciar worker y recuperación con
   `/ejecucion`/intentos/época/fencing, perfil OTel opcional, modo SQLite
   alternativo, límites/avisos demo). Enlazado desde `README.md`,
   `docs/despliegue.md` y `docs/guia-tecnica.md`; ticket 22 apunta a
   `docs/demo-p6.md` sin afirmar video grabado. `docs/post.md`,
   `docs/post.en.md` y `docs/guion-video.md` no se modificaron.

### Hallazgos aceptados con justificación (sin cambio de código)

- **`docs/post.md`, `docs/post.en.md` y `docs/guion-video.md` desactualizados
  sobre P6:** no se tocan por instrucción explícita del owner; el video sigue
  «pendiente de decisión/grabación del owner» y el post como borrador pendiente
  de OK. El material P6 vive en README, guía, runbook, reporte y
  `docs/demo-p6.md`.
- **Reintentos JSON de OpenCode como una sola llamada lógica** (tensión con
  `spec.md:473-475`): desviación de diseño aceptada y documentada en tickets
  17/19/20, guía y ADR 0015; la cota conservadora × `MAX_INTENTOS_JSON` cubre
  los hasta 3 intentos HTTP y el `UsoProveedor` agregado acumula el costo
  conocido. No hay reintentos ocultos de transporte (timeout/429/5xx los
  reintenta solo el worker).
- **Suite P3 completa en SQLite, no parametrizada a PostgreSQL:** los tests con
  `PRAGMA`/`sqlite_master`/errores `sqlite3` no son portables; la cobertura PG
  se concentra en migraciones/triggers/backend y flujos críticos durables,
  documentado como límite en ticket 16 y guía.
- **SQL directo en módulos P6 (`durable/`, `harness/`):** se acepta por ser SQL
  portable sobre `BaseDatos` (shim PostgreSQL con `?`→`%s`, `FOR UPDATE SKIP
  LOCKED`, `RETURNING`), cubierto por tests PG reales y coherente con el resto
  del repo; no se introdujo ORM ni dependencias nuevas.
- **`smoke_real_p6.py` con clave corre el arnés P3 en SQLite en proceso:** no
  ejercita el stack durable; limitación conocida documentada en 21/22 y guía.
  La cobertura durable queda en la suite PG, el harness y el SIGKILL real.

### Verificación de los fixes (22/12/2026, Windows, `.venv`, `PYTHONPATH=<worktree>/src`)

- `pytest tests/test_documentacion.py tests/test_compose_otel.py tests/test_config.py tests/test_cli.py tests/test_db.py tests/test_fixtures_config.py -q`:
  **`134 passed, 1 skipped`** (skip = test de `test_cli.py` que requiere
  `DOCAGENT_TEST_POSTGRES_URL`).
- `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent pytest tests/test_db_postgres.py tests/test_durable_api_postgres.py -q`:
  **`16 passed`** (`1:22`).
- `ruff check .`: **`All checks passed!`**; `mypy` (strict, `src`):
  **`Success: no issues found in 115 source files`**.
- `docker compose config --quiet` (default, `--profile observabilidad` y
  `-f docker-compose.sqlite.yml`): **exit 0** en los tres.
- **Prueba real acotada de Compose con contraseña especial:** con
  `DOCAGENT_DB_PASSWORD='p@ss/w%rd:x'`, `docker compose up --build -d` levantó
  `db` y `api` `healthy` y `worker` `Up`; `/api/ready` → `200
  {"estado":"ok","base":"ok"}` (la URL percent-encodeada conectó a PostgreSQL
  17); `docker compose exec api docagent seed` → 79 Documentos con fixture y 4
  Legajos semilla; `scripts/smoke_e2e.py --url http://localhost:8000` → exit 0
  (`dev-003` y `dev-004` en `contrato_generado`, DOCX/PDF descargados y
  verificados, Auditoría íntegra). Luego `docker compose down -v` limpió
  contenedores, red y volúmenes de la prueba.
- `git merge feat/docagent-p6`: **`Already up to date.`** (sin conflictos).
- Sin push, sin cambios de PR/CI remoto y sin tocar `docs/post.md`,
  `docs/post.en.md`, `docs/guion-video.md`, `docs/evaluacion-durabilidad-p6.md`
  ni `docs/eval/durabilidad-p6.json`.

## Revisi��n final r2 Codex (22/12/2026)

Segunda revisi��n final sobre `7898658` (integraci��n `feat/docagent-p6`):
2 P1 y 2 P2 confirmados y corregidos en la rama `fix/p6-final-c` (worktree
`.worktrees/p6-fix-c`), sin push y sin tocar `docs/post.md`,
`docs/post.en.md` ni `docs/guion-video.md`.

- **[P1] Re-verificaci��n paga fuera del ledger durable:** en
  `DOCAGENT_EJECUCION=durable`, `Revisor.resolver_excepcion` comprueba antes de
  persistir si la re-verificaci��n re-ejecutar��a Clasificaci��n o Extracci��n
  (`Procesador.reverificacion_requiere_pasos_pagos`). Si es as�� (p. ej. cambi��
  el modelo/versi��n de prompt del Proveedor o el OCR), rechaza fail-closed con
  `409 reverificacion_requiere_ledger` antes de escribir, sin llamar al
  Proveedor, sin crear reservas/uso y sin modificar Excepci��n, resoluci��n ni
  Auditor��a. La resoluci��n normal que solo re-ejecuta Verificaci��n sigue inline
  y sin costo; `en_proceso` (P3) conserva la re-verificaci��n inline. L��mite
  operativo documentado: no hay camino durable que re-ejecute
  Clasificaci��n/Extracci��n desde la API de resoluci��n; exige restaurar la
  configuraci��n vigente del Proveedor u operar desde el flujo durable con ledger.
- **[P1] Credenciales PostgreSQL en stderr/logs:** nuevo
  `docagent.seguridad.describir_error_seguro` (tipo/c��digo estable y solo
  mensaje de dominio redactado; nunca `str(exc)` de drivers). Aplicado a los
  caminos de error de CLI (`worker`, `migrate`, `seed`, `serve`, `eval`,
  `dataset`) y redacci��n de userinfo/URLs; `Settings.secretos_conocidos` incluye
  adem��s la contrase��a de una `DOCAGENT_DB_URL` expl��cita. `api/app.py` ya
  registraba solo tipo/c��digo en el arranque. Tests con URL sintética
  `...SECRETO_MARCADOR%ZZ...` en worker/migrate y arranque de API: el marcador no
  aparece en stdout/stderr/logs y el CLI sale con c��digo distinto de 0.
- **[P2] Arriendo antes de cada reintento HTTP de OpenCode:** m��dulo neutral
  `proveedores/arriendo.py` (`ContextVar` + `con_verificador_arriendo`, default
  no-op en P3/eval/standalone); `ProveedorPresupuestado` instala el chequeo
  alrededor de la llamada l��gica y `ProveedorOpenCodeGo._solicitar` lo invoca
  antes de cada intento HTTP. Si falla, propaga `ErrorArriendoVencido` sin
  segundo HTTP, sin envolverlo como `ErrorProveedor` reintentable y sin
  escrituras del worker vencido; la reserva abierta se cierra como
  `no_liquidada` al reclamar otro worker. Tests de adaptador (con y sin
  verificador; 1 intento con fallo y 3 intentos normales) y PG con servidor
  falso: `test_opencode_durable_arriendo_perdido_entre_reintentos_json_no_hace_segundo_http`.
- **[P2] Heartbeat estrictamente menor que el arriendo:** validaci��n en
  `Settings` y en el constructor de `Worker` (`heartbeat_segundos <
  arriendo_segundos`, ambos positivos, mensaje en espa��ol; default 10 < 30).
  Tests de config (default, igual, mayor y menor) y `Worker` directo;
  `.env.example`, `docs/guia-tecnica.md` y `docs/despliegue.md` actualizados;
  las ayudas existentes usan heartbeat = arriendo / 3.

### Verificaci��n de esta ronda (22/12/2026, Windows, `.venv`, `PYTHONPATH=<worktree>/src`)

- Suite focalizada no PG (`test_observabilidad`, `test_cli`, `test_config`,
  `test_proveedor_opencode`, `test_proveedor_opencode_api`,
  `test_proveedor_opencode_uso`, `test_presupuesto_adaptador`,
  `test_aprobacion_api`, `test_revision_api`, `test_revision_ui`,
  `test_pipeline`, `test_documentacion`, `test_logging`, `test_seguridad`):
  **`279 passed, 1 skipped, 2 warnings in 93.04s`** (skip = test worker PG sin
  `DOCAGENT_TEST_POSTGRES_URL`).
- PG `tests/test_durable_api_postgres.py tests/test_durable_presupuesto_postgres.py`:
  **`48 passed, 1 warning in 398.58s`**.
- PG `tests/test_db_postgres.py tests/test_durable_contrato_postgres.py`:
  **`33 passed, 1 warning in 338.80s`**.
- PG `tests/test_otel_durable_postgres.py`:
  **`14 passed, 1 warning in 176.35s`**.
- `ruff check .`: **`All checks passed!`**; `mypy` (strict, `src`):
  **`Success: no issues found in 118 source files`**.
- `git merge feat/docagent-p6`: **`Already up to date.`** (sin conflictos).
- Sin push, sin cambios de PR/CI remoto y sin tocar `docs/post.md`,
  `docs/post.en.md`, `docs/guion-video.md`, `docs/evaluacion-durabilidad-p6.md`
  ni `docs/eval/durabilidad-p6.json`.

## Revisión final r3 Codex (22/12/2026)

Tercera revisión final sobre `25ef0b4` (integración `feat/docagent-p6`): 1 P1 y
1 P2 confirmados y corregidos en la rama `fix/p6-final-d` (worktree
`.worktrees/p6-fix-d`), sin push y sin tocar `docs/post.md`,
`docs/post.en.md` ni `docs/guion-video.md`.

- **[P1] Carrera entre la re-verificación inline durable y `POST /procesar`:**
  en `DOCAGENT_EJECUCION=durable`, `Revisor.resolver_excepcion` mantiene el lock
  de fila del Legajo (`bloquear_legajo`) desde antes de persistir la resolución
  hasta terminar `Procesador.reverificar` y la sincronización de estado, en la
  misma transacción (las transacciones internas de `Procesador` anidan con
  `SAVEPOINT`; `BaseDatos.lectura()` reutiliza la conexión activa del hilo
  cuando ya hay una transacción abierta). La re-verificación inline durable
  sigue siendo solo Verificación determinista: si requiere Clasificación o
  Extracción falla cerrado con `409 reverificacion_requiere_ledger` antes de
  escribir. Un `POST /procesar` concurrente espera el lock de fila del Legajo y,
  al ver el estado final (`requiere_revision`/`listo_para_aprobacion`), responde
  `409 transicion_invalida` sin crear tarea `procesar_legajo` ni ejecutar un
  worker en paralelo. En `en_proceso`/SQLite se conserva la re-verificación
  inline posterior al commit de P3. Test PG determinista nuevo:
  `test_resolver_excepcion_durable_serializa_reverificacion_inline_contra_post_procesar`
  (pausa Verificación con evento, verifica la espera en el lock, el 409 sin
  tarea, una sola pasada de Hallazgos/Excepciones/Pasos y cero llamadas pagas).
- **[P2] Heartbeat renovaba un arriendo vencido tras esperar el lock de fila:**
  `latir_tarea` ahora bloquea primero la fila de la tarea
  (`SELECT ... FOR UPDATE` en PostgreSQL) y recién después lee el reloj inyectado
  (`reloj` + `arriendo_segundos`, extendidos aditivamente sin romper
  `ahora`/`nuevo_vencimiento`) para evaluar el vencimiento y calcular el nuevo
  plazo. `Worker.latir` pasa su reloj y duración de arriendo; `verificar_arriendo`
  también acepta `reloj` y lo lee post-lock para el fencing. Tests PG
  deterministas con contención real de fila:
  `test_heartbeat_bajo_lock_no_renueva_arriendo_vencido_y_senaliza_perdida`
  (el reloj cruza el vencimiento mientras el heartbeat espera; no renueva,
  conserva vencimiento y `ultimo_latido_en`, y dispara la señal/log
  `arriendo_perdido`), `test_latir_bajo_lock_renueva_arriendo_vigente_con_hora_post_lock`
  (renueva con la hora post-lock: `MOMENTO_FIJO+5+30`) y
  `test_verificar_arriendo_bajo_lock_evalua_vencimiento_con_hora_post_lock`.
- Docs: `docs/guia-tecnica.md` y `docs/despliegue.md` describen el lock de la
  re-verificación durable y la evaluación post-lock del heartbeat/fencing.

### Verificación de esta ronda (22/12/2026, Windows, `.venv`, `PYTHONPATH=<worktree>/src`)

- PG `tests/test_durable_api_postgres.py`: **`16 passed, 1 warning in 142.00s`**.
- PG `tests/test_durable_reintentos_postgres.py`: **`12 passed, 1 warning in 110.10s`**.
- PG `tests/test_durable_presupuesto_postgres.py`: **`36 passed, 1 warning in 288.80s`**.
- PG `tests/test_db_postgres.py tests/test_durable_contrato_postgres.py`:
  **`33 passed, 1 warning in 328.19s`**.
- PG `tests/test_otel_durable_postgres.py`: **`14 passed, 1 warning in 172.23s`**.
- Suite no PG completa (`pytest -q` sin `DOCAGENT_TEST_POSTGRES_URL`):
  **`787 passed, 114 skipped, 5 deselected, 2 warnings in 359.81s`** (skips =
  tests PG/SIGKILL sin entorno Linux/PG).
- `ruff check .`: **`All checks passed!`**; `mypy` (strict, `src`):
  **`Success: no issues found in 118 source files`**.
- `git merge feat/docagent-p6`: **`Already up to date.`** (sin conflictos).
- Sin push, sin cambios de PR/CI remoto y sin tocar `docs/post.md`,
  `docs/post.en.md`, `docs/guion-video.md`, `docs/evaluacion-durabilidad-p6.md`
  ni `docs/eval/durabilidad-p6.json`.

## Comments

- **2026-12-24 — Cierre registrado (merge del PR #1, 2026-12-22).**
  Ticket 22 mergeado en `feat/docagent-p6`/PR #1: head `ac169fd`, merge a `main`
  `b309137` (22/12/2026, 19:08 UTC). Commits `bac8e2d`, `b87963d`, `0cf8a14`,
  `ad5dda4`, `580198b`, `d330af3` y fixes `01b6de2`/`fix/p6-final-*`.
  Verificación Docker/WSL2: stack durable final + worker, seed/smoke,
  recuperación con worker muerto, perfil OTel y alternativa SQLite; suite no-PG
  `787 passed, 114 skipped, 5 deselected` y suites PG dirigidas en verde;
  `ruff check .` y `mypy` OK. CI del PR (run `51142338076` sobre `ac169fd`) y
  post-merge en `main` (run `51144902220` sobre `b309137`): verde en los 3 jobs.
