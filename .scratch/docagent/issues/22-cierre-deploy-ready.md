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

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [ ] README de DocAgent actualizado (ES + resumen EN si corresponde): qué
      aporta P6, resultados medidos con N/condiciones, límites honestos
      (at-least-once, posibles llamadas duplicadas al Proveedor, N chico,
      overhead local, no es SLA), y comandos para demo durable, harness,
      pruebas y smoke real opcional. Los resultados de P3 (extracción,
      verificación, straight-through, contrato) siguen en su lugar y enlazados.
- [ ] ADRs de P6 renumerados e integrados en `docs/adr/` de DocAgent a
      continuación de los de P3 (hoy 0001–0011), sin colisionar; términos de
      `glossary.md` agregados a `GLOSSARY.md` en una sección de durabilidad;
      diagrama de arquitectura con API, PostgreSQL (tablas P6 + dominio P3),
      worker, colector opcional y los flujos de procesamiento, compuerta humana
      y generación.
- [ ] Runbook actualizado (`docs/despliegue.md` y/o sección P6): diferencia
      entre `DOCAGENT_EJECUCION=durable` (PostgreSQL + worker, demo P6) y
      `en_proceso` (SQLite, sin garantías P6); variables; volumen/backup de
      PostgreSQL; cómo ver una tarea, matar/reiniciar worker, interpretar
      tareas `fallida`/`presupuesto_agotado`, reservas no liquidadas y reintento
      explícito; cómo habilitar el colector OTel; qué comando queda pendiente
      si no hay `OPENCODE_API_KEY`.
- [ ] Compose de DocAgent en modo durable: `db` (PostgreSQL con versión fijada,
      healthcheck y volumen), `api` y `worker` sanos, colector OTel opcional por
      perfil. `docker compose up` + `make seed` (o comandos equivalentes)
      permiten recorrer un legajo sintético: carga → procesamiento →
      excepción → resolución → aprobación → contrato → descarga, y matar el
      worker a mitad de un Paso para ver la recuperación. Guion de demo de 2–3
      minutos listo para sumar al video de P3 (la grabación es del owner).
- [ ] `.env.example` documenta todas las variables P6 sin secretos; no hay
      claves, PII real ni datos de clientes versionados; logs y errores
      saneados.
- [ ] CI con PostgreSQL real: suite P3 existente (SQLite) + suite P6 (fallas
      deterministas, muerte real con `SIGKILL`, no regresión, privacidad OTel),
      `ruff`, `mypy` y reporte reproducible; cobertura de módulos nuevos ≥80 %
      o justificación explícita. `/code-review` de Estándares y Spec sin
      hallazgos abiertos.
- [ ] El cierre declara explícitamente lo que P6 no demuestra: no es
      exactly-once de Proveedor, no es un SLA de producción ni alta
      disponibilidad, no reemplaza las Evaluaciones de calidad de P3; los
      defaults de presupuesto/reglas de demo no son valores de cliente real.
