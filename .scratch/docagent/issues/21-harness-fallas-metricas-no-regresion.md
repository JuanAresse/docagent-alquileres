# 21: Harness de inyección de fallas, métricas de durabilidad y no regresión

**What to build:** Un harness reproducible ejecuta escenarios de falla
versionados contra el modo durable (proveedor falso, reloj y azar inyectables;
muerte real de worker con `SIGKILL` en Linux para la recuperación), produce
resultados crudos y un reporte con tasa de tareas completadas tras caída,
tiempo de reanudación, duplicados, tareas que exceden presupuesto y overhead de
latencia. Compara el pipeline en modo en proceso contra modo durable con los
mismos legajos sintéticos para verificar que P3 no cambió de resultado.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 18 — Compuerta de aprobación durable de P3 y Generación como tarea
  durable.
- 19 — Presupuesto por legajo con reservas, liquidación y corte sin
  sobregiro.
- 20 — Propagación de contexto OTel entre API, worker, reintentos,
  aprobación y generación.
- 09 — Dataset sintético de 50 legajos (20 `dev`, 30 `eval`) con Ground truth.
- 11 — Arnés de Evaluación y reporte determinista con `ProveedorFalso`.

**Status:** resolved

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] Escenarios deterministas versionados, ejecutables con un comando local y
      en CI sin red ni claves: caída simulada entre Pasos y dentro de un Paso
      antes/después de reservar, llamar y confirmar; arriendo vencido con
      fencing; dos workers compitiendo; timeout y 429 con `Retry-After`; 5xx
      agotado; error permanente; backoff que sobrevive reinicio; `POST /procesar`
      y `POST /contrato` duplicados secuenciales y concurrentes; flujo de
      excepción → resolución → aprobación → contrato; aprobación duplicada 409;
      rechazo terminal; crash entre aprobación y generación; crash durante
      generación; presupuesto exacto, insuficiente, con reserva no liquidada y
      reintento explícito; trazabilidad OTel completa sin PII.
- [x] Prueba de recuperación con muerte real: un worker en subproceso es
      terminado con `SIGKILL` contra PostgreSQL real durante Extracción y otra
      durante Generación; un segundo worker retoma al vencer el arriendo y
      completa. Verifica Pasos completados una sola vez, un solo Contrato,
      presupuesto y estados. Corre en CI Linux y se reproduce con Compose.
- [x] El harness registra por escenario y repetición: estado final de tarea y
      Legajo, tiempos de reclamo y reanudación, llamadas al Proveedor, costo
      liquidado/no liquidado/liberado, Contratos generados, snapshots y
      `trace_id`; los datos crudos quedan versionados o son reproducibles con
      semilla y configuración.
- [x] Reporte reproducible `docs/evaluacion-durabilidad-p6.md` (generado desde
      los JSON crudos) con definiciones de métricas, N por escenario,
      configuración (TTL de arriendo, heartbeat, backoff, máximo de intentos,
      presupuesto), commit, entorno y límites. Proporciones con IC 95 % Wilson
      cuando corresponde; con N chico se muestran muestras o mediana/máximo y no
      se presenta un p95 como concluyente. No se escriben resultados antes de
      correr la suite.
- [x] No regresión funcional: los 30 legajos del split `eval` de P3 se procesan
      con el mismo `ProveedorFalso`/`OcrFalso` en modo en proceso (SQLite) y en
      modo durable (PostgreSQL + worker); se comparan clasificación, extracción,
      verificación, Hallazgos/Excepciones, straight-through, resultado de
      aprobación y texto/hashes del Contrato generado. Cualquier diferencia
      falla la suite; los tests y el reporte determinista de P3 siguen verdes.
- [x] Benchmark de overhead con el mismo conjunto y proveedor falso: (a) modo
      en proceso sobre PostgreSQL vs. modo durable PostgreSQL + worker; (b) modo
      en proceso SQLite (stack P3) vs. modo durable PostgreSQL + worker. Reporta
      milisegundos agregados por Legajo y por Paso, transacciones/consultas
      extra y entorno (hardware/CI, versión de PostgreSQL, fsync). No se usa
      como SLA.
- [x] Comando de smoke real documentado y opcional: si existe
      `OPENCODE_API_KEY`, corre un legajo sintético acotado con presupuesto
      explícito usando el arnés P3 en SQLite en proceso (no el stack durable;
      ver nota de alcance); si no, termina marcado «pendiente de clave OpenCode
      Go» sin romper CI ni bloquear el reporte determinista. Los comandos de 12
      (`make eval-real`) siguen funcionando.
- [x] Las pruebas no usan `sleep` para simular vencimientos ni backoff; el reloj
      es inyectable. La prueba de proceso real usa timeouts acotados, limpia
      procesos y no deja archivos temporales huérfanos.

**Evidencia real (2026-12-22, Linux/Docker, commit `12eebaeaf8761dce6af362a43bbf169556e13711`):**

- **Base final 16–20:** `git merge feat/docagent-p6` sobre `0c33aeb` fue limpio, sin conflictos (merge commit `12eebaeaf8761dce6af362a43bbf169556e13711`; incluye el merge `f09b34c` del ticket 20 con fixes Codex r1/r2 y migración 0017). Los resultados crudos y el reporte corresponden a esta base final.
- **Entorno real de corrida:** imagen Linux construida desde el `Dockerfile` del worktree (`docker build -t docagent:p6-21 .`, incluye `src/`, dataset y `scripts/`), ejecutada en Docker sobre WSL2 (`Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.41`, CPU AMD Ryzen 7 5700U, 16 hilos, Python 3.12.16, Docker=True, CI=False, tmp `/tmp`), contra PostgreSQL 17.12 real (`postgres:17-alpine`, contenedor en namespace de red compartido; URL interna `postgresql://docagent:docagent@127.0.0.1:5432/docagent`, equivalente al servicio de pruebas del host en `127.0.0.1:55432`), `fsync=on`, `synchronous_commit=on`, `shared_buffers=128MB`. Fecha UTC de corrida: `2026-12-22T14:11:12Z`.
- **Comando ejecutado (exit 0):**
  `docker run --name p6-harness-final --network container:p6-pg-test docagent:p6-21 python scripts/harness_durabilidad.py --pg-url postgresql://docagent:docagent@127.0.0.1:5432/docagent --salida-json /app/docs/eval/durabilidad-p6.json --reporte /app/docs/evaluacion-durabilidad-p6.md --n-escenarios 3 --n-sigkill 3 --repeticiones-benchmark 3 --warmup-benchmark 1 --commit 12eebaeaf8761dce6af362a43bbf169556e13711`
  Los artefactos copiados al repo son `docs/eval/durabilidad-p6.json` (JSON crudo versionado, ~996 KB) y `docs/evaluacion-durabilidad-p6.md` (generado exclusivamente desde el JSON; `--solo reporte` regenera idéntico y un test lo verifica).
- **Escenarios deterministas:** 25 escenarios versionados × N=3 = **75/75 repeticiones OK** (`IC95 Wilson 95.1–100.0 %`), con reloj/azar inyectables (sin `sleep` para simular plazos), `ProveedorFalso` con costos sintéticos, `OcrFalso`, `ConvertidorPdfFalso`, app y worker reales. Duplicados de tareas=0, Pasos=0, Contratos=0, snapshots=0; 6 llamadas al Proveedor duplicadas esperadas y reportadas aparte (`caida_extraccion_despues_llamar` y `arriendo_vencido_fencing`, 3 cada uno, máximo 1 por repetición) por la ventana at-least-once. Todas las repeticiones con invariante de presupuesto OK y 0 reservas abiertas.
- **Reintentos, fencing y presupuesto:** timeout→reintento 3/3 (reclamo 2 s simulados, no liquidado USD 0.03 total, liquidado USD 0.24); 429 con `Retry-After` 3/3 (liberado USD 0.03, reanudación 5 s simulados, liquidado USD 0.24); 5xx agotado 3/3 (`intentos_agotados`, no liquidado USD 0.09, 3 llamadas); error permanente 3/3 (reserva liberada, 1 llamada); backoff persistente tras reinicio 3/3 (2 s); dos workers compitiendo 3/3 (un solo ganador, 1 intento). Presupuesto exacto 3/3 (liquidado USD 0.24); insuficiente 3/3 (`presupuesto_agotado`, 7 llamadas, liquidado USD 0.21); reserva no liquidada + reintento explícito 3/3 (no liquidado USD 0.03 conservado, límite ampliado completa, 9 reservas, 3 tareas, 9 llamadas). Duplicados secuenciales/concurrentes de `/procesar` y `/contrato`, flujo excepción→resolución→aprobación→contrato (R06), 409 de aprobación duplicada, rechazo terminal, crash entre aprobación y generación y crash durante generación: 3/3 cada uno.
- **OTel:** escenario `otel_trazabilidad_completa` 3/3: un solo `trace_id` entre timeout/reintento/reinicio/aprobación/generación, 3 intentos con 3 `span_id` distintos, 21 spans exportados (2 intentos procesar, 1 generar, 5 Pasos, 9 GenAI), links a intento anterior y aprobación, `gen_ai.client.inference` v0.1.0 con `NO_CONTENT`, `error.type=proveedor_timeout` en el fallo, 0 fugas de PII, 0 spans de intento/Paso abiertos, orígenes `procesar,aprobar,contrato` y `UsoProveedor` con el mismo trace_id.
- **SIGKILL real (Linux/POSIX):** 2 escenarios × N=3 = **6/6 OK** (`IC95 Wilson 61.0–100.0 %`), worker 1 en subproceso real con wrapper lento inyectado por `scripts/p6_worker_lento.py` (sin hooks en `src/`), muerto con `SIGKILL` (`exit -9`), worker 2 retoma tras vencer arriendo real de 2 s (heartbeat 0.5 s). Extracción: reclamo mediana/máximo **1823.8 / 1874.8 ms**, reanudación **3929.6 / 4099.5 ms**, 4 Pasos completados una vez, 0 Contratos, liquidado USD 0.08, no liquidado USD 0.01 (1 reserva no liquidada), invariante OK. Generación: reclamo **1741.6 / 1859.8 ms**, reanudación **2121.3 / 3419.2 ms**, 5 Pasos, 1 Contrato, 1 snapshot, 2 intentos (abandonado + completado), sin temporales huérfanos, liquidado USD 0.08, no liquidado USD 0.00. En Windows el test se omite y se marca explícitamente (skip).
- **No regresión funcional (split eval):** **30/30 legajos comparados sin diferencias** (`diferencias_total=0`), 122 documentos, 582 campos esperados del dataset (756 filas de campos persistidos del catálogo comparadas), 130 Pasos, 420 Hallazgos, 113 Excepciones, 10 snapshots y 10 Contratos (texto normalizado + hashes DOCX/PDF) idénticos entre SQLite en proceso y durable PostgreSQL + worker; estados `contrato_generado=10`, `requiere_revision=20`; 234 llamadas al Proveedor en ambos modos. Política: se aprueba y genera Contrato solo desde `listo_para_aprobacion` (los 20 en revisión no se aprueban ni generan; compuerta humana de P3 intacta). Tiempo total de la corrida de 30 en esta única pasada: 26.757 s SQLite vs 126.503 s durable (referencia local del entorno, no es benchmark de SLA).
- **Benchmark de overhead:** 30 legajos eval × 3 repeticiones medidas, 1 warm-up completo descartado por brazo. Total por legajo mediana / máximo ms: **A SQLite en proceso 771.9 / 1628.4**; **B PostgreSQL en proceso directo (`BaseDatosPostgreSQL` inyectada) 3325.7 / 4214.3**; **C durable PostgreSQL + worker 3658.2 / 4910.3**. Procesamiento (mediana): 697.8 / 3123.6 / 3427.7 ms; por Paso Extracción: 185.2 / 464.3 / 680.0 ms (tablas completas de fases y Pasos en el reporte). Transacciones/consultas por pasada: A 20 252 sentencias SQL (4 949 SELECT, 4 373 escrituras, 4 706 BEGIN); B `xact_commit` 5 443 / `xact_rollback` 4 040 / `tup_returned` 1 190 615 (mediana); C `xact_commit` 9 873 / `xact_rollback` 6 658 / `tup_returned` 2 326 990 (mediana); llamadas Proveedor 234/pasada en los tres brazos; tareas 0/0/40, intentos 0/0/40, reservas 0/0/234. Medición local Docker/WSL2 con `fsync=on` y `synchronous_commit=on`; incluye apertura de conexión por operación y sondeo configurado (sondeo 0.01 s, espera API 0.01 s); **no es SLA ni p95 concluyente**.
- **Calidad y tests:** `ruff check .` → `All checks passed!`; `mypy` (strict, `src`) → `Success: no issues found in 115 source files`. Suite completa PG en 4 shards Docker (todos los archivos de tests, `PYTHONPATH=/trabajo/src`, `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:5432/docagent` en el namespace del contenedor; equivalente host `postgresql://docagent:docagent@127.0.0.1:55432/docagent`): **835 passed, 1 skipped, 5 deselected** (shards 133/295/200/207; duraciones 3:06–6:05; skip = rama no-POSIX de SIGKILL; deselect = marcadores `integracion`/`real`), incluyendo `test_harness_escenarios`, `test_harness_no_regresion`, `test_harness_benchmark`, `test_harness_reporte`, `test_harness_sigkill` (real en Linux), `test_otel_durable_postgres` (ticket 20 con fixes) y toda la suite P3. `docker compose -f docker-compose.p6.yml config --quiet` → exit 0. P3 `python -m docagent eval --proveedor falso --split eval --dataset data/sintetico/v1 --salida-json /tmp/det.json --reporte /tmp/rep.md` → exit 0 (30 legajos, reporte generado; `docs/eval/determinista.json` y `docs/evaluacion-docagent.md` intactos). `python scripts/smoke_real_p6.py` sin `OPENCODE_API_KEY` → estado «pendiente de clave OpenCode Go», exit 0 sin red; `make eval-real` sin cambios de contrato.
- **Cobertura de módulos nuevos (justificación):** no se impone umbral 80% al harness de integración porque los 25 escenarios (75 repeticiones), la no regresión de 30 legajos, el benchmark de 3 brazos y el SIGKILL real se ejecutan completos contra PostgreSQL real en esta evidencia y en el job CI `harness-p6`; pytest cubre reporte reproducible (mutación/regeneración), smoke sin red, definiciones versionadas, subconjuntos representativos de escenarios (incluido OTel), no regresión (comparación + detección de diferencias), benchmark (3 brazos) y SIGKILL (skip fuera de POSIX + ejecución real en Linux).
- **Límites honestos:** at-least-once (un crash entre llamada paga y checkpoint puede duplicar la llamada; se reporta aparte; no hay exactly-once), N chico (N=3; se usan IC 95 % Wilson y mediana/máximo, sin p95 concluyente), `ProveedorFalso` costo 0/sintético (no mide costo ni calidad real de un LLM), sin alta disponibilidad ni failover, tiempos de benchmark/SIGKILL de un entorno local Docker/WSL2 (no SLA), `SIGKILL` sólo Linux/POSIX (en Windows se omite), y el overhead durable incluye conexión por operación y sondeo con la configuración declarada.

**Revisión Codex P2 (2026-12-22) — 3 correcciones aplicadas con TDD:**

- `f9c3d28` **P2-1 reporte de no regresión:** `src/docagent/harness/reporte.py` ahora deriva el resultado de `diferencias_total`, diferencias reales y completitud (`dataset.legajos` vs `comparados.legajos` y detalle de legajos únicos). Si hay diferencias o faltan legajos, muestra **FALLÓ la comparación de no regresión**, el conteo de diferencias, legajos afectados/faltantes, motivos y detalle del modo base, sin afirmar «sin diferencias» ni «idénticos»/«iguales en ambos modos». Con 30/30 y 0 diferencias conserva el texto exitoso. Tests en `tests/test_harness_reporte.py` cubren diferencias, legajo faltante (por conteo y por detalle), texto exitoso real y regeneración consistente.
- `a14809f` **P2-2 completitud del dataset eval:** `src/docagent/harness/observacion.py` valida el split contra el manifiesto completo (`archivos` del split, `conteos.legajos_por_split`, exactamente los 30 legajos `eval-001..eval-030`, existencia de todos los archivos, `ground_truth.json` presente, sin legajos no declarados y SHA-256 de documentos) y falla con `ErrorDatasetIncompleto` antes de ejecutar/comparar; el CLI devuelve 2 sin generar JSON/reporte y `ejecutar_no_regresion` exige N=30 real. Tests en `tests/test_harness_dataset_completo.py` cubren dataset real completo (30/122), carpeta de legajo faltante (`eval-017`), `ground_truth.json` faltante (`eval-005`) y CLI con salidas ausentes.
- `5513cac` **P2-3 conteos de repetición:** `ConfigHarness.__post_init__` exige `n_escenarios > 0`, `n_sigkill > 0`, `repeticiones_benchmark > 0` y `pases_warmup_benchmark >= 0` (0 permitido sólo para warm-up); el CLI valida antes de tocar PostgreSQL/dataset y devuelve 2 con «Argumentos inválidos» sin crear JSON/reporte; `ejecutar_benchmark` y `ejecutar_sigkill` validan overrides explícitos; el chequeo de no regresión del CLI también falla si `comparados.legajos != dataset.legajos`. Tests en `tests/test_harness_cli_validacion.py` cubren ceros/negativos por parámetro, warm-up 0 permitido con valores válidos (benchmark mockeado) y overrides directos.
- **Regeneración del reporte:** `python scripts/harness_durabilidad.py --solo reporte --salida-json docs/eval/durabilidad-p6.json --reporte docs/evaluacion-durabilidad-p6.md` se ejecutó desde el JSON crudo real; el contenido generado es idéntico al versionado (la corrida real ya era 30/30 con 0 diferencias, JSON crudo intacto). No se repitió la corrida completa de ~28 min porque los datos crudos no cambian; sí se corrió el subset relevante contra PostgreSQL.
- **Verificación:** `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent pytest tests/test_harness_reporte.py tests/test_harness_dataset_completo.py tests/test_harness_cli_validacion.py tests/test_harness_no_regresion.py tests/test_harness_benchmark.py tests/test_harness_sigkill.py tests/test_documentacion.py -q` → **33 passed, 1 skipped** (skip = rama no-POSIX de SIGKILL; el SIGKILL real Linux ya quedó validado en la corrida del commit `12eebae`), y `pytest tests/test_harness_escenarios.py -q` → **2 passed**. `ruff check .` → `All checks passed!`; `mypy` → `Success: no issues found in 115 source files`. `git merge feat/docagent-p6` → `Already up to date` (base `12eebae`).

**Nota de alcance del smoke real P6 (revisión final, 2026-12-22):**
`scripts/smoke_real_p6.py` no se ejecutó con `OPENCODE_API_KEY` (solo la rama
sin clave, «pendiente de clave OpenCode Go»). Con clave, el script ejecuta el
arnés de Evaluación P3 en SQLite **en proceso** (`ejecutar_evaluacion` con
`ProveedorOpenCodeGo`), no el stack durable PostgreSQL + worker: no ejercita
cola, arriendo, fencing, ledger durable ni OTel. Es una limitación conocida y
documentada del smoke real opcional; la cobertura durable vive en la suite PG,
el harness y el `SIGKILL` real.

## Comments

- **2026-12-24 — Cierre registrado (merge del PR #1, 2026-12-22).**
  Ticket 21 (`feat/p6-21`) mergeado en `feat/docagent-p6`/PR #1: head del PR
  `ac169fd`, merge a `main` `b309137` (22/12/2026). Commits `1c21d35`,
  `0c33aeb`, `523b118` y fixes Codex `f9c3d28`, `a14809f`, `5513cac`, `d878337`.
  Evidencia real (Docker/Linux, commit `12eebae`, 2026-12-22): 75/75
  escenarios deterministas, 6/6 SIGKILL real, no regresión 30/30
  (`diferencias_total=0`) y benchmark de 3 brazos; suite PG en 4 shards
  `835 passed, 1 skipped, 5 deselected`; `ruff check .` y `mypy` OK. CI del PR
  (`51142338076`) y post-merge en `main` (`51144902220`): verde en los 3 jobs.
