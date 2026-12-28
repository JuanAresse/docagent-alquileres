# DocAgent — guía técnica (detalle de implementación, tickets 01–22)

Esta guía conserva el detalle técnico acumulado durante la Fase B (tickets
01–15, P3) y la extensión P6 (tickets 16–22, sección final «Extensión P6»):
módulos, API, persistencia, dataset sintético, Proveedor real, evaluación,
demo, despliegue. Para la presentación del proyecto y los resultados medidos,
ver el [README](../README.md); para los reportes de evaluación,
[`evaluacion-docagent.md`](evaluacion-docagent.md) (P3) y
[`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md) (P6); para el
runbook de despliegue, [`despliegue.md`](despliegue.md).

## Qué incluye el repositorio

- Paquete Python instalable `docagent` (layout `src/`, Python ≥ 3.12) con
  FastAPI, Pydantic v2, `pydantic-settings`, Jinja2, httpx y
  `python-multipart`; dependencias de desarrollo: pytest, ruff y mypy. Las
  dependencias directas declaran cotas inferiores y superiores en
  `pyproject.toml` (p. ej. `fastapi>=0.115,<1`, `pydantic>=2.7,<3`,
  `pytest>=8.2,<10`) para evitar majors no probados. La imagen Docker instala
  `.[dev]` a propósito para poder correr los tests de integración dentro del
  contenedor; el compose final/P6 puede separar stages de runtime y test.
- Configuración validada al arrancar con los valores por defecto de la spec y
  ejemplo versionado [`.env.example`](../.env.example). `OPENCODE_API_KEY` es un
  secreto opcional: nunca aparece en `repr`, serializaciones, logs ni errores.
- Persistencia con dos motores detrás de `crear_base_datos(url)`: SQLite en modo
  WAL (modo en proceso de P3) y PostgreSQL con psycopg 3 (modo durable de P6,
  `BaseDatosPostgreSQL` con shim DB-API y pooling por operación); migraciones
  SQL versionadas por motor, tabla de control `migraciones`, checksum por
  archivo y transacciones componibles. El arranque de la app migra la base (o se
  ejecuta `docagent migrate`); en PostgreSQL las migraciones toman un advisory
  lock para que API y worker puedan arrancar a la vez.
- Módulo de **Auditoría** append-only por legajo (ADR 0008): encadena hashes
  SHA-256 sobre JSON canónico, actualiza el ancla del legajo en la misma
  transacción y verifica integridad detectando alteraciones y borrados; triggers
  SQLite rechazan `UPDATE` y `DELETE`.
- App FastAPI con factory e inyección de dependencias (settings, base, reloj y
  auditoría), endpoints `GET /api/health` y `GET /api/ready`, errores de dominio
  con códigos estables y logging JSON con redacción de secretos.
- **Recepción (ticket 02):** `POST /api/legajos` y la UI Jinja2 (`GET /`,
  `POST /ui/legajos`) reciben archivos sueltos (PDF, PNG o JPG) o un único ZIP,
  validan extensión + magic bytes + tamaño (PDF con pypdf para contar páginas),
  guardan cada original una sola vez en `DOCAGENT_DATA_DIR/objetos/<sha256>`
  (escritura atómica), persisten Legajo, Documentos y Procedencia en SQLite,
  colapsan Duplicados del mismo envío y registran Auditoría en la misma
  transacción. Migración `0002_legajos_documentos.sql`.
- **Pipeline y Clasificación (ticket 03):** migración
  `0003_pasos_clasificacion_uso.sql` (`pasos`, `clasificaciones_documento`,
  `uso_proveedor`); interfaz `Proveedor` (`clasificar`/`extraer`) con
  `ProveedorFalso` determinista por fixtures; `POST /api/legajos/{id}/procesar`
  ejecuta o reanuda Pasos de forma idempotente y reanudable (Clasificación con
  tipo, calidad, confianza, uso y Auditoría); `GET /api/legajos/{id}` devuelve
  Documentos clasificados, Pasos y uso acumulado del Proveedor.
- **Extracción, Evidencia y Cruce OCR (ticket 04):** migración
  `0004_extraccion_cache_ocr.sql` (`campos_extraidos`, `cache_extraccion`,
  `cache_ocr`); catálogo v1 tipado de 21 campos por tipo de documento
  (`docagent.extraccion.campos`) y normalización estricta de fechas, montos,
  DNI/CUIL, moneda y textos; reglas puras de Evidencia y Confianza
  (`docagent.extraccion.cruce`, ADR 0003); parsers OCR determinísticos por
  etiquetas (`docagent.extraccion.parsers_ocr`); interfaz `MotorOcr` con
  `OcrFalso` (fixtures por SHA-256, contador y perturbación sembrada) y
  `TesseractOcr` real (`tesseract` + `pdftoppm`); Paso **Extracción** con Cruce
  Proveedor/OCR, caché por Documento y uso registrado; `GET /api/legajos/{id}`
  expone `campos` con valor canónico, Confianza, origen, causa, candidatos y
  Evidencia.
- **Verificación determinística, Hallazgos y Excepciones (ticket 05):**
  migración `0005_verificacion_excepciones_waivers.sql` (`hallazgos`,
  `excepciones`, `waivers`); configuración versionada `reglas@1`
  (`docagent.verificacion.config`), Verificador puro
  `docagent.verificacion.verificador.verificar`, Paso **Verificación** en el
  `Procesador`, waivers por `(regla_id, referencias canónicas)` y detalle con
  `hallazgos` y `excepciones`. Al terminar, el Legajo queda
  `listo_para_aprobacion` (0 Excepciones abiertas) o `requiere_revision` (≥1).
- **Revisión humana: Bandeja, resolución y Rechazo (ticket 06):** migración
  `0006_resoluciones_humanas.sql` (`resoluciones_humanas`); servicio
  `docagent.revision.Revisor` (`resolver_excepcion` y `rechazar_legajo`,
  extendido luego con `aprobar_legajo` en el ticket 07); `asignar_valor` solo en
  Excepciones `R10`/`R11` (corrige el campo canónico con origen
  `correccion_humana`), `aceptar_justificada` solo en `R02`–`R09` y
  `C01`–`C03` (waiver por regla y referencias), `R01` solo se cierra
  rechazando el Legajo; motivo obligatorio, resolución persistida, Auditoría y
  re-verificación en la misma operación. API `GET /api/legajos`,
  `POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver` y
  `POST /api/legajos/{id}/rechazar`; UI `/` con Bandeja filtrable y
  `/legajos/{id}` con Evidencia, Confianza, candidatos, Hallazgos, Excepciones
  y formularios de resolución/rechazo. Ninguna acción de este ticket lleva el
  Legajo a `aprobado`.
- **Aprobación humana y Snapshot aprobado (ticket 07):** migración
  `0007_snapshots_aprobados.sql` (`snapshots_aprobados` con triggers SQLite que
  rechazan `UPDATE` y `DELETE`); `Revisor.aprobar_legajo(legajo_id)` permite
  aprobar solo en `listo_para_aprobacion` con cero Excepciones abiertas y todos
  los Pasos hasta Verificación completados con su clave vigente; en una misma
  transacción crea el Snapshot versión 1 (contenido JSON canónico con Fecha de
  referencia, Documentos del paquete y campos canónicos vigentes, incluidas
  correcciones humanas), calcula su hash SHA-256, pasa el Legajo a `aprobado` y
  audita `legajo_aprobado`; API `POST /api/legajos/{id}/aprobar`, detalle con
  `snapshot` y UI con botón de confirmación y resumen del Snapshot (versión,
  hash, Operador y fecha). La Generación (ticket 08) leerá exclusivamente
  `obtener_snapshot_aprobado(db, legajo_id)`.
- **Generación del Contrato generado (ticket 08):** migración
  `0008_contratos_generados.sql` (`contratos_generados` con
  `UNIQUE(legajo_id, version)` y triggers SQLite que rechazan `UPDATE`/`DELETE`);
  plantilla versionada `contrato_locacion@1` (`docagent.contrato`) con leyenda
  «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL» y formato visible
  determinista (fechas `dd/mm/yyyy`, montos `$ 1.234.567,89`); `GeneradorContrato`
  arma DOCX (python-docx determinista) y PDF (LibreOffice headless con
  `ConvertidorPdfFalso` en tests) solo desde el Snapshot aprobado, registra el
  Paso `generacion` completado, la fila del contrato (versión, plantilla,
  snapshot, hashes, Operador y fecha) y el evento `contrato_generado` en una
  transacción, con compensación de archivos si falla; API
  `POST /api/legajos/{id}/contrato` (201/200 idempotente, 409/404/422/500),
  descargas `GET .../contrato/{version}/docx|pdf`, `DetalleLegajo.contratos`,
  y UI con sección «Generar contrato» en `aprobado` y tarjeta «Contrato
  generado» con metadatos y enlaces.
- **Proveedor real OpenCode Go (ticket 10):** adaptador `ProveedorOpenCodeGo`
  seleccionable con `DOCAGENT_PROVEEDOR=opencode-go` (misma interfaz
  `Proveedor` que `ProveedorFalso`), endpoint OpenAI-compatible
  `OPENCODE_GO_BASE_URL` por defecto `https://opencode.ai/inference/go/openai/v1`,
  clave `OPENCODE_API_KEY` desde entorno o `.env.local` (cwd o `../.env.local`),
  header `x-opencode-session` estable, envío de páginas como imágenes (PNG/JPG
  directos o PDF rasterizado con `pdftoppm`), prompts versionados
  `clasificacion@1`/`extraccion@1` con JSON estricto, reintento acotado solo de
  contenido inválido, uso/costo por llamada (`usage.opencode.list_cost` o tabla
  de precios configurable), errores tipados sin reintento automático de
  transitorios y presupuesto por legajo y por corrida con `presupuesto_excedido`.
- `Dockerfile` (usuario no root, healthcheck, `tesseract-ocr`,
  `tesseract-ocr-spa`, `poppler-utils`, `libreoffice-writer` para la
  conversión DOCX→PDF y el dataset sintético versionado en
  `/app/data/sintetico/v1`), `docker-compose.yml` deploy-ready por defecto
  (PostgreSQL 17 + `api` + `worker` durable + colector OTel opcional por perfil,
  volúmenes `docagent_pg`/`docagent_var`, sin claves) y
  `docker-compose.sqlite.yml` como alternativa SQLite/en proceso de P3 (un
  servicio `app`, volumen `docagent_var`), `Makefile` y workflow de GitHub
  Actions con ruff, mypy y pytest (SQLite + PostgreSQL 17 real) más el job
  `harness-p6` (los marcadores `integracion` y `real` no corren en el camino
  por defecto; ver «Tests, lint y CI» y «Extensión P6»). La imagen instala
  `.[dev]` para poder ejecutar los tests de integración dentro del contenedor;
  el deploy real puede separar stages de runtime y test.
- CLI `docagent`: `serve`, `migrate`, `seed` y `dataset generar`
  (`docagent --version` también).
- **Demo sin clave, seed y runbook (ticket 13):** `docagent seed` (o
  `make seed`) crea de forma idempotente cuatro Legajos sintéticos de demo
  (`demo-limpio`, `demo-discrepancia`, `demo-regla-negocio`,
  `demo-documento-otro`) desde `data/sintetico/v1` con `ProveedorFalso`/
  `OcrFalso` y escribe los fixtures JSON que la app recarga en caliente
  (`DOCAGENT_FIXTURES_FALSO`/`DOCAGENT_FIXTURES_OCR`); `scripts/smoke_e2e.py`
  (o `make smoke`) recorre contra el stack subir ZIP → procesar → Excepción con
  Evidencia → resolver → aprobar → generar contrato → descargar DOCX/PDF →
  auditoría e integridad; `GET /api/legajos/{id}/auditoria` y
  `/auditoria/integridad` exponen la Auditoría; el runbook deploy-ready (sin
  activar) vive en [`docs/despliegue.md`](despliegue.md).
- **Dataset sintético `sintetico-v1`** (ticket 09): generador determinista
  abierto en `src/docagent/dataset/`, 50 Legajos ficticios (`dev` 20 = 14
  limpios + 6 con inconsistencias; `eval` 30 = 10 limpios + 20 con
  inconsistencias), documentos PDF/PNG/JPG con la leyenda «MUESTRA SINTÉTICA —
  SIN VALIDEZ», Ground truth por legajo con campos canónicos, evidencias
  (página + fragmento) e inconsistencias inyectadas, y manifiesto con conteos,
  semillas, SHA-256 por archivo y `hash_manifiesto` canónico. El dataset está
  versionado en [`data/sintetico/v1/`](../data/sintetico/v1/) con su
  [README](../data/sintetico/v1/README.md).

## Requisitos

- **Docker** con Docker Compose v2 (camino recomendado para levantar la app).
- **Python ≥ 3.12** y `pip` para desarrollo local y tests. El CI corre en
  Python 3.12; el desarrollo local se probó con Python 3.13.
- `make` es opcional: el Makefile solo envuelve los comandos que se muestran
  abajo. En Windows sin `make`, usar los equivalentes de PowerShell.

No se necesita `tesseract` ni LibreOffice en el host: el OCR real (Tesseract
con español y `pdftoppm` de poppler) y la conversión DOCX→PDF (LibreOffice
headless, `soffice`) ya están en la imagen Docker. En el host sin Tesseract
los tests inyectan `OcrFalso`; para una app local sin Docker se puede usar
`DOCAGENT_OCR=falso` (sin texto OCR, la Confianza de evidencia no verificable
queda `baja`). Para la Generación, los tests del camino rápido inyectan
`ConvertidorPdfFalso` (sin binarios); una app local sin LibreOffice solo podrá
generar contratos si se le inyecta un conversor PDF.

## Inicio rápido con Docker Compose (stack durable por defecto y alternativa SQLite)

Con Docker arriba, el stack deploy-ready (PostgreSQL 17 + API + worker durable,
dataset sintético en la imagen, Tesseract/poppler/LibreOffice disponibles) se
levanta y se siembra en dos pasos, **sin claves**; el primer `up --build`
requiere red y después la demo corre local:

```bash
docker compose up --build -d          # o: make up (db + api + worker)
docker compose ps                     # db y api healthy; worker Up
curl -fsS http://localhost:8000/api/health
curl -fsS http://localhost:8000/api/ready
docker compose exec api docagent seed   # o: make seed / docker compose run --rm api docagent seed
curl -fsS http://localhost:8000/api/legajos
# abrir la UI: http://localhost:8000/
make smoke                            # .venv/bin/python scripts/smoke_e2e.py --url http://localhost:8000
docker compose down                   # conserva volúmenes; `docker compose down -v` resetea la demo
```

En PowerShell (Windows 10+ trae `curl.exe`; no usar el alias `curl` de
PowerShell 5.1):

```powershell
docker compose up --build -d
docker compose ps
curl.exe -s http://localhost:8000/api/health
curl.exe -s http://localhost:8000/api/ready
docker compose exec api docagent seed
docker compose run --rm api docagent seed   # alternativa sin api corriendo
Start-Process http://localhost:8000/
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
docker compose down -v                # reset completo de la demo durable
```

- **Servicios y puertos:** `api` (imagen `docagent:local`) expone UI y API en el
  puerto **8000** con healthcheck `python -m docagent.healthcheck` contra `GET
  /api/ready`; `db` (imagen fijada `postgres:17-alpine`) escucha solo en la red
  del proyecto con healthcheck `pg_isready`; `worker` (misma imagen, comando
  `docagent worker`) no expone HTTP y tiene el healthcheck heredado desactivado.
  El colector `otel-collector` (imagen fijada
  `otel/opentelemetry-collector-contrib:0.115.1`) es opcional bajo el perfil
  `observabilidad` y se explica en «Extensión P6».
- **Persistencia:** PostgreSQL vive en el volumen nombrado `docagent_pg`
  (volumen Docker `docagent_docagent_pg`); la app y el worker comparten
  `docagent_var` (`docagent_docagent_var`) montado en `/app/var` con
  `datos/objetos/` (originales por SHA-256), `datos/contratos/` (DOCX/PDF) y
  `datos/demo/fixtures_*.json`. El dataset sintético (`/app/data/sintetico/v1`)
  viaja en la imagen. `docker compose down` conserva los volúmenes; `down -v`
  los borra.
- **Sin claves por defecto:** el Compose fija `DOCAGENT_EJECUCION=durable`,
  `DOCAGENT_PROVEEDOR=falso`, `DOCAGENT_OCR=falso`, las rutas de fixtures en
  `/app/var/datos/demo/`, `DOCAGENT_OPERADOR=operador-demo`, los parámetros
  durables y `OPENCODE_API_KEY` vacía. El Proveedor real (ticket 10) solo se
  activa a mano con `DOCAGENT_PROVEEDOR=opencode-go` y la clave por entorno
  (ver runbook y [`.env.example`](../.env.example)).
- **Seed (`docagent seed` / `make seed`):** idempotente (ids deterministas
  `demo-limpio`, `demo-discrepancia`, `demo-regla-negocio`,
  `demo-documento-otro`; correrlo dos veces no duplica Legajos ni archivos).
  Genera fixtures JSON para los 79 Documentos de los legajos `dev` en
  `<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json` y `fixtures_ocr.json` (o en las
  rutas `DOCAGENT_FIXTURES_*` configuradas) y crea los cuatro Legajos
  sintéticos:
  - `demo-limpio` (`dev-001`) → `listo_para_aprobacion`, sin Excepciones;
  - `demo-discrepancia` (`dev-002`, fixture del Proveedor con `ingreso_neto`
    +2 % frente al OCR/Ground truth) → `requiere_revision`, 1 Excepción
    `R10_confianza_minima` (`discrepancia_fuentes`, candidatos proveedor/OCR y
    Evidencia);
  - `demo-regla-negocio` (`dev-019`, Ground truth con `R02`/`R04`/`R05`
    inyectadas, extracción fiel) → `requiere_revision`, 3 Excepciones;
  - `demo-documento-otro` (`dev-017`, Ground truth con documento extra `otro`
    y `C03` más reglas inyectadas) → `requiere_revision`, 4 Excepciones.
  Los fixtures cubren todos los legajos `dev`; `dev-003` (discrepancia) y
  `dev-004` (limpio) son los que sube el smoke. La app recarga los JSON si
  cambian (mtime/tamaño), así que `docker compose up -d` + seed no requiere
  reiniciar los contenedores. Formato documentado en [`.env.example`](../.env.example)
  y en el docstring de `src/docagent/seed.py`.
- **Smoke E2E (`scripts/smoke_e2e.py` / `make smoke`):** contra la URL indicada
  (`--url`, por defecto `http://localhost:8000` o `DOCAGENT_URL`) verifica
  `/api/health`, `/api/ready` y la UI; sube un ZIP/archivos de `dev-003` →
  `POST /procesar` (en durable encola y espera al worker) → ve la Excepción
  `R10` con candidatos y Evidencia → la resuelve con `asignar_valor` eligiendo
  el valor del OCR → Legajo en `listo_para_aprobacion`; sube `dev-004` (limpio)
  → procesa → `listo_para_aprobacion`; en ambos aprueba → genera contrato
  (tarea durable `generar_contrato`) → descarga DOCX y PDF verificando
  Content-Type, bytes mágicos, SHA-256 y tamaño → consulta `/auditoria` e
  `/auditoria/integridad` (válida). Sale con código 0 e imprime un resumen JSON;
  sin clave y solo con datos sintéticos.
- **Runbook de despliegue:** [`docs/despliegue.md`](despliegue.md) (arquitectura
  PostgreSQL + API + worker + colector opcional, variables, healthchecks,
  volúmenes, backup/restore PostgreSQL + volumen, runbook operativo con
  `/ejecucion`, muerte/reinicio del worker, tareas fallidas/presupuesto agotado,
  reservas no liquidadas, reintento explícito, alternativa SQLite, smoke real
  opcional y checklist de activación humana; nada se contrata ni activa). Guion
  operativo de demo P6 de 2–3 minutos: [`docs/demo-p6.md`](demo-p6.md).
- **Alternativa SQLite/en proceso (P3):** `docker compose -f
  docker-compose.sqlite.yml up --build -d` (proyecto `docagent-sqlite`, volumen
  y red propios; `make up-sqlite`, `make seed-sqlite`, `make smoke-sqlite`).
  Un servicio `app` con SQLite WAL en `/app/var/docagent.db` y pipeline en
  proceso; sin garantías P6. El detalle de esa demo P3 sigue vigente en la
  sección «Desarrollo local» y en [`docs/despliegue.md`](despliegue.md).

## Desarrollo local (sin Docker)

Con `make` (Linux/macOS/WSL):

```bash
make install   # crea .venv e instala el paquete en modo editable con [dev]
make test      # pytest
make lint      # ruff check . && mypy
make migrate   # docagent migrate
make dataset   # regenera data/sintetico/v1 (sintetico-v1)
make up        # docker compose up --build -d (durable: db + api + worker)
make seed      # docker compose run --rm api docagent seed (idempotente)
make smoke     # scripts/smoke_e2e.py contra http://localhost:8000
make demo      # make up + make seed
make down      # docker compose down
# Alternativa SQLite / en proceso (docker-compose.sqlite.yml, proyecto docagent-sqlite)
make up-sqlite / make seed-sqlite / make smoke-sqlite / make down-sqlite / make demo-sqlite
# P6: harness y smoke real opcional (ver «Extensión P6»)
make harness-p6 / make harness-p6-reporte / make smoke-real-p6
```

En Windows PowerShell sin `make`:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\mypy
.\.venv\Scripts\python -m docagent migrate
.\.venv\Scripts\python -m docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
.\.venv\Scripts\python -m docagent seed --dataset data/sintetico/v1
.\.venv\Scripts\python -m docagent serve --port 8000
.\.venv\Scripts\python scripts\smoke_e2e.py --url http://localhost:8000
```

`docagent seed` local usa la base y el directorio de datos configurados
(`DOCAGENT_DB_URL`, `DOCAGENT_DATA_DIR`; por defecto `sqlite:///./var/docagent.db`
y `./var/datos`), escribe los fixtures en `DOCAGENT_FIXTURES_FALSO`/
`DOCAGENT_FIXTURES_OCR` si están definidas o en `<data_dir>/demo/` y crea los
cuatro Legajos semilla. Para que una app local lea esos fixtures hay que
apuntar `DOCAGENT_FIXTURES_FALSO=./var/datos/demo/fixtures_falso.json` y
`DOCAGENT_FIXTURES_OCR=./var/datos/demo/fixtures_ocr.json` (o fijarlos en
`.env.local`, ignorado por git). `make seed` y `make smoke` apuntan al stack
durable (servicio `api`) y asumen `make up`; los targets `*-sqlite` usan
`docker-compose.sqlite.yml`. `make demo` equivale a `make up` seguido de `make
seed`. Apuntar `docagent seed` a PostgreSQL requiere `DOCAGENT_EJECUCION=durable`
y `DOCAGENT_DB_URL=postgresql://...` (el seed aplica migraciones y procesa los
Legajos semilla con el pipeline en proceso sobre esa base; no crea tareas en la
cola).

En Linux/macOS los ejecutables del entorno quedan en `.venv/bin/` en lugar de
`.venv\Scripts\`. El entry point instalado es `docagent` (`docagent serve`,
`docagent migrate`, `docagent seed`, `docagent dataset generar`,
`docagent --version`); `python -m docagent` es equivalente.

## Dataset sintético (`sintetico-v1`)

Dataset abierto, reproducible y **100 % sintético** para desarrollo, demo y
evaluación (cero PII real; nombres, DNI, CUIL, domicilios y empleadores son
inventados). Vive versionado en [`data/sintetico/v1/`](../data/sintetico/v1/) y su
detalle completo (composición, esquema, canonicalización y límites) está en
[`data/sintetico/v1/README.md`](../data/sintetico/v1/README.md).

Regenerar desde las semillas fijas (sin red; mismos bytes y mismo
`hash_manifiesto`):

```bash
docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
# o: make dataset
```

En PowerShell:

```powershell
.\.venv\Scripts\python -m docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1
```

- **Composición:** 50 legajos → `dev` 20 (14 limpios + 6 con inconsistencias) y
  `eval` 30 (10 limpios + 20 con inconsistencias). En `eval` cada uno de los 11
  tipos inyectables produce al menos 5 pares (legajo, regla) y al menos 1 en
  `dev`: `R01_documento_faltante`, `R02_cuil_invalido`,
  `R03_cuil_dni_incoherente`, `R04_nombre_incoherente`,
  `R05_ingreso_declarado_inflado`, `R06_ingreso_insuficiente`,
  `R07_fechas_contrato_incoherentes`, `R08_dni_vencido`,
  `R09_recibo_antiguo`, `C02_calidad_no_legible` (≥ 15 documentos no legibles
  en `eval`) y `C03_documento_otro` (≥ 5 legajos con documento extra).
- **Documentos por legajo:** DNI frente y dorso en PNG/JPG, recibo de sueldo y
  contrato de alquiler en PDF (algunos PDF escaneados sin capa de texto), y
  documento extra `otro_1` (certificado de trabajo, garantía o comprobante)
  cuando corresponde. Tres plantillas visuales por tipo de documento, fechas y
  montos en tres formatos visibles, nombres con acentos y mayúsculas variables,
  y leyenda «MUESTRA SINTÉTICA — SIN VALIDEZ» en cada página y en metadata.
- **Ground truth por legajo** (`<split>/<legajo_id>/ground_truth.json`):
  `legajo_id`, `split`, `fecha_referencia`, `documentos` (`doc_id`, `archivo`,
  `tipo`, `calidad`, `paginas`, `sha256`), `campos` canónicos (`{doc_id: {campo:
  valor}}`; fechas `YYYY-MM-DD`, montos string decimal con 2 decimales, `moneda`
  `ARS`), `evidencias` (`{doc_id: {campo: {archivo, pagina, fragmento}}}`) e
  `inconsistencias_inyectadas` (`{regla_id, descripcion, doc_id?, campo?}`).
- **Manifiesto** (`manifiesto.json`): `version`, `generado_por`,
  `fecha_generacion` (fuera del hash), `semillas` (`base`, `dev`, `eval`),
  `conteos` calculados por split/regla/calidad/plantilla/formato, `archivos`
  (`[{ruta, sha256, bytes}]`) y `hash_manifiesto`, SHA-256 del JSON canónico
  del manifiesto sin `fecha_generacion` ni `hash_manifiesto`.
- **Fixture rápido:** `data/sintetico/v1/dev/dev-001` y `dev-002` son dos
  legajos limpios completos, con todos los campos opcionales y PDFs con capa de
  texto, para tests de tickets posteriores sin regenerar los 50 legajos. Los
  tests de determinismo generan subconjuntos con
  `docagent.dataset.generar(..., composicion=Composicion(legajos_dev=N,
  legajos_eval=0))`; el CLI también acepta `--legajos-dev`, `--legajos-eval` y
  `--semilla`.
- **Tamaño:** el dataset versionado pesa ~3,4 MB (253 archivos); el límite
  objetivo de los tests es ≤ 25 MB. Dependencias: `reportlab` y `Pillow`
  (generador de documentos), `pypdf` (validación de PDFs en Recepción y
  lectura en tests).

## API actual

| Método y ruta | Éxito | Fallo |
|---|---|---|
| `GET /api/health` | `200 {"estado": "ok", "servicio": "docagent"}`; no consulta la base | — |
| `GET /api/ready` | `200 {"estado": "ok", "base": "ok"}` si la base responde y está migrada | `503 {"codigo": "base_no_disponible", "mensaje": "..."}` |
| `POST /api/legajos` | `201` con el Legajo recibido (`id`, `estado: "ingresado"`, Procedencia, Documentos, `duplicados` e `ignorados`) | `422` con detalle por archivo; ver «Recepción de legajos» |
| `GET /api/legajos?estado=` | `200` lista resumida de Legajos (`id`, `estado`, `fecha_recepcion`, `fecha_referencia`, `cantidad_documentos`, `excepciones_abiertas`); orden estable con `requiere_revision` primero; filtro opcional por Estado del legajo | `422 solicitud_invalida` si el estado no es válido |
| `GET /api/legajos/{id}` | `200` con el detalle del Legajo: Documentos con Procedencia y Clasificación, Pasos, uso acumulado del Proveedor, Campos extraídos con Evidencia, Confianza y candidatos, Hallazgos del último intento, Excepciones, `snapshot` (Snapshot aprobado o `null`) y `contratos` (Contratos generados; `[]` si no hay) | `404 legajo_no_encontrado` |
| `GET /api/legajos/{id}/auditoria` | `200` con la línea de tiempo de Auditoría del Legajo (`legajo_id`, `secuencia`, `tipo_evento`, `actor`, `payload`, `hash_anterior`, `hash_evento`, `ocurrido_en`) ordenada por secuencia y encadenada por hash | `404 legajo_no_encontrado` |
| `GET /api/legajos/{id}/auditoria/integridad` | `200 {"legajo_id", "valido", "cantidad_eventos", "motivo", "detalle"}`: recalcula la cadena de hashes y la compara contra el ancla persistida | `404 legajo_no_encontrado` |
| `POST /api/legajos/{id}/procesar` | `200` con el detalle del Legajo resultante (ejecuta o reanuda el pipeline; ver «Procesamiento y detalle») | `404 legajo_no_encontrado`; `409 transicion_invalida` sin modificar nada |
| `POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver` | `200` con el `DetalleLegajo` actualizado tras resolver (`asignar_valor` o `aceptar_justificada`) y re-verificar | `404 legajo_no_encontrado`/`excepcion_no_encontrada`; `409 transicion_invalida`/`excepcion_no_abierta`; `422 accion_invalida`/`accion_no_admitida`/`motivo_obligatorio`/`valor_obligatorio`/`valor_invalido`/`referencia_*`; ver «Revisión humana» |
| `POST /api/legajos/{id}/rechazar` | `200` con el `DetalleLegajo` en `rechazado` (terminal) | `404 legajo_no_encontrado`; `409 transicion_invalida` fuera de `requiere_revision`/`listo_para_aprobacion`; `422 motivo_obligatorio` |
| `POST /api/legajos/{id}/aprobar` | `200` con el `DetalleLegajo` ya en `aprobado` y su `snapshot` v1 inmutable (versión, hash, Operador, fecha y contenido) | `404 legajo_no_encontrado`; `409 transicion_invalida` fuera de `listo_para_aprobacion` (incluida una segunda aprobación), `409 excepciones_abiertas`, `409 pasos_no_vigentes` |
| `POST /api/legajos/{id}/contrato` | `201` con `ContratoGeneradoDetalle` si se generó ahora (`aprobado` → `contrato_generado`); `200` con el contrato existente si ya había sido generado (idempotente, sin regenerar) | `404 legajo_no_encontrado`; `409 transicion_invalida` en cualquier otro estado (o `snapshot_no_encontrado`); `422 dato_requerido_faltante`/`valor_en_conflicto`; `500 pdf_conversion_fallida`/`pdf_no_disponible`/`pdf_timeout` sin efectos |
| `GET /api/legajos/{id}/contrato/{version}/docx` y `.../pdf` | `200` con los bytes del DOCX/PDF (`Content-Type` y `Content-Disposition: attachment; filename="contrato-<legajo_id>-v<version>.docx|pdf"` estables), verificados contra el hash registrado | `404 legajo_no_encontrado`/`contrato_no_encontrado`; `422` si la versión no es entera |
| `GET /` | `200` HTML con el formulario de carga, la Bandeja de excepciones filtrable (`?estado=`), el Operador activo y el aviso de solo datos sintéticos | `422` HTML si el filtro de estado es inválido |
| `POST /ui/legajos` | `200` HTML con el Legajo creado (id, estado, Documentos, duplicados e ignorados) y enlace a su detalle | `422` HTML con los errores de validación |
| `GET /legajos/{id}` | `200` HTML con documentos, Campos extraídos + Evidencia + Confianza + candidatos, Hallazgos/Excepciones, formularios de resolución/rechazo, botón «Aprobar Legajo» con confirmación en `listo_para_aprobacion`, resumen del Snapshot aprobado, sección «Generar contrato» con confirmación en `aprobado` y tarjeta «Contrato generado» con metadatos y descargas en `contrato_generado` | `404` HTML si el Legajo no existe |
| `POST /ui/legajos/{id}/excepciones/{excepcion_id}/resolver` | `303` a `/legajos/{id}` tras resolver con el mismo servicio que la API | `422`/`409`/`404` HTML re-renderizando el detalle con el error legible |
| `POST /ui/legajos/{id}/rechazar` | `303` a `/legajos/{id}` tras rechazar con motivo | `422`/`409`/`404` HTML re-renderizando el detalle con el error legible |
| `POST /ui/legajos/{id}/aprobar` | `303` a `/legajos/{id}` tras aprobar con el mismo servicio que la API | `409`/`404` HTML re-renderizando el detalle con el error legible |
| `POST /ui/legajos/{id}/contrato` | `303` a `/legajos/{id}` tras generar (o devolver el existente) con el mismo `GeneradorContrato` que la API | `409`/`422`/`500`/`404` HTML re-renderizando el detalle con el error legible |

Los errores de dominio usan un cuerpo estable
`{"codigo": "...", "mensaje": "...", "detalles"?: ...}` con mensajes en español
(base para los 409 y 422 de la máquina de estados):

- `422 solicitud_invalida`: validación de la solicitud (los detalles indican
  campo y tipo; no se repiten los valores recibidos).
- `409 conflicto` (o el código específico que pase cada operación de dominio,
  por ejemplo `transicion_invalida`).
- `404 no_encontrado`, `405 metodo_no_permitido`.
- `500 error_interno`: cuerpo genérico; el detalle técnico queda solo en logs
  estructurados y redactados.

## Recepción de legajos (ticket 02)

`POST /api/legajos` acepta `multipart/form-data` con:

- `archivos`: uno o varios archivos (se repite el campo). Si el envío es un
  único archivo cuyo contenido tiene firma ZIP (`PK\x03\x04`, `PK\x05\x06` o
  `PK\x07\x08`) se expande como ZIP **aunque su extensión no sea `.zip`**. Un ZIP
  no puede mezclarse con otros archivos (`422 zip_mezclado`).
- `fecha_referencia` (opcional): fecha ISO `YYYY-MM-DD`. Si falta o está vacía
  se usa la fecha de recepción del reloj (UTC). Una fecha inválida responde
  `422 fecha_referencia_invalida` sin crear el Legajo.

Formatos admitidos: **PDF** (`%PDF-` y lectura con pypdf; las páginas se
cuentan y un PDF corrupto/cifrado/sin páginas no se admite), **PNG** y **JPG**
(extensión + magic bytes coincidentes; `.jpeg` también se acepta como `jpg`).
Las imágenes cuentan como 1 página. El tamaño máximo por archivo es
`DOCAGENT_MAX_TAMANO_ARCHIVO_MB` (20 MB por defecto).

La respuesta `201` tiene esta forma (los `id` de Legajo son UUID hexadecimales y
los de Documento enteros):

```json
{
  "id": "3f2c9d0e8b7a4c1d9e6f5a4b3c2d1e0f",
  "estado": "ingresado",
  "operador": "operador-demo",
  "fecha_recepcion": "2026-03-10T09:30:00Z",
  "fecha_referencia": "2026-03-10",
  "documentos": [
    {
      "id": 1,
      "nombre_original": "dni.pdf",
      "tamano": 12345,
      "sha256": "64-caracteres-hexadecimales",
      "tipo_archivo": "pdf",
      "paginas": 2
    }
  ],
  "duplicados": [{"nombre_original": "copia-dni.pdf", "sha256": "64-caracteres-hexadecimales"}],
  "ignorados": [{"nombre": "notas.txt", "motivo": "formato_no_admitido"}]
}
```

Reglas de la Recepción:

- **Subida directa:** si algún archivo es inválido responde `422` con
  `codigo: "archivos_invalidos"` y `detalles: [{"nombre", "motivo", "mensaje"}]`
  por archivo; no crea el Legajo ni guarda binarios. Otros `422` posibles:
  `sin_archivos`, `fecha_referencia_invalida`, `zip_invalido` (ZIP corrupto o
  `.zip` con contenido que no es ZIP), `zip_mezclado` y
  `sin_documentos_admitidos`.
- **ZIP:** las entradas no admitidas, vacías, corruptas, ilegibles o con rutas
  inseguras (absolutas, con `..`, unidad Windows o byte nulo) se ignoran y se
  listan en `ignorados` con `{nombre, motivo}`; las entradas de directorio se
  omiten sin listarse. Límites sanos: hasta 100 entradas de archivo, hasta
  `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` descomprimidos por entrada y hasta 10 veces
  ese tope en total (200 MB por defecto; el ZIP recibido se acota a ese total
  más 1 MiB). Las entradas se leen acotadas sin confiar solo en el tamaño
  declarado en el encabezado.
- **Almacén content-addressed:** cada original se guarda una sola vez en
  `DOCAGENT_DATA_DIR/objetos/<sha256>` con escritura atómica (temporal en el
  mismo directorio + `os.replace`), aunque se repita en el mismo envío o en
  otros Legajos. Los tickets siguientes leen los bytes del Documento con
  `AlmacenContenido(data_dir).leer(sha256)`.
- **Duplicados:** dos archivos con el mismo SHA-256 dentro del mismo Legajo
  registran un solo Documento (el primero); los demás aparecen en `duplicados`
  (`{nombre_original, sha256}`) y no duplican el binario. La restricción
  `UNIQUE (legajo_id, sha256)` también está en la base.
- **Procedencia:** `legajos` guarda `estado` (inicial `ingresado`), `operador`,
  `fecha_recepcion` (UTC), `fecha_referencia`, `creado_en` y `actualizado_en`;
  `documentos` guarda `nombre_original`, `tamano`, `sha256`, `tipo_archivo`,
  `paginas`, `operador` (migración `0010_documento_operador.sql`, con backfill
  del operador del Legajo para filas previas), `creado_en` (= fecha/hora de
  recepción) y `legajo_id`. Se leen con `obtener_legajo(db, id)` y
  `documentos_de_legajo(db, id)`; `DocumentoDetalle` y la UI exponen
  `operador` en la Procedencia de cada Documento.
- **Auditoría:** en la misma transacción se registran `legajo_recibido`, un
  `documento_registrado` por Documento y un `duplicado_descartado` por
  Duplicado, todos con `trace_id: null` reservado. Los payloads llevan ids,
  hashes, tamaños, tipos, páginas y motivos; nunca nombres originales ni
  valores de campos personales (ADR 0005).

Códigos de `motivo` (en `ignorados` y en los `detalles` de los `422`):

| Motivo | Significado |
|---|---|
| `formato_no_admitido` | Extensión fuera de PDF, PNG, JPG/JPEG (y ZIP como contenedor). |
| `contenido_invalido` | Magic bytes ausentes o no coincidentes con la extensión, o PDF corrupto/ilegible/cifrado/sin páginas. |
| `vacio` | Archivo de 0 bytes. |
| `tamano_excedido` | Supera el máximo por archivo (o el contenedor ZIP su tope). |
| `ruta_insegura` | Entrada ZIP con ruta absoluta, `..`, unidad Windows o byte nulo (zip-slip). |
| `limite_entradas` | Entrada ZIP posterior a las primeras 100. |
| `limite_tamano_total` | La entrada excedería el tope total descomprimido del ZIP. |
| `entrada_corrupta` | La entrada ZIP no se pudo leer (CRC, cifrado, compresión no soportada). |
| `zip_invalido` | El ZIP no se pudo abrir o un `.zip` no tiene contenido ZIP. |
| `zip_mezclado` | Se envió un ZIP junto con otros archivos. |

Ejemplo con `curl` (archivos sueltos con fecha de referencia explícita):

```bash
curl -i -X POST http://localhost:8000/api/legajos \
  -F "archivos=@./sintetico/dni.pdf;type=application/pdf" \
  -F "archivos=@./sintetico/recibo.jpg;type=image/jpeg" \
  -F "fecha_referencia=2026-03-10"

curl -i -X POST http://localhost:8000/api/legajos \
  -F "archivos=@./sintetico/carpeta.zip;type=application/zip"
```

En PowerShell (Windows 10+ trae `curl.exe`; no usar el alias `curl` de
PowerShell 5.1):

```powershell
curl.exe -i -X POST http://localhost:8000/api/legajos `
  -F "archivos=@.\sintetico\dni.pdf;type=application/pdf" `
  -F "archivos=@.\sintetico\recibo.jpg;type=image/jpeg" `
  -F "fecha_referencia=2026-03-10"

curl.exe -i -X POST http://localhost:8000/api/legajos `
  -F "archivos=@.\sintetico\carpeta.zip;type=application/zip"
```

La UI equivalente está en `http://localhost:8000/`: formulario con selección
múltiple de archivos (o un ZIP), fecha de referencia opcional y el aviso
visible «Solo datos sintéticos — no cargar documentos reales». Al enviar,
`POST /ui/legajos` usa el mismo servicio de Recepción y muestra el Legajo
creado con sus Documentos, duplicados e ignorados, o los errores de validación
en HTML. Solo se admiten datos sintéticos.

## Procesamiento y detalle del Legajo (tickets 03, 04 y 05)

`POST /api/legajos/{id}/procesar` ejecuta o reanuda el pipeline y responde
`200` con el mismo cuerpo que `GET /api/legajos/{id}`:

- Estados permitidos: `ingresado`, `en_procesamiento` (reanuda) y
  `error_procesamiento` (reintenta). En cualquier otro estado responde
  `409 {"codigo": "transicion_invalida", "mensaje": "..."}` sin escribir nada
  (ni Pasos, ni uso, ni Auditoría). Legajo inexistente: `404 legajo_no_encontrado`.
- Al procesar, el Legajo pasa a `en_procesamiento`. El runner registra el Paso
  `recepcion` como `completado` a partir de los datos ya persistidos en la carga
  y crea `clasificacion`, `extraccion` y `verificacion`; ejecuta en orden los
  Pasos implementados (`clasificacion`, `extraccion` y `verificacion`). Al
  completar Verificación el Legajo sale de `en_procesamiento`:
  `listo_para_aprobacion` si no quedan Excepciones abiertas o
  `requiere_revision` si hay al menos una (nunca `aprobado` automáticamente).
- **Clasificación:** migración `0009_cache_clasificacion.sql`
  (`cache_clasificacion`). Por cada Documento (incluidos los duplicados ya
  colapsados) busca en la caché con clave `(sha256, proveedor, modelo,
  version_prompt)`; si falta, lee los bytes del almacén
  (`AlmacenContenido.leer(sha256)`), verifica el presupuesto por Legajo y llama
  a `Proveedor.clasificar(documento)`. La propuesta y su uso se guardan en la
  misma transacción que la fila de `uso_proveedor` **antes de seguir con el
  siguiente Documento**: un fallo a mitad del Paso conserva el uso de los
  Documentos anteriores y el reintento no repite esas llamadas; el mismo
  Documento (mismo hash) en otro Legajo reutiliza la caché sin nueva llamada ni
  costo. Al completar todos los Documentos, en una transacción se persisten tipo
  (`dni`, `recibo_sueldo`, `contrato_alquiler`, `otro`), calidad (`legible`,
  `rotado`, `borroso`, `ilegible`), confianza (`alta`, `media`, `baja`),
  proveedor, modelo y versión de prompt, y un evento `documento_clasificado` en
  Auditoría por Documento (con `llamada_proveedor` y `cache_clasificacion`, sin
  contenido ni nombres). El resultado del Paso informa
  `cantidad_documentos`, `cantidad_llamadas` (= llamadas reales),
  `llamadas_proveedor`, `cache_hits_clasificacion` y por Documento
  `llamada_proveedor` / `cache_clasificacion`.
- **Idempotencia y reanudación:** clave `(legajo_id, paso, hash_entradas,
  version_paso)`; el hash se calcula sobre JSON canónico de Documentos,
  Fecha de referencia, Proveedor/modelo/versión de prompt (y Motor OCR y
  versión de catálogo en Extracción).
  Un Paso `completado` con la misma clave no se re-ejecuta ni llama al Proveedor.
  Un Paso `fallido` o `en_curso` huérfano se reintenta desde su inicio
  incrementando `intento`; la Clasificación y la Extracción retoman con la caché
  por Documento y no vuelven a pagar lo ya confirmado. Si el Proveedor falla
  (p. ej. `ErrorProveedor`, fixture ausente o error inesperado), el Paso queda
  `fallido` con un error saneado (`codigo`, `mensaje`, `transitorio`,
  `cobro_confirmado`), el Legajo pasa a `error_procesamiento`, no se persisten
  clasificaciones parciales del intento (sí las cachés y filas de
  `uso_proveedor` ya confirmadas Documento a Documento) y se registra
  `paso_fallido`; al reintentar con el Proveedor sano se retoma desde ese Paso
  sin repetir `recepcion` ni los Documentos ya cacheados. El tope por Legajo se
  evalúa contra el uso persistido, de modo que lo pagado antes del fallo cuenta.
- **Transacciones y Auditoría:** cada Paso completado escribe en una sola
  transacción su estado, las clasificaciones, las filas de `uso_proveedor` y los
  eventos (`procesamiento_iniciado`, `paso_iniciado`, `documento_clasificado`,
  `paso_completado`, `paso_fallido`; actor `operador` para el inicio y
  `sistema` para Pasos/Proveedor). Los eventos llevan `trace_id: null`
  reservado para P6. La cadena se verifica con
  `Auditoria.verificar_integridad(legajo_id)`.
- **ProveedorFalso:** determinista y sin red; responde desde `fixtures`
  (clave = SHA-256 del Documento) con uso simbólico (costo 0, tokens 0, latencia
  0). Se inyecta en tests con `create_app(settings, reloj=..., proveedor=...)`
  (también se puede inyectar el Motor OCR con `ocr=...`); por defecto
  `DOCAGENT_PROVEEDOR=falso` construye un `ProveedorFalso` sin fixtures (un
  documento sin fixture falla con `fixture_ausente`). Con
  `DOCAGENT_PROVEEDOR=opencode-go`, `create_app` construye un
  `ProveedorOpenCodeGo` con los valores de `Settings`; si falta
  `OPENCODE_API_KEY` falla al construir con `ErrorNoDisponible` código
  `proveedor_sin_clave` (503), sin exponer secretos. Ver «Proveedor real
  OpenCode Go». Formato de fixtures y contador:

  ```python
  from docagent.proveedores import ProveedorFalso

  proveedor = ProveedorFalso(
      fixtures={
          "<sha256>": {
              "clasificacion": {
                  "tipo": "dni",  # dni | recibo_sueldo | contrato_alquiler | otro
                  "calidad": "legible",  # legible | rotado | borroso | ilegible
                  "confianza": "alta",  # alta | media | baja
              },
              "extraccion": {  # opcional (ticket 04); si falta -> extraccion_no_disponible
                  "campos": {
                      "<campo_canonico>": {
                          "valor": "<valor crudo>",
                          "evidencia": {
                              "pagina": 1,  # entero >= 1
                              "fragmento": "<texto visible en la página>",
                              "bbox": [x0, y0, x1, y1],  # opcional o null
                          },
                      }
                  }
              },
          }
      },
      modelo_clasificacion="falso",  # opcional
      modelo_extraccion="falso",  # opcional
      fallar_en={"<sha256>"},  # falla una sola vez por documento
      fallar_siempre=set(),  # falla en cada llamada
  )
  proveedor.llamadas  # {"<sha256>": 1}
  ```

- **Detalle (`GET /api/legajos/{id}`):** devuelve `id`, `estado`, `operador`,
  `fecha_recepcion`, `fecha_referencia`, `creado_en`, `actualizado_en`,
  `documentos` (Procedencia con `operador` + `clasificacion` o `null`), `pasos` (`paso`,
  `estado`, `version_paso`, `hash_entradas`, `intento`, `iniciado_en`,
  `terminado_en`, `error` saneado o `null`, `resultado` o `null`),
  `uso_proveedor` (`llamadas`, `tokens_entrada`, `tokens_salida`,
  `costo_estimado_usd` como decimal serializado, `latencia_ms` y `por_paso`) y
  `campos` (lista ordenada por `documento_id` y `campo`; ver «Extracción»).
  `hallazgos` y `excepciones` incluyen `version_reglas`. Antes de procesar,
  `pasos` es `[]`, las clasificaciones son `null` y `campos`
  es `[]`. El modelo `DetalleLegajo` (`src/docagent/api/modelos.py`) es el punto
  de extensión para los campos de los tickets 05–08.

Ejemplo con `curl`:

```bash
curl -s -X POST http://localhost:8000/api/legajos/<id>/procesar
curl -s http://localhost:8000/api/legajos/<id>
```

Límite conocido: con `DOCAGENT_PROVEEDOR=falso` y `DOCAGENT_FIXTURES_FALSO`
vacío (sin fixtures) un Legajo recién cargado termina en `error_procesamiento`
con `fixture_ausente`; la demo sin clave usa los fixtures que genera
`docagent seed` (ticket 13) y los tests inyectan fixtures. La UI de detalle de
revisión está descrita en la sección del ticket 06; el procesamiento se dispara
por API (`POST /api/legajos/{id}/procesar`).

## Extracción, Evidencia y Cruce OCR (ticket 04)

El Paso **Extracción** obtiene los **Campos extraídos** de cada Documento del
paquete documental (`dni`, `recibo_sueldo`, `contrato_alquiler`) con su valor
canónico, **Evidencia** (documento, página, fragmento y bbox opcional) y
**Confianza** derivada del **Cruce OCR** (ADR 0003). Los Documentos `otro` no
se extraen: no generan filas, llamadas ni uso.

### Catálogo de campos v1 y normalización

Catálogo tipado en `docagent.extraccion.campos` (`VERSION_CATALOGO_CAMPOS =
"campos@1"`, modelos Pydantic `frozen` con `extra="forbid"`): 21 campos.

| Documento | Campos (requeridos en **negrita**) | Modelo |
|---|---|---|
| DNI | **`numero_dni`**, **`apellidos`**, **`nombres`**, `fecha_nacimiento?`, **`fecha_vencimiento`**, `domicilio?` | `CamposDni` |
| Recibo de sueldo | **`empleador`**, **`trabajador_nombre`**, **`trabajador_cuil`**, **`fecha_ingreso`**, **`fecha_emision`**, **`ingreso_neto`** | `CamposRecibo` |
| Contrato de alquiler | **`locador_nombre`**, **`locatario_nombre`**, **`inmueble_domicilio`**, **`monto_alquiler`**, **`moneda`**, **`fecha_inicio`**, **`fecha_fin`**, **`fecha_firma`**, **`ingreso_declarado`** | `CamposContrato` |

- Formas canónicas en texto/JSON: fechas ISO `YYYY-MM-DD`, montos con dos
  decimales (`"1250000.00"`), `numero_dni` (8 dígitos) y `trabajador_cuil` (11
  dígitos) solo dígitos, `moneda` tres letras mayúsculas, textos con espacios
  colapsados conservando acentos y mayúsculas.
- `normalizar_valor(campo, bruto) -> str | None` (pura) acepta fechas
  `dd/mm/yyyy`, `d/m/aaaa`, ISO `aaaa-mm-dd`, `dd-mm-aaaa`, `dd.mm.aaaa` y
  largo `20 de agosto de 2028`; montos es_AR `$ 1.234.567,89`, `ARS
  1.234.567,89`, en_US `$ 1,234,567.89` y variantes con o sin símbolo, signo y
  separadores razonables (cuantiza half-up a 2 decimales); DNI/CUIL con o sin
  puntos/guiones/espacios; moneda a mayúsculas; textos con `NFC` y espacios
  colapsados.
- Un valor no normalizable (o vacío) se trata como fuente ausente: si ninguna
  fuente produce el campo, la fila queda ausente (`campo_ausente`) y el motivo
  (`valor_vacio` / `valor_no_normalizable`, sin el valor crudo) queda en
  `resultados.del paso.motivos` (`documento_id`, `campo`, `fuente`, `motivo`).

### Cruce, Evidencia y Confianza (`docagent.extraccion.cruce`)

Funciones puras y determinísticas (`evaluar_campo`, `verificar_evidencia`,
`normalizar_para_cote`, `derivar_confianza`):

- **Evidencia verificable:** la página citada existe en el texto OCR; el
  fragmento normalizado (NFKC, sin acentos, minúsculas, espacios colapsados)
  aparece en el texto OCR de esa página; si hay `bbox = (x0, y0, x1, y1)`, la
  página debe informar `ancho` y `alto` y cumplirse `0 <= x0 < x1 <= ancho` y
  `0 <= y0 < y1 <= alto`. Un bbox sin dimensiones de página no es verificable.
- **`alta`:** Proveedor y OCR coinciden (valores normalizados; en textos se
  comparan sin mayúsculas/acentos) y la Evidencia del Proveedor verifica. El
  valor vigente es el del Proveedor y `origen="proveedor"`.
- **`media`:** una sola fuente produjo el campo y su Evidencia verifica
  (Proveedor sin campo OCR, o solo OCR con su fragmento/página verificados).
  `origen` es `"proveedor"` u `"ocr"` según la fuente.
- **`baja`:** `discrepancia_fuentes` (ambas fuentes difieren; `candidatos =
  {"proveedor": ..., "ocr": ...}` con ambos valores normalizados y valor
  provisional el del Proveedor), `evidencia_no_verificable` (fragmento ausente,
  bbox fuera de página o sin dimensiones, o sin texto OCR) o `campo_ausente`.
- **Campo ausente:** `valor=null`, `confianza=null`, `origen=null`,
  `causa_baja="campo_ausente"`, `candidatos=null`, `evidencia=null`. Se
  persiste una fila por cada campo del catálogo del tipo, incluso ausentes, para
  que R10/R11 (ticket 05) los lean sin ambigüedad.
- Si las fuentes coinciden pero la Evidencia del Proveedor no verifica:
  `baja` / `evidencia_no_verificable`.

### Parsers OCR (`docagent.extraccion.parsers_ocr`)

`parsear_ocr(tipo, TextoPorPagina)` devuelve `{campo: CampoOcr(pagina,
fragmento, valor_normalizado)}` (claves exactas `valor_normalizado`, `pagina`,
`fragmento`). Busca etiquetas visibles de las plantillas del dataset tolerando
etiqueta y valor en la misma línea o en la siguiente, acentos/mayúsculas y un
error de OCR en etiquetas de una palabra:

- DNI: `APELLIDOS`, `NOMBRES`, `FECHA DE NACIMIENTO`, `FECHA DE VENCIMIENTO`,
  `DOMICILIO`, `N° / Nº / Nro. / Número DE DOCUMENTO`.
- Recibo: `EMPLEADOR`, `TRABAJADOR`, `CUIL`, `FECHA DE INGRESO`, `FECHA DE
  EMISIÓN`, `INGRESO NETO`.
- Contrato: `LOCADOR`, `LOCATARIO`, `DOMICILIO DEL INMUEBLE`, `MONTO DEL
  ALQUILER`, `MONEDA`, `FECHA DE INICIO`, `FECHA DE FIN`, `FECHA DE FIRMA`,
  `INGRESO DECLARADO`.

No roba como valor encabezados/pies/cláusulas ni la siguiente etiqueta; un
valor visible no normalizable se omite. Se probó contra el texto real (`pypdf`)
de capa de texto de `dev-001`, `dev-002`, `dev-005` y `dev-006` comparando con
`ground_truth.json` (60 campos) y contra Tesseract real en Docker sobre DNI
(frente y dorso de `dev-001`) y contrato (`dev-002`): 15/15 campos esperados
correctos. En el recibo renderizado multicolumna el OCR real puede mezclar
columnas; el Cruce lo expone como discrepancia/evidencia no verificable en vez
de inventar un valor (límite del layout, no del parser).

### Motores OCR (`docagent.ocr`)

Interfaz `MotorOcr`: `nombre`, `version`, `ocr(DocumentoEntrada) ->
TextoPorPagina(paginas=[PaginaOcr(numero, texto, ancho?, alto?)])`. Errores
tipados `ErrorOcr(codigo, mensaje, transitorio)`; nunca incluyen contenido.

- **`OcrFalso`** (`nombre="falso"`, `version` configurable por defecto
  `"falso@1"`): fixtures por SHA-256 con forma
  `{"<sha256>": {"paginas": [{"numero": 1, "texto": "...", "ancho": 640,
  "alto": 400}]}}` (`ancho`/`alto` opcionales; también acepta `TextoPorPagina`).
  Un hash sin fixture devuelve `paginas=[]`. Contador `llamadas` (dict),
  `llamadas_por_documento(sha)`, `total_llamadas` (cuenta intentos fallidos).
  `fallar_en` (una vez por hash) y `fallar_siempre` lanzan `ErrorOcr` con
  `codigo="fallo_simulado_ocr"`, `transitorio=True`. Perturbación determinista
  sembrada para evals: `semilla: int | None`, `tasa_error: float` en `[0, 1]`
  (con `tasa_error > 0` exige `semilla`); por página vacía el texto con
  probabilidad `tasa_error` usando un RNG sembrado por `(semilla, sha256,
  numero)`.
- **`TesseractOcr`** (`nombre="tesseract"`, `version="tesseract-<idioma>@1"`,
  por defecto `spa`): ejecuta `tesseract <archivo> stdout -l <idioma>` sobre
  PNG/JPG; en PDF rasteriza con `pdftoppm -r 200 -png` y aplica Tesseract por
  página; devuelve texto y dimensiones de la imagen/página en píxeles. No se
  buscan binarios al construir: si falta `tesseract` (o `pdftoppm` en PDF)
  lanza `ErrorOcr(codigo="ocr_no_disponible")`; PDF/imagen ilegible →
  `ocr_documento_invalido`; timeout → `ocr_timeout` (transitorio); código de
  salida distinto de 0 → `ocr_fallo`. Una página sin texto devuelve `texto=""`.
  Límite: no devuelve cajas por palabra (solo texto y dimensiones); una
  Evidencia OCR usa `bbox=null`.
- Selección por `DOCAGENT_OCR` (`tesseract` por defecto | `falso`) y
  `DOCAGENT_OCR_IDIOMA` (`spa` por defecto), o inyectando
  `create_app(..., ocr=...)`. Los tests usan `OcrFalso`; `OcrFalso()` sin
  fixtures sirve cuando solo interesa que el OCR no aporte texto.

### Paso Extracción, caché y uso

- Para cada Documento del paquete (cualquier Calidad, incluidos rotado,
  borroso o ilegible; `otro` se omite) lee los bytes del almacén, consulta la
  caché por Documento y si no hay entrada llama una vez a
  `Proveedor.extraer(documento, tipo)` y a `MotorOcr.ocr(documento)`.
- **Caché por Documento** (persistida en la misma transacción que el uso):
  - `cache_extraccion`: clave `(sha256, tipo, proveedor, modelo,
    version_prompt)` con `propuesta_json` (cruda) y `uso_json` (uso de la
    llamada). Si se reutiliza no se llama al Proveedor ni se registra uso.
  - `cache_ocr`: clave `(sha256, motor, version)` con `paginas_json`. Si se
    reutiliza no se llama al OCR.
  - Cada llamada real al Proveedor en Extracción agrega una fila en
    `uso_proveedor` (`paso="extraccion"`, `documento_id`, proveedor, modelo,
    versión de prompt, tokens, costo y latencia) y se persiste junto con la
    caché **antes de seguir con el siguiente Documento**: un fallo a mitad del
    Paso conserva lo ya pagado y el reintento no repite llamadas de los
    Documentos ya extraídos (ni del Proveedor del Documento cuyo OCR falló).
- El Paso falla (`fallido`, error tipado de `ErrorProveedor`/`ErrorOcr`
  saneado; Legajo `error_procesamiento`) si el Proveedor o el OCR fallan, sin
  persistir Campos parciales de ese intento (las cachés y usos ya confirmados
  quedan). Al completar todos los Documentos, en **una** transacción hace
  UPSERT de `campos_extraidos` por `(documento_id, campo)`, limpia filas
  obsoletas si cambió el catálogo/tipo, marca el Paso `completado` con
  `resultado_json`, registra eventos de Auditoría y actualiza el Legajo.
- `resultado_json` del Paso (sin valores personales ni fragmentos):
  `cantidad_documentos`, `cantidad_documentos_extraidos`, `cantidad_campos`,
  `campos_ausentes`, `por_confianza` (`alta`/`media`/`baja`),
  `por_causa_baja` (`discrepancia_fuentes`/`evidencia_no_verificable`/
  `campo_ausente`), `llamadas_proveedor`, `llamadas_ocr`,
  `cache_hits_extraccion`, `cache_hits_ocr`, `documentos` (por documento:
  `documento_id`, `tipo`, `extraido`, `cantidad_campos`, `llamada_proveedor`,
  `cache_extraccion`, `llamada_ocr`, `cache_ocr`, `campos_ignorados`) y
  `motivos`.
- **Auditoría** (misma transacción, actor `sistema`, `trace_id: null`):
  `documento_extraido` por Documento del paquete (ids, hashes, tipo,
  proveedor/modelo/versión de prompt, motor/versión OCR, conteos y flags de
  llamada/caché) y `paso_completado` de `extraccion` con el resumen de conteos.
  Nunca lleva valores de campos, fragmentos, nombres originales ni contenido.
- **Idempotencia:** la clave del Paso suma al hash de entradas la versión del
  catálogo (`campos@1`), el Proveedor/modelo/versión de prompt de Extracción y
  Motor OCR/versión. Un segundo `procesar` no repite Clasificación ni
  Extracción ni llamadas; el mismo Documento (mismo SHA-256) en otro Legajo
  reutiliza la caché de Clasificación, `cache_extraccion` y `cache_ocr` sin
  nueva llamada ni costo (el Paso informa `cache_hits_clasificacion`,
  `cache_hits_extraccion` y `cache_hits_ocr`).
- Con Verificación implementada (ticket 05), el Legajo termina en
  `listo_para_aprobacion` o `requiere_revision` según las Excepciones abiertas;
  el detalle de la Verificación se describe en la sección siguiente.

### Verificación determinística, reglas `reglas@1` y Excepciones (ticket 05)

El Paso **Verificación** es determinístico y versionado: corre el Verificador
puro `docagent.verificacion.verificador.verificar(hechos, config_reglas,
fecha_referencia, waivers) -> list[Hallazgo]` (sin base, sin red ni reloj
propio) sobre Documentos, Clasificaciones, Campos extraídos, la Fecha de
referencia y los waivers activos.

- **Configuración `reglas@1`** (`ConfigReglas`, `docagent.verificacion.config`):
  `version="reglas@1"`, `factor_ingreso_minimo=3`,
  `max_antiguedad_recibo_dias=60`, `tolerancia_ingreso_declarado=0.05`.
  Inyectable en `create_app(..., config_reglas=...)` y en `Procesador` (por
  defecto se deriva de `Settings`: `DOCAGENT_FACTOR_INGRESO_MINIMO`,
  `DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS`,
  `DOCAGENT_TOLERANCIA_INGRESO_DECLARADO`). La versión y los parámetros
  canónicos quedan en `resultado_json` del Paso, en la Auditoría y en el hash
  de entradas del Paso; cambiar un parámetro no cambia código y dispara una
  nueva pasada.
- **Resultado por regla:** 14 Hallazgos por pasada (`R01`–`R11`, `C01`–`C03`)
  con `regla_id`, `version_reglas`, `resultado`
  (`conforme` | `discrepancia` | `no_verificable`), `explicacion` en español,
  `referencias` canónicas (`{documento_id?, campo?}` o `{tipo_documento}`),
  `valores_comparados` (JSON), `waiver_aplicado` y `origen`
  (`verificacion` | `clasificacion`). Faltar un documento o campo requerido
  devuelve `no_verificable` (nunca una excepción no controlada) y también abre
  Excepción; con varias causas por regla se devuelve un solo Hallazgo con
  todas las referencias.

| Regla | Condición conforme |
|---|---|
| `R01_paquete_completo` | Al menos un Documento legible de `dni`, `recibo_sueldo` y `contrato_alquiler` (Duplicados ya colapsados). |
| `R02_cuil_valido` | `trabajador_cuil` con 11 dígitos y dígito verificador módulo 11 válido (mismo algoritmo que el generador del dataset). |
| `R03_cuil_dni_coherente` | Los 8 dígitos centrales del CUIL coinciden con `numero_dni`. |
| `R04_nombre_coherente` | `trabajador_nombre` = `apellidos` + `nombres` = `locatario_nombre` normalizados (mayúsculas, sin acentos, espacios colapsados y conjunto de tokens). |
| `R05_ingreso_declarado_vs_recibo` | \|`ingreso_declarado` − `ingreso_neto`\| / `ingreso_neto` ≤ tolerancia (5 % por defecto); `ingreso_neto` ≤ 0 → `no_verificable`. |
| `R06_ingreso_minimo` | `ingreso_neto` ≥ factor × `monto_alquiler` (factor 3 por defecto); `moneda` ≠ `ARS` → `no_verificable`. |
| `R07_fechas_contrato` | `fecha_inicio` < `fecha_fin`; `fecha_firma` ≤ `fecha_inicio`; `fecha_fin` > Fecha de referencia. |
| `R08_dni_vigente` | `fecha_vencimiento` ≥ Fecha de referencia. |
| `R09_recibo_vigente` | `fecha_emision` ≤ Fecha de referencia; antigüedad ≤ 60 días; `fecha_ingreso` ≤ `fecha_emision`. |
| `R10_confianza_minima` | Todo campo requerido con valor presente tiene Confianza alta o media (baja/desconocida → discrepancia con causa y candidatos). |
| `R11_campo_requerido_faltante` | Todo campo requerido del catálogo de cada tipo de documento existente fue extraído (en DNI frente/dorso se agrupa por tipo). |
| `C01_clasificacion_dudosa` | Ningún Documento tiene confianza de Clasificación baja. |
| `C02_calidad_no_legible` | Todos los Documentos tienen Calidad `legible`. |
| `C03_documento_fuera_de_paquete` | No hay Documentos de tipo `otro` (un waiver lo puede suprimir). |

- **Waivers:** `R02`–`R09` y `C01`–`C03` admiten aceptación justificada; un
  waiver activo que coincide por `(regla_id, clave_referencias)` convierte un
  resultado no conforme en `conforme` con `waiver_aplicado=true` y no abre
  Excepción. `R01`, `R10` y `R11` no admiten waiver (se ignoran aunque exista
  uno). Funciones puras reutilizadas por la revisión humana (ticket 06):
  `canonicalizar_referencias`, `serializar_referencias`, `clave_referencias`,
  `normalizar_referencias` y `referencias_desde_json` (`docagent.verificacion`).
- **Persistencia (migración `0005_verificacion_excepciones_waivers.sql`):**
  `hallazgos` guarda todos los Hallazgos por `(legajo_id, intento, regla_id)`;
  `excepciones` abre una Excepción por Hallazgo no conforme no cubierto por
  waiver (`estado`: `abierta` | `resuelta` | `superada`, `UNIQUE(hallazgo_id)`);
  `waivers` guarda `referencias_json`, `clave_referencias`, motivo y Operador
  (`UNIQUE(legajo_id, regla_id, clave_referencias)`).
- **Funciones de repositorio de Verificación usadas por el pipeline y la
  revisión humana (ticket 06)** (`docagent.verificacion.repositorio`): `persistir_pasada` / `registrar_pasada`
  (supera las Excepciones `abierta` de intentos anteriores, conserva las
  `resuelta` y el historial, abre las nuevas), `obtener_excepciones_abiertas`,
  `obtener_excepciones`, `obtener_hallazgos_ultimo_intento`, `obtener_hallazgos`,
  `crear_waiver` / `guardar_waiver` y `obtener_waivers_activos` /
  `obtener_waivers`. `Procesador.reverificar(legajo_id)` acepta un Legajo en
  `requiere_revision` o `listo_para_aprobacion`, re-ejecuta los Pasos cuya clave
  cambió (nueva pasada `intento+1`) y deja el Estado final; si nada cambió, no
  modifica nada.
- **Idempotencia y estado final:** el hash de entradas de Verificación incluye
  Documentos, Clasificaciones, Campos extraídos (valor y Confianza), Fecha de
  referencia, versión y parámetros de reglas y waivers activos. Un segundo
  `procesar` sobre un Legajo ya verificado responde `409 transicion_invalida`
  sin efectos; cambiar reglas, waivers o campos cambia la clave y dispara un
  nuevo intento. `resultado_json` del Paso incluye `version_reglas`,
  `parametros_reglas`, `cantidad_hallazgos`, `por_resultado`, `por_regla`,
  `excepciones_abiertas` y `waivers_aplicados`. La Auditoría registra
  `paso_completado` (con conteos y versión/parámetros de reglas),
  `excepcion_abierta` por Excepción nueva (ids, regla, intento y referencias) y
  `waiver_aplicado` si corresponde, sin valores de campos personales.
- **Detalle (`GET /api/legajos/{id}`):** `DetalleLegajo` suma `hallazgos` (del
  último intento: `id`, `regla_id`, `version_reglas`, `resultado`,
  `explicacion`, `referencias`, `valores_comparados`, `waiver_aplicado`) y
  `excepciones` (`id`, `regla_id`, `version_reglas`, `estado`, `intento`,
  `explicacion`, `referencias`, `valores_comparados`, ordenadas por intento e
  id). La UI de detalle muestra `version_reglas` de Hallazgos y Excepciones y
  `operador` en la tabla de Documentos.
- **Fallo del Paso:** deja el Paso `fallido`, el Legajo en
  `error_procesamiento`, evento `paso_fallido` y sin Hallazgos ni Excepciones de
  ese intento; al reintentar se retoma desde Verificación sin repetir
  Clasificación ni Extracción.

### Detalle de Campos extraídos (`GET /api/legajos/{id}`)

`DetalleLegajo` suma `campos`, ordenado por `documento_id` y `campo`:

```json
{
  "documento_id": 1,
  "campo": "fecha_emision",
  "valor": "2026-07-10",
  "confianza": "baja",
  "origen": "proveedor",
  "causa_baja": "discrepancia_fuentes",
  "candidatos": {"proveedor": "2026-07-10", "ocr": "2026-07-11"},
  "evidencia": {"pagina": 1, "fragmento": "10/07/2026", "bbox": null}
}
```

`origen` ∈ `proveedor | ocr | correccion_humana` (reservado para HITL),
`confianza` ∈ `alta | media | baja` (o `null` si ausente), `causa_baja` ∈
`discrepancia_fuentes | evidencia_no_verificable | campo_ausente` (o `null`),
`evidencia.bbox` es `[x0, y0, x1, y1]` o `null`; un campo ausente lleva
`valor/confianza/origen/candidatos/evidencia = null` y
`causa_baja="campo_ausente"`.

### Contrato de fixtures de Extracción y OCR (para tickets 10 y 11)

- `PropuestaExtraccion(campos: dict[str, CampoPropuesto])`;
  `CampoPropuesto(valor: str, evidencia: EvidenciaPropuesta)`;
  `EvidenciaPropuesta(pagina: int >= 1, fragmento: str, bbox:
  tuple[float, float, float, float] | None = None)`. Todos `frozen`,
  `extra="forbid"`; el Proveedor devuelve valores **crudos** por nombre
  canónico y el pipeline normaliza y cruza.
- `FixtureDocumento` de `ProveedorFalso`: `{clasificacion: {tipo, calidad,
  confianza}, extraccion?: {campos: {<campo>: {valor, evidencia: {pagina,
  fragmento, bbox?}}}}}`. Sin `extraccion` → `ErrorExtraccionNoDisponible`
  (`extraccion_no_disponible`).
- `OcrFalso`: `{<sha256>: {paginas: [{numero, texto, ancho?, alto?}]}}`.

### Docker e integración real de Tesseract

La imagen incluye `tesseract-ocr`, `tesseract-ocr-spa` y `poppler-utils`.
El test marcado `integracion` ejecuta `TesseractOcr` y los parsers dentro de
la imagen `docagent:local` sobre documentos sintéticos del dataset versionado
(DNI frente/dorso de `dev-001` y contrato de `dev-002`); el comando es:

```powershell
docker build -t docagent:local .
.venv\Scripts\python -m pytest -m integracion tests\test_ocr_tesseract_integracion.py
```

En Linux/WSL: `.venv/bin/python -m pytest -m integracion
tests/test_ocr_tesseract_integracion.py`. Si Docker o la imagen no están
disponibles, el test se saltea; el resto de la suite usa `OcrFalso`.

## Revisión humana: Bandeja de excepciones, resolución y Rechazo (ticket 06)

El **Operador** activo (`DOCAGENT_OPERADOR`, por defecto `operador-demo`) revisa
los Legajos en `/`, abre `/legajos/{id}` y resuelve cada Excepción abierta o
rechaza el Legajo, siempre con motivo no vacío. Ninguna acción de este ticket
lleva el Legajo a `aprobado`: lo deja en `listo_para_aprobacion`,
`requiere_revision` o `rechazado`. La aprobación con Snapshot se documenta en la
sección del ticket 07.

### Persistencia (`0006_resoluciones_humanas.sql`)

```sql
resoluciones_humanas (
  id INTEGER PK AUTOINCREMENT,
  legajo_id TEXT NOT NULL FK legajos,
  excepcion_id INTEGER NULL FK excepciones,
  accion TEXT NOT NULL CHECK (accion IN ('asignar_valor','aceptar_justificada','rechazo')),
  regla_id TEXT NULL,
  documento_id INTEGER NULL FK documentos,
  campo TEXT NULL,
  valor_anterior TEXT NULL,
  valor_nuevo TEXT NULL,
  motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
  operador TEXT NOT NULL CHECK (length(trim(operador)) > 0),
  creado_en TEXT NOT NULL
)
```

Cada resolución humana (resolver una Excepción o rechazar el Legajo) inserta su
fila con el Operador activo, la fecha/hora del reloj inyectado, el motivo
recortado y los valores anterior/nuevo cuando corresponden (`asignar_valor`), y
registra en la **misma transacción** el evento de Auditoría:
`excepcion_resuelta` (actor Operador; payload solo con `resolucion_id`,
`excepcion_id`, `regla_id`, `accion`, `documento_id`, `campo`, `waiver_id` y
`trace_id`) o `legajo_rechazado` (`resolucion_id`, `accion`, `trace_id`). Ni el
payload de Auditoría ni los logs llevan motivo, valores anteriores/nuevos ni
valores de campos personales (ADR 0005).

### Servicio (`docagent.revision`)

- `Revisor` (`docagent.revision.Revisor`, construido para la app con
  `docagent.api.dependencias.crear_revisor(servicios)`; el ticket 07 puede
  extenderlo con la aprobación):
  - `resolver_excepcion(legajo_id, excepcion_id, accion, motivo, valor=None,
    documento_id=None, campo=None) -> ResolucionHumana`
  - `rechazar_legajo(legajo_id, motivo) -> ResolucionHumana`
- `obtener_resoluciones(db, legajo_id) -> list[ResolucionHumana]` y
  `guardar_resolucion(con, ...)` en `docagent.revision.repositorio`;
  `ResolucionHumana`, `AccionResolucion` (`asignar_valor`,
  `aceptar_justificada`, `rechazo`) y `REGLAS_ASIGNAR_VALOR`.
- Matriz estricta de acciones (cualquier otra combinación responde `422
  accion_no_admitida` sin efectos):

  | Regla | `asignar_valor` | `aceptar_justificada` (waiver) | Rechazar Legajo |
  |---|---|---|---|
  | `R01_paquete_completo` | no | no | sí |
  | `R10_confianza_minima`, `R11_campo_requerido_faltante` | sí | no | sí |
  | `R02`–`R09`, `C01`–`C03` | no | sí | sí |

- **`asignar_valor` (solo `R10`/`R11`):** la Excepción referencia uno o más
  pares `{documento_id, campo}`; con una sola referencia se usa esa, con varias
  el request debe indicar `documento_id` + `campo` (`422 referencia_requerida` /
  `referencia_invalida` si faltan o no pertenecen a las referencias). Se valida
  que el Documento pertenezca al Legajo y que el campo sea **requerido** del
  catálogo de su tipo (los opcionales no generan R10/R11); se normaliza con
  `normalizar_valor(campo, valor)` (`422 valor_obligatorio`/`valor_invalido`).
  Actualiza `campos_extraidos`: `valor` canónico, `confianza='alta'`,
  `origen='correccion_humana'`, `causa_baja=NULL`, `candidatos=NULL`, conserva
  la Evidencia existente y `actualizado_en` del reloj; si el campo faltaba, crea
  la fila con Evidencia nula. Guarda `valor_anterior`/`valor_nuevo`, marca la
  Excepción `resuelta` y re-verifica. Una referencia `{campo}` de `R11` (varios
  Documentos del mismo tipo) exige `documento_id` en el request y se valida
  contra el catálogo del tipo de ese Documento.
- **`aceptar_justificada` (solo `R02`–`R09`, `C01`–`C03`):** crea el waiver con
  `guardar_waiver` para `(regla_id, referencias canónicas de la Excepción)` en
  la misma transacción, con motivo y Operador; marca la Excepción `resuelta` y
  re-verifica. Las pasadas siguientes respetan el waiver por
  `(regla_id, clave_referencias)` y no reabren esa Excepción.
- **Re-verificación:** la resolución se confirma primero en su transacción y
  luego se invoca `Procesador.reverificar(legajo_id)`, que re-ejecuta
  Verificación con la clave de entradas cambiada (campos y/o waiver) en un nuevo
  intento (`intento+1`): las Excepciones abiertas anteriores se superan, la
  resuelta queda como historial y se abren Excepciones nuevas para lo que siga
  no conforme (incluido un valor corregido que rompe otra regla). Si la
  re-verificación falla, queda el Paso `verificacion` fallido y el Legajo en
  `error_procesamiento`, con la resolución ya persistida; `POST .../procesar`
  reintenta desde ese Paso. Si no quedan Excepciones abiertas el Legajo pasa a
  `listo_para_aprobacion`; si quedan, sigue en `requiere_revision`.
- **Modo durable (fail-closed):** si un cambio de Proveedor/modelo/versión de
  prompt (o de OCR) invalidó Clasificación o Extracción, re-verificar exigiría
  llamadas pagas; en `DOCAGENT_EJECUCION=durable`, `Revisor.resolver_excepcion`
  rechaza antes de escribir con `409 reverificacion_requiere_ledger` sin llamar
  al Proveedor ni modificar Excepción, Excepción-resolución, ledger o Auditoría.
  La re-verificación que solo re-ejecuta Verificación (campos, waiver o config de
  reglas) sigue siendo inline y sin costo y, en durable, corre dentro de la
  misma transacción que mantiene el lock de fila del Legajo (`bloquear_legajo`)
  desde antes de persistir la resolución hasta la sincronización de estado: un
  `POST /procesar` concurrente espera ese lock y luego ve el estado final
  (`requiere_revision`/`listo_para_aprobacion`), responde `409
  transicion_invalida` y no crea tarea durable. En `en_proceso` se conserva la
  re-verificación inline de P3 posterior al commit de la resolución, con el
  Proveedor configurado (también si cambió el modelo: la corrida paga ocurre
  dentro del mismo request, como en P3).
- **R10/R11 con varias referencias:** al asignar un campo la Excepción vieja
  queda `resuelta` y la nueva pasada abre una Excepción nueva por los campos
  restantes; al asignar el último, el Legajo queda `listo_para_aprobacion`.
- **Rechazo:** permitido en `requiere_revision` y `listo_para_aprobacion`;
  inserta `ResolucionHumana` con acción `rechazo` (sin regla/documento/campo ni
  valores), pasa el Legajo a `rechazado` (terminal) y audita
  `legajo_rechazado`. En `rechazado`, `procesar`, resolver y rechazar responden
  `409 transicion_invalida`; el detalle sigue consultable (sin acciones en UI).
- **Errores estables:** `404 legajo_no_encontrado`/`excepcion_no_encontrada`
  (incluida una Excepción de otro Legajo); `409 transicion_invalida` (Legajo
  fuera de `requiere_revision` al resolver o fuera de revisión/listo al
  rechazar) y `409 excepcion_no_abierta`; `422 accion_invalida`,
  `accion_no_admitida`, `motivo_obligatorio`, `valor_obligatorio`,
  `valor_invalido`, `referencia_requerida`, `referencia_invalida`,
  `campo_no_requerido`; `409 waiver_duplicado` si el waiver ya existía. Toda
  validación corre antes de escribir y cualquier fallo revierte la transacción
  completa (sin efectos parciales).
- **Logs:** `docagent.revision` registra `excepcion_resuelta` con ids, regla,
  acción, documento/campo y estado final; `legajo_rechazado` con ids, acción y
  estado. No incluye motivo ni valores; los errores de la API registran solo
  código, estado HTTP y ruta, y no repiten valores recibidos.

### API HTTP

- `GET /api/legajos?estado=` → `200` lista de `ResumenLegajo` (`id`, `estado`,
  `fecha_recepcion`, `fecha_referencia`, `cantidad_documentos`,
  `excepciones_abiertas`). Orden estable: prioridad
  `requiere_revision` → `listo_para_aprobacion` → resto de estados de la máquina,
  luego `fecha_recepcion` descendente e `id` ascendente. `estado` inválido →
  `422 solicitud_invalida`.
- `POST /api/legajos/{legajo_id}/excepciones/{excepcion_id}/resolver` con JSON
  `{accion: "asignar_valor" | "aceptar_justificada", motivo: str, valor?: str,
  documento_id?: int, campo?: str}` → `200` con `DetalleLegajo` actualizado;
  `404/409/422` con el envelope de errores existente. Campos extra prohibidos
  (`422 solicitud_invalida`).
- `POST /api/legajos/{legajo_id}/rechazar` con `{motivo: str}` → `200` con
  `DetalleLegajo` en `rechazado`.
- Ejemplo:

  ```powershell
  curl.exe -s "http://localhost:8000/api/legajos?estado=requiere_revision"
  curl.exe -s -X POST "http://localhost:8000/api/legajos/<id>/excepciones/<exc>/resolver" `
    -H "Content-Type: application/json" `
    -d '{"accion":"asignar_valor","motivo":"Prevalece OCR","valor":"2026-07-10"}'
  curl.exe -s -X POST "http://localhost:8000/api/legajos/<id>/rechazar" `
    -H "Content-Type: application/json" -d '{"motivo":"Documentación inviable"}'
  ```

### UI Jinja2 (sin build)

- **`GET /`:** mantiene el formulario de carga y el aviso de solo datos
  sintéticos; suma la **Bandeja de excepciones** con legajos, Estado, fecha de
  recepción, fecha de referencia, cantidad de Documentos y Excepciones abiertas,
  filtro `GET /?estado=<estado>` (inválido → `422` HTML), orden con
  `requiere_revision` primero y enlace a `/legajos/{id}`. Tras cargar, la
  página de resultado enlaza al detalle.
- **`GET /legajos/{id}`:** cabecera con id, Estado del legajo, Operador activo,
  fecha de recepción y Fecha de referencia, más el aviso de datos sintéticos;
  Documentos con tipo, Calidad y confianza de clasificación; Campos extraídos
  con valor, badge de Confianza, origen/causa, Evidencia (documento, página,
  fragmento y bbox si existe) y candidatos en conflicto; Hallazgos y
  Excepciones con explicación, regla, estado, referencias y valores comparados.
  Para cada Excepción abierta en `requiere_revision`: formularios
  `asignar_valor` por cada referencia `documento_id`+`campo` de `R10`/`R11`
  (referencia en inputs ocultos, candidatos como radios + campo de texto para
  corregir + motivo obligatorio) y formulario `aceptar_justificada` (motivo
  obligatorio) solo si la regla admite waiver; para `R01` se indica que solo se
  puede rechazar el Legajo. Formulario de rechazo del Legajo con motivo en
  `requiere_revision`/`listo_para_aprobacion`; acciones ocultas en estados no
  revisables (en `rechazado` se muestra que el rechazo es terminal).
- **`POST /ui/legajos/{id}/excepciones/{excepcion_id}/resolver`:** formulario
  URL-encoded (`accion`, `motivo`, `valor`, `valor_candidato`, `documento_id`,
  `campo`); si el texto `valor` viene cargado tiene prioridad sobre el candidato
  elegido. Usa el mismo `Revisor` que la API: en éxito redirige `303` a
  `/legajos/{id}`; en error de dominio re-renderiza el detalle con el mensaje
  legible y el status `422`/`409`/`404` (legajo inexistente → página de error
  HTML `404`). No re-muestra valores ni motivos inválidos.
- **`POST /ui/legajos/{id}/rechazar`:** formulario con `motivo`; mismo patrón
  `303`/re-render con error.

## Aprobación humana y Snapshot aprobado (ticket 07)

El **Operador** activo (`DOCAGENT_OPERADOR`) aprueba un Legajo en
`listo_para_aprobacion` desde `POST /api/legajos/{id}/aprobar` o desde el botón
«Aprobar Legajo» de `/legajos/{id}`. La aprobación crea el **Snapshot aprobado**
inmutable versión 1, pasa el Legajo a `aprobado` y lo audita en la misma
transacción. Ningún otro camino de código lleva un Legajo a `aprobado` ni crea
Snapshots (ADR 0002). Un Legajo en `requiere_revision`, `ingresado`,
`en_procesamiento`, `error_procesamiento`, `rechazado`, `aprobado` o
`contrato_generado` responde `409` sin efectos.

### Persistencia (`0007_snapshots_aprobados.sql`)

```sql
snapshots_aprobados (
  id INTEGER PK AUTOINCREMENT,
  legajo_id TEXT NOT NULL FK legajos ON DELETE RESTRICT,
  version INTEGER NOT NULL CHECK (version >= 1),
  hash_contenido TEXT NOT NULL CHECK (length(hash_contenido) = 64),
  contenido_json TEXT NOT NULL,
  aprobado_por TEXT NOT NULL CHECK (length(trim(aprobado_por)) > 0),
  aprobado_en TEXT NOT NULL,
  creado_en TEXT NOT NULL,
  UNIQUE (legajo_id, version)
)
CREATE INDEX idx_snapshots_aprobados_legajo ON snapshots_aprobados (legajo_id, version)
```

- `aprobado_en` y `creado_en` guardan el mismo instante UTC del reloj inyectado.
- Triggers SQLite `snapshots_aprobados_sin_update` y
  `snapshots_aprobados_sin_delete` rechazan `UPDATE` y `DELETE` con
  `RAISE(ABORT, ...)` (error de integridad). No existe operación de dominio que
  modifique o borre un Snapshot.
- Límite conocido (ADR 0008): como en la Auditoría, alguien con control total
  del archivo SQLite podría quitar los triggers; la base los impide en
  operación normal.

### Contenido y hash del Snapshot

Modelos Pydantic `frozen`, `extra="forbid"` en `docagent.revision.modelos`:

- `ContenidoSnapshot`: `version` (`1`), `fecha_referencia` (`date`),
  `documentos: list[DocumentoSnapshot]`, `campos_corregidos:
  list[CampoCorregido]`.
- `DocumentoSnapshot`: `documento_id`, `tipo`, `campos: dict[str, str]`.
- `CampoCorregido`: `documento_id`, `campo`.
- `SnapshotAprobado`: `id`, `legajo_id`, `version`, `hash_contenido`,
  `contenido: ContenidoSnapshot`, `aprobado_por`, `aprobado_en`, `creado_en`.

Forma del `contenido_json` canónico (sin `legajo_id`, para que el hash dependa
solo de los datos aprobados y de la Fecha de referencia):

```json
{
  "version": 1,
  "fecha_referencia": "2026-07-18",
  "documentos": [
    {
      "documento_id": 1,
      "tipo": "contrato_alquiler",
      "campos": {"fecha_inicio": "2026-07-22", "monto_alquiler": "640000.00"}
    }
  ],
  "campos_corregidos": [{"documento_id": 4, "campo": "fecha_emision"}]
}
```

Decisiones documentadas:

- Se incluyen solo Documentos del paquete (`dni`, `recibo_sueldo`,
  `contrato_alquiler`) ordenados por `documento_id`; los Documentos `otro` se
  excluyen (no aportan datos al contrato).
- `campos` contiene solo los campos con valor canónico no nulo de ese Documento
  (extraídos o corregidos por humanos), con nombres ordenados; el valor es el
  vigente en `campos_extraidos` al aprobar.
- `campos_corregidos` siempre está presente (lista vacía si no hubo
  correcciones) y enumera los campos incluidos cuyo `origen` es
  `correccion_humana`, ordenados por `(documento_id, campo)`.
- `version` es `1` en esta versión del contrato de datos.
- `hash_contenido` = SHA-256 hexadecimal de
  `serializar_canonico(contenido.model_dump(mode="json"))` (UTF-8, claves
  ordenadas, sin espacios, `ensure_ascii=False`). `serializar_contenido` y
  `calcular_hash_contenido` en `docagent.revision.snapshot` son puras y
  determinísticas; `construir_contenido_snapshot` arma el contenido desde
  Documentos, Clasificaciones y Campos extraídos sin I/O y valida los campos
  agregados por tipo de documento contra el catálogo tipado (`modelo_de_tipo`:
  `CamposDni`, `CamposRecibo`, `CamposContrato`). Un valor canónico inválido o
  un campo desconocido/en conflicto falla ruidosamente con
  `ErrorValidacionDominio` código `snapshot_invalido` (ADR 0004) en lugar de
  aprobar datos corruptos.

### Servicio (`docagent.revision`)

- `Revisor.aprobar_legajo(legajo_id) -> SnapshotAprobado` (mismo `Revisor` que
  resolución/rechazo, construido con `crear_revisor(servicios)`). Compuertas en
  una sola transacción, antes de escribir:
  - Legajo inexistente → `404 legajo_no_encontrado`.
  - Estado distinto de `listo_para_aprobacion` (incluye una segunda aprobación
    en `aprobado`) → `409 transicion_invalida`.
  - Alguna Excepción `abierta` → `409 excepciones_abiertas`.
  - Snapshot previo para el Legajo → `409 snapshot_ya_existente`.
  - Alguno de los Pasos `recepcion`, `clasificacion`, `extraccion` o
    `verificacion` no `completado` o con versión/hash de entradas distinto del
    vigente (`Procesador.pasos_vigentes(legajo_id)`) → `409 pasos_no_vigentes`.
- Si pasa las compuertas, en la **misma transacción**: inserta el Snapshot
  versión 1, pasa el Legajo a `aprobado` actualizando `actualizado_en`, y
  registra el evento de Auditoría `legajo_aprobado` con actor Operador y
  payload exacto `{version, hash_contenido, estado}` (sin valores de campos).
  El log `legajo_aprobado` (`docagent.revision`) solo lleva `legajo_id`,
  `snapshot_id`, `version`, `hash_contenido` y `estado_legajo` (ADR 0005).
- Lectura para la Generación (ticket 08):
  `obtener_snapshot_aprobado(db, legajo_id, version=None) -> SnapshotAprobado |
  None` en `docagent.revision` / `docagent.revision.repositorio`. Devuelve el
  contenido ya tipado (`SnapshotAprobado.contenido`); la Generación debe usar
  exclusivamente esa fuente y no volver a leer `campos_extraidos`.
- API/UI exponen el Snapshot como `SnapshotAprobadoDetalle`: `id`, `version`,
  `hash_contenido`, `aprobado_por`, `aprobado_en` y `contenido`.

### API HTTP y UI Jinja2

- `POST /api/legajos/{legajo_id}/aprobar` (sin cuerpo o `{}`) → `200` con el
  `DetalleLegajo` actualizado: `estado: "aprobado"` y `snapshot` con el
  Snapshot creado; `GET /api/legajos/{id}` incluye `snapshot` (`null` si el
  Legajo aún no fue aprobado). Errores con el envelope existente.
- `GET /legajos/{id}`: en `listo_para_aprobacion` muestra el formulario
  «Aprobar Legajo» con confirmación (`onsubmit="return confirm(...)"`) hacia
  `POST /ui/legajos/{id}/aprobar`; el formulario de rechazo del Legajo sigue
  disponible. El POST usa el mismo `Revisor`, redirige `303` a `/legajos/{id}` y
  ante error de dominio re-renderiza el detalle en HTML con `409`/`404`.
- En `aprobado` (o posterior) el detalle muestra el resumen del **Snapshot
  aprobado** (versión, hash SHA-256, Operador que aprobó y fecha/hora UTC) y su
  contenido en un desplegable, oculta las acciones de revisión, aprobación y
  rechazo, y mantiene el aviso de solo datos sintéticos y el Operador activo.
- Ejemplo:

  ```powershell
  curl.exe -s -X POST "http://localhost:8000/api/legajos/<id>/aprobar"
  ```

## Generación del Contrato generado (ticket 08)

En estado `aprobado`, el **Operador** activo (`DOCAGENT_OPERADOR`) genera el
contrato de locación `contrato_locacion@1` desde `POST /api/legajos/{id}/contrato`
o desde el botón «Generar contrato» de `/legajos/{id}`. El Legajo pasa a
`contrato_generado`; la generación es idempotente y toma todos sus datos
exclusivamente del **Snapshot aprobado** (`obtener_snapshot_aprobado`), nunca de
`campos_extraidos` (ADR 0010). En cualquier otro estado distinto de `aprobado` y
`contrato_generado` responde `409 transicion_invalida` sin crear archivos ni
registros.

### Persistencia (`0008_contratos_generados.sql`)

```sql
contratos_generados (
  id INTEGER PK AUTOINCREMENT,
  legajo_id TEXT NOT NULL FK legajos ON DELETE RESTRICT,
  version INTEGER NOT NULL CHECK (version >= 1),
  plantilla TEXT NOT NULL CHECK (no vacía),
  snapshot_version INTEGER NOT NULL CHECK (snapshot_version >= 1),
  snapshot_hash TEXT NOT NULL CHECK (length = 64),
  docx_sha256 TEXT NOT NULL CHECK (length = 64),
  pdf_sha256 TEXT NOT NULL CHECK (length = 64),
  generado_por TEXT NOT NULL CHECK (no vacío),
  generado_en TEXT NOT NULL,
  creado_en TEXT NOT NULL,
  UNIQUE (legajo_id, version)
)
CREATE INDEX idx_contratos_generados_legajo ON contratos_generados (legajo_id, version)
```

- Triggers SQLite `contratos_generados_sin_update` y
  `contratos_generados_sin_delete` rechazan `UPDATE` y `DELETE` con
  `RAISE(ABORT, ...)` (error de integridad): el registro es inmutable. No se
  editó `0003`: su tabla `pasos` ya admitía el Paso `generacion`.
- Los archivos viven bajo `DOCAGENT_DATA_DIR`:
  `contratos/<legajo_id>/v<version>/contrato.docx` y `contrato.pdf`,
  direccionados por legajo y versión. La versión 1 es la inicial; el modelo
  `UNIQUE (legajo_id, version)` queda listo para versiones futuras.
- Límite conocido (P3-D5): los archivos se escriben con temporales en el
  directorio destino + `os.replace` antes de confirmar la transacción; si la
  transacción falla se borran los archivos recién escritos (compensación), pero
  un crash del proceso entre el `os.replace` y el commit puede dejar archivos
  huérfanos sin fila. La ventana se endurece en P6.

### Plantilla `contrato_locacion@1` y formato visible

`docagent.contrato.plantilla` define cláusulas fijas sintéticas en español
(partes, objeto, plazo, precio, firma y anexo de solvencia) con la leyenda
visible «DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL» y los marcadores
`{{locador_nombre}}`, `{{locatario_nombre}}`, `{{numero_dni}}`,
`{{inmueble_domicilio}}`, `{{monto_alquiler}}`, `{{moneda}}`,
`{{fecha_inicio}}`, `{{fecha_fin}}`, `{{fecha_firma}}`, `{{ingreso_neto}}`,
`{{empleador}}`, `{{ingreso_declarado}}` y `{{fecha_emision}}`.

- **Formato visible determinista desde los valores canónicos:**
  fechas ISO `YYYY-MM-DD` → `dd/mm/yyyy` (p. ej. `2026-07-22` → `22/07/2026`);
  montos decimales → `$ 1.234.567,89` con punto de miles y coma decimal
  (`640000.00` → `$ 640.000,00`); `moneda` tal cual (`ARS`); `numero_dni` con
  ocho dígitos; textos canónicos del Snapshot. `fecha_emision` es la fecha UTC
  del reloj inyectado al generar.
- **Mapeo por tipo de documento del Snapshot:** `dni` → `numero_dni`;
  `recibo_sueldo` → `empleador`, `ingreso_neto`; `contrato_alquiler` → el
  resto. Si hay varios Documentos del mismo tipo con el mismo campo, los valores
  coincidentes se unifican y los conflictivos fallan con
  `422 valor_en_conflicto`; un campo requerido ausente falla con
  `422 dato_requerido_faltante` (con `detalles: [{"campo": ...}]`, sin valores).
  La sustitución reemplaza todos los marcadores y rechaza delimitadores
  residuales (`{{`, `}}`, `<<`, `>>`) con `marcador_residual`.
- **DOCX determinista:** `python-docx` en memoria con propiedades fijas
  (autor `DocAgent (demo sintética)`, título, fechas fijas) y ZIP reescrito con
  fecha fija `1980-01-01`, de modo que el mismo contexto y reloj producen los
  mismos bytes y hashes.
- **Conversores PDF:** `ConvertidorPdf` es un Protocol con
  `convertir(docx: bytes) -> bytes`. `LibreOfficeConvertidor` ejecuta
  `soffice --headless --norestore --nologo --nodefault --convert-to pdf` sobre
  un directorio temporal con perfil propio (timeout configurable por defecto 60
  s, limpieza de temporales) y falla tipado con `ErrorConversionPdf`:
  `pdf_no_disponible`, `pdf_timeout` o `pdf_conversion_fallida` (HTTP 500).
  `ConvertidorPdfFalso` renderiza el mismo texto del DOCX a un PDF mínimo
  determinista con reportlab (`invariant=1`), cuenta llamadas y permite simular
  fallas; se inyecta en `create_app(..., convertidor_pdf=...)` para el camino
  rápido de tests sin LibreOffice.
- **Golden:** `tests/test_contrato_plantilla.py` compara el texto normalizado
  del DOCX y del PDF falso contra `tests/golden/contrato_locacion_v1.txt` con
  snapshot fijo de `dev-001` y reloj congelado `2026-03-10`; el test de
  integración marca `integracion` hace lo mismo con LibreOffice real dentro de
  la imagen Docker.

### Servicio (`docagent.contrato.GeneradorContrato`)

- `generar(legajo_id) -> ContratoGenerado` (construido con
  `crear_generador(servicios)` en `docagent.api.dependencias`): en `aprobado`
  lee el Snapshot, arma contexto, renderiza DOCX, convierte a PDF, calcula
  `docx_sha256`/`pdf_sha256`, escribe ambos archivos atómicamente y en una sola
  transacción registra:
  - Paso `generacion` (`estado=completado`, `version_paso="generacion@1"`,
    `intento=1`, `hash_entradas` = SHA-256 canónico de
    `{plantilla, snapshot_hash, fecha_emision}`, `resultado_json` con versión,
    plantilla, snapshot, hashes y `generado_en`);
  - fila `contratos_generados` (versión 1, plantilla, versión y hash del
    snapshot, hashes DOCX/PDF, `generado_por` = Operador, `generado_en` =
    reloj inyectado, `creado_en` = mismo instante);
  - `UPDATE legajos SET estado='contrato_generado'` y evento de Auditoría
    `contrato_generado` (actor Operador; payload exacto `{version, plantilla,
    snapshot_hash, docx_sha256, pdf_sha256}`, sin valores personales).
- En `contrato_generado` es idempotente: devuelve el Contrato existente con los
  mismos hashes, sin llamar al conversor, sin regenerar archivos y sin crear
  Paso ni evento. Legajo inexistente → `404 legajo_no_encontrado`; estado
  inválido → `409 transicion_invalida`; `aprobado` sin Snapshot → `409
  snapshot_no_encontrado`; dato faltante/conflictivo → `422`; fallo del
  conversor → `500` tipado. Ningún fallo deja Contrato, archivos, Paso
  `generacion` completado ni cambio de estado.
- `descargar(legajo_id, version, formato) -> bytes` verifica el SHA-256 del
  archivo contra el hash registrado antes de servirlo (`404
  legajo_no_encontrado`/`contrato_no_encontrado`, `500 archivo_contrato_corrupto`
  si fue alterado).
- Logs `docagent.contrato` (`contrato_generado`, `contrato_ya_generado`) solo
  llevan `legajo_id`, versión, plantilla, hashes y estado; nunca valores de
  campos personales (ADR 0005).

### API HTTP, `DetalleLegajo` y UI

- `ContratoGeneradoDetalle` (`docagent.api.modelos`, `frozen`,
  `extra="forbid"`): `id`, `version`, `plantilla`, `snapshot_version`,
  `snapshot_hash`, `docx_sha256`, `pdf_sha256`, `generado_por`, `generado_en`.
  `DetalleLegajo` suma `contratos: list[ContratoGeneradoDetalle]` (`[]` si no
  hay), en orden de versión.
- `POST /api/legajos/{legajo_id}/contrato` (sin cuerpo o `{}`) → `201` con el
  `ContratoGeneradoDetalle` recién generado; `200` con el existente si el
  Legajo ya estaba en `contrato_generado`; `404`/`409`/`422`/`500` con el
  envelope `{codigo, mensaje, detalles?}`.
- `GET /api/legajos/{legajo_id}/contrato/{version}/docx` y `.../pdf` →
  `Content-Type` `application/vnd.openxmlformats-officedocument.wordprocessingml.document`
  o `application/pdf`, `Content-Disposition: attachment; filename="contrato-<legajo_id>-v<version>.docx|pdf"`
  y bytes idénticos a los hashes registrados.
- UI `/legajos/{id}`: en `aprobado` muestra la sección «Generar contrato» con
  formulario `POST /ui/legajos/{id}/contrato` y confirmación; en
  `contrato_generado` muestra la tarjeta «Contrato generado» con versión,
  plantilla, versión/hash del Snapshot, Operador y fecha de aprobación,
  hashes DOCX/PDF, Generado por, fecha de generación y enlaces «Descargar
  DOCX»/«Descargar PDF» a los endpoints; el botón de generación desaparece. Los
  errores de dominio (`409`/`422`/`500`/`404`) re-renderizan el detalle en HTML
  con el mensaje legible. Se mantienen el aviso de solo datos sintéticos, el
  Operador activo y el resto de la página.
- Ejemplo:

  ```powershell
  curl.exe -s -X POST "http://localhost:8000/api/legajos/<id>/contrato"
  curl.exe -s -o contrato.docx "http://localhost:8000/api/legajos/<id>/contrato/1/docx"
  curl.exe -s -o contrato.pdf "http://localhost:8000/api/legajos/<id>/contrato/1/pdf"
  ```

### LibreOffice en Docker y test de integración

La imagen instala `libreoffice-writer` con `--no-install-recommends` además de
Tesseract y poppler. El test marcado `integracion`
(`tests/test_contrato_integracion.py`) ejecuta `renderizar_docx` +
`LibreOfficeConvertidor` dentro de la imagen `docagent:local` sobre el snapshot
sintético fijo y compara el texto normalizado del DOCX y del PDF real contra
`tests/golden/contrato_locacion_v1.txt`:

```powershell
docker build -t docagent:local .
.venv\Scripts\python -m pytest -m integracion tests\test_contrato_integracion.py
```

En Linux/WSL: `.venv/bin/python -m pytest -m integracion
tests/test_contrato_integracion.py`. Si Docker o la imagen no están
disponibles, el test se saltea; el camino por defecto usa `ConvertidorPdfFalso`.

## Proveedor real OpenCode Go (ticket 10)

`ProveedorOpenCodeGo` implementa la misma interfaz `Proveedor` que
`ProveedorFalso` (`clasificar` y `extraer` devuelven `Resultado` con
`UsoProveedor`), así que el pipeline, las reglas y el Verificador no cambian al
elegirlo. Se activa con `DOCAGENT_PROVEEDOR=opencode-go` (o inyectando un
`ProveedorOpenCodeGo` en `create_app(..., proveedor=...)`); `create_app` lo
construye desde `Settings` y, si falta la clave, falla al construir con
`ErrorNoDisponible` código `proveedor_sin_clave` (503) sin exponer secretos.

### Endpoint, clave y sesión

- **Endpoint:** `POST {OPENCODE_GO_BASE_URL}/chat/completions` con
  `OPENCODE_GO_BASE_URL` por defecto
  `https://opencode.ai/inference/go/openai/v1`. Debe usar `https://` para
  cualquier host remoto; sólo se admite `http://` en hosts loopback
  (`localhost`, `127.0.0.1`, `::1`) para tests con servidor local, de modo que
  la clave nunca viaja en claro a un host remoto. El endpoint de la Console
  `/inference/openai/v1` (pago por uso, HTTP 402 con la clave Go) se rechaza
  explícitamente al validar la configuración (en `Settings` y en el
  constructor del Proveedor).
- **Clave:** `OPENCODE_API_KEY` se lee del entorno o de archivos `.env`
  (nunca se imprime, loguea, persiste ni commitea). Orden de prioridad:
  variables de entorno > `.env.local` del directorio actual > `.env` del
  directorio actual > `../.env.local` (el `.env.local` del hub cuando el repo
  vive en `portafolio-ai/docagent-alquileres`) > valores por defecto. En un
  worktree (`.worktrees/<n>`) `../.env.local` apunta al checkout principal, no
  al hub: exportar `OPENCODE_API_KEY` o crear `.env.local` en el worktree. La
  clave es un `SecretStr` en `Settings` y también se redacta en logs.
- **Sesión:** header `x-opencode-session` obligatorio (sin él el Proveedor
  responde 400 `MissingSessionID`). Si `OPENCODE_SESSION_ID` está definida
  (entorno o `.env.local`; no es secreta) se usa tal cual (letras, dígitos,
  `. _ : -`, 1–128); si no, el Proveedor genera `docagent-<uuid4hex>` por
  instancia y lo usa en todas las llamadas de esa corrida. Se registra en los
  logs estructurados.
- **Headers:** `Authorization: Bearer $OPENCODE_API_KEY`,
  `Content-Type: application/json`, `User-Agent: docagent/1.0` y
  `x-opencode-session`.

### Modelos, prompts y envío multimodal

- `DOCAGENT_MODELO_CLASIFICACION` y `DOCAGENT_MODELO_EXTRACCION` (por defecto
  `deepseek-v4.1-flash`; alternativas multimodales/PDF `claude-haiku-5-5`,
  `gpt-5.6-luna`, `glm-5.4`). Para los modelos de razonamiento conocidos
  (`claude-haiku-5-5`, `gpt-5.6-luna`, `glm-5.4`, `kimi-k3`) se envía
  `reasoning_effort: "low"` para que no agoten `max_tokens` razonando.
- **Prompts versionados** (`docagent/proveedores/prompts.py`):
  `clasificacion@1` y `extraccion@1`. Ambos piden un único objeto JSON estricto
  sin texto extra, con `temperature: 0` y `max_tokens` configurable
  (`DOCAGENT_MAX_TOKENS`, 2048 por defecto); la temperatura 0 se registra en
  cada log `proveedor_llamada`. El prompt de Extracción lista el catálogo de
  campos del tipo de documento desde `docagent.extraccion.campos` (fuente
  única) y exige que `valor` sea literal, que `fragmento` sea texto literal
  visible en la página citada, `pagina` 1-based y `bbox` opcional (`null` si no
  se sabe).
- **Páginas como imágenes (recorte v1 documentado en ADR 0009):** PNG/JPG se
  envían directos como data URL (`image/png` o `image/jpeg`); un PDF se
  rasteriza a PNG con `pdftoppm -r 200 -png` (poppler, incluido en la imagen
  Docker) y cada página se envía como `image_url` data URL en el mensaje de
  usuario, en orden. Se envían como máximo `DOCAGENT_MAX_PAGINAS_ENVIO` páginas
  (5 por defecto; las primeras `N`, y el prompt lo aclara). En el host Windows
  sin poppler, un PDF falla con `ErrorProveedor` código
  `pdftoppm_no_disponible` (no transitorio, sin cobro) antes de cualquier
  llamada HTTP; las imágenes funcionan sin poppler. La spec mencionaba envío
  nativo de PDF y texto OCR auxiliar para modelos solo-texto: la v1 usa
  siempre imágenes porque el catálogo Go configurado es multimodal; ambas
  variantes quedan fuera hasta que haga falta y no cambian la interfaz
  `Proveedor`.
- **Validación y reintentos:** se extrae `choices[0].message.content` (se
  toleran fences markdown ```` ```json ````), se parsea y se valida con
  `PropuestaClasificacion` o `PropuestaExtraccion` (Pydantic `frozen`,
  `extra="forbid"`). Si el contenido no es JSON válido o no valida, se
  reintenta hasta 2 veces más (3 intentos HTTP en total, cada uno es una
  llamada paga); si los 3 fallan se lanza `ErrorProveedor` código
  `respuesta_invalida`, `transitorio=False`, `cobro_confirmado=True`.

### Uso, costo y presupuesto

- **`UsoProveedor`** (sin cambios de esquema): `proveedor="opencode-go"`,
  `modelo` según el Paso, `version_prompt` (`clasificacion@1`/`extraccion@1`),
  `tokens_entrada` y `tokens_salida` desde `usage.prompt_tokens` /
  `usage.completion_tokens`, `costo_estimado_usd` (Decimal) y `latencia_ms`.
  Los tokens, el costo y la latencia de **todos los intentos internos** de una
  llamada lógica se suman en un único `UsoProveedor`; el pipeline persiste una
  fila `uso_proveedor` por llamada lógica (el detalle del Legajo los acumula).
  `usage.opencode` observado (`billing_source`, `list_cost`, `allowance`,
  `tokens`) se registra en el log `proveedor_llamada` y queda disponible en
  `proveedor.ultimo_usage_opencode`; no se persiste en la base.
- **Origen del costo (sin inventar precios):**
  1. Si `usage.opencode.list_cost` es interpretable como USD (número, texto
     numérico con o sin `USD`/`$`, o dict con `usd`/`monto`/`amount` y moneda
     USD o ausente) se usa ese valor (origen `proveedor`). Es el caso observado
     con la clave del owner (plan Go Plus, `billing_source: "go-plus"`).
  2. Si no viene `list_cost`, se estima con la tabla
     `DOCAGENT_PRECIOS_USD_POR_MILLON` (JSON `{"modelo": {"entrada": 0.15,
     "salida": 0.60}}`, USD por millón de tokens; reemplaza la tabla por
     defecto). Por defecto solo trae `deepseek-v4.1-flash` con los precios de
     lista citados en la guía del hub: USD 0,15/M de entrada y USD 0,60/M de
     salida; el cálculo se cuantiza a micro-USD (origen `tabla`).
  3. Si el modelo no está en la tabla y la respuesta no informa costo, se
     registra `0` con un log de advertencia `costo_proveedor_no_disponible`
     (origen `desconocido`): el número no se inventa y el presupuesto no puede
     contabilizar esas llamadas; configurar la tabla o usar un modelo que
     informe `list_cost`.
  El origen elegido queda en el campo `costo_origen` del log
  `proveedor_llamada`.
- **Presupuesto por legajo** (`DOCAGENT_PRESUPUESTO_USD_LEGAJO`, 0.25 por
  defecto): antes de cada llamada al Proveedor, el `Procesador` suma el costo
  real acumulado en `uso_proveedor` para ese Legajo (cada llamada confirmada
  en Clasificación o Extracción ya está persistida Documento a Documento con su
  caché) y, si el acumulado ya alcanzó o supera el tope, **no llama** y el Paso
  falla con `ErrorPresupuestoExcedido` código `presupuesto_excedido`
  (`transitorio=False`, `cobro_confirmado=False`); el Legajo queda en
  `error_procesamiento` y puede reintentarse con `POST /procesar` (si el
  presupuesto no cambió, vuelve a cortar sin llamar; los Documentos ya
  cacheados no se repiten). La guardia no conoce el adaptador concreto.
- **Presupuesto por corrida** (`DOCAGENT_PRESUPUESTO_USD_CORRIDA`, 3.00 por
  defecto): `ProveedorOpenCodeGo` mantiene un acumulador en la instancia
  (`costo_corrida_usd`) que suma el costo de cada intento HTTP apenas llega la
  respuesta (incluidos los intentos con JSON inválido, que se cobran) y lo
  verifica antes de cada intento HTTP; si ya alcanzó el tope, no hace la
  llamada y lanza `presupuesto_excedido`. En `create_app` la instancia vive en
  `Servicios` y se comparte entre Legajos de la corrida: en modo servidor es
  un tope **por proceso** desde el arranque (no persiste entre reinicios ni
  workers); el arnés de Evaluación crea una app y un Proveedor nuevos por
  corrida, por lo que allí acota exactamente esa corrida (ADR 0009). Las
  llamadas de una corrida son secuenciales: una llamada en curso puede exceder
  el tope como máximo en su propio costo; reservas atómicas y concurrencia
  quedan para P6 (ADR 0015). `ProveedorFalso` (costo 0) nunca se corta.
- **Contabilidad de fallos en la llamada:** la caché y la fila de
  `uso_proveedor` se persisten por Documento en Clasificación y Extracción; un
  fallo en un Documento posterior no borra el uso ya pagado y el reintento no
  repite las llamadas cacheadas. La llamada que falla (JSON inválido persistente
  o error HTTP) no tiene fila de uso; el costo de intentos con JSON inválido
  previos a un 429/5xx posterior sube con el error HTTP correspondiente
  (`cobro_confirmado=False` en ese error), límite contable que P6 reemplaza con
  reservas y contabilidad de cobros inciertos (ADR 0015).

### Errores tipados

Todos son `ErrorProveedor` (`codigo`, `mensaje`, `transitorio`,
`cobro_confirmado`); el pipeline los sanea en el error del Paso y deja el
Legajo en `error_procesamiento`, sin datos parciales del Paso. En v1 **no se
reintentan** los errores transitorios (una sola llamada HTTP; el reintento es
manual o de P6):

| Situación | `codigo` | `transitorio` | `cobro_confirmado` |
|---|---|---|---|
| Timeout de la llamada HTTP | `proveedor_timeout` | `true` | `false` |
| Conexión fallida o cortada | `proveedor_conexion` | `true` | `false` |
| HTTP 429 | `proveedor_rate_limit` | `true` | `false` |
| HTTP 5xx | `proveedor_error_servidor` | `true` | `false` |
| HTTP 401/403 | `proveedor_no_autorizado` | `false` | `false` |
| HTTP 404 | `proveedor_no_encontrado` | `false` | `false` |
| HTTP 402 (p. ej. endpoint de Console) | `proveedor_pago_requerido` | `false` | `false` |
| HTTP 400 u otro 4xx | `proveedor_solicitud_invalida` | `false` | `false` |
| JSON/contenido inválido tras 3 intentos | `respuesta_invalida` | `false` | `true` |
| Presupuesto por legajo o corrida agotado | `presupuesto_excedido` | `false` | `false` |
| Falta `pdftoppm` para un PDF | `pdftoppm_no_disponible` | `false` | `false` |
| PDF que `pdftoppm` no puede rasterizar | `pdf_no_rasterizable` | `false` | `false` |

Los mensajes de error son legibles y nunca incluyen la clave, el cuerpo de la
respuesta HTTP, el contenido del documento ni los prompts. Los logs
estructurados (`proveedor_llamada`, `proveedor_error`,
`proveedor_presupuesto_excedido`, `costo_proveedor_no_disponible`) llevan solo
metadatos: modelo, versión de prompt, temperatura, intento, sesión, tokens,
costo y su origen, latencia, estado HTTP y `billing_source`/`list_cost`/
`allowance`; nunca el contenido de las páginas ni el texto de los prompts.

### Prueba de humo real

El test `tests/test_proveedor_opencode_real.py` está marcado `real`, no corre en
el camino por defecto y exige **dos** opt-ins explícitos: `DOCAGENT_RUN_REAL=1`
y `OPENCODE_API_KEY` en el entorno del proceso; si falta cualquiera se saltea
sin gastar. Hace una clasificación y una extracción mínimas sobre
`data/sintetico/v1/dev/dev-001/dni_frente.png` (imagen, sin necesidad de
poppler) con presupuesto acotado (USD 0,05). El fixture de tests limpia
`OPENCODE_API_KEY` y `DOCAGENT_RUN_REAL` salvo para tests `real`. En
PowerShell, cargando la clave desde `.env.local` sin imprimirla:

```powershell
$line = Get-Content ..\.env.local | Where-Object { $_ -match '^\s*OPENCODE_API_KEY=' } | Select-Object -First 1
$env:OPENCODE_API_KEY = (($line -split '=', 2)[1]).Trim().Trim('"').Trim("'")
try { $env:DOCAGENT_RUN_REAL = "1"; .\.venv\Scripts\python -m pytest -m real tests\test_proveedor_opencode_real.py -q -s }
finally { Remove-Item Env:OPENCODE_API_KEY, Env:DOCAGENT_RUN_REAL -ErrorAction SilentlyContinue }
```

Sin los opt-ins el estado es explícito: `SKIPPED ... smoke real desactivado` o
`pendiente de clave OpenCode Go`. `make test-real` fija `DOCAGENT_RUN_REAL=1`
pero sigue requiriendo la clave en el entorno.
El smoke imprime una línea `SMOKE_REAL {...}` con metadatos (modelo, tokens,
`usage.opencode`, latencia, validez, cantidad de campos extraídos y costo de la
corrida), nunca la clave ni valores de campos. Evidencia de la corrida del
2026-12-21 (plan Go Plus, `deepseek-v4.1-flash`, 2 llamadas HTTP, costo
estimado total USD 0,0005334):

- Clasificación de `dni_frente.png`: `tipo=dni`, `calidad=legible`,
  `confianza=alta`, 510 tokens de entrada / 48 de salida, `latencia_ms=43877`,
  `list_cost=0.0001053`, `allowance=0.00012636`, `billing_source="go-plus"`,
  `resultado_valido=true`.
- Extracción de `dni_frente.png`: 4 campos con evidencia (`apellidos`,
  `fecha_nacimiento`, `nombres`, `numero_dni`), 1030 tokens de entrada / 456 de
  salida, `latencia_ms=2572`, `list_cost=0.0004281`,
  `allowance=0.00051372`, `billing_source="go-plus"`, `resultado_valido=true`.
- `usage.opencode` real observado:
  `{"billing_source": "go-plus", "list_cost": <número>, "allowance": <número>, "tokens": {"input": ..., "output": ..., "reasoning": ..., "cache_read": 0, "cache_write_5m": 0, "cache_write_1h": 0}}`;
  el parser usa `list_cost` como costo informado y guarda el resto como
  metadatos de log.
- Límites del smoke: N=1 documento sintético, 2 llamadas, un solo modelo y un
  solo día; no es una medición de calidad ni reemplaza la corrida real de
  evaluación (`make eval-real`, ticket 12). La latencia de la primera llamada
  (43,9 s) quedó por debajo del timeout por defecto de 60 s.

## Evaluación: corrida determinista y corrida real (tickets 11 y 12)

El reporte [`evaluacion-docagent.md`](evaluacion-docagent.md) se genera
siempre desde JSON crudos versionados; no se edita a mano:

- `docs/eval/determinista.json`: corrida determinista con **ProveedorFalso**,
  **OcrFalso** y simulador sembrado (`simulador@1`), sin red ni clave. Mide el
  pipeline, las reglas y el arnés; no mide la calidad de un LLM. Se regenera con
  `make eval` (o `.venv/bin/python -m docagent eval --proveedor falso --split eval`).
- `docs/eval/real-opencode.json`: corrida real con **ProveedorOpenCodeGo** y
  `OcrFalso` con el texto derivado del Ground truth **sin perturbaciones** (el
  lado OCR es el oráculo determinista del texto visible), `ConvertidorPdfFalso`,
  reloj fijo `2026-12-22T12:00:00Z`, Operador `eval-operador` y el mismo split
  `eval` congelado (hash de manifiesto registrado en Condiciones). La corrida
  versionada vigente es la **r2** (`eval-real-20261222-r2`, 2026-12-22T05:10:22Z,
  commit `b334faf7daa3b747a94f72298959b2301bdbcb83`, tope de corrida USD 1.80):
  28/30 Legajos completados y 2/30 en `error_procesamiento` por
  `respuesta_invalida` en Extracción; la corrida r1 anterior queda en el
  historial de git. Incluye
  `uso_opencode` agregado por modelo (`llamadas_http`, tokens de
  `usage.opencode`, `list_cost`, `allowance`, `billing_source`) y su cotejo con
  la suma de `uso_proveedor` (costo y tokens), además de `corrida_parcial` si se
  alcanza el tope de presupuesto de corrida (los legajos cortados quedan en
  `error_procesamiento` con código `presupuesto_excedido`).
- **Latencia por llamada y por legajo:** el arnés lee las filas de
  `uso_proveedor` de la base temporal (una por llamada lógica) y las guarda en
  `legajos[].llamadas_proveedor`; `metricas.costo_latencia.por_llamada` trae
  `n`, p50/p95/total por llamada y por Paso. El reporte muestra ambas
  granularidades y rotula la latencia agregada como «total por legajo (suma de
  llamadas)»; no se mezcla con la latencia por llamada (ADR 0017).
- **Medias macro e IC:** las proporciones llevan N e IC 95 % Wilson; las medias
  macro se reportan con N y sin IC (ADR 0017).
- **PDF del contrato:** ambas corridas usan `ConvertidorPdfFalso` determinista;
  la conversión real con LibreOffice se cubre con el test de integración/golden
  y el smoke Docker, no con la métrica de contrato del arnés (ADR 0017).

### `make eval-real`

El target `make eval-real` corre el arnés real con presupuesto acotado:

```makefile
DOCAGENT_PRESUPUESTO_USD_CORRIDA ?= 2.00
DOCAGENT_PRESUPUESTO_USD_LEGAJO ?= 0.25
DOCAGENT_MODELO_CLASIFICACION ?= deepseek-v4.1-flash
DOCAGENT_MODELO_EXTRACCION ?= deepseek-v4.1-flash
OPENCODE_SESSION_ID ?= eval-real-20261222
EVAL_REAL_SALIDA_JSON ?= docs/eval/real-opencode.json
EVAL_REPORTE ?= docs/evaluacion-docagent.md
```

Requiere `OPENCODE_API_KEY` en el entorno, en `.env.local` del directorio
actual o en `../.env.local` (nunca se imprime ni se pasa como argumento de
línea de comandos). Opciones equivalentes del CLI:
`--modelo`, `--modelo-clasificacion`, `--modelo-extraccion`,
`--presupuesto-usd`, `--presupuesto-legajo-usd`, `--sesion-id`, `--commit`
(o la variable `DOCAGENT_EVAL_COMMIT`) y `--salida-json` (por defecto
`docs/eval/real-opencode.json` con `--proveedor opencode-go`). Sin clave, el
CLI falla con código 2 y un mensaje claro (`proveedor_sin_clave`), sin fallback
silencioso a `ProveedorFalso`. Los errores del Proveedor se registran por
Legajo (`error_procesamiento` con código) y la corrida sigue; si se alcanza el
tope de presupuesto de corrida, las llamadas siguientes fallan con
`presupuesto_excedido` y el reporte declara la corrida parcial (legajos
completados, costo y motivo del corte).

En este host Windows no hay `pdftoppm` (poppler) ni `soffice`: la corrida real
sobre PDFs debe ejecutarse **dentro de la imagen Docker** (que instala poppler,
Tesseract y LibreOffice y copia el dataset en `/app/data/sintetico/v1`), con
`--env-file` apuntando al `.env.local` del hub y un volumen para escribir
`docs/` en el worktree. El contenedor no tiene `.git`: se pasa `--commit` con
el hash evaluado. Ejemplo reproducible (PowerShell; nunca imprime la clave):

```powershell
docker build -t docagent:local .
docker run --rm `
  --env-file ..\.env.local `
  -e DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00 `
  -e DOCAGENT_PRESUPUESTO_USD_LEGAJO=0.25 `
  -e OPENCODE_SESSION_ID=eval-real-20261222 `
  -v "${PWD}\docs:/app/docs" `
  docagent:local python -m docagent eval --proveedor opencode-go --split eval `
    --dataset data/sintetico/v1 `
    --salida-json docs/eval/real-opencode.json `
    --reporte docs/evaluacion-docagent.md `
    --commit <hash-del-commit-evaluado> `
    --modelo deepseek-v4.1-flash
```

En Linux/macOS con poppler y el entorno cargado: `make eval-real` (o
`.venv/bin/python -m docagent eval --proveedor opencode-go --split eval`).
El reporte final se regenera desde los dos JSON crudos (`determinista.json` y
`real-opencode.json`) al escribir `docs/evaluacion-docagent.md`; la corrida
determinista conserva su sección íntegra y el reporte agrega la sección
«Corrida real — OpenCode Go» con todas las métricas, IC 95 % Wilson, N,
condiciones, costo/latencia reales, análisis de fallas y límites.

## Configuración

Todas las variables están documentadas en [`.env.example`](../.env.example).
Prioridad: variables de entorno > `.env.local` del directorio actual > `.env`
del directorio actual > `../.env.local` > valores por defecto.
`.env`, `.env.local` y `.env.*.local` están ignorados por git.

| Variable | Valor por defecto | Descripción |
|---|---|---|
| `DOCAGENT_EJECUCION` | `en_proceso` | `en_proceso` (SQLite, pipeline en la API; default local) \| `durable` (PostgreSQL + worker; Compose por defecto; ver «Extensión P6»). |
| `DOCAGENT_DB_URL` | `sqlite:///./var/docagent.db` | URL de la base: SQLite por archivo (`sqlite:///<ruta>`) en `en_proceso`, PostgreSQL (`postgresql://...`) en `durable`. Si falta en modo durable se construye con las componentes `DOCAGENT_DB_*`; si se define explícitamente, tiene prioridad. |
| `DOCAGENT_DATA_DIR` | `./var/datos` | Directorio de datos de la demo; se crea al arrancar. Los originales viven en `objetos/<sha256>`. |
| `DOCAGENT_PROVEEDOR` | `falso` | `falso` (determinista, `ProveedorFalso`) u `opencode-go` (Proveedor real; requiere `OPENCODE_API_KEY`). |
| `DOCAGENT_OCR` | `tesseract` | Motor OCR del Paso Extracción: `tesseract` (real, en la imagen Docker) o `falso` (`OcrFalso`, sin binarios; útil en el host). |
| `DOCAGENT_OCR_IDIOMA` | `spa` | Idioma de Tesseract (`spa`, `spa+eng`, etc.; solo letras, dígitos, `_ + . -`). |
| `DOCAGENT_FIXTURES_FALSO` | vacío (sin fixtures) | Ruta opcional a un JSON de fixtures de `ProveedorFalso` por SHA-256; el seed lo escribe en `<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json` (Compose: `/app/var/datos/demo/fixtures_falso.json`). Se recarga si cambia; ausente = fixtures vacíos. |
| `DOCAGENT_FIXTURES_OCR` | vacío (sin fixtures) | Ruta opcional a un JSON de fixtures de `OcrFalso` por SHA-256; por defecto del seed `<DOCAGENT_DATA_DIR>/demo/fixtures_ocr.json` (Compose: `/app/var/datos/demo/fixtures_ocr.json`). |
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | Base URL compatible OpenAI del Proveedor real. Exige `https://` salvo hosts loopback (`localhost`, `127.0.0.1`, `::1`) para tests locales; no usar `/inference/openai/v1` (Console paga por uso; se rechaza al validar). |
| `OPENCODE_API_KEY` | vacía (ausente) | Secreto opcional del Proveedor real. Nunca se imprime, loguea ni persiste. |
| `OPENCODE_SESSION_ID` | vacía (ausente) | Id opcional (no secreto) para el header `x-opencode-session`; si falta se genera `docagent-<uuid4hex>` por instancia/corrida. |
| `DOCAGENT_MODELO_CLASIFICACION` | `deepseek-v4.1-flash` | Modelo para Clasificación (alternativas: `claude-haiku-5-5`, `gpt-5.6-luna`, `glm-5.4`). |
| `DOCAGENT_MODELO_EXTRACCION` | `deepseek-v4.1-flash` | Modelo para Extracción. |
| `DOCAGENT_MAX_PAGINAS_ENVIO` | `5` | Máximo de páginas de un documento que se envían al Proveedor (las primeras N). |
| `DOCAGENT_MAX_TOKENS` | `2048` | `max_tokens` pedido al Proveedor. |
| `DOCAGENT_PRECIOS_USD_POR_MILLON` | `{"deepseek-v4.1-flash": {"entrada": 0.15, "salida": 0.60}}` | Tabla JSON de precios de lista USD por millón de tokens (reemplaza la tabla por defecto) usada si la respuesta no trae `usage.opencode.list_cost`. |
| `DOCAGENT_OPERADOR` | `operador-demo` | Operador activo en modo demo. |
| `DOCAGENT_PRESUPUESTO_USD_CORRIDA` | `3.00` | Tope de presupuesto estimado por corrida (USD); lo verifica el acumulador del Proveedor antes de cada intento HTTP. |
| `DOCAGENT_PRESUPUESTO_USD_LEGAJO` | `0.25` | Tope de presupuesto estimado por legajo (USD); no puede superar el de corrida. Lo verifica el pipeline contra `uso_proveedor` antes de llamar al Proveedor. |
| `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` | `20` | Tamaño máximo por archivo admitido en la carga (MB). |
| `DOCAGENT_FACTOR_INGRESO_MINIMO` | `3` | Factor mínimo de `ingreso_neto` sobre `monto_alquiler` (`R06`, `reglas@1`). |
| `DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS` | `60` | Antigüedad máxima del recibo en días (`R09`, `reglas@1`). |
| `DOCAGENT_TOLERANCIA_INGRESO_DECLARADO` | `0.05` | Tolerancia relativa entre ingreso declarado y recibo (`R05`, `reglas@1`). |

En modo durable, si `DOCAGENT_DB_URL` no está definida, `Settings` construye la
URL PostgreSQL con `DOCAGENT_DB_HOST` (default `localhost`), `DOCAGENT_DB_PORT`
(`5432`), `DOCAGENT_DB_NAME`, `DOCAGENT_DB_USER` y `DOCAGENT_DB_PASSWORD`
(defaults demo `docagent`), percent-encodeando usuario, contraseña y base con
`urllib.parse.quote`; una contraseña con `/`, `%`, `@` o `:` no rompe la URL.
El Compose pasa `DOCAGENT_DB_HOST=db`, puerto `5432` y el resto de componentes
con los mismos defaults que `db` (sin concatenar credenciales crudas).

La configuración se valida al arrancar (presupuestos positivos, tamaño entero
positivo, proveedor y motor OCR conocidos, idioma OCR válido, URL `https` no
Console —`http` sólo en loopback—, `OPENCODE_SESSION_ID` sin caracteres de
header, tabla de precios JSON válida con montos no negativos,
`DOCAGENT_MAX_PAGINAS_ENVIO` y `DOCAGENT_MAX_TOKENS` enteros positivos, URL
sqlite con archivo). Un error de configuración en la CLI sale con código 2 e
informa variable y motivo sin repetir valores recibidos que puedan ser
secretos.

## Base de datos, migraciones y auditoría

- **Motores:** `crear_base_datos(url)` devuelve `BaseDatosSQLite` (SQLite por
  archivo en modo WAL, `src/docagent/db/base_datos.py`) para `en_proceso` o
  `BaseDatosPostgreSQL` (`src/docagent/db/base_datos_pg.py`, psycopg 3 con
  `FOR UPDATE SKIP LOCKED`, savepoints y transacciones de lectura
  `REPEATABLE READ`) para `durable` (ADR 0012). El SQL de dominio es portable;
  `Settings` exige `sqlite:///<archivo>` en `en_proceso` y
  `postgresql://...`/`postgres://...` en `durable`.
- **Migraciones:** archivos `NNNN_nombre.sql` en
  `src/docagent/db/migraciones_sql/` (SQLite) y
  `src/docagent/db/migraciones_sql_postgres/` (PostgreSQL), aplicados en orden
  por `BaseDatos.aplicar_migraciones()`. La tabla `migraciones` guarda versión,
  nombre, SHA-256 del archivo y fecha de aplicación. Editar una migración ya
  aplicada o tener una versión desconocida hace fallar la migración
  (`ErrorMigracion`): los cambios de esquema se agregan como archivo nuevo. La
  app y el worker aplican las pendientes al arrancar; `docagent migrate` hace lo
  mismo desde la CLI. En PostgreSQL la aplicación toma un advisory lock de
  sesión (`pg_advisory_lock`) para que API y worker puedan migrar
  concurrentemente sin chocar.
- **Transacciones:** `BaseDatos.transaccion()` abre `BEGIN IMMEDIATE` y
  confirma o revierte al salir; anidada dentro de otra transacción del mismo
  hilo usa `SAVEPOINT`, así un módulo puede componerse con la transacción de
  otro. `BaseDatos.lectura()` abre una transacción de lectura con snapshot
  consistente para verificar varias consultas (p. ej. eventos + ancla) sin
  tomar lock de escritura. `BaseDatos.conexion()` abre una conexión autocommit
  para lecturas o DDL puntual.
- **Migraciones aplicadas:** `0001_auditoria.sql` (eventos y ancla de
  Auditoría con triggers append-only), `0002_legajos_documentos.sql`
  (`legajos`, `documentos`), `0003_pasos_clasificacion_uso.sql` (`pasos`,
  `clasificaciones_documento`, `uso_proveedor`) y
  `0004_extraccion_cache_ocr.sql`:
  - `campos_extraidos(id PK, legajo_id FK, documento_id FK, campo, valor
    nullable, confianza nullable CHECK alta|media|baja, origen nullable CHECK
    proveedor|ocr|correccion_humana, causa_baja nullable CHECK
    discrepancia_fuentes|evidencia_no_verificable|campo_ausente,
    candidatos_json, evidencia_json, creado_en, actualizado_en, UNIQUE
    (documento_id, campo))` con índice por `legajo_id`.
  - `cache_extraccion(sha256, tipo, proveedor, modelo, version_prompt,
    propuesta_json, uso_json, creado_en, UNIQUE (sha256, tipo, proveedor,
    modelo, version_prompt))`.
  - `cache_ocr(sha256, motor, version, paginas_json, creado_en, UNIQUE
    (sha256, motor, version))`.
  - `0005_verificacion_excepciones_waivers.sql`: `hallazgos(id PK, legajo_id
    FK, intento, regla_id, version_reglas, resultado CHECK
    conforme|discrepancia|no_verificable, explicacion, referencias_json,
    valores_json, waiver_aplicado 0|1, origen CHECK
    verificacion|clasificacion, creado_en, UNIQUE(legajo_id, intento,
    regla_id))`; `excepciones(id PK, legajo_id FK, hallazgo_id FK UNIQUE,
    regla_id, version_reglas, intento, estado CHECK
    abierta|resuelta|superada, creado_en, actualizado_en)`; `waivers(id PK,
    legajo_id FK, regla_id, referencias_json, clave_referencias, motivo,
    operador, creado_en, UNIQUE(legajo_id, regla_id, clave_referencias))`.
  - `0006_resoluciones_humanas.sql`: `resoluciones_humanas(id PK, legajo_id FK,
    excepcion_id FK nullable, accion CHECK
    asignar_valor|aceptar_justificada|rechazo, regla_id nullable, documento_id
    FK nullable, campo nullable, valor_anterior nullable, valor_nuevo nullable,
    motivo NOT NULL no vacío, operador NOT NULL no vacío, creado_en)` con
    índices por `(legajo_id, id)` y `excepcion_id`.
  - `0007_snapshots_aprobados.sql`: `snapshots_aprobados(id PK, legajo_id FK
    ON DELETE RESTRICT, version >= 1, hash_contenido de 64 caracteres,
    contenido_json, aprobado_por no vacío, aprobado_en, creado_en, UNIQUE
    (legajo_id, version))`, índice `(legajo_id, version)` y triggers
    `snapshots_aprobados_sin_update` / `snapshots_aprobados_sin_delete`.
  - `0008_contratos_generados.sql`: `contratos_generados(id PK, legajo_id FK
    ON DELETE RESTRICT, version >= 1, plantilla no vacía, snapshot_version >= 1,
    snapshot_hash/docx_sha256/pdf_sha256 de 64 caracteres, generado_por no vacío,
    generado_en, creado_en, UNIQUE (legajo_id, version))`, índice
    `(legajo_id, version)` y triggers `contratos_generados_sin_update` /
    `contratos_generados_sin_delete`.
  - `0009_cache_clasificacion.sql`: `cache_clasificacion(sha256 CHECK length 64,
    proveedor, modelo, version_prompt, propuesta_json, uso_json, creado_en,
    UNIQUE (sha256, proveedor, modelo, version_prompt))`.
  - `0010_documento_operador.sql`: agrega `operador TEXT` a `documentos` y
    completa las filas existentes con el `operador` de su Legajo (backfill).
  - **PostgreSQL (modo durable):** las migraciones `0001`–`0010` portadas a
    `src/docagent/db/migraciones_sql_postgres/` (mismas tablas, restricciones y
    triggers de inmutabilidad/append-only) y las migraciones P6:
    `0011_p6_durable.sql` (`tareas_durables`, `intentos_tarea`, `trazas_legajo`,
    índices, `UNIQUE` parcial de tarea activa y checks de estado/arriendo),
    `0012_p6_reintentos_backoff.sql` (`resultado`, `disponible_en`,
    `codigo_error` en intentos), `0013_p6_paso_iniciado.sql` (`paso_iniciado`),
    `0014_generacion_fecha_emision.sql` (`fecha_emision` en tareas),
    `0015_p6_presupuesto_ledger.sql` (`reservas_presupuesto` en
    `NUMERIC(12,6)`), `0016_p6_presupuesto_costo_conocido.sql` (columnas de
    costo conocido/origen) y `0017_p6_otel_span_id.sql` (`span_id` en
    intentos). `test_db_postgres.py` verifica las 17 versiones, triggers,
    columnas y concurrencia.
- **Auditoría (`docagent.auditoria.Auditoria`):**
  - `registrar(legajo_id, tipo_evento, actor, payload) -> EventoAuditoria`:
    solo inserción; valida entradas con `evento_auditoria_invalido` (422),
    serializa el payload como JSON canónico (claves ordenadas, sin espacios),
    calcula `sha256` sobre el JSON canónico de
    `{legajo_id, secuencia, tipo_evento, actor, payload, hash_anterior, ocurrido_en}`
    e inserta el evento y actualiza el ancla (`anclas_auditoria`) en la misma
    transacción. El `hash_anterior` del primer evento es `null`. `legajo_id`
    acepta texto o entero y se normaliza a texto.
  - `eventos(legajo_id) -> list[EventoAuditoria]`: línea de tiempo ordenada por
    secuencia.
  - `verificar_integridad(legajo_id) -> ResultadoIntegridad`: recalcula la
    cadena completa y la compara contra el ancla. Devuelve `valido`,
    `cantidad_eventos`, `motivo` y `detalle`; motivos estables:
    `hash_no_coincide`, `payload_no_canonico`, `secuencia_no_contigua`,
    `encadenamiento_roto`, `ancla_faltante`, `ancla_no_coincide`.
  - **Triggers:** `eventos_auditoria_sin_update` y
    `eventos_auditoria_sin_delete` rechazan `UPDATE` y `DELETE` sobre
    `eventos_auditoria`.
  - **Límite conocido (ADR 0008):** la verificación detecta alteraciones y
    borrados hechos saltando los triggers, pero no un atacante con control
    total del archivo SQLite que reescriba a la vez eventos y ancla de forma
    coherente; eso requeriría un ancla externa.
  - Toda acción de dominio futura debe registrar eventos a través de esta
    interfaz, nunca escribiendo la tabla directamente, y sin valores de campos
    personales ni claves (ADR 0005).

### Cómo extender la base para los próximos tickets

1. Agregar una migración nueva `src/docagent/db/migraciones_sql/0011_....sql`
   (nunca editar las migraciones 0001–0010 ya aplicadas).
2. Usar `BaseDatos.transaccion()` para escrituras multi-sentencia y pasar la
   misma transacción (de forma implícita por anidamiento) a
   `Auditoria.registrar(...)` para que el estado de dominio y sus eventos sean
   atómicos.
3. Sumar routers FastAPI con `Depends(obtener_servicios)` (expone `settings`,
   `db`, `reloj`, `auditoria`, `proveedor`, `ocr`, `config_reglas` y
   `convertidor_pdf`) y lanzar errores derivados de `ErrorDominio` con códigos
   estables.
4. Para leer Documentos de un Legajo usar `obtener_legajo(db, id)` y
   `documentos_de_legajo(db, id)` (`docagent.ingreso`); los bytes del original
   se leen del almacén con `AlmacenContenido(settings.data_dir).leer(sha256)`.
   Al sumar columnas a `documentos` o `legajos`, hacerlo en migración nueva.
5. Los Pasos nuevos se suman al `Procesador` (`docagent.pipeline.procesador`)
   con su versión y hash de entradas en `docagent.pipeline.entradas`; el
   detalle de la API se arma en `docagent.api.consultas` con los modelos de
   `docagent.api.modelos`.

## Estructura del repositorio

```text
src/docagent/
  __init__.py            versión del paquete
  __main__.py            python -m docagent
  cli.py                 docagent serve | migrate | seed | dataset generar
  config.py              Settings (pydantic-settings) y validaciones
  fixtures.py            FixturesPorHash: fixtures JSON por SHA-256 recargables
  seed.py                seed demo: fixtures desde el Ground truth + Legajos semilla
  smoke.py               flujo smoke E2E reutilizable (httpx/TestClient)
  reloj.py               reloj inyectable en UTC
  canonico.py            JSON canónico y SHA-256 compartidos
  almacen.py             AlmacenContenido: objetos/<sha256> atómicos en disco
  logging_json.py        logging JSON con redacción de secretos
  healthcheck.py         sonda para Docker
  dominio/errores.py     ErrorDominio, ErrorConflicto, ErrorValidacionDominio, ...
  dominio/estados.py     EstadoLegajo, TipoDocumento, CalidadDocumento, Confianza,
                         NombrePaso, EstadoPaso, TipoArchivo, OrigenCampo,
                         CausaConfianzaBaja, ResultadoHallazgo, OrigenHallazgo,
                         EstadoExcepcion y AccionResolucion
  db/                    BaseDatos SQLite (WAL), BaseDatosPostgreSQL (psycopg 3),
                         migraciones y URL
    migraciones_sql/0001..0010 (SQLite; ver lista arriba)
    migraciones_sql_postgres/0001..0017 (PostgreSQL: P3 portado + P6)
  observabilidad.py      trazador OTel, contexto W3C persistido por Legajo,
                         atributos docagent.* y spans GenAI v0.1.0
  durable/               modo durable P6: modelos, repositorio (tareas, intentos,
                         arriendo, fencing), worker, orquestador de la API,
                         presupuesto (ledger, reservas, ProveedorPresupuestado),
                         reintentos (Full Jitter, Retry-After), trazas y errores
  harness/               harness P6: escenarios deterministas, no regresión,
                         benchmark, SIGKILL real, smoke real, CLI y reporte
  proveedores/instrumentacion.py  spans GenAI y atributos sin PII
  db/migraciones_sql (SQLite) / db/migraciones_sql_postgres (PostgreSQL)
  auditoria/             Auditoria, EventoAuditoria, ResultadoIntegridad
  ingreso/               Recepción: modelos, validación de archivos/ZIP, servicio
                         recibir_legajo y repositorio de Legajo/Documento
  proveedores/           Interfaz Proveedor, modelos (Resultado, UsoProveedor,
                         PropuestaClasificacion, PropuestaExtraccion,
                         CampoPropuesto, EvidenciaPropuesta),
                         ErrorProveedor/ErrorPresupuestoExcedido, ProveedorFalso,
                         ProveedorOpenCodeGo (opencode.py), prompts versionados
                         (prompts.py) y fábrica por settings
  ocr/                   MotorOcr, PaginaOcr/TextoPorPagina, ErrorOcr, OcrFalso,
                         TesseractOcr y fábrica por settings
  extraccion/            Catálogo de campos v1 y normalización (campos.py),
                         Cruce/Evidencia/Confianza (cruce.py), parsers OCR
                         (parsers_ocr.py), modelos, repositorio de campos y caché
  pipeline/              Procesador (Clasificación, Extracción y Verificación),
                         modelos Paso/Clasificación/uso, repositorio y
                         versiones/hashes de entradas por Paso
  verificacion/          ConfigReglas reglas@1, Verificador puro (R01–R11,
                         C01–C03), waivers/referencias canónicas, modelos
                         Hallazgo/Excepción/Waiver y repositorio de persistencia
  revision/              Revisor HITL (resolver_excepcion, rechazar_legajo,
                         aprobar_legajo), ResolucionHumana, SnapshotAprobado,
                         ContenidoSnapshot, contenido/hash puro (snapshot.py)
                         y repositorio de resoluciones, correcciones y Snapshot
  contrato/              Generación: plantilla contrato_locacion@1 y contexto puro
                         (plantilla.py), DOCX determinista y conversores PDF
                         (documentos.py), GeneradorContrato, modelos y repositorio
  dataset/               generador determinista, modelos GT/manifiesto, render PDF/imagen
  templates/             UI Jinja2: base, inicio (carga + bandeja), legajo creado,
                         legajo_detalle (HITL, aprobación y contrato) y error
  api/                   create_app, dependencias (crear_procesador/crear_revisor/
                         crear_generador), errores, salud, legajos
                         (lista/detalle/procesar/resolver/rechazar/aprobar/
                         contrato/auditoría e integridad), UI y modelos/consultas
scripts/smoke_e2e.py     smoke E2E contra el stack (sin clave, datos sintéticos)
scripts/harness_durabilidad.py    CLI del harness P6 (JSON + reporte)
scripts/p6_worker_lento.py        worker real con wrapper lento para SIGKILL
scripts/smoke_real_p6.py          smoke real P6 opcional (pendiente de clave)
data/sintetico/v1/       Dataset sintético versionado (50 legajos, ground truths,
                         manifiesto.json y README del dataset)
tests/                   pytest sin red por defecto; suites PostgreSQL/P6 con
                         DOCAGENT_TEST_POSTGRES_URL y reloj/directorios temporales
docs/eval/durabilidad-p6.json     JSON crudo del harness P6 (ticket 21)
docs/evaluacion-durabilidad-p6.md reporte P6 generado desde ese JSON
docs/adr/                decisiones de arquitectura (0001–0018)
docs/despliegue.md       runbook deploy-ready (sin activar) y checklist humana
docker-compose.yml       stack deploy-ready por defecto (db + api + worker + OTel opcional)
docker-compose.sqlite.yml alternativa SQLite/en proceso (servicio app)
deploy/otel-collector-config.yaml  config versionada del colector OTel opcional
.venv/                   (no versionado) entorno local; ver Makefile
.scratch/docagent/       especificación y tickets
```

## Tests, lint y CI

```bash
.venv/bin/python -m pytest     # o: .venv\Scripts\python -m pytest en Windows
.venv/bin/ruff check .
.venv/bin/mypy
# Integración real de Tesseract y LibreOffice dentro de la imagen Docker
# (requiere docker build -t docagent:local .)
.venv/bin/python -m pytest -m integracion
# Smoke real de OpenCode Go (requiere OPENCODE_API_KEY y DOCAGENT_RUN_REAL=1; ver arriba)
DOCAGENT_RUN_REAL=1 .venv/bin/python -m pytest -m real tests/test_proveedor_opencode_real.py -q -s
```

- **Camino por defecto determinista:** `addopts` en `pyproject.toml` excluye
  `integracion` y `real` (`-m 'not integracion and not real'`), así que
  `pytest` / `make test` / el CI nunca hacen llamadas reales ni dependen de
  Docker aunque existan la imagen local o `OPENCODE_API_KEY`. Los marcadores se
  piden explícitamente con `-m integracion` (`make test-integracion`) o
  `-m real` (`make test-real`, que además fija `DOCAGENT_RUN_REAL=1`; la clave
  sigue siendo obligatoria).
- Los tests por defecto no usan red externa, corren con SQLite y directorios
  temporales (`tmp_path`) y reloj inyectado, con `ProveedorFalso` y `OcrFalso`.
  `tests/test_revision_api.py` y `tests/test_revision_ui.py` cubren la costura
  API/UI de revisión (resolución R10/R11 y waiver R02–R09/C01–C03, matriz de
  acciones, errores 404/409/422, rechazo terminal, listado/filtro de bandeja,
  auditoría/resoluciones persistidas y redacción en logs).
  `tests/test_aprobacion_api.py` y `tests/test_aprobacion_ui.py` cubren la
  aprobación humana y el Snapshot aprobado: hash canónico estable y sensible a
  un cambio de valor, aprobación feliz con Snapshot v1 y Auditoría, valores
  corregidos por humanos (y no el anterior), `campos_corregidos`, exclusión de
  Documentos `otro`, Operador configurado, gates 404/409 por estado y por
  segunda aprobación, Legajo rechazado, Excepciones abiertas y Pasos no
  vigentes insertados en la base, triggers de inmutabilidad `UPDATE`/`DELETE`,
  ausencia de aprobación automática, redacción en logs/Auditoría y UI (botón
  solo en `listo_para_aprobacion` con confirmación, POST `303`, resumen del
  Snapshot sin acciones de revisión y errores HTML).
  `tests/test_contrato_plantilla.py`, `tests/test_contrato_api.py` y
  `tests/test_contrato_ui.py` cubren la Generación: formato visible y
  plantilla, contexto solo desde el Snapshot (unificación/conflicto/faltantes),
  DOCX/PDF falsos deterministas y golden fijo, conversor LibreOffice con
  binario ausente/fallo, generación feliz (archivos, hashes, Paso `generacion`,
  Auditoría, `contratos` en el detalle), idempotencia (200, un solo contrato y
  Paso, conversor llamado una vez), gates 409 por estado y 404 de legajo/
  versión, descargas con Content-Type/Disposition/hashes, procedencia con
  valores corregidos por humanos y campos `campos_extraidos` envenenados tras
  aprobar, fallo del conversor y reintento, rollback con compensación de
  archivos, inmutabilidad por triggers, redacción en logs/Auditoría y UI
  (botón con confirmación en `aprobado`, tarjeta «Contrato generado» con
  metadatos y descargas, errores HTML 409/422/500/404).
  `tests/test_proveedor_opencode.py` y `tests/test_proveedor_opencode_api.py`
  prueban `ProveedorOpenCodeGo` contra un servidor HTTP falso local
  (`tests/servidor_http_falso.py`, `ThreadingHTTPServer` en `127.0.0.1`): éxito
  de clasificación y extracción con evidencia, headers reales y sesión estable,
  body multimodal base64, JSON en fences, reintentos de JSON inválido (éxito y
  fallo persistente), timeout/conexión/429/5xx/4xx con una sola llamada,
  presupuesto por legajo y por corrida, parseo de `usage.opencode`/costo con y
  sin `list_cost`, PDF sin `pdftoppm` y redacción de la clave en logs, errores,
  Auditoría, uso y base. El marcador `integracion` cubre el adaptador
  `TesseractOcr` real dentro de la imagen Docker
  (`tests/test_ocr_tesseract_integracion.py`, se saltea si Docker o la imagen no
  están disponibles) y `LibreOfficeConvertidor` real en Docker
  (`tests/test_contrato_integracion.py`, golden DOCX/PDF con `soffice`, también
  se saltea sin Docker/imagen); el marcador `real` cubre el smoke de OpenCode Go
  (`tests/test_proveedor_opencode_real.py`, se saltea si `OPENCODE_API_KEY` no
  está en el entorno del proceso; la corrida real completa de evaluación es del
  ticket 12). Los tests del dataset verifican el
  dataset versionado `data/sintetico/v1` con código independiente del generador
  (reglas, hashes, leyenda, evidencias en PDFs con `pypdf` y composición), y el
  determinismo del generador con subconjuntos acotados.
  `tests/test_fixtures_config.py` cubre la carga y recarga de fixtures JSON por
  variables de entorno (`DOCAGENT_FIXTURES_FALSO`/`DOCAGENT_FIXTURES_OCR`);
  `tests/test_seed.py` las cuatro semillas, sus estados, la validez de los
  fixtures frente a los parsers e idempotencia del CLI; `tests/test_smoke_directo.py`
  el smoke E2E contra `TestClient` con la app configurada por fixtures;
  `tests/test_auditoria_api.py` los endpoints `/auditoria` e integridad; y
  `tests/test_pipeline_ocr_real_integracion.py` el pipeline con
  `ProveedorFalso` y `TesseractOcr` real dentro de la imagen Docker (los tres
  tests `-m integracion` también se corren dentro del contenedor; ver
  [`docs/despliegue.md`](despliegue.md)).
- `ruff` y `mypy` (modo estricto sobre `src/`) se ejecutan también en el
  workflow [`.github/workflows/ci.yml`](../.github/workflows/ci.yml) en cada push
  y pull request, con Python 3.12. El job `calidad` usa un servicio
  `postgres:17-alpine` y exporta `DOCAGENT_TEST_POSTGRES_URL`, de modo que
  `pytest` corre la suite P3 SQLite, la suite P6 PostgreSQL (durable, reintentos,
  presupuesto, OTel) y los tests PostgreSQL de P3; además valida `docker compose
  config` del compose durable, del perfil `observabilidad` y de
  `docker-compose.sqlite.yml`. El job `harness-p6` (Linux) corre escenarios
  deterministas, no regresión, benchmark y SIGKILL real con `postgres:17-alpine`
  y publica el JSON y el reporte como artefactos. `pytest -m integracion` y
  `pytest -m real` no corren en el camino por defecto.
- **Cobertura de módulos nuevos:** `coverage`/`pytest-cov` no están instalados
  en `.venv` ni declarados en `[dev]`; para no sumar dependencias innecesarias
  se documenta justificación cualitativa: `durable/` se cubre con
  `test_durable_api_postgres.py`, `test_durable_contrato_postgres.py`,
  `test_durable_presupuesto_postgres.py`, `test_durable_reintentos_postgres.py`,
  `test_otel_durable_postgres.py`, `test_observabilidad.py`,
  `test_reintentos.py`, `test_presupuesto_adaptador.py` y `test_db_postgres.py`;
  `proveedores/instrumentacion.py` con `test_observabilidad.py`,
  `test_otel_durable_postgres.py` y `test_proveedor_opencode_api.py`; y
  `harness/` con `test_harness_escenarios.py`, `test_harness_no_regresion.py`,
  `test_harness_benchmark.py`, `test_harness_sigskill.py`,
  `test_harness_reporte.py`, `test_harness_cli_validacion.py`,
  `test_harness_dataset_completo.py` y la corrida real del job `harness-p6` en
  CI. Los tests de integración (`-m integracion`) cubren los binarios reales
  dentro de Docker.

## Datos sintéticos y privacidad

- Todo el desarrollo, los tests y la demo usan **datos sintéticos**; no hay PII
  real ni claves en el repositorio.
- Los logs de la aplicación son JSON estructurado (una línea por evento con
  `ts`, `nivel`, `logger`, `mensaje`, `datos` y `excepcion` cuando corresponde)
  y redactan cualquier aparición de `OPENCODE_API_KEY`, incluidos tracebacks;
  uvicorn conserva sus líneas de arranque y acceso en texto. Los errores de
  validación no repiten los valores recibidos.
- La Auditoría guarda referencias, hashes, estados y conteos, no valores de
  campos personales. La tabla `resoluciones_humanas` guarda el motivo, Operador,
  valores anterior/nuevo y acción para trazabilidad de la decisión humana; los
  logs y la Auditoría no copian motivos ni valores (ADR 0005). La tabla
  `snapshots_aprobados` guarda el contenido canónico aprobado (con los valores
  que necesita la Generación) y su hash; los logs y eventos de aprobación solo
  llevan versión, hash y estado. `contratos_generados` guarda metadatos y hashes
  del contrato, y `DOCAGENT_DATA_DIR/contratos/<legajo_id>/v<version>/` guarda
  los DOCX/PDF generados (con los datos sintéticos aprobados); la Auditoría de
  `contrato_generado` solo lleva versión, plantilla, hashes y snapshot hash.
- La v1 no tiene autenticación real: hay un único Operador configurado por
  entorno (`DOCAGENT_OPERADOR`). No exponer la demo a Internet ni cargar
  documentos reales.

## Documentación

- Especificación: [`.scratch/docagent/spec.md`](../.scratch/docagent/spec.md)
- Tickets: [`.scratch/docagent/issues/`](../.scratch/docagent/issues/)
- Runbook de despliegue deploy-ready: [`docs/despliegue.md`](despliegue.md)
- Guion operativo de demo P6 (2–3 minutos): [`docs/demo-p6.md`](demo-p6.md)
- Glosario: [`GLOSSARY.md`](../GLOSSARY.md)
- Decisiones (ADRs): [`docs/adr/`](adr/)
- Convenciones para agentes: [`AGENTS.md`](../AGENTS.md)
- Ejemplo de entorno: [`.env.example`](../.env.example)
- Licencia MIT: [`LICENSE`](../LICENSE)

## Extensión P6 — durabilidad, reintentos, presupuesto y OTel (tickets 16–22)

P6 agrega a DocAgent un **modo durable** (`DOCAGENT_EJECUCION=durable`) que
convierte el procesamiento y la generación en tareas persistidas ejecutadas por
un worker separado sobre PostgreSQL, sin cambiar el modelo de dominio ni la API
de P3. Los ADRs son [`0012`](adr/0012-cola-durable-postgres-sin-broker.md)
(cola durable PostgreSQL sin broker), [`0013`](adr/0013-at-least-once-checkpoints-fencing.md)
(at-least-once, checkpoints y fencing), [`0014`](adr/0014-aprobacion-durable-sin-autoaprobacion.md)
(aprobación durable sin autoaprobación), [`0015`](adr/0015-presupuesto-reservas-conservadoras.md)
(presupuesto con reservas) y [`0016`](adr/0016-otel-contexto-persistido-por-intento.md)
(OTel con contexto persistido por intento). El reporte medido es
[`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md) (JSON crudo
[`eval/durabilidad-p6.json`](eval/durabilidad-p6.json)); el runbook operativo
está en [`despliegue.md`](despliegue.md).

### Modos y configuración

| Modo | `DOCAGENT_EJECUCION` | `DOCAGENT_DB_URL` | Ejecución | Uso |
|---|---|---|---|---|
| Durable (P6) | `durable` | `postgresql://...` (o `postgres://...`) | `api` encola/une y espera; `worker` (`docagent worker`) reclama y ejecuta Pasos | `docker-compose.yml`, deploy-ready y tests PG |
| En proceso (P3) | `en_proceso` | `sqlite:///<archivo>` | el propio proceso de la API ejecuta los Pasos | `docker-compose.sqlite.yml`, desarrollo local y tests SQLite |

`Settings` valida la combinación al arrancar (durable exige PostgreSQL;
en_proceso exige SQLite). En durable, `DOCAGENT_DB_URL` puede faltar: se arma
desde `DOCAGENT_DB_HOST/PORT/NAME/USER/PASSWORD` con percent-encoding (el
Compose fija `db`/`5432` y pasa las demás componentes); una URL explícita tiene
prioridad. Las variables P6 están documentadas en
[`.env.example`](../.env.example) y en [`despliegue.md`](despliegue.md):
`DOCAGENT_EJECUCION`, `DOCAGENT_DB_URL`, `DOCAGENT_DB_HOST`, `DOCAGENT_DB_PORT`,
`DOCAGENT_DB_NAME`, `DOCAGENT_DB_USER`, `DOCAGENT_DB_PASSWORD`,
`DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS`,
`DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS`, `DOCAGENT_DURABLE_SONDEO_SEGUNDOS`,
`DOCAGENT_DURABLE_ESPERA_SEGUNDOS`,
`DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS`,
`DOCAGENT_DURABLE_MAX_INTENTOS_PASO`,
`DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS`,
`DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS`, `DOCAGENT_PRESUPUESTO_USD_LEGAJO`,
`DOCAGENT_PRESUPUESTO_USD_CORRIDA` y las `DOCAGENT_OTEL_*`.

### PostgreSQL único, migraciones y API

- **Un solo PostgreSQL** contiene las tablas de dominio de P3 (portadas por
  `db/migraciones_sql_postgres/0001`–`0010`) y las tablas P6:
  `tareas_durables` (tipo `procesar_legajo`/`generar_contrato`, estado, época,
  dueño, vencimiento de arriendo, `disponible_desde`, límite de presupuesto,
  `fecha_emision`, causa), `intentos_tarea` (número, dueño, época, estado,
  resultado, `trace_id`, `span_id`, paso, `codigo_error`, `disponible_en`,
  heartbeat), `reservas_presupuesto` (ledger USD en `NUMERIC(12,6)` por
  intento/llamada) y `trazas_legajo` (carrier W3C del Legajo). Migraciones
  `0011`–`0017`; `UNIQUE` parcial impide dos tareas activas del mismo tipo para
  un Legajo. La API no cambia su contrato P3: suma
  `GET /api/legajos/{legajo_id}/ejecucion` (tareas, intentos, `trace_id`,
  presupuesto con reservas), aditivo y sin PII. `POST /api/legajos/{id}/procesar`
  en durable valida el estado como P3, encola o une a la tarea activa y espera
  el estado terminal (`DOCAGENT_DURABLE_ESPERA_SEGUNDOS`); `POST
  /api/legajos/{id}/contrato` hace lo mismo con `generar_contrato` (en
  `contrato_generado` devuelve el existente sin crear tarea). `docagent worker`
  reclama tareas de ambos tipos (`--once`, `--dueno` disponibles).
- **Migraciones concurrentes:** `aplicar_migraciones_postgres` toma un advisory
  lock de sesión (`pg_advisory_lock`) para que API y worker no apliquen la misma
  migración a la vez; test de concurrencia en `test_db_postgres.py`.

### Worker, arriendo, época, heartbeat y fencing

- **Reclamo:** `reclamar_tarea` usa `FOR UPDATE SKIP LOCKED` en una transacción
  corta, exige estado `en_cola`, `disponible_desde <= ahora` y ausencia de
  arriendo vigente; al tomar la tarea actualiza dueño, incrementa la **época** y
  fija `arriendo_vencimiento`; incrementa el número de intento.
- **Heartbeat:** hilo independiente del Paso en curso que renueva el arriendo
  solo si dueño y época coinciden **y el arriendo no está vencido**
  (`arriendo_vencimiento > ahora`); bloquea primero la fila de la tarea
  (`SELECT ... FOR UPDATE` en PostgreSQL) y evalúa el vencimiento con el reloj
  inyectado leído después del lock, de modo que esperar contención no renueva
  un arriendo ya vencido; una llamada lenta al Proveedor u OCR no lo
  bloquea. `DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS` debe ser estrictamente menor que
  `DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS` (default 10 s < 30 s); `Settings` y el
  constructor de `Worker` rechazan heartbeat >= arriendo para no perder el
  arriendo antes del primer latido. Si no renueva (vencido o dueño/época
  distintos), el worker sabe que perdió el arriendo y deja de trabajar en esa
  tarea: señaliza el evento de arriendo perdido y, antes de iniciar cada Paso o
  llamar al Proveedor, corta el intento sin nuevas llamadas pagas ni escrituras,
  devolviendo resultado con fencing rechazado (no es fallo de dominio ni
  reintento). `ProveedorPresupuestado` instala el chequeo de arriendo también
  dentro de la llamada al Proveedor: `ProveedorOpenCodeGo` lo invoca antes de
  cada intento HTTP interno de reparación JSON (`proveedores/arriendo.py`), así
  que un worker que perdió el arriendo no inicia otro HTTP pago tras un JSON
  inválido; en P3/evaluaciones/standalone el chequeo es no-op. Si el worker muere
  o se cuelga, el arriendo vence y otro worker (o el mismo reiniciado) reclama
  con época nueva.
- **Fencing transaccional:** toda confirmación de dominio (Paso, uso,
  liquidación, Auditoría, estado del Legajo, avance/cierre de tarea) ocurre en
  una transacción que bloquea la fila de la tarea y verifica dueño/época/arriendo
  vigentes (`verificar_arriendo`, que también lee el reloj inyectado después del
  lock); si falla, lanza `ErrorArriendoVencido` y se revierte todo (un worker
  vencido no deja escrituras de dominio ni Auditoría).
- **Checkpoints = Pasos P3:** no hay tabla de checkpoints propia. Al reanudar,
  el worker retoma desde el primer Paso no `completado`; un Paso `completado`
  con su clave de idempotencia no se repite ni vuelve a llamar al Proveedor; un
  `en_curso` huérfano o un `fallido` se ejecuta de nuevo desde su inicio
  (apoyado en las cachés por Documento de P3). Al reclamar un arriendo vencido,
  las reservas abiertas del intento abandonado pasan a `no_liquidada` y el
  intento queda `abandonado`. El procesamiento es **at-least-once**: un crash
  entre la llamada paga al Proveedor y la confirmación puede repetir esa
  llamada; no hay exactly-once de Proveedor.
- **Concurrencia:** dos workers no obtienen la misma tarea; el `UNIQUE` parcial
  de tareas activas evita duplicar tareas de procesamiento o generación para un
  mismo Legajo; `POST /procesar`/`POST /contrato` concurrentes se serializan con
  el lock de la fila del Legajo. En durable, `resolver` mantiene ese lock durante
  la re-verificación inline determinista y la sincronización de estado, así que
  un `POST /procesar` concurrente espera y ve el estado final (409 sin tarea) en
  lugar de encolar un worker en paralelo. `test_durable_api_postgres.py` y
  `test_durable_contrato_postgres.py` cubren dos workers, crash determinista,
  arriendo vencido y fencing.

### Reintentos y backoff

- **Errores tipados:** solo los errores transitorios del Proveedor/OCR
  (timeout, conexión, 429, 5xx con `transitorio=True`) se reintentan; un error
  permanente o un presupuesto excedido no. `Retry-After` del adaptador fija un
  piso para la demora.
- **Backoff exponencial Full Jitter persistido:** `PoliticaReintentos`
  (`durable/reintentos.py`) calcula `delay = uniform(0, min(tope, base * 2^(intento-1)))`
  con reloj y azar inyectables (sin `sleep` en tests) y guarda `disponible_en`
  en el intento y en la tarea (`disponible_desde`). El intento queda
  `error_transitorio`, la tarea vuelve a `en_cola` sin worker retenido y el
  Legajo permanece `en_procesamiento` durante la espera. El contador de intentos
  del Paso incluye los intentos abandonados por arriendo vencido.
- **Agotamiento:** al alcanzar `DOCAGENT_DURABLE_MAX_INTENTOS_PASO` (5 por
  defecto), el Paso queda `fallido`, la tarea `fallida` y el Legajo
  `error_procesamiento` (o `aprobado` si falló la Generación). El reintento
  posterior es **explícito** (`POST /procesar` o `POST /contrato`); no hay
  reintento automático de errores permanentes ni de tareas `presupuesto_agotado`.

### Generación como tarea durable

- `POST /api/legajos/{id}/contrato` sobre un Legajo `aprobado` encola o une una
  tarea `generar_contrato` con `fecha_emision` fijada al encolar (fecha UTC del
  reloj). El worker ejecuta `GeneradorContrato.preparar_generacion` y `generar`
  bajo fencing; la Generación sigue leyendo exclusivamente el Snapshot aprobado
  y la plantilla `contrato_locacion@1`.
- **Fecha de emisión estable:** los reintentos de una misma tarea usan la
  `fecha_emision` guardada en la tarea aunque cruce la medianoche; un reintento
  explícito tras un fallo crea una tarea nueva y usa la fecha vigente.
- **PDF normalizado y escritura idempotente:** `_normalizar_pdf` fija metadatos
  variables del PDF (fechas XMP/PDF, `/ID`, `DocChecksum`) para que el hash sea
  reproducible; la ruta de salida es determinística por Legajo/versión y la
  escritura es atómica (temporal + `os.replace`). Repetir la Generación devuelve
  el mismo Contrato sin crear filas ni archivos adicionales; un fallo deja la
  tarea `fallida` y el Legajo `aprobado`, y un nuevo `POST /contrato` crea otra
  tarea.
- **Aprobación sin worker retenido:** la compuerta humana es la de P3
  (`requiere_revision`, `listo_para_aprobacion`, `aprobado`, `rechazado`,
  Excepciones, Snapshot y Auditoría). Cuando el procesamiento termina, la tarea
  queda `completada`; no existe estado «esperando aprobación» ni worker
  ocupado, y ninguna caída o timeout aprueba automáticamente (ADR 0014).

### Presupuesto por Legajo: ledger, reservas y liquidación

- **Ledger exacto:** `reservas_presupuesto` guarda USD en `NUMERIC(12,6)`
  (`Decimal` en Python; nunca `float`). Antes de cada llamada paga,
  `ProveedorPresupuestado` (`durable/presupuesto.py`) pide al adaptador la
  estimación máxima garantizada y, en una transacción corta que bloquea la
  cuenta del Legajo, verifica
  `liquidado + reservado_abierto + no_liquidado + estimación <= límite`; si
  entra, crea una reserva `abierta` por `(intento, llamada_clave)` y llama fuera
  de la transacción. Si no entra, no llama: el Paso falla con
  `presupuesto_excedido`, el Legajo queda `error_procesamiento` y la tarea
  `presupuesto_agotado` (terminal, sin reintento automático).
- **Liquidación:** en el camino exitoso la reserva queda pendiente y
  `Procesador` la liquida en la misma transacción fenced que persiste el caché
  del Documento e inserta `UsoProveedor` con `trace_id` (por Documento; la
  confirmación del Paso ocurre después en su propia transacción fenced). En
  fallos, la reserva se resuelve en una transacción fenced antes de propagar el
  error: si el adaptador confirma que no hubo cobro (p. ej. 429 o validación
  previa), la reserva pasa a `liberada`; si el cobro es incierto (timeout,
  conexión cortada, 5xx sin uso, arriendo vencido), pasa a `no_liquidada` y
  sigue descontada. Un costo real mayor que la estimación se detecta como
  anomalía de contrato (`anomalia_contrato_presupuesto`): se registra, audita y
  expone (`anomalias_contrato`), la reserva se liquida al costo real, se corta
  la tarea sin reintento automático ni llamadas posteriores y `comprometido_usd`
  puede superar el límite por ese cargo conocido, visible en `/ejecucion`;
  nunca se continúa gastando en silencio.
- **Invariante normal y reintento explícito:** antes de cada llamada se
  garantiza `liquidado + reservado_abierto + no_liquidado + estimado <= límite`
  (si no entra, no se llama). El ledger del Legajo conserva lo liquidado y no
  liquidado entre tareas; un reintento explícito con el mismo límite vuelve a
  denegar si no hay cupo. La anomalía de contrato es la excepción explícita y
  visible (costo real > estimación) que puede dejar `comprometido > límite` por
  el cargo conocido y corta la tarea. No hay endpoint de ampliación en v1: el
  límite sale de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0.25 USD, demo). La guardia
  secuencial de P3 sigue vigente en modo en proceso.

### OpenTelemetry (opcional)

- **Carrier W3C persistido por Legajo:** al encolar la primera tarea se inyecta
  el contexto W3C (`traceparent` y, si existe, `tracestate`; nunca `baggage`)
  en `trazas_legajo` con origen `procesar`/`aprobar`/`contrato`. El worker
  extrae ese contexto aunque corra en otro proceso.
- **Spans por intento y por Paso:** cada intento de tarea abre un span nuevo
  (`span_id` nuevo) en el mismo `trace_id` del Legajo, con links al intento
  anterior y al span de aprobación cuando corresponde; cada Paso abre un span
  hijo `docagent.paso.<paso>`. Los spans de intento se cierran al liberar el
  arriendo: no quedan abiertos durante backoff, espera humana ni entre tareas.
- **GenAI semconv v0.1.0:** cada llamada al Proveedor abre
  `gen_ai.client.inference` (`CLIENT`) con `gen_ai.operation.name`,
  `gen_ai.provider.name`, `gen_ai.request.model` y uso de tokens cuando está
  disponible; la captura de prompts/respuestas queda en `NO_CONTENT`. Los
  atributos propios usan prefijo `docagent.*`; prohibido PII, contenido,
  prompts o claves en spans, logs, errores y eventos. El `trace_id` del intento
  se propaga a `UsoProveedor.trace_id` y a los eventos de Auditoría de P3.
- **Exportación no bloqueante:** `DOCAGENT_OTEL_HABILITADO=false` por defecto
  no exporta ni requiere colector. Habilitado, exporta OTLP/HTTP por lotes
  (`DOCAGENT_OTEL_ENDPOINT`, por defecto en Compose
  `http://otel-collector:4318/v1/traces`; `service.name` `docagent-api` y
  `docagent-worker`, timeout `DOCAGENT_OTEL_TIMEOUT_SEGUNDOS`). Si el colector
  falta o falla, la tarea completa igual: PostgreSQL y el harness son la fuente
  de verdad, las trazas no son prueba de completitud. En Compose el colector es
  el perfil opcional `observabilidad`
  (`otel/opentelemetry-collector-contrib:0.115.1`, config
  [`deploy/otel-collector-config.yaml`](../deploy/otel-collector-config.yaml)).
  Tests: `test_observabilidad.py`, `test_otel_durable_postgres.py` y
  `test_compose_otel.py`.

### Harness de durabilidad, resultados y límites (ticket 21)

- **Comando:** `python scripts/harness_durabilidad.py --pg-url
  "$DOCAGENT_TEST_POSTGRES_URL" [--n-escenarios N] [--n-sigkill N]
  [--repeticiones-benchmark N] [--warmup-benchmark N] [--solo
  escenarios|no_regresion|benchmark|sigkill|reporte]`; atajos `make harness-p6`
  y `make harness-p6-reporte`; el smoke real opcional es
  `make smoke-real-p6` (`scripts/smoke_real_p6.py`). El JSON crudo versionado
  es `docs/eval/durabilidad-p6.json` (`schema durabilidad-p6@1`); el reporte
  `docs/evaluacion-durabilidad-p6.md` se **genera exclusivamente** desde ese
  JSON (sin cifras a mano).
- **Escenarios deterministas:** 25 escenarios con reloj y azar inyectables (sin
  `sleep`): caídas entre Pasos y antes/después de reservar, llamar y confirmar;
  arriendo vencido y fencing; dos workers compitiendo; timeout/429 con
  `Retry-After`; 5xx agotado; error permanente; backoff persistido entre
  reinicios; procesar/contrato duplicados secuenciales y concurrentes; flujo
  excepción→resolución→contrato; 409 de aprobación duplicada; rechazo terminal;
  crash entre aprobación y generación; caída de generación; presupuesto exacto,
  insuficiente y no liquidada con reintento explícito; trazabilidad OTel
  completa. Cada repetición usa un schema PostgreSQL aislado, `ProveedorFalso`/
  `OcrFalso`/`ConvertidorPdfFalso` y verifica invariantes de dominio,
  presupuesto, fencing y unicidad. Las proporciones llevan IC 95 % Wilson.
- **SIGKILL real:** en Linux/POSIX el harness arranca un worker real en
  subproceso con un wrapper lento (`scripts/p6_worker_lento.py`) durante
  Extracción o Generación, lo mata con `SIGKILL` y lanza un segundo worker que
  espera el vencimiento del arriendo y completa; verifica Pasos/Contrato
  únicos, presupuesto y estados. En Windows no hay `SIGKILL`: se omite y se
  marca explícitamente.
- **No regresión y benchmark:** compara estado final, Documentos, Campos,
  Pasos, Hallazgos, Excepciones, Snapshot (hash y contenido normalizado),
  Contratos y uso entre SQLite en proceso y durable PostgreSQL + worker sobre
  los 30 Legajos `eval`; mide mediana/máximo por fase, por Paso, transacciones
  y consultas extra en tres brazos (A: SQLite en proceso; B: PostgreSQL en
  proceso; C: durable PostgreSQL + worker) con warm-up descartado.
- **Resultados medidos (22/12/2026, commit
  `12eebaeaf8761dce6af362a43bbf169556e13711`, PostgreSQL 17.12, Linux WSL2
  AMD Ryzen 7 5700U, N=3 por escenario):** 75/75 = 100.0 % escenarios
  deterministas (IC 95 % 95.1–100.0 %); 0 tareas/Pasos/Contratos/snapshots
  duplicados y 6 llamadas al Proveedor duplicadas en 2 escenarios (ventana
  at-least-once esperada); no regresión 30/30 sin diferencias
  (`diferencias_total=0`); SIGKILL real 6/6 = 100.0 % (IC 95 % 61.0–100.0 %;
  exit -9); benchmark local mediana por Legajo: SQLite 771.9 ms, PostgreSQL en
  proceso 3325.7 ms, durable PostgreSQL + worker 3658.2 ms. Smoke real P6:
  `pendiente de clave OpenCode Go`.
- **Límites:** at-least-once (no exactly-once de Proveedor; un crash en la
  ventana llamada→checkpoint puede repetir la llamada), N chico (IC Wilson
  anchos; mediana/máximo, no p95 concluyente), `ProveedorFalso` no mide costo,
  calidad ni latencia de un LLM real, medición local que no es SLA, sin alta
  disponibilidad ni failover, SIGKILL solo Linux/POSIX, defaults de
  presupuesto/reglas de demo que no son de un cliente real, y no reemplaza las
  Evaluaciones de calidad de P3 (ver [`evaluacion-durabilidad-p6.md`](evaluacion-durabilidad-p6.md)
  y [`despliegue.md`](despliegue.md)).

### Cobertura y verificación

`coverage`/`pytest-cov` no están en `.venv` ni en `[dev]`; no se agregaron
dependencias. La cobertura de los módulos nuevos es cualitativa y se apoya en:
`test_durable_api_postgres.py`, `test_durable_contrato_postgres.py`,
`test_durable_presupuesto_postgres.py`, `test_durable_reintentos_postgres.py`,
`test_otel_durable_postgres.py` (durable, API, worker, fencing, generación,
presupuesto, reintentos y OTel contra PostgreSQL real);
`test_observabilidad.py`, `test_reintentos.py`, `test_presupuesto_adaptador.py`
(unidades); `test_db_postgres.py` (migraciones, triggers, `SKIP LOCKED`,
concurrencia); y `test_harness_escenarios.py`, `test_harness_no_regresion.py`,
`test_harness_benchmark.py`, `test_harness_sigkill.py`,
`test_harness_reporte.py`, `test_harness_cli_validacion.py`,
`test_harness_dataset_completo.py` (harness). El CI ejecuta la suite completa
con PostgreSQL 17 y el job `harness-p6` en Linux; `test_compose_otel.py`,
`test_config.py`, `test_fixtures_config.py`, `test_documentacion.py` y
`test_seed.py`/`test_smoke_directo.py` cubren compose, variables P6, docs y demo.
