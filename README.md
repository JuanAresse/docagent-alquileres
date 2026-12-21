# DocAgent — ingreso documental agéntico para alquileres

Pipeline con estado que convierte una carpeta de documentos de un postulante
(DNI, recibo de sueldo y contrato de alquiler) en un **Legajo** verificado y un
**Contrato generado** listo para revisión humana: extracción estructurada con
evidencia, verificación determinística, bandeja de excepciones y auditoría
append-only con cadena de hashes.

> **Estado: Fase B — ticket 01 (esqueleto ejecutable) implementado.**
> El repositorio ya trae el paquete instalable, la app FastAPI con
> `/api/health` y `/api/ready`, la base SQLite con migraciones, el módulo de
> Auditoría, Docker Compose, Makefile y CI. Los tickets 02–22 (recepción,
> pipeline, OCR/Proveedor, verificación, HITL, snapshot, generación de
> contrato, dataset, evaluación, seed, runbook y extensión long-running P6)
> están pendientes; ver [`.scratch/docagent/issues/`](.scratch/docagent/issues/).
>
> **Solo datos sintéticos.** La demo es de un único Operador sin autenticación
> real y no debe usarse con documentos de personas reales (ADR 0005). Licencia
> MIT.

## Qué incluye este ticket

- Paquete Python instalable `docagent` (layout `src/`, Python ≥ 3.12) con
  FastAPI, Pydantic v2, `pydantic-settings`, Jinja2, httpx y
  `python-multipart`; dependencias de desarrollo: pytest, ruff y mypy.
- Configuración validada al arrancar con los valores por defecto de la spec y
  ejemplo versionado [`.env.example`](.env.example). `OPENCODE_API_KEY` es un
  secreto opcional: nunca aparece en `repr`, serializaciones, logs ni errores.
- Base SQLite en modo WAL con migraciones SQL versionadas, tabla de control
  `migraciones`, checksum por archivo y transacciones componibles. El arranque
  de la app migra la base (o se ejecuta `docagent migrate`).
- Módulo de **Auditoría** append-only por legajo (ADR 0008): encadena hashes
  SHA-256 sobre JSON canónico, actualiza el ancla del legajo en la misma
  transacción y verifica integridad detectando alteraciones y borrados; triggers
  SQLite rechazan `UPDATE` y `DELETE`.
- App FastAPI con factory e inyección de dependencias (settings, base, reloj y
  auditoría), endpoints `GET /api/health` y `GET /api/ready`, errores de dominio
  con códigos estables y logging JSON con redacción de secretos.
- `Dockerfile` (usuario no root, healthcheck) + `docker-compose.yml` con volumen
  para `var/`, `Makefile` y workflow de GitHub Actions con ruff, mypy y pytest.
- CLI `docagent`: por ahora `serve` y `migrate` (`docagent --version` también).

## Requisitos

- **Docker** con Docker Compose v2 (camino recomendado para levantar la app).
- **Python ≥ 3.12** y `pip` para desarrollo local y tests. El CI corre en
  Python 3.12; el desarrollo local se probó con Python 3.13.
- `make` es opcional: el Makefile solo envuelve los comandos que se muestran
  abajo. En Windows sin `make`, usar los equivalentes de PowerShell.

No se necesita `tesseract` ni LibreOffice en el host: el OCR y la conversión
DOCX→PDF se incorporan a la imagen Docker en los tickets de Extracción y
Generación (por ahora la imagen es `python:3.12-slim` + el paquete).

## Inicio rápido con Docker Compose

```bash
docker compose up --build -d
docker compose ps
curl -s http://localhost:8000/api/health
curl -s http://localhost:8000/api/ready
docker compose logs -f app
docker compose down
```

En PowerShell:

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/api/health
Invoke-RestMethod http://localhost:8000/api/ready
docker compose logs -f app
docker compose down
```

- El servicio `app` expone el puerto **8000** y su healthcheck consulta
  `GET /api/ready` con `python -m docagent.healthcheck`.
- La base SQLite y el directorio de datos viven en `/app/var` sobre el volumen
  nombrado `docagent_var` (el proyecto Compose se llama `docagent`), de modo que
  sobreviven a `docker compose down`. `docker compose down -v` borra el volumen.
- El compose no define claves: usa `DOCAGENT_PROVEEDOR=falso` (determinista, sin
  red). Para el Proveedor real se suman las variables `OPENCODE_*` cuando exista
  soporte (tickets 10 y 12); el diseño no activa credenciales por sí solo.

## Desarrollo local (sin Docker)

Con `make` (Linux/macOS/WSL):

```bash
make install   # crea .venv e instala el paquete en modo editable con [dev]
make test      # pytest
make lint      # ruff check . && mypy
make migrate   # docagent migrate
make up        # docker compose up --build -d
make down      # docker compose down
```

En Windows PowerShell sin `make`:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check .
.\.venv\Scripts\mypy
.\.venv\Scripts\python -m docagent migrate
.\.venv\Scripts\python -m docagent serve --port 8000
```

En Linux/macOS los ejecutables del entorno quedan en `.venv/bin/` en lugar de
`.venv\Scripts\`. El entry point instalado es `docagent` (`docagent serve`,
`docagent migrate`, `docagent --version`); `python -m docagent` es equivalente.

## API actual

| Método y ruta | Éxito | Fallo |
|---|---|---|
| `GET /api/health` | `200 {"estado": "ok", "servicio": "docagent"}`; no consulta la base | — |
| `GET /api/ready` | `200 {"estado": "ok", "base": "ok"}` si la base responde y está migrada | `503 {"codigo": "base_no_disponible", "mensaje": "..."}` |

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

## Configuración

Todas las variables están documentadas en [`.env.example`](.env.example).
Prioridad: variables de entorno > `.env.local` > `.env` > valores por defecto.
`.env`, `.env.local` y `.env.*.local` están ignorados por git.

| Variable | Valor por defecto | Descripción |
|---|---|---|
| `DOCAGENT_DB_URL` | `sqlite:///./var/docagent.db` | URL de la base. En v1 solo `sqlite:///<ruta-de-archivo>`. |
| `DOCAGENT_DATA_DIR` | `./var/datos` | Directorio de datos de la demo; se crea al arrancar. |
| `DOCAGENT_PROVEEDOR` | `falso` | `falso` (determinista) u `opencode-go` (se usa en tickets posteriores). |
| `OPENCODE_GO_BASE_URL` | `https://opencode.ai/inference/go/openai/v1` | Base URL compatible OpenAI del Proveedor real. |
| `OPENCODE_API_KEY` | vacía (ausente) | Secreto opcional del Proveedor real. Nunca se imprime, loguea ni persiste. |
| `DOCAGENT_MODELO_CLASIFICACION` | `deepseek-v4.1-flash` | Modelo para Clasificación. |
| `DOCAGENT_MODELO_EXTRACCION` | `deepseek-v4.1-flash` | Modelo para Extracción. |
| `DOCAGENT_OPERADOR` | `operador-demo` | Operador activo en modo demo. |
| `DOCAGENT_PRESUPUESTO_USD_CORRIDA` | `3.00` | Tope de presupuesto estimado por corrida (USD). |
| `DOCAGENT_PRESUPUESTO_USD_LEGAJO` | `0.25` | Tope de presupuesto estimado por legajo (USD); no puede superar el de corrida. |
| `DOCAGENT_MAX_TAMANO_ARCHIVO_MB` | `20` | Tamaño máximo por archivo admitido en la carga (MB). |

La configuración se valida al arrancar (presupuestos positivos, tamaño entero
positivo, proveedor conocido, URL http(s), URL sqlite con archivo). Un error
de configuración en la CLI sale con código 2 e informa variable y motivo sin
repetir valores recibidos que puedan ser secretos.

## Base de datos, migraciones y auditoría

- **Motor:** SQLite por archivo en modo WAL (`src/docagent/db/base_datos.py`),
  detrás de la fábrica `crear_base_datos(url)`. El SQL de dominio es portable;
  PostgreSQL queda para más adelante cambiando `DOCAGENT_DB_URL` cuando exista
  el backend (ADR 0007). Hoy una URL que no sea `sqlite:///` falla con un
  mensaje claro.
- **Migraciones:** archivos `NNNN_nombre.sql` en
  `src/docagent/db/migraciones_sql/`, aplicados en orden por
  `BaseDatos.aplicar_migraciones()`. La tabla `migraciones` guarda versión,
  nombre, SHA-256 del archivo y fecha de aplicación. Editar una migración ya
  aplicada o tener una versión desconocida hace fallar la migración
  (`ErrorMigracion`): los cambios de esquema se agregan como archivo nuevo.
  La app aplica las pendientes al arrancar; `docagent migrate` hace lo mismo
  desde la CLI.
- **Transacciones:** `BaseDatos.transaccion()` abre `BEGIN IMMEDIATE` y
  confirma o revierte al salir; anidada dentro de otra transacción del mismo
  hilo usa `SAVEPOINT`, así un módulo puede componerse con la transacción de
  otro. `BaseDatos.lectura()` abre una transacción de lectura con snapshot
  consistente para verificar varias consultas (p. ej. eventos + ancla) sin
  tomar lock de escritura. `BaseDatos.conexion()` abre una conexión autocommit
  para lecturas o DDL puntual.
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

1. Agregar una migración nueva `src/docagent/db/migraciones_sql/0002_....sql`
   (nunca editar la 0001 ya aplicada).
2. Usar `BaseDatos.transaccion()` para escrituras multi-sentencia y pasar la
   misma transacción (de forma implícita por anidamiento) a
   `Auditoria.registrar(...)` para que el estado de dominio y sus eventos sean
   atómicos.
3. Sumar routers FastAPI con `Depends(obtener_servicios)` (expone `settings`,
   `db`, `reloj` y `auditoria`) y lanzar errores derivados de `ErrorDominio`
   con códigos estables.

## Estructura del repositorio

```text
src/docagent/
  __init__.py            versión del paquete
  __main__.py            python -m docagent
  cli.py                 docagent serve | migrate
  config.py              Settings (pydantic-settings) y validaciones
  reloj.py               reloj inyectable en UTC
  canonico.py            JSON canónico y SHA-256 compartidos
  logging_json.py        logging JSON con redacción de secretos
  healthcheck.py         sonda para Docker
  dominio/errores.py     ErrorDominio, ErrorConflicto, ErrorValidacionDominio, ...
  db/                    BaseDatos SQLite (WAL), migraciones y URL
    migraciones_sql/0001_auditoria.sql
  auditoria/             Auditoria, EventoAuditoria, ResultadoIntegridad
  api/                   create_app, dependencias, errores, rutas de salud
tests/                   pytest sin red, con SQLite y directorios temporales
docs/adr/                decisiones de arquitectura
.scratch/docagent/       especificación y tickets
```

## Tests, lint y CI

```bash
.venv/bin/python -m pytest     # o: .venv\Scripts\python -m pytest en Windows
.venv/bin/ruff check .
.venv/bin/mypy
```

- Los tests por defecto no usan red externa, corren con SQLite y directorios
  temporales (`tmp_path`) y reloj inyectado. Los marcadores `integracion` y
  `real` están reservados para adaptadores externos (Tesseract, LibreOffice,
  OpenCode Go) en tickets posteriores.
- `ruff` y `mypy` (modo estricto sobre `src/`) se ejecutan también en el
  workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) en cada push
  y pull request, con Python 3.12.

## Datos sintéticos y privacidad

- Todo el desarrollo, los tests y la demo usan **datos sintéticos**; no hay PII
  real ni claves en el repositorio.
- Los logs de la aplicación son JSON estructurado (una línea por evento con
  `ts`, `nivel`, `logger`, `mensaje`, `datos` y `excepcion` cuando corresponde)
  y redactan cualquier aparición de `OPENCODE_API_KEY`, incluidos tracebacks;
  uvicorn conserva sus líneas de arranque y acceso en texto. Los errores de
  validación no repiten los valores recibidos.
- La Auditoría guarda referencias, hashes, estados y conteos, no valores de
  campos personales.
- La v1 no tiene autenticación real: hay un único Operador configurado por
  entorno (`DOCAGENT_OPERADOR`). No exponer la demo a Internet ni cargar
  documentos reales.

## Documentación

- Especificación: [`.scratch/docagent/spec.md`](.scratch/docagent/spec.md)
- Tickets: [`.scratch/docagent/issues/`](.scratch/docagent/issues/)
- Glosario: [`GLOSSARY.md`](GLOSSARY.md)
- Decisiones (ADRs): [`docs/adr/`](docs/adr/)
- Convenciones para agentes: [`AGENTS.md`](AGENTS.md)
- Ejemplo de entorno: [`.env.example`](.env.example)
- Licencia MIT: [`LICENSE`](LICENSE)
