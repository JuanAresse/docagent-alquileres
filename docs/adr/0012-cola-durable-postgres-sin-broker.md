# 0012 — Modo durable con PostgreSQL del pipeline y worker propio, sin broker externo

**Estado:** aceptado en Fase A (21/12/2026), integrado como ADR 0012 de DocAgent e implementado en P6 (tickets 16–22, 22/12/2026); corresponde a P6 y no a la Fase B de P3 (`src/docagent/durable/`, `docker-compose.yml`).

## Contexto

P3 v1 usa SQLite en archivo y ejecuta el pipeline dentro del proceso de la
FastAPI (ADR 0006 y 0007 de P3), con estado persistido por `Paso`. P6 necesita
que el procesamiento y la generación sobrevivan caídas de API/worker, que
varios workers concurrentes no ejecuten la misma tarea, reintentos con backoff,
espera humana sin worker retenido, presupuesto con reservas atómicas y contexto
OTel persistido. El stack objetivo ya contempla Python/FastAPI + base
(PostgreSQL/SQLite) + Docker Compose; el programa no quiere infraestructura
pesada ni un repo nuevo.

## Decisión

P6 agrega un **modo durable** (`DOCAGENT_EJECUCION=durable`) que usa
**PostgreSQL como almacén único** del pipeline y un worker propio en el mismo
paquete `docagent`. Las tablas de tareas durables, intentos, reservas y traza
del legajo viven en ese PostgreSQL junto con las tablas de dominio de P3. Los
workers toman trabajo con `FOR UPDATE SKIP LOCKED`, arriendo con heartbeat y
época de fencing (ADR 0013). No se agrega Temporal, Celery, Redis,
RabbitMQ ni otro broker.

El **modo en proceso** de P3 (`DOCAGENT_EJECUCION=en_proceso`, SQLite, sin
worker) se conserva para sus tests y demo rápida; no ofrece garantías de P6. El
`docker compose up` de DocAgent en modo durable suma PostgreSQL y worker.

## Alternativas consideradas

- **Temporal:** aporta workflows durables, retries, timers y señales, pero un
  Temporal self-hosted suma Temporal Server, PostgreSQL propio (`temporal` y
  `temporal_visibility`), UI, esquema, shards fijos, upgrades de a una versión
  menor, backups y monitoreo. Es desproporcionado para un pipeline de pasos
  lineales que ya tiene PostgreSQL y estado persistido por Paso; además cambia
  el modelo de ejecución de P3. Se reconsidera si el producto necesitara
  workflows ramificados, versionado de workflows o timers largos.
- **Celery + Redis/RabbitMQ (o PGMQ):** requiere broker y workers; con
  `acks_late` igual puede ejecutar una tarea dos veces al morir el worker, así
  que no elimina idempotencia, checkpoints ni ledger. Redis con persistencia por
  defecto puede perder tareas y el `visibility_timeout` (1 h por defecto) no es
  el arriendo de P6. Suma otro sistema y configuración.
- **FastAPI `BackgroundTasks`:** corre in-process después de la respuesta; no
  documenta persistencia, replay ni reintentos. No sobrevive al reinicio del
  proceso ni coordina workers.
- **SQLite como cola durable:** admite un solo escritor a la vez incluso en WAL
  (mismo host, sin filesystem de red), no tiene `SKIP LOCKED` y complica
  concurrencia/fencing. Se mantiene para el modo en proceso; el modo durable
  exige PostgreSQL.
- **Cola en un PostgreSQL separado del de dominio:** agrega un segundo almacén y
  rompe la atomicidad entre tarea, `Paso`, uso, auditoría y estado del `Legajo`.
  Un solo PostgreSQL permite la transacción con fencing de ADR 0013.

## Consecuencias

- El `docker compose up` de P6 tiene `db` (PostgreSQL con versión fijada,
  healthcheck y volumen), `api` y `worker`; agrega un servicio local gratuito,
  no un servicio pago. 13/14 y ADR 0007 de P3 se actualizan en 22 para
  documentar ambos modos.
- P6 debe portar migraciones, restricciones y triggers de P3 a PostgreSQL y
  correr los tests de P3 también contra PostgreSQL (16); los tests SQLite de
  P3 deben seguir verdes en modo en proceso.
- El sondeo periódico y las transacciones extra agregan overhead; se mide en el
  reporte de 21. Si el volumen futuro lo justifica, se puede evaluar otro
  motor, pero no ahora.
- El costo operativo no es cero: PostgreSQL pasa a ser almacén crítico del modo
  durable (backup/volumen documentados en el runbook); sin SLA ni HA en v1.

**Evidencia:** `../research.md` (PostgreSQL `SKIP LOCKED`, SQLite, Celery,
Temporal, FastAPI, Compose).
