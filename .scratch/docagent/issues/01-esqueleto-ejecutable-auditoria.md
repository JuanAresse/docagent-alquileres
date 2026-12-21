# 01: Esqueleto ejecutable: FastAPI, SQLite, Docker Compose, CI y auditoría append-only

**What to build:** Un desarrollador clona el repo y ejecuta `docker compose up --build` (o `make test` en local) y obtiene la app FastAPI con `GET /api/health` (200 sin depender de la base) y `GET /api/ready` (200 con la base disponible, 503 si no), la base SQLite migrada al arrancar y un módulo de **Auditoría** append-only con cadena de hashes por legajo que otros módulos puedan usar desde ya. El repo queda con paquete Python instalable, configuración validada por entorno, CI de lint/tipos/tests y README de arranque. Contexto: `.scratch/docagent/spec.md`, ADR 0007 y ADR 0008.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] Paquete Python instalable `docagent` (Python ≥ 3.12) con FastAPI, Pydantic v2 y `pydantic-settings`; configuración validada al arrancar con los valores por defecto de la spec y ejemplo de entorno versionado (`.env.example`) que documenta todas las variables; `.env`, `.env.local` y `.env.*.local` ignorados por git.
- [ ] `docker compose up --build` levanta un servicio `app` con la base SQLite en un volumen y healthcheck; `GET /api/health` responde 200 sin base y `GET /api/ready` responde 200 con base disponible y 503 si no.
- [ ] Infraestructura de migraciones versionadas que se aplica al arrancar (o con comando documentado) y crea las tablas base, incluida la de eventos de auditoría.
- [ ] Módulo de Auditoría con interfaz `registrar(legajo_id, tipo_evento, actor, payload)` (solo inserción, encadena el hash del evento anterior del legajo, JSON canónico con claves ordenadas, y actualiza en la misma transacción el ancla del Legajo: hash del último evento y cantidad de eventos), `eventos(legajo_id)` ordenado y `verificar_integridad(legajo_id)` que recalcula la cadena y la compara contra el ancla, devolviendo válido/inválido y detalle.
- [ ] Triggers de la base rechazan `UPDATE` y `DELETE` sobre eventos de auditoría; el test altera la base saltando el trigger y comprueba que `verificar_integridad` detecta la modificación de un evento, el borrado de un evento intermedio y el borrado de los últimos eventos (ancla).
- [ ] Tests de health/ready (con y sin base), de auditoría (orden, encadenamiento, manipulación detectada, payload canónico) y de configuración; corren sin Docker con SQLite y directorios temporales.
- [ ] Workflow de GitHub Actions definido para `ruff`, `mypy` y `pytest`; los mismos comandos pasan en local vía `make lint` y `make test` (el verde en remoto se verifica en Fase B, cuando exista el repo en GitHub).
- [ ] README inicial con propósito, requisitos, quickstart (`docker compose up`, `make test`), y `LICENSE` MIT ya presente; sin claves, rutas locales ni PII.
