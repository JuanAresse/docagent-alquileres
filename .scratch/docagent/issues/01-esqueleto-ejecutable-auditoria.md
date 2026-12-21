# 01: Esqueleto ejecutable: FastAPI, SQLite, Docker Compose, CI y auditoría append-only

**What to build:** Un desarrollador clona el repo y ejecuta `docker compose up --build` (o `make test` en local) y obtiene la app FastAPI con `GET /api/health` (200 sin depender de la base) y `GET /api/ready` (200 con la base disponible, 503 si no), la base SQLite migrada al arrancar y un módulo de **Auditoría** append-only con cadena de hashes por legajo que otros módulos puedan usar desde ya. El repo queda con paquete Python instalable, configuración validada por entorno, CI de lint/tipos/tests y README de arranque. Contexto: `.scratch/docagent/spec.md`, ADR 0007 y ADR 0008.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] Paquete Python instalable `docagent` (Python ≥ 3.12) con FastAPI, Pydantic v2 y `pydantic-settings`; configuración validada al arrancar con los valores por defecto de la spec y ejemplo de entorno versionado (`.env.example`) que documenta todas las variables; `.env`, `.env.local` y `.env.*.local` ignorados por git.
- [x] `docker compose up --build` levanta un servicio `app` con la base SQLite en un volumen y healthcheck; `GET /api/health` responde 200 sin base y `GET /api/ready` responde 200 con base disponible y 503 si no.
- [x] Infraestructura de migraciones versionadas que se aplica al arrancar (o con comando documentado) y crea las tablas base, incluida la de eventos de auditoría.
- [x] Módulo de Auditoría con interfaz `registrar(legajo_id, tipo_evento, actor, payload)` (solo inserción, encadena el hash del evento anterior del legajo, JSON canónico con claves ordenadas, y actualiza en la misma transacción el ancla del Legajo: hash del último evento y cantidad de eventos), `eventos(legajo_id)` ordenado y `verificar_integridad(legajo_id)` que recalcula la cadena y la compara contra el ancla, devolviendo válido/inválido y detalle.
- [x] Triggers de la base rechazan `UPDATE` y `DELETE` sobre eventos de auditoría; el test altera la base saltando el trigger y comprueba que `verificar_integridad` detecta la modificación de un evento, el borrado de un evento intermedio y el borrado de los últimos eventos (ancla).
- [x] Tests de health/ready (con y sin base), de auditoría (orden, encadenamiento, manipulación detectada, payload canónico) y de configuración; corren sin Docker con SQLite y directorios temporales.
- [x] Workflow de GitHub Actions definido para `ruff`, `mypy` y `pytest`; los mismos comandos pasan en local vía `make lint` y `make test` (el verde en remoto se verifica en Fase B, cuando exista el repo en GitHub).
- [x] README inicial con propósito, requisitos, quickstart (`docker compose up`, `make test`), y `LICENSE` MIT ya presente; sin claves, rutas locales ni PII.

## Comments

### 2026-12-21 — Implementación (Fase B)

Cerrado en la rama `ticket/01-esqueleto-auditoria` (con `feat/docagent-v1` incluida en su historia).

- Código y tests: `2b6923c` — `feat: esqueleto ejecutable con settings, SQLite/WAL, auditoría, API y CLI`.
- Docker, Compose, Makefile, CI y README: `cf330d5` — `build: Docker Compose, Makefile, CI y README de arranque`.

Evidencia local (Windows, Python 3.13.0 en `.venv`, Docker 29.1.3 / Compose v2.40.3, 2026-12-21):

- `.venv\Scripts\python -m pytest` → `100 passed, 1 warning in 6.04s` (el warning es una deprecación de terceros de `starlette.testclient` sobre `httpx`; no afecta el resultado). Los tests usan SQLite y `tmp_path`, sin red externa y con reloj inyectado.
- `.venv\Scripts\ruff check .` → `All checks passed!`
- `.venv\Scripts\mypy` → `Success: no issues found in 21 source files` (estricto sobre `src/`).
- `make` no está instalado en el host Windows: no se ejecutó el binario `make`; sus targets equivalen a los comandos anteriores y a `docker compose`, documentados en README («Desarrollo local»).
- `docker compose config --quiet` → exit 0.
- `docker compose up --build -d` → imagen `docagent:local` construida; `docagent-app-1` `Up (healthy)` en `0.0.0.0:8000->8000/tcp`; `GET /api/health` → 200 `{"estado":"ok","servicio":"docagent"}`; `GET /api/ready` → 200 `{"estado":"ok","base":"ok"}`; `docker compose exec app id` → `uid=10001(docagent) gid=10001(docagent)`; dentro del contenedor la base quedó en WAL con tablas `migraciones`, `eventos_auditoria`, `anclas_auditoria` y triggers `eventos_auditoria_sin_update` / `eventos_auditoria_sin_delete`, y el archivo `0001_auditoria.sql` quedó empaquetado en el wheel instalado. Tras `docker compose restart app`, `/api/ready` volvió a responder 200 y el log mostró `migraciones_aplicadas: []` (idempotencia). `docker compose down -v` dejó 0 contenedores `docagent`, sin red ni volumen `docagent_docagent_var`.
- CI (`.github/workflows/ci.yml`): definido para Python 3.12 con `pip install -e ".[dev]"`, `ruff check .`, `mypy` y `pytest` en push y pull request; no se ejecutó en GitHub porque el remoto todavía no está publicado (Fase B).

Notas para los tickets 02+:

- Migración nueva como `src/docagent/db/migraciones_sql/0002_<nombre>.sql` (no editar la 0001: se valida el SHA-256 aplicado). `docagent migrate` y el arranque de la app aplican las pendientes.
- Escrituras con `BaseDatos.transaccion()` (`BEGIN IMMEDIATE`, anidable con `SAVEPOINT` en el mismo hilo); lecturas consistentes de varias consultas con `BaseDatos.lectura()`. `Auditoria.registrar(...)` se compone con una transacción externa.
- `eventos_auditoria.legajo_id` y `anclas_auditoria.legajo_id` son `TEXT` sin FK a `legajos` (la tabla aún no existe); `Auditoria` acepta `str | int` y normaliza a texto.
- Routers nuevos: `Depends(obtener_servicios)` expone `settings`, `db`, `reloj` y `auditoria`; los errores derivados de `ErrorDominio` (`ErrorConflicto` 409, `ErrorValidacionDominio` 422, `ErrorNoEncontrado` 404, `ErrorNoDisponible` 503) se traducen al envelope `{"codigo", "mensaje", "detalles"?}`.
- Límite documentado (ADR 0008): `verificar_integridad` detecta alteraciones y borrados hechos saltando los triggers, pero no una reescritura coherente de eventos + ancla por alguien con control total del archivo SQLite. Uvicorn mantiene sus líneas de arranque/acceso en texto; los logs de la app son JSON y redactan `OPENCODE_API_KEY`.
