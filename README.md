# DocAgent — ingreso documental agéntico para alquileres

Pipeline con estado que convierte una carpeta de documentos sintéticos de un postulante (DNI, recibo
de sueldo y contrato de alquiler) en un **Legajo** verificado y un **Contrato generado** listo para
revisión humana: extracción con evidencia, cruce OCR, verificación determinística, bandeja de
excepciones HITL, aprobación humana, snapshot inmutable, generación DOCX/PDF y auditoría
append-only. Para equipos inmobiliarios, gestorías y quienes construyen y evalúan sistemas
documentales con IA.

**Estado:** v1 + P6 — Fase B (tickets 01–15) y P6 (tickets 16–22 implementados: modo durable
PostgreSQL 17 + worker, reintentos/backoff, presupuesto con reservas, OTel opcional) · **Licencia:**
MIT · **CI:** [![CI](https://github.com/JuanAresse/docagent-alquileres/actions/workflows/ci.yml/badge.svg)](https://github.com/JuanAresse/docagent-alquileres/actions/workflows/ci.yml)

**Demo y quickstart:** [Quickstart](#quickstart) · [Resultados P3](#resultados) · [Durabilidad P6](#resultados-p6) · [Guion demo P6](docs/demo-p6.md) · [Reporte P3](docs/evaluacion-docagent.md) · [Reporte P6](docs/evaluacion-durabilidad-p6.md) · [Guía técnica](docs/guia-tecnica.md) · [ADRs](docs/adr/) · [English summary](README.en.md) · [Guion del video](docs/guion-video.md)

> **Solo datos sintéticos.** Dataset, legajos, nombres, DNI, CUIL y montos son ficticios; no hay PII
> real. La demo no tiene autenticación real ni debe usarse con documentos reales (ADR 0005); el
> contrato generado no tiene validez legal.
>
> **Video de 3 minutos: producido por el agente y aprobado por el owner el 27/12/2026.**
> [`docs/demo/docagent-demo-3min.mp4`](docs/demo/docagent-demo-3min.mp4) (2:59,40; subtítulos ES incrustados) y [`docs/demo/docagent-demo-3min-en.mp4`](docs/demo/docagent-demo-3min-en.mp4) (misma duración; subtítulos EN incrustados), con [`docagent-demo-3min.srt`](docs/demo/docagent-demo-3min.srt) (ES), [`docagent-demo-3min.en.srt`](docs/demo/docagent-demo-3min.en.srt) (EN) y [`docagent-demo-3min-poster.png`](docs/demo/docagent-demo-3min-poster.png) (póster: placa de cierre); guion en [`docs/guion-video.md`](docs/guion-video.md). P6 está implementado (ver [durabilidad P6](#resultados-p6), [runbook](docs/despliegue.md) y ADRs 0012–0016).

| Qué es | Evidencia | Stack |
|---|---|---|
| De documentos a Legajo verificado y contrato: cada Hallazgo no conforme abre una Excepción con Evidencia; nada se aprueba solo. En P6 el pipeline corre en PostgreSQL 17 con worker durable, reintentos y presupuesto con reservas. | P3 real (`deepseek-v4.1-flash`): 30 Legajos sintéticos, 582 campos, 549/582 = 94.3 %, costo USD 0.07246586, fugas 0/20. P3 determinista: 542/582 = 93.1 %. P6 harness con PostgreSQL 17 real: 75/75 escenarios, no regresión 30/30, SIGKILL real 6/6. | Python 3.12+, FastAPI, Pydantic v2, SQLite WAL (modo en proceso) o PostgreSQL 17 + worker (modo durable), Jinja2, Tesseract, LibreOffice, OpenTelemetry opcional, Docker Compose, OpenCode Go |

<a id="resultados"></a>
## Resultados medidos

**Límites de las cifras P3:** N = 30 Legajos sintéticos (122 Documentos, 582 campos esperados) del
split `eval` congelado; **una sola corrida versionada** por condición (22/12/2026); **no es holdout
ciego** (se usó `dev` para desarrollo); la corrida real usa `OcrFalso` derivado del Ground truth **sin
ruido** y un solo modelo; 28/30 Legajos completaron el pipeline y 2/30 quedaron en `error_procesamiento` (`respuesta_invalida` en
Extracción: `eval-013`, `eval-018`); no hay usuarios reales ni uso en producción.
Proporciones con IC 95 % Wilson; medias macro sin IC.

### Corrida real — OpenCode Go (`deepseek-v4.1-flash`)

Condiciones: `2026-12-22T05:10:22Z`, commit `b334faf7daa3b747a94f72298959b2301bdbcb83`, dataset `sintetico-v1` (hash de manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`), prompts `clasificacion@1`/`extraccion@1`, reglas `reglas@1`,
sesión `eval-real-20261222-r2`, presupuesto tope USD 1.80 / USD 0.25 por Legajo. Mide el modelo real y el pipeline
completo; el OCR de referencia es `OcrFalso` con texto del Ground truth sin perturbaciones y el PDF usa
`ConvertidorPdfFalso`.

| Métrica | Resultado (IC 95 % Wilson) | N | Condición |
|---|---|---|---|
| Exactitud por campo (micro) | 549/582 = 94.3 % (IC 95 % 92.1–95.9 %) | 582 | campos esperados del Ground truth |
| Exactitud de clasificación (tipo) | 122/122 = 100.0 % (IC 95 % 96.9–100.0 %) | 122 | 4 clases |
| Exactitud de calidad | 114/122 = 93.4 % (IC 95 % 87.6–96.6 %) | 122 | 4 clases |
| Detección de inconsistencias — precisión / recall (micro) | 96/123 = 78.0 % (IC 95 % 69.9–84.5 %) / 96/113 = 85.0 % (IC 95 % 77.2–90.4 %) | 123 / 113 | contra oráculo del Ground truth; recall de instancias inyectadas 74/87 = 85.1 % |
| Tasa straight-through (`listo_para_aprobacion`) | 0/30 = 0.0 % (IC 95 % 0.0–11.4 %) | 30 | tras `POST /procesar`; `requiere_revision` 28/30 = 93.3 %; `error_procesamiento` 2/30 = 6.7 % |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | Legajos con Hallazgos no conformes del oráculo que llegan a `listo_para_aprobacion` |
| Documento generado | 0 evaluados; 30 fuera de la métrica (28 `requiere_revision`, 2 `error_procesamiento`; N=0, no aplica) | 0 | no se aprueban Legajos en la evaluación |
| Costo real del Proveedor | USD 0.07246586 (`list_cost`; `uso_proveedor` USD 0.06499398; `allowance` USD 0.08695874) | 30 | `usage.opencode.list_cost`, `billing_source=go-plus` |
| Tokens (total) | `usage.opencode` entrada 278,123 / salida 81,916 (`uso_proveedor` 271,943 / 69,628) | 30 | 237 llamadas HTTP vs 230 filas de uso (2 Legajos con `respuesta_invalida` y reintentos de JSON) |
| Latencia de pared por Legajo (p50 / p95) | 21,614.8 / 36,067.7 ms | 30 | incluye red y modelo; Proveedor por llamada p50/p95 1,995.0 / 4,546.6 ms (230 llamadas); total por Legajo (suma) p50/p95 17,600.5 / 23,140.5 ms |

### Corrida determinista — `ProveedorFalso` + `OcrFalso` + simulador sembrado

Condiciones: `2026-12-22T05:08:13Z`, commit `b334faf7daa3b747a94f72298959b2301bdbcb83`, mismo dataset y reglas `reglas@1`; `simulador@1` con semilla `20261222` y tasas declaradas de
5 % (campo omitido, error de clasificación, valor erróneo y error OCR), 0 red y 0 clave, `ConvertidorPdfFalso`. Mide
el pipeline, las reglas y el arnés; **no mide la calidad de un LLM**.

| Métrica | Resultado (IC 95 % Wilson) | N | Condición |
|---|---|---|---|
| Exactitud por campo (micro) | 542/582 = 93.1 % (IC 95 % 90.8–94.9 %) | 582 | campos esperados del Ground truth |
| Exactitud de clasificación (tipo) | 120/122 = 98.4 % (IC 95 % 94.2–99.5 %) | 122 | 4 clases |
| Exactitud de calidad | 118/122 = 96.7 % (IC 95 % 91.9–98.7 %) | 122 | 4 clases |
| Detección de inconsistencias — precisión / recall (micro) | 113/155 = 72.9 % (IC 95 % 65.4–79.3 %) / 113/113 = 100.0 % (IC 95 % 96.7–100.0 %) | 155 / 113 | contra oráculo del Ground truth; recall de instancias inyectadas 87/87 = 100.0 % |
| Tasa straight-through (`listo_para_aprobacion`) | 2/30 = 6.7 % (IC 95 % 1.8–21.3 %) | 30 | tras `POST /procesar`; `requiere_revision` 28/30 = 93.3 % |
| Tasa de fugas (objetivo 0) | 0/20 = 0.0 % (IC 95 % 0.0–16.1 %) | 20 | Legajos con Hallazgos no conformes del oráculo que llegan a `listo_para_aprobacion` |
| Documento generado | 2 evaluados (`eval-003`, `eval-007`); texto exact-match DOCX y PDF 0/2 = 0.0 % (IC 95 % 0.0–65.8 %); marcadores correctos 24/26 = 92.3 % (IC 95 % 75.9–97.9 %) | 2 | 28 Legajos fuera de la métrica por `requiere_revision` |
| Costo y tokens del Proveedor | USD 0.00 y 0 tokens (uso simbólico; no aplica costo de modelo) | 30 | `ProveedorFalso`/`OcrFalso` |
| Latencia de pared total por Legajo (p50 / p95) | 725.3 / 1064.2 ms | 30 | overhead del pipeline y del arnés sobre TestClient; no determinista |

**Lectura P3:** la corrida determinista demuestra reproducibilidad del pipeline y del arnés; la real
muestra el modelo sobre texto de referencia perfecto y con N chico: 28/30 Legajos requirieron
revisión, 2/30 terminaron en `error_procesamiento` y 0 contratos se evaluaron; la precisión de 78.0 % tiene 27 falsos
positivos de `R10_confianza_minima` y el recall de 85.0 % tiene 17 falsos negativos (incluidos los campos sin extraer
de los Legajos fallidos). Detalle, matrices de confusión y fallas en [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md); crudos versionados [`docs/eval/real-opencode.json`](docs/eval/real-opencode.json) y
[`docs/eval/determinista.json`](docs/eval/determinista.json).

<a id="resultados-p6"></a>
### Durabilidad P6 — harness con `ProveedorFalso` y PostgreSQL 17 real

Condiciones: `2026-12-22T14:11:12Z`, commit `12eebaeaf8761dce6af362a43bbf169556e13711`, dataset `sintetico-v1` (`eval`: 30 Legajos, 122 Documentos, 582 campos), PostgreSQL
17.12 real (`fsync=on`, `synchronous_commit=on`), Linux WSL2 x86_64, AMD Ryzen 7 5700U (16 hilos), Python 3.12.16; N=3 por
escenario determinista y por escenario SIGKILL; 3 repeticiones de benchmark + 1 warm-up descartado;
`ProveedorFalso`/`OcrFalso` con costos sintéticos. Es una **medición local del harness**; no es un SLA ni una garantía
de producción. Reporte generado desde el JSON crudo: [`docs/evaluacion-durabilidad-p6.md`](docs/evaluacion-durabilidad-p6.md) y [`docs/eval/durabilidad-p6.json`](docs/eval/durabilidad-p6.json).

| Métrica | Resultado (IC 95 % Wilson) | N | Condición |
|---|---|---|---|
| Escenarios deterministas (25 escenarios) | 75/75 = 100.0 % (IC 95 % 95.1–100.0 %) | 75 | reloj y azar inyectables, sin `sleep`; 25 escenarios × 3 repeticiones con PostgreSQL real |
| Duplicados de dominio (tareas / Pasos / Contratos / snapshots) | 0 / 0 / 0 / 0 | 75 | fencing y claves idempotentes de P3 impiden escrituras dobles |
| Llamadas al Proveedor duplicadas (ventana at-least-once) | 6 en 2 escenarios (`llamadas_proveedor=6`): `caida_extraccion_despues_llamar` 3 + `arriendo_vencido_fencing` 3 | 75 | crash entre llamar y confirmar; duplicado esperado y contado aparte |
| Presupuesto por Legajo (ledger USD) | invariante normal OK; borde 0.24 / 0.03 / 0 USD (liquidado / no liquidado / liberado); reservas abiertas 0 | 75 | `NUMERIC(12,6)`; reserva antes de llamar; timeout/5xx/arriendo vencido → no liquidada; sin anomalías de contrato (costo real ≤ estimación) |
| No regresión funcional (split `eval`) | 30/30 legajos comparados sin diferencias (`diferencias_total=0`); 10 contratos, 130 Pasos y 122 Documentos idénticos | 30 | SQLite en proceso vs durable PostgreSQL + worker; 234 llamadas al Proveedor en ambos |
| Trazabilidad OTel | 1 `trace_id` por Legajo; 3 intentos con 3 `span_id` nuevos; 9 spans GenAI v0.1.0 `NO_CONTENT`; 0 fugas de PII; 0 spans abiertos | 1 | W3C persistido por Legajo; links a intento previo y aprobación; exportador no bloqueante |
| SIGKILL real (Linux/POSIX) | 6/6 = 100.0 % (IC 95 % 61.0–100.0 %); reclamo med/máx. 1823.8 / 1874.8 ms (extracción) y 1741.6 / 1859.8 ms (generación); reanudación 3929.6 / 4099.5 y 2121.3 / 3419.2 ms | 6 | worker real muerto con SIGKILL en Extracción y Generación; exit -9; 0 contratos duplicados |
| Benchmark local por Legajo (mediana / máximo) | SQLite 771.9 / 1628.4 ms; PostgreSQL en proceso 3325.7 / 4214.3 ms; durable PostgreSQL + worker 3658.2 / 4910.3 ms | 3 + 1 warm-up | mismo conjunto `eval`; overhead de sondeo/transacciones; mediana/máximo, no p95 ni SLA |
| Smoke real opcional P6 | pendiente de clave OpenCode Go | — | `make smoke-real-p6` / `python scripts/smoke_real_p6.py`; sin clave termina con estado pendiente y exit 0, sin red |

**Qué aporta P6 (sin cambiar el dominio ni la API de P3):**

- **Modo durable (`DOCAGENT_EJECUCION=durable`):** PostgreSQL 17 como almacén único (tablas de dominio P3 + tablas P6), API y
  worker en procesos separados; `POST /procesar` y `POST /contrato` encolan o se unen a una tarea durable y esperan el
  resultado (`GET /api/legajos/{id}/ejecucion` expone tareas, intentos, `trace_id` y ledger).
- **Recuperación:** arriendo con época, heartbeat y fencing transaccional; checkpoints = Pasos `completado`
  de P3; reanudación desde el primer Paso no completado; reintentos automáticos de errores
  transitorios con backoff exponencial Full Jitter y `Retry-After` persistido.
- **Aprobación y generación:** la compuerta humana no retiene workers; `POST /contrato` en `aprobado` crea una tarea `generar_contrato`
  separada que lee solo el Snapshot aprobado, con fecha de emisión y PDF normalizado.
- **Presupuesto por Legajo:** ledger en USD exactos (`NUMERIC(12,6)`), reserva máxima antes de cada llamada
  paga: se garantiza `liquidado + reservado_abierto + no_liquidado + estimado ≤ límite` (si no entra,
  no se llama); liquidación en la transacción fenced atómica de caché + uso + reserva por Documento
  (el Paso se confirma al final), liberación si no hubo cobro y reserva `no_liquidada` conservadora
  ante timeout/5xx/arriendo vencido. Un costo real mayor que la estimación se detecta como anomalía de
  contrato (se registra, audita y expone), se liquida al costo real y corta la tarea sin reintento:
  `comprometido` puede superar el límite por ese cargo conocido y queda visible; nunca se continúa
  gastando en silencio.
- **Observabilidad OTel opcional:** contexto W3C persistido por Legajo, span nuevo por intento y por
  Paso, spans GenAI `gen_ai.client.inference` v0.1.0 con captura `NO_CONTENT` (sin PII), exportador OTLP no bloqueante hacia el
  colector opcional del perfil `observabilidad`.

**Límites de P6 (honestos):** **at-least-once, no exactly-once:** un crash entre la llamada paga al
Proveedor y la confirmación del checkpoint puede repetir esa llamada; el harness la mide y reporta
por separado (6 llamadas duplicadas en 2 escenarios; 0 tareas/Pasos/Contratos/snapshots duplicados),
y el fencing impide escrituras dobles. **N chico:** N=3 por escenario y repetición; los IC 95 %
Wilson son anchos (p. ej. 43.9–100.0 % por escenario) y para tiempos se informa mediana y máximo, no
p95 concluyente. **ProveedorFalso:** escenarios y benchmark usan `ProveedorFalso`/`OcrFalso` con costo 0 o sintético; no
miden costo, calidad ni latencia de un LLM real ni reemplazan las Evaluaciones de calidad P3.
**Overhead local, no SLA:** los tiempos son de este host/VM Linux (fecha, commit, CPU, PostgreSQL y
contenedor arriba); no son un acuerdo de nivel de servicio ni comparación entre proveedores, y el
modo durable abre conexiones por operación y sondea la cola. **Sin alta disponibilidad:** PostgreSQL
y worker son procesos únicos locales; no se prueba failover, réplica ni pérdida de la base; tampoco
es un SLA de producción. **SIGKILL solo Linux/POSIX:** en Windows se marca omitido; los escenarios
deterministas simulan la muerte con reloj inyectable y fencing y no sustituyen la prueba real.
**Defaults de demo:** presupuesto USD 0.25 por Legajo, USD 3.00 por corrida, factor 3×, antigüedad
60 días y tolerancia 5 % son cotas/parámetros de demostración, no valores de un cliente real (ADR
0011); el smoke real P6 sigue pendiente de clave OpenCode Go.

<a id="evaluacion"></a>
## Cómo se evalúa (y qué no prueba)

- **P3 — Dataset y graders:** `sintetico-v1` (50 Legajos ficticios: 20 `dev` / 30 `eval`) con generador abierto y
  determinista, manifiesto con semilla, conteos y hashes; cada Documento lleva «MUESTRA SINTÉTICA —
  SIN VALIDEZ» y cero PII real ([README del dataset](data/sintetico/v1/README.md)). Graders determinísticos: exactitud por campo y F1 de tokens
  contra el Ground truth; accuracy y matriz de confusión; oráculo por Legajo = Hallazgos no
  conformes del **Verificador** puro `reglas@1` sobre el Ground truth; precisión/recall; straight-through,
  revisión y fugas; contrato contra golden; costo/latencia.
- **P3 — Simulador y límites:** `ProveedorFalso`/`OcrFalso` en evaluación usan `simulador@1` (semilla `20261222`, perturbaciones
  sembradas y contadas); la corrida real no aplica perturbaciones y usa `OcrFalso` con texto del Ground
  truth sin ruido. La determinista no prueba calidad de un LLM; la real no es holdout ciego: una
  corrida, un modelo, N=30, sin OCR real ni documentos reales, sin producción, autenticación,
  concurrencia ni legalidad del contrato; el PDF usa `ConvertidorPdfFalso`; los Legajos que requieren revisión no se
  aprueban en la evaluación ([ADR 0017](docs/adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md), [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md)).
- **P6 — Harness de durabilidad:** `scripts/harness_durabilidad.py` (`make harness-p6`) corre contra PostgreSQL real: 25 escenarios
  deterministas (caídas antes/después de reservar, llamar y confirmar; arriendo vencido y fencing;
  dos workers compitiendo; timeout/429 con `Retry-After`; 5xx agotado; error permanente; backoff persistido
  entre reinicios; procesar/contrato duplicados secuenciales y concurrentes; flujo
  excepción→resolución→contrato; 409 de aprobación duplicada; rechazo terminal; crash entre
  aprobación y generación; caída de generación; presupuesto exacto, insuficiente y no liquidada con
  reintento explícito; trazabilidad OTel completa), `SIGKILL` real de un worker Linux/POSIX en Extracción
  y Generación, no regresión de los 30 Legajos `eval` (SQLite en proceso vs durable PostgreSQL +
  worker) y benchmark A/B/C con warm-up descartado. Cada proporción lleva N e IC 95 % Wilson; el
  reporte [`docs/evaluacion-durabilidad-p6.md`](docs/evaluacion-durabilidad-p6.md) se genera solo desde [`docs/eval/durabilidad-p6.json`](docs/eval/durabilidad-p6.json).
- **P6 — Qué NO prueba:** exactly-once de Proveedor, alta disponibilidad/failover, SLA de
  producción, calidad o costo de un modelo real (usa `ProveedorFalso`), fallas de red reales, ni reemplaza las
  Evaluaciones de calidad P3. La cobertura de módulos nuevos se apoya en las suites PG/harness/OTel
  y el job `harness-p6` de CI (ver guía técnica).

<a id="quickstart"></a>
## Demo y quickstart (verificable en 5–10 min)

Requisitos: Docker con Compose v2 y, para smoke/tests, Python ≥ 3.12 con `.venv` (`python -m venv .venv` y `.\.venv\Scripts\python -m pip install -e ".[dev]"` en Windows;
`make install` en Linux/macOS/WSL). `make` es opcional.

**Stack por defecto (deploy-ready): PostgreSQL 17 + API + worker durable.**

```bash
make up       # docker compose up --build -d (db + api + worker con healthchecks)
make seed     # docker compose run --rm api docagent seed (fixtures JSON y 4 Legajos semilla)
make smoke    # .venv/bin/python scripts/smoke_e2e.py --url http://localhost:8000
```

En PowerShell sin `make`:

```powershell
docker compose up --build -d
docker compose ps                 # db y api healthy; worker Up (healthcheck HTTP desactivado)
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready
docker compose exec api docagent seed   # alternativa: docker compose run --rm api docagent seed
Start-Process http://localhost:8000/
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
docker compose down -v            # reset completo: borra PostgreSQL y el volumen de datos
```

- **Red en el primer arranque:** el primer `docker compose up --build -d` baja imágenes y dependencias (requiere red); con la imagen construida y PostgreSQL descargado, la demo (seed, UI, smoke y `ProveedorFalso`) corre local sin clave ni red externa.
- **Seed y smoke:** `docagent seed` es idempotente; escribe los fixtures JSON en el volumen compartido `/app/var/datos/demo/fixtures_falso.json` y `fixtures_ocr.json`
  (79 Documentos `dev`) y crea `demo-limpio` (`dev-001`, `listo_para_aprobacion`), `demo-discrepancia` (`dev-002`, `requiere_revision`, 1 Excepción `R10_confianza_minima` con candidatos y
  Evidencia), `demo-regla-negocio` (`dev-019`, 3 Excepciones) y `demo-documento-otro` (`dev-017`, 4 Excepciones); la discrepancia de `demo-discrepancia` es un fixture inyectado por `ProveedorFalso` (+2 % en `ingreso_neto`), no un error observado de un modelo real. `make smoke` sube `dev-003` y `dev-004` → `POST /procesar`
  (en durable encola y espera al worker) → resuelve con `asignar_valor` → aprueba → genera contrato → descarga
  DOCX/PDF verificando Content-Type, bytes mágicos y SHA-256 → Auditoría e integridad.
- **Recorrido UI (`http://localhost:8000/`):** abrí `demo-discrepancia`, elegí el candidato OCR de `ingreso_neto`, escribí un motivo y tocá
  **Asignar valor** → **Aprobar Legajo** (Snapshot aprobado v1 con hash) → **Generar contrato**
  (tarjeta «Contrato generado») → **Descargar DOCX/PDF**. `demo-limpio` ya está listo para aprobar; `demo-documento-otro`
  muestra `C03` y `R01` (solo rechazo). El aviso «Solo datos sintéticos» permanece visible.
- **Matar y recuperar el worker:** `docker compose kill worker` (o `stop`) con una tarea en cola o a mitad de un Paso y luego
  `docker compose start worker`: la tarea se reclama al vencer el arriendo (`DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS=30` por defecto) y se reanuda desde el último Paso
  completado. Seguí tareas, intentos, `trace_id` y ledger en `GET /api/legajos/{id}/ejecucion` y `docker compose logs worker`; runbook completo en [`docs/despliegue.md`](docs/despliegue.md) y guion operativo de demo de 2–3 minutos en [`docs/demo-p6.md`](docs/demo-p6.md).
- **Colector OTel opcional:** `DOCAGENT_OTEL_HABILITADO=true docker compose --profile observabilidad up -d` agrega `otel-collector` (imagen fijada `otel/opentelemetry-collector-contrib:0.115.1`, OTLP HTTP `:4318`, config [`deploy/otel-collector-config.yaml`](deploy/otel-collector-config.yaml),
  exportador `debug` local). Deshabilitado por defecto; un exportador caído no bloquea el dominio.
- **Alternativa SQLite / en proceso (P3):** `docker compose -f docker-compose.sqlite.yml up --build -d` (o `make up-sqlite`), `docker compose -f docker-compose.sqlite.yml exec app docagent seed` (o `make seed-sqlite`), smoke con `make smoke-sqlite` y reset con `docker compose -f docker-compose.sqlite.yml down -v`
  (`make down-sqlite`). Usa el proyecto `docagent-sqlite` (volumen y red propios): un solo servicio `app` con SQLite WAL y pipeline
  en proceso; no ofrece las garantías de P6.
- **Harness P6, reporte y smoke real opcional:**

  ```bash
  export DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@localhost:55432/docagent
  make harness-p6           # escenarios + no regresión + benchmark + SIGKILL Linux (JSON y reporte)
  make harness-p6-reporte   # regenera docs/evaluacion-durabilidad-p6.md solo desde el JSON crudo
  make smoke-real-p6        # sin OPENCODE_API_KEY: «pendiente de clave OpenCode Go» (exit 0, sin red)
  ```

  El harness exige PostgreSQL real de pruebas (`DOCAGENT_TEST_POSTGRES_URL`, `--pg-url` o `HARNESS_P6_ARGS`); en Windows omite SIGKILL y lo
  declara (la prueba real corre en Linux/CI/Docker). El smoke real P6 pago es opcional, no corre en
  CI y queda pendiente de clave OpenCode Go.
- **Evaluación determinista P3 y corrida real opcional:** `.\.venv\Scripts\python -m docagent eval --proveedor falso --split eval` (o `make eval`, ~30 s, sin red) regenera JSON
  y reporte. `make eval-real` (o `docagent eval --proveedor opencode-go --split eval`) requiere `OPENCODE_API_KEY` (entorno o `.env.local`, nunca en el repo), Docker en Windows
  (poppler/soffice no están en el host) y presupuesto acotado (Makefile: corrida USD 2.00, Legajo USD 0.25, sesión `eval-real-20261222`); en Windows se corre dentro de la imagen (ver [`docs/guia-tecnica.md`](docs/guia-tecnica.md)):
  ```powershell
  docker run --rm --env-file ..\.env.local `
    -e DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00 -e OPENCODE_SESSION_ID=eval-real-20261222 `
    -v "${PWD}\docs:/app/docs" docagent:local python -m docagent eval --proveedor opencode-go `
      --split eval --salida-json docs/eval/real-opencode.json --reporte docs/evaluacion-docagent.md --commit <SHA>
  ```
- **Tests, lint y CI:** `make test` / `pytest` corre por defecto solo lo determinista y sin red (`integracion` y `real`
  excluidos). Con `DOCAGENT_TEST_POSTGRES_URL` definido, `pytest` corre además la suite PostgreSQL real (P3 PG + P6 PG: durable,
  reintentos, presupuesto, OTel, harness). `make lint` ejecuta `ruff check .` y `mypy` (strict sobre `src/`). El workflow
  [`.github/workflows/ci.yml`](.github/workflows/ci.yml) usa `postgres:17-alpine` como servicio, valida `docker compose config` (durable, perfil `observabilidad` y SQLite), corre ruff, mypy, pytest
  y un job `harness-p6` en Linux (escenarios, no regresión 30, benchmark y SIGKILL real) con artefactos
  JSON/reporte. `make test-integracion` pide Docker con Tesseract/poppler/LibreOffice reales; `make test-real` exige además `OPENCODE_API_KEY` y
  `DOCAGENT_RUN_REAL=1`. La imagen instala `.[dev]` para correr integración dentro del contenedor.

## Arquitectura y decisiones

```mermaid
flowchart LR
    OP["Operador / navegador / API HTTP"] --> API["api (FastAPI + UI Jinja2)<br/>encola tareas y espera"]
    API --> PG[("PostgreSQL 17<br/>dominio P3 + tareas_durables,<br/>intentos_tarea, reservas_presupuesto, trazas_legajo")]
    WORKER["worker (docagent worker)<br/>arriendo + heartbeat + fencing"] --> PG
    WORKER --> PF["ProveedorFalso / OcrFalso<br/>fixtures JSON en el volumen"]
    WORKER --> TOOLS["Tesseract + poppler · LibreOffice"]
    WORKER -. opcional .-> REAL["OpenCode Go (solo con clave)"]
    API -. OTLP .-> OTEL["otel-collector (perfil observabilidad)<br/>opcional, puerto 4318"]
    WORKER -. OTLP .-> OTEL
    API --> VAR["volumen docagent_var:<br/>originales, contratos, fixtures"]
    WORKER --> VAR
    subgraph FLUJOS["Flujos"]
      P["Procesamiento: Recepción → Clasificación → Extracción → Verificación"] --> H["Compuerta humana: Bandeja → resolver/rechazar → aprobar → Snapshot aprobado"]
      H --> G["Generación: tarea generar_contrato (solo Snapshot) → DOCX/PDF"]
    end
    API --> FLUJOS
    FLUJOS --> PG
```

- **Alcance y contrato:** un paquete documental (DNI, recibo de sueldo, contrato de alquiler) más la
  clase `otro`; modelos Pydantic v2 con campos extra prohibidos y valores canónicos ([ADR 0001](docs/adr/0001-alcance-v1-paquete-documental.md), [ADR 0004](docs/adr/0004-pydantic-como-contrato-de-datos.md)).
- **Sin aprobación automática:** un Legajo sin Excepciones queda `listo_para_aprobacion`; solo la acción humana
  explícita crea el Snapshot aprobado. La Confianza (alta/media/baja) se deriva del cruce
  Proveedor/OCR y de la Evidencia verificable, no de lo que declare el modelo ([ADR 0002](docs/adr/0002-sin-aprobacion-automatica.md), [ADR 0003](docs/adr/0003-confianza-por-cruce-llm-ocr.md)).
- **Verificación y reglas versionadas:** `reglas@1` (R01–R11, C01–C03) configurables por entorno; los
  defaults son de demo y no política legal ([ADR 0011](docs/adr/0011-reglas-negocio-configurables-defaults-demo.md)).
- **Durabilidad P6:** `DOCAGENT_EJECUCION=durable` usa PostgreSQL 17 como almacén único (dominio P3 + tablas P6), cola propia
  con `FOR UPDATE SKIP LOCKED` y worker separado con arriendo/época/heartbeat/fencing; checkpoints = Pasos `completado` de P3;
  reintentos con backoff exponencial Full Jitter y `Retry-After` persistido; la Generación es una tarea
  durable separada posterior a la aprobación; la compuerta humana no retiene workers; presupuesto
  USD exactos con ledger/reservas/liquidación/no liquidado; OTel con contexto W3C persistido por
  Legajo y spans GenAI v0.1.0 `NO_CONTENT` ([ADR 0006](docs/adr/0006-estado-persistido-por-paso-idempotencia.md), [ADR 0007](docs/adr/0007-persistencia-sqlite-demo-portable-postgres.md), [ADR 0012](docs/adr/0012-cola-durable-postgres-sin-broker.md), [ADR 0013](docs/adr/0013-at-least-once-checkpoints-fencing.md), [ADR 0014](docs/adr/0014-aprobacion-durable-sin-autoaprobacion.md), [ADR 0015](docs/adr/0015-presupuesto-reservas-conservadoras.md), [ADR 0016](docs/adr/0016-otel-contexto-persistido-por-intento.md)). El modo en proceso SQLite de P3 sigue intacto.
- **Trazabilidad y salida controlada:** Auditoría append-only con cadena de hashes y triggers anti
  UPDATE/DELETE; el Contrato generado sale solo del Snapshot aprobado con plantilla `contrato_locacion@1`, triggers de
  inmutabilidad, escritura atómica y PDF por LibreOffice headless en Docker ([ADR 0008](docs/adr/0008-auditoria-append-only-cadena-de-hashes.md), [ADR 0010](docs/adr/0010-generacion-solo-desde-snapshot-aprobado.md)).
- **Proveedor y privacidad:** `ProveedorFalso` (sin red) y OpenCode Go (`x-opencode-session`, prompts versionados, JSON validado
  con reintentos acotados, costo/latencia por llamada); solo datos sintéticos y redacción de
  PII/claves en logs, errores y auditoría ([ADR 0009](docs/adr/0009-proveedor-compatible-openai-intercambiable.md), [ADR 0005](docs/adr/0005-datos-sinteticos-y-redaccion-de-pii.md)); metodología y demo en [ADR 0017](docs/adr/0017-evaluacion-simulador-oraculo-ocr-referencia.md) y [ADR 0018](docs/adr/0018-demo-sin-clave-fixtures-seed-smoke.md).

## Dataset, limitaciones y próximos pasos

- **Dataset:** [`data/sintetico/v1/`](data/sintetico/v1/) (50 Legajos: 20 `dev` + 30 `eval`, 122 Documentos en `eval`, manifiesto y hash;
  regenerable con `docagent dataset generar` o `make dataset`); detalle en [`data/sintetico/v1/README.md`](data/sintetico/v1/README.md).
- **Limitaciones v1 + P6:** un paquete documental y 4 tipos; solo datos sintéticos; demo de un único
  Operador sin autenticación real; P6 es at-least-once (no exactly-once de Proveedor), sin alta
  disponibilidad ni SLA, con N chico y mediciones locales; el modo durable no cambia el dominio ni
  la compuerta humana; SQLite en proceso sigue sin garantías P6; PDF de evaluación con `ConvertidorPdfFalso`; OCR de
  referencia sin ruido en la corrida real; N=30 y una corrida; sin holdout ciego; ninguna garantía
  legal. Detalle en [`docs/evaluacion-docagent.md`](docs/evaluacion-docagent.md), [`docs/evaluacion-durabilidad-p6.md`](docs/evaluacion-durabilidad-p6.md) y [`docs/despliegue.md`](docs/despliegue.md).
- **Estado y próximos pasos:** el video de 3 min fue producido por el agente y aprobado por el owner el 27/12/2026 ([`docs/demo/docagent-demo-3min.mp4`](docs/demo/docagent-demo-3min.mp4); guion en [`docs/guion-video.md`](docs/guion-video.md)). El post se publicó en LinkedIn el 26/12/2026: [`docs/post.md`](docs/post.md) (resumen EN en [`docs/post.en.md`](docs/post.en.md)). Activación/deploy real, credenciales productivas, valores
  de presupuesto/reglas para un cliente real y piloto con datos reales quedan fuera de Fase B; el
  repo queda deploy-ready, no activado.

## Documentación y estructura

- [Guía técnica](docs/guia-tecnica.md) (tickets 01–15 y sección P6), [Reporte P3](docs/evaluacion-docagent.md), [Reporte P6](docs/evaluacion-durabilidad-p6.md), [JSON crudo P6](docs/eval/durabilidad-p6.json), [ADRs](docs/adr/) (0001–0018), [Runbook](docs/despliegue.md), [Video de 3 min (aprobado 27/12/2026)](docs/demo/docagent-demo-3min.mp4) y [Guion del video](docs/guion-video.md), [Post (publicado en LinkedIn el 26/12/2026)](docs/post.md) y [resumen EN](docs/post.en.md), [Verificación del Anexo A](docs/verificacion-anexo-a.md), [English summary](README.en.md),
  [Especificación](.scratch/docagent/spec.md), [Glosario](GLOSSARY.md), [Dataset](data/sintetico/v1/README.md), [`.env.example`](.env.example).
- `src/docagent/`: paquete instalable (API FastAPI, UI Jinja2, pipeline, extracción, verificación, revisión,
  contrato, proveedores, OCR, auditoría, dataset, evals, seed/smoke, `durable/` con
  worker/orquestador/presupuesto/reintentos, `observabilidad.py` y `harness/`). `tests/`: suite determinista, PG/harness/OTel y
  de integración. `scripts/`: smoke, `harness_durabilidad.py`, `p6_worker_lento.py`, `smoke_real_p6.py`. `data/sintetico/v1/`: dataset versionado. `docs/`: reportes, ADRs, guía,
  runbook, guion y verificación. `Dockerfile`, `docker-compose.yml` (durable, por defecto), `docker-compose.sqlite.yml` (alternativa P3), `deploy/otel-collector-config.yaml`,
  `Makefile`, `.github/workflows/ci.yml`.

## Licencia

MIT. Ver [`LICENSE`](LICENSE).
