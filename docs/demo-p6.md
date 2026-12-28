# Guion operativo de demo P6 (2–3 minutos)

Demo reproducible del modo durable de DocAgent en Docker Compose: PostgreSQL 17
+ API + worker, sin claves y sin red después del primer build, con datos sintéticos. Es un guion de
operación para grabar o mostrar en vivo; **no es un video grabado y no tiene
video propio**: el video de 3 minutos aprobado por el owner el 27/12/2026
documenta el flujo de [`guion-video.md`](guion-video.md) y está en
[`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4).

> **Solo datos sintéticos.** No cargar documentos reales. La demo no tiene
> autenticación real (un único Operador) y no es producción ni un SLA.

## Preparación (antes de los 2–3 minutos)

Requisitos: Docker Desktop con Compose v2 y, para el smoke opcional, Python
≥ 3.12 con `.venv` (`python -m venv .venv` y
`.\.venv\Scripts\python -m pip install -e ".[dev]"`). En Linux/macOS/WSL se
puede usar `make`; abajo se muestran ambos caminos.

```powershell
# 1. Stack durable por defecto: PostgreSQL 17 + api + worker
docker compose up --build -d
docker compose ps                       # db y api healthy; worker Up
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready

# 2. Sembrar fixtures y 4 Legajos sintéticos (idempotente)
docker compose exec api docagent seed   # o: make seed
docker compose exec api docagent seed   # segunda vez: no duplica nada
```

En Linux/macOS/WSL: `make up` y `make seed` equivalen a los pasos 1 y 2.
El seed escribe los fixtures JSON en el volumen compartido `docagent_var`
(`/app/var/datos/demo/fixtures_falso.json` y `fixtures_ocr.json`) y crea:

| Legajo | Estado inicial | Qué mostrar |
|---|---|---|
| `demo-discrepancia` | `requiere_revision` | 1 Excepción `R10_confianza_minima` (`discrepancia_fuentes`) con candidatos Proveedor/OCR y Evidencia; ideal para resolver → aprobar → contrato → descarga. |
| `demo-limpio` | `listo_para_aprobacion` | Sin Excepciones; listo para aprobar y generar contrato. |
| `demo-regla-negocio` | `requiere_revision` | 3 Excepciones de reglas de negocio. |
| `demo-documento-otro` | `requiere_revision` | 4 Excepciones (`C03` y reglas); solo rechazo. |

## Recorrido guionizado (2–3 minutos)

### 0:00–0:30 — Stack durable arriba y sembrado

1. Mostrar `docker compose ps`: `db` (`postgres:17-alpine`) y `api` en
   `healthy`; `worker` (`docagent worker`) `Up` sin healthcheck HTTP.
2. Mostrar `curl.exe -s http://localhost:8000/api/ready` →
   `{"estado":"ok","base":"ok"}` y `curl.exe -s http://localhost:8000/api/legajos`
   con los 4 Legajos semilla. Aclarar: sin `OPENCODE_API_KEY`,
   `ProveedorFalso`/`OcrFalso` responden desde fixtures (costo 0, sin red); el
   aviso «Solo datos sintéticos» está visible en la UI.

### 0:30–1:40 — Cargar/procesar → excepción → resolver → aprobar → contrato → descarga

Camino visual en la UI (`Start-Process http://localhost:8000/` o abrir
`http://localhost:8000/`):

1. Abrir **`demo-discrepancia`** en la Bandeja: se ve el Legajo en
   `requiere_revision` con la Excepción `R10_confianza_minima`
   (`discrepancia_fuentes`) y los candidatos de Proveedor y OCR con su
   Evidencia.
2. Elegir el candidato OCR de `ingreso_neto`, escribir un motivo sintético
   (p. ej. «discrepancia de fuentes en demo sintética») y tocar **Asignar valor**.
   El Legajo pasa a `listo_para_aprobacion` (sigue sin aprobarse solo).
3. Tocar **Aprobar Legajo**: se crea el **Snapshot aprobado** inmutable v1 con
   su hash (compuerta humana; sin aprobación automática).
4. Tocar **Generar contrato**: en modo durable se encola y ejecuta la tarea
   `generar_contrato` en el worker, que lee solo el Snapshot aprobado.
5. En la tarjeta «Contrato generado», tocar **Descargar DOCX** y **Descargar
   PDF** (el PDF lleva la leyenda «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ
   LEGAL»).

Camino por API/CLI (equivalente, útil si no se quiere navegar en vivo):

```powershell
# Listar Legajos y ver una ejecución durable (tareas, intentos, trace_id, ledger)
curl.exe -s http://localhost:8000/api/legajos
curl.exe -s http://localhost:8000/api/legajos/demo-discrepancia/ejecucion

# Subir/procesar dev-003 y dev-004, resolver, aprobar, generar y descargar:
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
```

`scripts/smoke_e2e.py` recorre el flujo completo por HTTP (sube `dev-003` con
discrepancia → `POST /api/legajos/{id}/procesar` → resuelve con
`asignar_valor` → aprueba → `POST /api/legajos/{id}/contrato` → descarga
DOCX/PDF verificando Content-Type, bytes mágicos y SHA-256 → Auditoría e
integridad). En modo durable, `POST /procesar` y `POST /contrato` encolan o se
unen a una tarea y esperan al worker.

### 1:40–2:30 — Matar/reiniciar el worker y mostrar recuperación

El worker reclama tareas con `FOR UPDATE SKIP LOCKED`, mantiene un arriendo con
época y heartbeat, y confirma cada Paso en una transacción con fencing. La
recuperación se puede mostrar de dos formas:

**Opción A — tarea en cola con el worker detenido (rápida y determinista):**

```powershell
# 1. Detener el worker para que la tarea quede en cola
docker compose stop worker
# 2. Subir un Legajo sintético y pedir su procesamiento en segundo plano
#    (en otra terminal o con Start-Process / Invoke-WebRequest; ver runbook §3)
#    Mientras el worker está detenido, POST /api/legajos/{id}/procesar espera
#    (timeout 60 s) y la tarea queda en_cola.
curl.exe -s http://localhost:8000/api/legajos/<legajo_id>/ejecucion
# 3. Reiniciar el worker: reclama la tarea de inmediato
docker compose start worker
curl.exe -s http://localhost:8000/api/legajos/<legajo_id>/ejecucion
docker compose logs --tail=50 worker
```

**Opción B — matar el worker a mitad de un Paso (arriendo vencido):**

```powershell
# Con una tarea en ejecución (p. ej. usando scripts/p6_worker_lento.py contra
# el PostgreSQL del stack, ver runbook §3 y E3 del ticket 22):
docker compose kill worker
docker compose start worker
# Esperar el vencimiento del arriendo (DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS=30 s
# por defecto) y consultar:
curl.exe -s http://localhost:8000/api/legajos/<legajo_id>/ejecucion
```

Qué señalar en `/ejecucion` y en los logs:

- La tarea pasa por `en_cola` → `ejecutando` → `completada`; `intentos_tarea`
  muestra el intento anterior como `abandonado` (dueño/época viejos) y el nuevo
  con **época incrementada** y el mismo `trace_id` del Legajo.
- Los Pasos ya `completado` (checkpoints = Pasos de P3) no se repiten; el
  worker retoma desde el primer Paso no completado.
- Las reservas abiertas del intento abandonado pasan a `no_liquidada` y siguen
  descontadas por prudencia; el ledger (`límite`, `liquidado`, `no_liquidado`,
  `comprometido`, `disponible`, `reservas`, `anomalías`) queda visible en
  `/ejecucion`.
- Un worker vencido que intenta confirmar recibe rechazo de **fencing** y no
  deja escrituras de dominio ni de Auditoría.
- Si la API venció su espera (60 s por defecto), la tarea sigue persistida:
  consultar `/ejecucion` o reintentar el POST (se une a la tarea activa).

Procedimiento completo y consultas SQL de inspección:
[`despliegue.md`](despliegue.md) §«Runbook operativo (modo durable)».

### 2:30–3:00 — Cierre y límites

- Mostrar `GET /api/legajos/{id}/auditoria/integridad` → `valido: true` y, si
  hubo OTel, los spans en el colector (sección siguiente).
- Recordar límites: solo datos sintéticos; demo de un Operador sin
  autenticación; at-least-once (no exactly-once de Proveedor: un crash entre la
  llamada paga y el checkpoint puede repetir la llamada; el fencing evita
  escrituras dobles); sin alta disponibilidad ni SLA; credenciales y
  presupuestos son de demo; el video de 3 minutos fue producido por el agente
  y aprobado por el owner el 27/12/2026 ([`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4)).

## Perfil OTel opcional (no hace falta para la demo base)

Deshabilitado por defecto (`DOCAGENT_OTEL_HABILITADO=false`). Para mostrar
trazas sin bloquear el dominio:

```powershell
$env:DOCAGENT_OTEL_HABILITADO = "true"
docker compose --profile observabilidad up -d
docker compose --profile observabilidad ps
docker compose --profile observabilidad logs -f otel-collector
# procesar un Legajo (UI o smoke) y ver spans con service.name docagent-api /
# docagent-worker y gen_ai.client.inference sin contenido (NO_CONTENT)
docker compose --profile observabilidad down   # sin -v conserva datos
Remove-Item Env:DOCAGENT_OTEL_HABILITADO
```

El colector usa la imagen fijada
`otel/opentelemetry-collector-contrib:0.115.1`, la config versionada
[`../deploy/otel-collector-config.yaml`](../deploy/otel-collector-config.yaml)
y exportador `debug` local. Si el colector falta o falla, la tarea completa
igual: PostgreSQL y el ledger son la fuente de verdad.

## Modo SQLite alternativo (sin garantías P6)

Para una demo más corta de P3 (un solo servicio `app` con SQLite WAL y pipeline
en proceso, sin worker ni recuperación):

```powershell
docker compose -f docker-compose.sqlite.yml up --build -d
docker compose -f docker-compose.sqlite.yml exec app docagent seed
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
docker compose -f docker-compose.sqlite.yml down -v
```

No levantar ambos compose a la vez (comparten el puerto 8000). El modo SQLite
no ofrece tareas durables, reintentos automáticos, presupuesto con reservas,
OTel ni recuperación tras caída; usar `docker compose up --build -d` para la
demo P6.

## Limpieza

```powershell
docker compose down        # detiene contenedores y red; conserva volúmenes
docker compose down -v     # reset completo: borra PostgreSQL y el volumen de datos
```

## Avisos y límites de la demo

- **Solo sintético:** documentos, nombres, DNI, CUIL y montos son ficticios;
  no cargar documentos reales ni usar el contrato generado como válido.
- **No producción ni SLA:** sin autenticación real, sin TLS, sin alta
  disponibilidad ni failover; PostgreSQL y worker son procesos únicos locales.
- **At-least-once:** puede repetirse una llamada paga al Proveedor en la
  ventana crash→checkpoint; no hay exactly-once de Proveedor.
- **Presupuesto:** antes de cada llamada se garantiza `liquidado +
  reservado_abierto + no_liquidado + estimado ≤ límite`; un costo real mayor a
  la estimación se registra como anomalía de contrato visible, se liquida al
  costo real y corta la tarea (puede dejar `comprometido > límite` por ese
  cargo conocido; nunca continúa gastando en silencio). Los valores (0.25 USD
  por Legajo, 3.00 USD por corrida) son de demo.
- **Video y post:** este guion operativo de P6 no tiene video propio; el video de 3 minutos
  aprobado por el owner el 27/12/2026 documenta el flujo de
  [`guion-video.md`](guion-video.md) y está en
  [`demo/docagent-demo-3min.mp4`](demo/docagent-demo-3min.mp4). El post se publicó en LinkedIn el
  26/12/2026. Este guion operativo de P6 no implica un video propio de P6 ni publicación externa del video.
- **Smoke real P6 opcional:** `make smoke-real-p6` sin clave termina
  «pendiente de clave OpenCode Go» (exit 0, sin red); con clave ejecuta el
  arnés P3 en SQLite en proceso, no el stack durable. Ver
  [`guia-tecnica.md`](guia-tecnica.md) y [`despliegue.md`](despliegue.md).
