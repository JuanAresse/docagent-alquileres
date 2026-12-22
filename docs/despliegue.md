# Despliegue de DocAgent — runbook deploy-ready (sin activar)

Este documento deja a DocAgent listo para desplegar en un servidor **sin contratar
ni activar nada**. Todo lo que sigue es un procedimiento reproducible para un
paso humano posterior; el despliegue real, las credenciales y la exposición
pública **no se ejecutaron ni se contrataron** (ADR 0005 del hub y ADRs
0001–0018 del repo).

- **Stack por defecto (deploy-ready, P3 + P6):** `docker-compose.yml` levanta
  PostgreSQL 17 (`db`), la API FastAPI + UI Jinja2 (`api`) y el worker durable
  (`worker`, `docagent worker`) sobre el mismo paquete, con el volumen
  compartido `docagent_var` para datos, objetos, contratos y fixtures. El
  pipeline corre en modo durable: tareas persistidas, arriendo con
  heartbeat/fencing, reintentos con backoff, presupuesto con reservas y OTel
  opcional (ADR 0012 a 0016, implementados en los tickets 16–22). El colector
  OTel es un servicio opcional bajo el perfil `observabilidad`.
- **Alternativa SQLite / en proceso (P3):** `docker-compose.sqlite.yml` conserva
  la demo de un solo servicio `app` con SQLite WAL y pipeline en proceso, sin
  worker ni garantías P6. Ver «Modo SQLite alternativo».
- **Solo datos sintéticos.** La instancia de demo no tiene autenticación real
  (un único Operador configurado por `DOCAGENT_OPERADOR`) y no debe usarse con
  documentos de personas reales. Ver «Limitaciones del modo demo».
- **Deploy-ready, no deploy:** no hay servidor, dominio, TLS, credenciales
  productivas ni servicios pagos contratados. Ver «Checklist de activación».

## Arquitectura

```mermaid
flowchart LR
    subgraph Cliente["Navegador / Operador humano / cliente HTTP"]
        UI["UI Jinja2<br/>/ y /legajos/{id}"]
        API_CLI["Cliente HTTP / smoke<br/>/api/*"]
    end

    subgraph Compose["Docker Compose — proyecto docagent (red docagent_default)"]
        API["api · FastAPI + UI<br/>encola/une tareas y espera<br/>GET /api/legajos/{id}/ejecucion"]
        WORKER["worker · docagent worker<br/>FOR UPDATE SKIP LOCKED<br/>arriendo + época + heartbeat + fencing"]
        PG[("db · PostgreSQL 17<br/>dominio P3 + tareas_durables,<br/>intentos_tarea, reservas_presupuesto,<br/>trazas_legajo")]
        OTEL["otel-collector (opcional)<br/>perfil observabilidad · OTLP :4318"]
    end

    subgraph Volumen["Volumen docagent_var → /app/var (compartido)"]
        Objetos["datos/objetos/&lt;sha256&gt;<br/>originales"]
        Contratos["datos/contratos/&lt;legajo&gt;/v&lt;n&gt;/<br/>DOCX + PDF"]
        Fixtures["datos/demo/fixtures_falso.json<br/>fixtures_ocr.json"]
    end

    subgraph Imagen["Imagen docagent:local (python:3.12-slim)"]
        Herramientas["Tesseract + poppler · LibreOffice headless<br/>dataset sintético /app/data/sintetico/v1"]
        Falso["ProveedorFalso + OcrFalso<br/>(fixtures JSON, sin red)"]
    end

    Externo["OpenCode Go (opcional, requiere clave)<br/>https://opencode.ai/inference/go/openai/v1"]

    UI --> API
    API_CLI --> API
    API -->|"encola / espera"| PG
    WORKER -->|"reclama, confirma con fencing"| PG
    API --> Volumen
    WORKER --> Volumen
    WORKER --> Falso
    WORKER --> Herramientas
    WORKER -. opcional .-> Externo
    API -. OTLP/HTTP .-> OTEL
    WORKER -. OTLP/HTTP .-> OTEL
```

| Componente | Dónde vive | Qué hace |
|---|---|---|
| `db` | Contenedor `docagent-db-1`, imagen fijada `postgres:17-alpine` | Almacén único: tablas de dominio de P3 (Legajos, Documentos, Pasos, Campos, Hallazgos/Excepciones, Resoluciones, Snapshots, Contratos, Uso del Proveedor, Auditoría) y tablas P6 (`tareas_durables`, `intentos_tarea`, `reservas_presupuesto`, `trazas_legajo`). Migraciones PostgreSQL `0001`–`0017` al arrancar; `pg_isready` como healthcheck. No publica el puerto 5432 al host. |
| `api` | Contenedor `docagent-api-1`, build local `docagent:local`, puerto **8000** | FastAPI + UI Jinja2 + `/api/health` y `/api/ready`. En `DOCAGENT_EJECUCION=durable`, `POST /api/legajos/{id}/procesar` encola o se une a una tarea `procesar_legajo`, `POST /api/legajos/{id}/contrato` encola o se une a `generar_contrato`, y ambos esperan el resultado (timeout `DOCAGENT_DURABLE_ESPERA_SEGUNDOS`, 60 s por defecto). Expone tareas, intentos, `trace_id` y ledger en `GET /api/legajos/{id}/ejecucion`. Las acciones humanas (resolver, rechazar, aprobar) usan los mismos endpoints y UI de P3. |
| `worker` | Contenedor `docagent-worker-1`, misma imagen/build, comando `docagent worker` | Reclama tareas elegibles con `FOR UPDATE SKIP LOCKED`, toma arriendo con época y heartbeat independiente del Paso en curso, ejecuta Pasos (checkpoint = Paso `completado` de P3) y confirma cada avance en una transacción con fencing. Ante error transitorio reprograma el intento con backoff exponencial Full Jitter y `Retry-After` en `disponible_desde`; ante error permanente o intentos agotados deja tarea `fallida` y Legajo `error_procesamiento`; ante presupuesto denegado deja tarea `presupuesto_agotado`. Aplica las migraciones al arrancar (con advisory lock para no chocar con la API). No expone HTTP; el healthcheck heredado de la imagen está desactivado en Compose. |
| `otel-collector` (opcional) | Contenedor `docagent-otel-collector-1`, solo con `--profile observabilidad`, imagen fijada `otel/opentelemetry-collector-contrib:0.115.1` | Recibe OTLP HTTP en `:4318` (publicado solo en `127.0.0.1:4318` y `127.0.0.1:4317`) con la config versionada [`deploy/otel-collector-config.yaml`](../deploy/otel-collector-config.yaml) y exporta las trazas con el exportador `debug` local. No es fuente de verdad ni bloquea la API/worker. |
| Volumen `docagent_pg` | Volumen Docker `docagent_docagent_pg` → `/var/lib/postgresql/data` | Datos de PostgreSQL (incluye la cola durable y el ledger de presupuesto). Crítico para backup. |
| Volumen `docagent_var` | Volumen Docker `docagent_docagent_var` → `/app/var` (montado en `api` y `worker`) | Originales content-addressed (`datos/objetos/<sha256>`), contratos DOCX/PDF (`datos/contratos/<legajo_id>/v<version>/`) y fixtures JSON de demo (`datos/demo/fixtures_*.json`). |
| Dataset sintético | `/app/data/sintetico/v1` dentro de la imagen (~3,4 MB) | 50 Legajos ficticios (`dev` 20 / `eval` 30) con Ground truth y manifiesto; lo usan seed, smoke y tests. No se monta desde el host ni está en el volumen. |
| OCR y conversión PDF | Binarios en la imagen (`tesseract-ocr`, `tesseract-ocr-spa`, `poppler-utils`, `libreoffice-writer`) | OCR real para `DOCAGENT_OCR=tesseract` y conversión DOCX→PDF de la Generación. La demo usa `DOCAGENT_OCR=falso` con fixtures. |
| Proveedor real | Externo, solo si se activa a mano | `ProveedorOpenCodeGo` contra `OPENCODE_GO_BASE_URL` (endpoint Go; se rechaza la Console paga). Sin `OPENCODE_API_KEY` falla al construir con `proveedor_sin_clave`. |

Flujos:

1. **Procesamiento:** la API recibe Documentos, persiste el Legajo y encola la
   tarea `procesar_legajo`; el worker reclama la tarea, ejecuta Recepción (ya
   persistida), Clasificación, Extracción y Verificación como Pasos
   idempotentes, confirma cada Paso con fencing y completa la tarea. El Legajo
   termina `listo_para_aprobacion` o `requiere_revision` (nunca `aprobado`
   automáticamente).
2. **Compuerta humana:** el Operador resuelve Excepciones, rechaza o aprueba
   desde la API/UI de P3. Mientras el Legajo espera revisión o aprobación no hay
   tarea activa ni worker retenido; el estado vive en PostgreSQL.
3. **Generación:** cuando el Operador pide `POST /contrato` sobre un Legajo
   `aprobado`, se encola una tarea `generar_contrato` separada (con fecha de
   emisión de la solicitud) que lee solo el Snapshot aprobado, genera DOCX y
   PDF, escribe los archivos de forma atómica y registra el Contrato y el Paso
   `generacion` en la transacción con fencing.

## Modos de ejecución

| Modo | `DOCAGENT_EJECUCION` | Base | Quién ejecuta los Pasos | Garantías | Dónde se usa |
|---|---|---|---|---|---|
| **Durable** (P6, por defecto en Compose) | `durable` | PostgreSQL (`postgresql://...`) | `api` encola y espera; `worker` (`docagent worker`) reclama y ejecuta | Tarea persistida, arriendo/época/heartbeat/fencing, reintentos con backoff, presupuesto con reservas, OTel opcional | `docker-compose.yml` / `make up`; deploy-ready |
| **En proceso** (P3) | `en_proceso` | SQLite por archivo (`sqlite:///<ruta>`) | El proceso de la API | Estado persistido por Paso, idempotencia y caché; sin cola durable, reintentos automáticos, reservas ni OTel | `docker-compose.sqlite.yml` (`make up-sqlite`), desarrollo local y tests SQLite de P3 |

`Settings` valida al arrancar: en modo `durable`, `DOCAGENT_DB_URL` debe ser
PostgreSQL; en modo `en_proceso`, debe ser `sqlite:///<archivo>`. El Compose
durable fija `DOCAGENT_EJECUCION=durable` y pasa las componentes PostgreSQL
(`DOCAGENT_DB_HOST=db`, `DOCAGENT_DB_PORT=5432`, `DOCAGENT_DB_NAME/USER/PASSWORD`
con los mismos defaults que el servicio `db`); `Settings` construye
`DOCAGENT_DB_URL` percent-encodeando usuario, contraseña y nombre de la base
(`urllib.parse.quote`), así que una contraseña válida con `/`, `%`, `@` o `:`
no rompe la URL ni cambia las credenciales. Si `DOCAGENT_DB_URL` se define
explícitamente, tiene prioridad sobre las componentes. El Compose SQLite fija
`en_proceso` y `sqlite:////app/var/docagent.db`. Cambiar de modo no requiere
tocar código.

## Variables de entorno

Prioridad en la app: variables de entorno del proceso > `.env.local` del
directorio actual > `.env` del directorio actual > `../.env.local` > valores
por defecto. `.env`, `.env.local` y `.env.*.local` están ignorados por git; ver
[`.env.example`](../.env.example). Los compose interpolan solo las variables
que referencian (sección siguiente). `.env.example` no contiene secretos:
`OPENCODE_API_KEY` queda vacía.

### Variables de la app (`Settings`)

| Variable | Default en `Settings` | Default en Compose durable | Descripción |
|---|---|---|---|
| `DOCAGENT_EJECUCION` | `en_proceso` | `durable` | `en_proceso` (SQLite, pipeline en la API) \| `durable` (PostgreSQL + worker). |
| `DOCAGENT_DB_URL` | `sqlite:///./var/docagent.db` | derivada de las componentes (`postgresql://docagent:docagent@db:5432/docagent` con credenciales percent-encodedas) | URL de la base; en durable exige PostgreSQL. Si se define explícitamente, tiene prioridad sobre `DOCAGENT_DB_HOST/PORT/NAME/USER/PASSWORD`. |
| `DOCAGENT_DB_HOST` | `localhost` | `db` | Host PostgreSQL para construir `DOCAGENT_DB_URL` cuando falta. |
| `DOCAGENT_DB_PORT` | `5432` | `5432` | Puerto PostgreSQL para construir la URL. |
| `DOCAGENT_DB_NAME` | `docagent` | `docagent` | Nombre de la base (default demo) usado en la URL y en `POSTGRES_DB`. |
| `DOCAGENT_DB_USER` | `docagent` | `docagent` | Usuario PostgreSQL (default demo) usado en la URL y en `POSTGRES_USER`. |
| `DOCAGENT_DB_PASSWORD` | `docagent` (demo) | `docagent` (demo) | Contraseña PostgreSQL (default demo) usada en la URL y en `POSTGRES_PASSWORD`; se percent-encodea al construir la URL y se redacta en logs si no es la demo. |
| `DOCAGENT_DATA_DIR` | `./var/datos` | `/app/var/datos` | Originales, contratos y fixtures; se crea al arrancar. |
| `DOCAGENT_PROVEEDOR` | `falso` | `falso` | `falso` (`ProveedorFalso`) \| `opencode-go` (Proveedor real). |
| `DOCAGENT_OCR` | `tesseract` | `falso` | `tesseract` (real, en la imagen) \| `falso` (`OcrFalso` con fixtures). |
| `DOCAGENT_OCR_IDIOMA` | `spa` | `spa` | Idioma de Tesseract (`spa`, `spa+eng`, etc.). |
| `DOCAGENT_FIXTURES_FALSO` | vacío | `/app/var/datos/demo/fixtures_falso.json` | JSON opcional de fixtures de `ProveedorFalso` por SHA-256; vacío = sin fixtures. |
| `DOCAGENT_FIXTURES_OCR` | vacío | `/app/var/datos/demo/fixtures_ocr.json` | JSON opcional de fixtures de `OcrFalso` por SHA-256. |
| `DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS` | `30` | `30` | Vencimiento del arriendo de una tarea (segundos); debe ser estrictamente mayor que `DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS`. |
| `DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS` | `10` | `10` | Intervalo del heartbeat que renueva el arriendo solo si sigue vigente (no vencido); si falla, el worker corta la tarea sin iniciar más Pasos ni llamadas. Debe ser estrictamente menor que `DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS` (default 10 < 30); `Settings` y `Worker` rechazan valores iguales o mayores. |
| `DOCAGENT_DURABLE_SONDEO_SEGUNDOS` | `1` | `1` | Espera entre sondeos del worker sin tareas. |
| `DOCAGENT_DURABLE_ESPERA_SEGUNDOS` | `60` | `60` | Timeout de la API esperando una tarea (encolar/unir). |
| `DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS` | `0.05` | `0.05` | Intervalo de sondeo de la API mientras espera. |
| `DOCAGENT_DURABLE_MAX_INTENTOS_PASO` | `5` | `5` | Máximo de intentos de un Paso ante errores transitorios (incluye intentos abandonados por arriendo vencido). |
| `DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS` | `1` | `1` | Base del backoff exponencial Full Jitter. |
| `DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS` | `60` | `60` | Tope del delay de reintentos y del piso `Retry-After`. |
| `DOCAGENT_OPERADOR` | `operador-demo` | `operador-demo` | Único Operador activo del modo demo. |
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | igual | Base OpenAI-compatible del Proveedor real; `https://` obligatorio salvo loopback. |
| `OPENCODE_API_KEY` | vacía (ausente) | vacía | Secreto opcional del Proveedor real; nunca se imprime, loguea ni persiste. |
| `OPENCODE_SESSION_ID` | vacía | vacía | Id estable no secreto para `x-opencode-session`. |
| `DOCAGENT_MODELO_CLASIFICACION` | `deepseek-v4.1-flash` | default | Modelo de Clasificación. |
| `DOCAGENT_MODELO_EXTRACCION` | `deepseek-v4.1-flash` | default | Modelo de Extracción. |
| `DOCAGENT_MAX_PAGINAS_ENVIO` | `5` | default | Máximo de páginas por documento enviadas al Proveedor. |
| `DOCAGENT_MAX_TOKENS` | `2048` | default | `max_tokens` pedido al Proveedor. |
| `DOCAGENT_PRECIOS_USD_POR_MILLON` | `{"deepseek-v4.1-flash": {"entrada": 0.15, "salida": 0.60}}` | default | Tabla JSON de precios de lista USD por millón de tokens. |
| `DOCAGENT_PRESUPUESTO_USD_CORRIDA` | `3.00` | `3.00` | Tope de costo estimado por corrida (USD) de P3; en durable las Evaluaciones lo usan y el Proveedor real lo verifica. |
| `DOCAGENT_PRESUPUESTO_USD_LEGAJO` | `0.25` | `0.25` | Tope de costo por Legajo (USD): en durable es el límite del ledger con reservas/liquidación/no liquidado; no puede superar el de corrida. |
| `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` | `20` | default | Tamaño máximo por archivo admitido (MB). |
| `DOCAGENT_FACTOR_INGRESO_MINIMO` | `3` | default | `reglas@1`, `R06`: `ingreso_neto >= factor × monto_alquiler`. |
| `DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS` | `60` | default | `reglas@1`, `R09`: antigüedad máxima del recibo. |
| `DOCAGENT_TOLERANCIA_INGRESO_DECLARADO` | `0.05` | default | `reglas@1`, `R05`: tolerancia relativa ingreso declarado vs recibo. |
| `DOCAGENT_OTEL_HABILITADO` | `false` | `false` | Habilita exportación OTLP/HTTP por lotes hacia el colector; nunca bloquea el dominio. |
| `DOCAGENT_OTEL_ENDPOINT` | `http://localhost:4318/v1/traces` | `http://otel-collector:4318/v1/traces` | Endpoint OTLP HTTP(S) de trazas. |
| `DOCAGENT_OTEL_SERVICE_NAME_API` | `docagent-api` | `docagent-api` | `service.name` de los spans de la API. |
| `DOCAGENT_OTEL_SERVICE_NAME_WORKER` | `docagent-worker` | `docagent-worker` | `service.name` de los spans del worker. |
| `DOCAGENT_OTEL_TIMEOUT_SEGUNDOS` | `2.0` | `2` | Timeout de exportación OTLP por lotes. |

### Variables leídas por los compose

| Variable | Default | Uso |
|---|---|---|
| `DOCAGENT_DB_NAME` | `docagent` | `POSTGRES_DB` y `DOCAGENT_DB_NAME` de la URL durable. |
| `DOCAGENT_DB_USER` | `docagent` | `POSTGRES_USER`, healthcheck (`$$POSTGRES_USER` dentro del contenedor) y `DOCAGENT_DB_USER` de la URL durable. |
| `DOCAGENT_DB_PASSWORD` | `docagent` | `POSTGRES_PASSWORD` y `DOCAGENT_DB_PASSWORD` de la URL durable (se percent-encodea en `Settings`). **Credenciales de demo**: nunca usar secretos reales en `.env` versionado ni en el repo; en un servidor real, definirlas fuera del repo y restringir permisos. |
| `DOCAGENT_FIXTURES_FALSO` / `DOCAGENT_FIXTURES_OCR` | rutas `/app/var/datos/demo/...` | Si se definen en el `.env` del host, sobrescriben la ruta dentro del contenedor: usar rutas visibles en el contenedor (p. ej. bajo `/app/var/datos`) o dejar el default. |

El Compose durable fija `DOCAGENT_DB_HOST=db` y `DOCAGENT_DB_PORT=5432` (no
publica PostgreSQL al host) y pasa `DOCAGENT_DB_NAME/USER/PASSWORD` con los
mismos defaults que el servicio `db`; no concatena una URL con credenciales
crudas. Una contraseña con `/`, `%`, `@` o `:` se envía tal cual a `db` y a
`Settings`, que la percent-encodea al armar `DOCAGENT_DB_URL`. Si se define
`DOCAGENT_DB_URL` en el entorno de la app fuera de Compose, esa URL explícita
tiene prioridad.

Los valores de reglas, presupuestos y tamaños son **parámetros de demo**, no
asesoramiento legal ni política de un cliente real (ADR 0011).

## Volúmenes y persistencia

- El proyecto Compose `docagent` define dos volúmenes nombrados:
  - `docagent_pg` (volumen Docker real `docagent_docagent_pg`) montado en
    `/var/lib/postgresql/data` de `db`.
  - `docagent_var` (volumen Docker real `docagent_docagent_var`) montado en
    `/app/var` de `api` y `worker` (propiedad de `docagent:docagent`,
    uid/gid 10001).
- `docker compose down` detiene y elimina contenedores y red, pero **conserva**
  ambos volúmenes. `docker compose down -v` **borra** los dos volúmenes (reset
  completo de la demo).
- El dataset sintético (`/app/data/sintetico/v1`) vive en la imagen, no en el
  volumen; reconstruir la imagen no borra volúmenes.
- El modo SQLite usa el proyecto `docagent-sqlite` con su propio volumen
  `docagent-sqlite_docagent_var` (SQLite `docagent.db` + `datos/`), separado del
  stack durable para no compartir red ni datos.

## Backup y restore (PostgreSQL + volumen de datos)

En modo durable la verdad de dominio y de P6 vive en PostgreSQL (`docagent_pg`)
y los archivos (originales, contratos y fixtures) en `docagent_var`. Un backup
completo requiere **ambos** componentes y debe ser consistente entre sí: hacer
el dump y la copia del volumen con el worker detenido (o con la app detenida)
para que no se generen contratos nuevos entre ambos pasos.

### Backup

```powershell
mkdir backups -Force
docker compose stop worker
# 1) Dump PostgreSQL en formato custom dentro del contenedor y copia al host
docker compose exec -T db sh -c 'pg_dump -U docagent -d docagent -Fc -f /tmp/docagent.dump'
docker compose cp db:/tmp/docagent.dump .\backups\docagent-pg-AAAAMMDD-HHMMSS.dump
docker compose exec -T db rm -f /tmp/docagent.dump
# 2) Copia del volumen de datos (objetos, contratos, fixtures)
docker run --rm --user root -v docagent_docagent_var:/var:ro -v "${PWD}\backups:/backup" `
  --entrypoint tar docagent:local -czf /backup/docagent-var-AAAAMMDD-HHMMSS.tgz -C /var .
docker compose start worker
```

En Linux/macOS/WSL, el mismo procedimiento con `docker compose exec -T db sh -c
'pg_dump ...'`, `docker compose cp` y `docker run ... -v
"$PWD/backups:/backup" ... tar -czf /backup/docagent-var-AAAAMMDD-HHMMSS.tgz -C
/var .`. Se usa la propia imagen `docagent:local` (ya trae `tar`) para no
depender de otra imagen ni de red. No redirigir `pg_dump` binario con `>` en
PowerShell 5.1 (corrompe el archivo); por eso se escribe dentro del contenedor
y se copia con `docker compose cp`.

### Restore

Con el stack detenido:

```powershell
docker compose down                       # no usar -v: conserva los volúmenes
docker compose up -d db                   # solo PostgreSQL para restaurar
docker compose cp .\backups\docagent-pg-AAAAMMDD-HHMMSS.dump db:/tmp/docagent.dump
docker compose exec -T db sh -c 'pg_restore -U docagent -d docagent --clean --if-exists /tmp/docagent.dump'
docker compose exec -T db rm -f /tmp/docagent.dump
# Restaurar el volumen de datos en un volumen nuevo (o vacío)
docker volume create docagent_docagent_var
docker run --rm --user root -v docagent_docagent_var:/var -v "${PWD}\backups:/backup:ro" `
  --entrypoint tar docagent:local -xzf /backup/docagent-var-AAAAMMDD-HHMMSS.tgz -C /var
docker compose up -d                      # db, api y worker
curl.exe -s http://localhost:8000/api/ready
```

`pg_restore --clean --if-exists` reemplaza los objetos existentes; si se
restaura en una base vacía, alcanza con `pg_restore -U docagent -d docagent
/tmp/docagent.dump`. Si se restaura en un volumen nuevo, `docker compose up -d`
crea/usa `docagent_docagent_var` (el `docker volume create` previo garantiza
que el tar se extraiga en el volumen correcto).

Verificación posterior al restore (con el stack arriba):

1. `GET /api/ready` responde `200 {"estado":"ok","base":"ok"}`.
2. `GET /api/legajos` lista los Legajos restaurados y `GET
   /api/legajos/{id}/ejecucion` muestra tareas, intentos y ledger.
3. Para cada Legajo, `GET /api/legajos/{id}/auditoria/integridad` devuelve
   `valido: true`.
4. Descargar un contrato de un Legajo en `contrato_generado` y recalcular su
   SHA-256 contra `docx_sha256`/`pdf_sha256` del detalle; verificar los
   originales en `datos/objetos/<sha256>`.
5. Si había tareas `en_cola`/`ejecutando` al hacer el backup, al levantar el
   worker se reclaman cuando vence el arriendo (o de inmediato si estaban en
   cola); revisar `GET /api/legajos/{id}/ejecucion`.

**Consistencia y límites:** el dump `-Fc` es consistente en caliente, pero la
copia del volumen debe hacerse sin escrituras nuevas (worker detenido) para que
los contratos referenciados por el dump existan en `docagent_var`. Si el
volumen de datos no se respalda, el dump referencia hashes de originales y
contratos que faltarán. Los backups deben guardarse fuera del servidor y
probarse periódicamente; el límite conocido de la Auditoría (ADR 0008) aplica
igual que en SQLite.

## Healthchecks y observabilidad

- `GET /api/health` → `200 {"estado":"ok","servicio":"docagent"}` sin tocar la
  base (liveness).
- `GET /api/ready` → `200 {"estado":"ok","base":"ok"}` si PostgreSQL responde y
  está migrado; `503 {"codigo":"base_no_disponible", ...}` si no (readiness).
- **`db`:** `pg_isready -U <usuario> -d <base>` (por defecto `docagent`) cada 5 s
  (`timeout=5s`, `retries=12`); `api` y `worker` esperan `condition:
  service_healthy`.
- **`api`:** `python -m docagent.healthcheck` consulta `http://127.0.0.1:8000/api/ready`
  (`interval=10s`, `timeout=5s`, `retries=5`, `start_period=15s`).
- **`worker`:** no expone HTTP; en Compose el healthcheck heredado de la imagen
  está desactivado (`healthcheck: disable: true`) para no marcar `unhealthy` un
  proceso sano. Se monitorea por logs JSON, por `GET /api/legajos/{id}/ejecucion`
  y por el estado de `tareas_durables` en PostgreSQL.
- **Tareas y ledger:** `GET /api/legajos/{id}/ejecucion` (modo durable) devuelve
  `modo`, `tareas` (id, tipo, estado, época, disponible_desde,
  arriendo_vencimiento, límite, causa, intentos con `trace_id`, `span_id`,
  duración, paso) y `presupuesto` (límite, liquidado, histórico, reservado
  abierto, no liquidado, liberado, costo real total, comprometido, disponible,
  anomalías de contrato y reservas). El detalle `GET /api/legajos/{id}` mantiene
  el contrato de P3.
- **Logs:** JSON estructurado por línea en stdout/stderr (`ts`, `nivel`,
  `logger`, `mensaje`, `datos`), con redacción de `OPENCODE_API_KEY` incluso en
  tracebacks. No se registran valores de campos personales ni contenido de
  documentos (ADR 0005); la Auditoría guarda referencias, hashes, estados y
  conteos. Uvicorn conserva sus líneas de acceso.
- **Auditoría por API:** `GET /api/legajos/{id}/auditoria` y
  `GET /api/legajos/{id}/auditoria/integridad`; alertar si `valido` es `false`.
- **OpenTelemetry opcional:** deshabilitado por defecto
  (`DOCAGENT_OTEL_HABILITADO=false`). Para habilitarlo con el colector incluido
  en Compose:

  ```powershell
  $env:DOCAGENT_OTEL_HABILITADO = "true"
  docker compose --profile observabilidad up -d
  docker compose --profile observabilidad ps
  docker compose --profile observabilidad logs -f otel-collector
  ```

  El colector recibe OTLP HTTP en `otel-collector:4318` (puertos publicados
  solo en `127.0.0.1:4317`/`4318` para inspección local), aplica `batch` y
  exporta con `debug`. `api` y `worker` exportan spans con `service.name`
  `docagent-api` / `docagent-worker`; un exportador caído o ausente no bloquea
  ni cambia el resultado de dominio. Para quitar el colector:
  `docker compose --profile observabilidad down` (sin `-v` conserva datos).
  En un servidor real, cambiar la config del colector por un exportador
  aprobado por el owner; no se envía nada a servicios pagos por defecto.
- **Monitoreo externo (a definir por el humano):** uptime sobre `/api/health` y
  `/api/ready`, alerta por contenedores `unhealthy` (db/api), logs JSON del
  worker, crecimiento de volúmenes y tareas `fallida`/`presupuesto_agotado`
  repetidas.

## Runbook operativo (modo durable)

### 1. Ver el estado general

```powershell
docker compose ps                         # db/api healthy; worker Up; colector si se habilitó
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready
docker compose logs --tail=50 worker
```

### 2. Ver tareas, intentos y presupuesto de un Legajo

```powershell
curl.exe -s http://localhost:8000/api/legajos/<legajo_id>/ejecucion
```

Estados de tarea en `tareas_durables`: `en_cola` (esperando ser reclamada o
reprogramada hasta `disponible_desde`), `ejecutando` (con `dueno`, `epoca` y
`arriendo_vencimiento`), `completada`, `fallida` y `presupuesto_agotado`
(terminales). Consultas SQL de inspección (solo lectura):

```powershell
docker compose exec db psql -U docagent -d docagent -x `
  -c "SELECT id, tipo, legajo_id, estado, epoca, dueno, arriendo_vencimiento, disponible_desde, causa FROM tareas_durables ORDER BY id DESC LIMIT 10;"
docker compose exec db psql -U docagent -d docagent -c `
  "SELECT id, tarea_id, numero, estado, resultado, paso, codigo_error, trace_id FROM intentos_tarea ORDER BY id DESC LIMIT 10;"
docker compose exec db psql -U docagent -d docagent -c `
  "SELECT estado, count(*), sum(estimado_usd) FROM reservas_presupuesto GROUP BY estado;"
```

### 3. Matar o reiniciar el worker y recuperación por arriendo

- Para simular una caída: `docker compose kill worker` (SIGKILL al proceso) o
  `docker compose stop worker`. Para reiniciarlo: `docker compose start worker`
  o `docker compose up -d worker`.
- Si el worker muere con una tarea reclamada (`ejecutando`), el arriendo vence
  a los `DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS` (30 s por defecto). El worker
  reiniciado (u otro worker) reclama la tarea con **época nueva**, marca el
  intento anterior `abandonado`, las reservas abiertas del intento abandonado
  pasan a `no_liquidada` y reanuda desde el primer Paso no `completado`
  (checkpoint = Paso completado de P3). Los Pasos ya completados y sus
  liquidaciones no se repiten.
- Si el worker muere con una tarea aún `en_cola`, el worker reiniciado la
  reclama de inmediato desde el primer Paso pendiente.
- Un worker cuyo arriendo venció y aun así intenta confirmar recibe fencing
  (`ErrorArriendoVencido`) y no deja escrituras de dominio ni de Auditoría. El
  heartbeat bloquea la fila de la tarea y recién entonces evalúa el vencimiento
  con el reloj, así que solo renueva un arriendo no vencido; si no renueva, el
  worker detecta la pérdida y deja de trabajar en la tarea sin iniciar nuevos
  Pasos ni llamadas pagas al Proveedor.
- La API que esperaba el resultado (`POST /procesar` o `POST /contrato`) tiene
  timeout `DOCAGENT_DURABLE_ESPERA_SEGUNDOS` (60 s); si vence, responde error
  de espera pero la tarea sigue persistida: consultar `/ejecucion` o reintentar
  el POST (se une a la tarea activa en vez de duplicarla).

### 4. Tareas `fallida`, `presupuesto_agotado` y reintento explícito

- **`fallida`:** error permanente del Proveedor/OCR/Generación o agotamiento de
  `DOCAGENT_DURABLE_MAX_INTENTOS_PASO` tras errores transitorios. El Paso queda
  `fallido` con error saneado (`codigo`, `mensaje`, `transitorio`,
  `cobro_confirmado`) y el Legajo en `error_procesamiento` (o, si falló la
  Generación, el Legajo sigue `aprobado` con el Paso `generacion` fallido).
  Los reintentos automáticos solo aplican a errores transitorios y hasta el
  máximo de intentos; un error permanente no se reintenta solo.
- **`presupuesto_agotado`:** el ledger del Legajo no pudo reservar el costo
  máximo estimado de la próxima llamada (`liquidado + abierto + no liquidado +
  estimación > límite`). No se hizo la llamada; el Paso queda `fallido` con
  `presupuesto_excedido`, el Legajo `error_procesamiento` y la tarea
  `presupuesto_agotado` (terminal, **sin reintento automático**).
- **Anomalía de contrato (`anomalia_contrato_presupuesto`):** si el Proveedor
  informa un costo real mayor que la estimación máxima garantizada, la reserva
  se liquida por el costo real con `anomalia_contrato=true`, se registra,
  audita y expone la anomalía, se corta la tarea (`fallida`, sin reintento
  automático ni llamadas posteriores) y `comprometido_usd` puede superar el
  límite por ese cargo conocido (visible en `/ejecucion`). No es un sobregiro
  silencioso: el límite se garantiza antes de cada llamada y la anomalía queda
  visible como excepción de contrato del Proveedor.
- **Reintento explícito de procesamiento:** `POST
  /api/legajos/{id}/procesar` sobre un Legajo en `error_procesamiento` (o
  `ingresado`/`en_procesamiento`) crea o une una tarea nueva en modo durable; el
  ledger del Legajo **conserva** lo liquidado y lo no liquidado de tareas
  anteriores. Si el límite no aumentó, la próxima reserva vuelve a ser denegada
  (no hay recarga automática). Para ampliar el cupo de un Legajo hay que
  cambiar `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (o el valor de la tarea) y reiniciar
  api/worker con el nuevo límite, o crear una nueva tarea según la operación
  vigente; no existe endpoint de ampliación en v1. Los Documentos ya cacheados
  no se vuelven a pagar.
- **Reintento explícito de contrato:** si `generar_contrato` falló, el Legajo
  permanece `aprobado` y un nuevo `POST /api/legajos/{id}/contrato` encola otra
  tarea `generar_contrato` (la anterior está `fallida`; el contrato no existe).
  Si el Legajo ya está `contrato_generado`, `POST /contrato` devuelve `200` con
  el Contrato existente sin crear tarea. En cualquier otro estado responde
  `409 transicion_invalida` sin crear tarea.
- **Reservas `no_liquidada`:** son reservas de intentos cuyo cobro es incierto
  (timeout, conexión cortada, 5xx sin uso o arriendo vencido). Siguen
  descontadas en `no_liquidado_usd` / `comprometido_usd` del ledger por
  prudencia (el proveedor pudo haber cobrado). El ledger y las reservas se
  consultan en `/ejecucion` y en `reservas_presupuesto`; no se liberan
  automáticamente.

### 5. Aprobación humana, Generación y reintentos de P3

La compuerta de aprobación es la de P3 (ADR 0014) y no cambia en modo durable:
`POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver`, `POST .../aprobar`,
`POST .../rechazar` y la UI usan los mismos servicios y estados. Un Legajo en
`requiere_revision` o `listo_para_aprobacion` no tiene tarea activa ni retiene
un worker; `POST .../contrato` solo se admite en `aprobado` (o devuelve el
existente en `contrato_generado`). La aprobación humana crea el Snapshot
aprobado inmutable en la misma transacción que el cambio de estado.

En `durable`, `resolver` re-verifica inline solo si el cambio afecta a
Verificación (campos/waiver/config de reglas; determinista y sin costo). La
resolución, esa re-verificación y la sincronización de estado mantienen el lock
de fila del Legajo en una misma transacción: un `POST /procesar` concurrente
espera y al ver el estado final responde 409 sin crear tarea. Si el
modelo/prompt del Proveedor o el OCR cambiaron de modo que Clasificación o
Extracción quedaron no vigentes, responde `409 reverificacion_requiere_ledger`
sin llamar al Proveedor ni persistir la resolución: esas llamadas pagas solo se
ejecutan dentro del ledger del worker. Restaurar la configuración vigente o
re-procesar con el ledger es una decisión operativa; el mensaje HTTP lo indica.

### 6. Smoke real opcional P6

```powershell
.\.venv\Scripts\python scripts\smoke_real_p6.py     # o: make smoke-real-p6
```

Sin `OPENCODE_API_KEY` termina con estado «pendiente de clave OpenCode Go»,
código 0 y sin red. Con clave disponible, ejecuta un legajo sintético acotado
con presupuesto explícito y registra `usage.opencode` sin imprimir la clave. No
corre en CI ni por defecto; la evaluación real de calidad de P3 sigue siendo
`make eval-real` (requiere `OPENCODE_API_KEY` y presupuesto acotado).

## Límites de entrada y de negocio (valores de demo)

- **Formatos admitidos:** PDF (`%PDF-` y lectura por `pypdf`), PNG y JPG
  (extensión y magic bytes coincidentes; `.jpeg` se acepta como `jpg`). No hay
  otros tipos en v1; un documento extra se clasifica como `otro` y abre
  `C03_documento_fuera_de_paquete` (no se extraen campos de él).
- **Tamaño máximo por archivo:** `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` = **20 MB**
  por defecto. Un envío directo inválido responde `422 archivos_invalidos` sin
  crear el Legajo.
- **ZIP:** un único ZIP por envío (no mezclado con archivos sueltos), hasta
  **100 entradas de archivo**, **20 MB** descomprimidos por entrada y **200 MB**
  en total (10 × el tope); el ZIP recibido se acota a **201 MiB**. Entradas no
  admitidas, vacías, corruptas o con rutas inseguras se ignoran y se informan en
  `ignorados`; si no queda ningún documento admitido responde `422`.
- **Presupuesto:** `DOCAGENT_PRESUPUESTO_USD_CORRIDA=3.00` y
  `DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25` por defecto (cotas de demo). En modo
  durable el límite del Legajo se registra en cada tarea y se aplica con el
  ledger de reservas/liquidación/no liquidado en USD exactos (ADR 0015); antes
  de cada llamada se garantiza `liquidado + reservado_abierto + no_liquidado +
  estimado ≤ límite` y, si no entra, no se llama (`presupuesto_agotado`). Un
  costo real mayor que la estimación se detecta como anomalía de contrato, se
  liquida al costo real y corta la tarea: `comprometido` puede superar el límite
  por ese cargo conocido y queda visible en `/ejecucion` (nunca sobregiro
  silencioso). El tope por corrida de P3 sigue aplicando a Evaluaciones y al
  acumulador del Proveedor real. No superar el de corrida con el de Legajo.
- **Reglas `reglas@1`:** 14 reglas (`R01`–`R11`, `C01`–`C03`); todas las no
  conformes bloquean la aprobación y abren una Excepción. Parámetros de demo:
  factor de ingreso 3×, antigüedad máxima del recibo 60 días, tolerancia de
  ingreso declarado ±5 %. Un Legajo sin Excepciones queda
  `listo_para_aprobacion`, nunca `aprobado` automáticamente.
- **Concurrencia:** en modo durable PostgreSQL admite varios workers con
  `FOR UPDATE SKIP LOCKED`, arriendo y fencing; en modo en proceso SQLite WAL
  admite lectores concurrentes y un escritor, sin cola durable ni reintentos
  automáticos.

## Modo SQLite alternativo (P3, sin garantías P6)

`docker-compose.sqlite.yml` usa el proyecto `docagent-sqlite` (red y volumen
propio `docagent-sqlite_docagent_var`) con un solo servicio `app` (FastAPI + UI
+ pipeline en proceso, SQLite WAL en `/app/var/docagent.db`). Es útil para una
demo rápida sin PostgreSQL/worker y para reproducir el comportamiento P3:

```powershell
docker compose -f docker-compose.sqlite.yml up --build -d
docker compose -f docker-compose.sqlite.yml ps
docker compose -f docker-compose.sqlite.yml exec app docagent seed   # o run --rm app
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
docker compose -f docker-compose.sqlite.yml down -v
```

No ofrece tareas durables, reintentos automáticos, presupuesto con reservas,
OTel ni recuperación tras caída; su runbook de backup es el del volumen
`docagent-sqlite_docagent_var` (SQLite + `datos/`), con la app detenida. No
levantar ambos compose a la vez en el mismo puerto 8000.

## Demo local y en Docker (comandos verificados)

Guion operativo de demo P6 de 2–3 minutos (recorrido sintético, matar/reiniciar
worker, OTel opcional y modo SQLite): [`demo-p6.md`](demo-p6.md).

Requisitos: Docker Desktop con Compose v2. Para el smoke desde el host, Python
≥ 3.12 con las dependencias instaladas (`.venv` del repo). En PowerShell:

```powershell
# 1. Stack deploy-ready por defecto: PostgreSQL 17 + api + worker durable
docker compose up --build -d
docker compose ps
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready

# 2. Sembrar la demo dentro del contenedor (idempotente; fixtures + 4 Legajos)
docker compose exec api docagent seed
#    alternativa sin contenedor api corriendo: docker compose run --rm api docagent seed

# 3. Abrir la UI y ver la Bandeja de excepciones
Start-Process http://localhost:8000/

# 4. Smoke E2E sin clave contra el stack (desde la raíz del repo)
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000

# 5. Ver una ejecución durable y su ledger
curl.exe -s http://localhost:8000/api/legajos/<legajo_id>/ejecucion

# 6. Matar y reiniciar el worker (observar recuperación por arriendo)
docker compose kill worker
docker compose start worker

# 7. Detener conservando volúmenes, o resetear la demo por completo
docker compose down
docker compose down -v
```

Con `make` (Linux/macOS/WSL o Windows con `make`):

```bash
make up            # docker compose up --build -d (durable)
make seed          # docker compose run --rm api docagent seed
make smoke         # .venv/bin/python scripts/smoke_e2e.py --url http://localhost:8000
make demo          # up + seed (durable)
make down          # docker compose down (conserva volúmenes)
make up-sqlite     # alternativa SQLite (docker-compose.sqlite.yml)
make seed-sqlite
make smoke-sqlite
make down-sqlite
make test / make lint / make eval / make eval-real
make harness-p6 / make harness-p6-reporte / make smoke-real-p6
```

Legajos semilla (ids deterministas, idempotentes) y estado esperado:

| Legajo | Origen | Estado | Excepciones abiertas |
|---|---|---|---|
| `demo-limpio` | `dev-001` | `listo_para_aprobacion` | 0 |
| `demo-discrepancia` | `dev-002` (+2 % en `ingreso_neto` del Proveedor) | `requiere_revision` | 1: `R10_confianza_minima` (`discrepancia_fuentes`) |
| `demo-regla-negocio` | `dev-019` (Ground truth con `R02`, `R04`, `R05`) | `requiere_revision` | 3 |
| `demo-documento-otro` | `dev-017` (Ground truth con `C03`, `R04`, `R05`, `R07`) | `requiere_revision` | 4 |

El seed escribe los fixtures en `DOCAGENT_FIXTURES_FALSO`/`DOCAGENT_FIXTURES_OCR`
si están definidas o, por defecto, en `<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json`
y `fixtures_ocr.json`. La app los recarga si cambian (mtime/tamaño), por lo que
`docker compose up -d` seguido de `docagent seed` no requiere reiniciar
api/worker. Formato en [`.env.example`](../.env.example).

## Pruebas reales dentro de Docker

Los tests de integración marcados `integracion` pueden correrse desde el host
(lanzan `docker run` con la imagen `docagent:local`) o dentro de la imagen (sin
docker-in-docker), con Tesseract y LibreOffice reales. El camino por defecto
(`pytest` / `make test`) los excluye junto con los `real`; la suite P6 usa
PostgreSQL real (`DOCAGENT_TEST_POSTGRES_URL`), y el job `harness-p6` de CI
corre escenarios, no regresión, benchmark y `SIGKILL` Linux:

```powershell
# Desde el host (requiere imagen construida)
docker build -t docagent:local .
.\.venv\Scripts\python -m pytest -m integracion tests\test_ocr_tesseract_integracion.py tests\test_contrato_integracion.py tests\test_pipeline_ocr_real_integracion.py
# Suite PostgreSQL/P6 si hay un PostgreSQL de pruebas accesible
$env:DOCAGENT_TEST_POSTGRES_URL = "postgresql://docagent:docagent@localhost:55432/docagent"
.\.venv\Scripts\python -m pytest
# Dentro de la imagen (montando tests, golden y dataset)
docker compose run --rm -e DOCAGENT_EJECUCION_EN_CONTENEDOR=1 `
  -v "${PWD}/tests:/app/tests:ro" -v "${PWD}/tests/golden:/golden:ro" -v "${PWD}/data:/data:ro" `
  --entrypoint python api -m pytest -q -m integracion `
  tests/test_ocr_tesseract_integracion.py tests/test_contrato_integracion.py tests/test_pipeline_ocr_real_integracion.py
```

- `test_ocr_tesseract_integracion.py`: Tesseract real extrae texto de DNI y
  contrato sintéticos y los parsers coinciden con el Ground truth.
- `test_contrato_integracion.py`: LibreOffice headless convierte el DOCX del
  snapshot sintético a PDF y el texto normalizado coincide con el golden.
- `test_pipeline_ocr_real_integracion.py`: pipeline completo con
  `ProveedorFalso` y `TesseractOcr` real sobre `dev-004`.

## Limitaciones del modo demo

- **Sin autenticación real:** un único Operador configurado por
  `DOCAGENT_OPERADOR` (por defecto `operador-demo`) firma resoluciones,
  aprobaciones, rechazos y contratos. Cualquier persona que alcance la UI/API
  actúa como ese Operador. No hay login, sesiones ni roles. No exponer a
  Internet sin proxy con TLS y restricción de acceso.
- **Solo datos sintéticos:** la UI muestra «Solo datos sintéticos. No cargar
  documentos reales»; el repo, tests, dataset y demo usan datos ficticios con la
  leyenda «MUESTRA SINTÉTICA — SIN VALIDEZ». No cargar documentos reales (ADR
  0005); el contrato generado lleva «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ
  LEGAL».
- **Modo sin clave:** `DOCAGENT_PROVEEDOR=falso` y `DOCAGENT_OCR=falso`
  responden desde fixtures deterministas (costo 0, sin red). Un Documento sin
  fixture falla con `fixture_ausente` y deja el Legajo en `error_procesamiento`.
- **Sin alta disponibilidad ni SLA:** PostgreSQL y worker son procesos únicos
  locales; el despliegue no prueba failover, replicación ni pérdida de la base.
  El modo durable es at-least-once (puede repetir una llamada al Proveedor en la
  ventana crash→checkpoint; fencing evita escrituras dobles de dominio) y el
  worker puede tardar hasta el vencimiento del arriendo en recuperarse.
- **Contenido de logs y volumen:** los logs JSON no llevan valores personales ni
  claves; no asumir cifrado en reposo del volumen o del disco (lo protege el
  servidor/proveedor).
- **Dependencias de la imagen:** la imagen instala `.[dev]` a propósito para
  correr tests de integración dentro del contenedor; es una limitación
  aceptada en Fase B (el deploy real puede separar stages runtime/test).

## Pasos de despliegue en un servidor y checklist de activación (NO ejecutados)

> Procedimiento para un humano. **No fueron ejecutados ni contratados**; no hay
> servidor, dominio, TLS ni credenciales activas. No usar con documentos reales.

Prerrequisitos sugeridos: servidor Linux con Docker Engine y Compose v2,
puertos 80/443 para el proxy inverso, salida HTTPS solo si se usará el
Proveedor real, y un usuario con acceso a los volúmenes del proyecto.

1. Copiar el repositorio en la versión aprobada y entrar al directorio.
2. Definir variables no secretas en el entorno del Compose; si se usan
   credenciales de PostgreSQL distintas de las de demo, definirlas fuera del
   repo (`DOCAGENT_DB_NAME`, `DOCAGENT_DB_USER`, `DOCAGENT_DB_PASSWORD`): el
   Compose pasa esas componentes y `Settings` arma la URL con percent-encoding
   (no hace falta concatenar la URL a mano; si se usa la app fuera de Compose,
   una `DOCAGENT_DB_URL` explícita tiene prioridad). No versionar `.env`.
3. Construir y levantar con `docker compose up --build -d`; esperar `db` y
   `api` `healthy` y `worker` arriba; verificar `/api/health` y `/api/ready`.
4. Sembrar la demo sintética si corresponde: `docker compose exec api docagent
   seed`; verificar `GET /api/legajos` y los fixtures en el volumen.
5. Ejecutar `scripts/smoke_e2e.py` contra `http://127.0.0.1:8000`.
6. Poner un proxy inverso con TLS (Caddy/Nginx) delante del puerto 8000 y
   restringir el acceso (VPN, allowlist o Basic Auth) mientras no haya
   autenticación real en la app. No publicar el 8000 a Internet en modo demo.
7. Programar backups de PostgreSQL (`pg_dump`) y del volumen `docagent_var`
   según «Backup y restore», con copia fuera del servidor y prueba periódica de
   restore + verificación de integridad.
8. Configurar monitoreo de `/api/health`, `/api/ready`, contenedores `unhealthy`,
   logs JSON, tareas `fallida`/`presupuesto_agotado`, reservas no liquidadas y
   disco. Habilitar el colector OTel solo si se decide y con un exportador
   aprobado (por defecto `debug` local).
9. Actualizaciones: bajar la versión aprobada, `docker compose build` y `docker
   compose up -d` (las migraciones pendientes se aplican al arrancar con
   advisory lock; las ya aplicadas no se editan). Antes de actualizar, hacer
   backup. Rollback: volver al commit/tag anterior, reconstruir y, si la
   migración nueva es incompatible, restaurar dump + volumen.
10. Solo cuando la checklist siguiente esté completa y aprobada por el owner,
    evaluar el Proveedor real y el retiro de restricciones.

### Checklist de activación (paso humano — NO ejecutada)

- [ ] **Servidor:** provisionar/contratar servidor o VM (no contratado).
- [ ] **Dominio y HTTPS:** dominio, certificado TLS y proxy inverso con
  renovación automática.
- [ ] **Restricción de acceso:** VPN/allowlist/Basic Auth en el proxy mientras
  no haya autenticación real.
- [ ] **Secretos:** gestionar `OPENCODE_API_KEY` solo por entorno o `.env.local`
  con permisos restringidos; nunca commitearla ni loguearla; rotación y dueño.
- [ ] **Credenciales de PostgreSQL:** reemplazar las de demo
  (`docagent:docagent`) por credenciales del entorno, fuera del repo, con
  permisos restringidos.
- [ ] **Proveedor real:** definir `OPENCODE_API_KEY`, `DOCAGENT_PROVEEDOR=opencode-go`
  (mantener `OPENCODE_GO_BASE_URL` en el endpoint Go), revisar modelos y tabla
  de precios, y correr `make eval-real` antes de usarlo en producción.
- [ ] **Presupuestos:** validar `DOCAGENT_PRESUPUESTO_USD_CORRIDA` y
  `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (defaults de demo) y decidir monitoreo del
  gasto y política ante tareas `presupuesto_agotado` y reservas no liquidadas.
- [ ] **Reglas y límites de negocio:** revisar factor de ingreso, antigüedad
  del recibo, tolerancia y `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` con el owner (ADR
  0011).
- [ ] **Datos y privacidad:** decisión explícita sobre datos reales (hoy
  prohibidos: solo sintéticos); un piloto real exige análisis de privacidad,
  autenticación/roles y política de retención/borrado (ADR 0005).
- [ ] **Backups:** backup programado de PostgreSQL y del volumen de datos fuera
  del servidor y restore de prueba con verificación de Auditoría y contratos.
- [ ] **Monitoreo:** alertas de `/api/health`, `/api/ready`, `unhealthy`, 5xx,
  `auditoria/integridad` inválida, tareas fallidas/presupuesto agotado y disco.
- [ ] **Autenticación real:** hoy no existe (un único Operador); decidir si se
  implementa antes de exponer la app.
- [ ] **Observabilidad:** decidir si se habilita el colector OTel (perfil
  `observabilidad`) y a qué exportador aprobado envía; el `debug` local no es
  para producción.
- [ ] **Cierre operativo:** responsable de guardia, retención de logs,
  procedimiento de incidentes y aviso de que el contrato generado es una
  demostración sin validez legal.

## Referencias

- Especificación: [`.scratch/docagent/spec.md`](../.scratch/docagent/spec.md).
- Tickets: [`.scratch/docagent/issues/`](../.scratch/docagent/issues/) (16–22
  P6; 13 runbook P3).
- ADRs: [`docs/adr/`](adr/): 0005 (solo datos sintéticos y redacción de PII),
  0007 (SQLite portable a PostgreSQL), 0008 (Auditoría append-only), 0009
  (Proveedor compatible OpenAI), 0011 (reglas configurables con defaults de
  demo), 0012 (cola durable PostgreSQL sin broker), 0013 (at-least-once,
  checkpoints y fencing), 0014 (aprobación durable sin autoaprobación), 0015
  (presupuesto con reservas conservadoras), 0016 (OTel con contexto persistido
  por intento), 0017 (evaluación) y 0018 (demo sin clave).
- Reportes: [`evaluacion-docagent.md`](evaluacion-docagent.md) (P3) y
  [`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md) (P6).
- Guía técnica: [`guia-tecnica.md`](guia-tecnica.md).
- Guion operativo de demo P6: [`demo-p6.md`](demo-p6.md).
- Configuración de ejemplo: [`.env.example`](../.env.example).
- README del repo: [`README.md`](../README.md).
