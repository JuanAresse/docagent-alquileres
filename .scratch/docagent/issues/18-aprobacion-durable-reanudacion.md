# 18: Compuerta de aprobación durable de P3 y Generación como tarea durable

**What to build:** En modo durable, la aprobación humana sigue siendo la de P3
—estados persistidos, Excepciones, Resoluciones humanas, `aprobar`, `rechazar`,
Snapshot aprobado inmutable y Auditoría— sin entidad ni endpoints nuevos de
P6. Cuando el procesamiento termina en `requiere_revision` o
`listo_para_aprobacion`, la tarea de procesamiento termina y no queda worker ni
arriendo retenido. Después de `aprobado`, `POST /api/legajos/{id}/contrato`
encola o se une a una tarea durable `generar_contrato`; un worker ejecuta el
Paso de Generación de P3 leyendo solo el Snapshot aprobado y la plantilla
versionada. Caídas o pedidos duplicados antes o durante la Generación producen
un solo Contrato generado.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 07 — Aprobación humana, Snapshot aprobado inmutable, gates por estado y
  Auditoría.
- 08 — Generación DOCX/PDF solo desde el Snapshot, idempotencia por
  `(snapshot, plantilla)`, Contrato generado y descargas.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] Al completar el procesamiento, la tarea queda `completada` y el Legajo en
      `requiere_revision` o `listo_para_aprobacion` según P3; no hay tarea
      activa ni arriendo mientras el Legajo espera revisión o aprobación.
- [x] Un Legajo esperando revisión o aprobación no bloquea al worker: otros
      Legajos se procesan y completan normalmente. La espera sobrevive
      reinicios de API y worker sin cambiar el estado del Legajo.
- [x] Las acciones `POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver`,
      `POST /api/legajos/{id}/aprobar` y `POST /api/legajos/{id}/rechazar`
      conservan exactamente el comportamiento de P3 en modo durable: actor
      Operador configurado, motivo obligatorio, gates 409, Snapshot inmutable
      único, rechazo terminal y Auditoría. Ningún camino de P6 ni del worker
      crea un Snapshot o pasa un Legajo a `aprobado`.
- [x] Repetir `aprobar` en `aprobado` (o aprobar con Excepciones abiertas,
      Pasos incompletos o estado incorrecto) devuelve 409 de P3 sin crear un
      segundo Snapshot ni tarea; un Legajo `rechazado` no encola Generación.
- [x] `POST /api/legajos/{id}/contrato` en modo durable:
      - en `aprobado`, encola una tarea `generar_contrato` o se une a la activa
        y espera el resultado para responder con el contrato de P3;
      - en `contrato_generado`, devuelve el Contrato existente de P3 sin crear
        tarea, archivos ni registros;
      - en cualquier otro estado devuelve 409 de P3 sin crear tarea.
- [x] Dos `POST /contrato` concurrentes sobre el mismo Legajo en `aprobado`
      crean una sola tarea activa; ambos reciben el mismo Contrato. Si el
      cliente corta, el worker completa la Generación.
- [x] El worker ejecuta la Generación de P3 únicamente desde el Snapshot
      aprobado y la plantilla versionada; persiste el Contrato generado, los
      hashes, el estado `contrato_generado` y el evento de Auditoría en la
      transacción con fencing. Un worker vencido no puede confirmar el
      Contrato.
- [x] Crash o reinicio de API/worker entre `aprobar` y `POST /contrato`: el
      Legajo sigue `aprobado` con su Snapshot y la Generación funciona al
      pedido. Crash del worker a mitad de la Generación: al vencer el arriendo
      otro worker retoma el Paso de Generación desde su inicio y produce
      exactamente un Contrato (mismos hashes, sin filas ni archivos duplicados).
- [x] Si la Generación falla (error de render, dato faltante, conversión), el
      Paso de Generación queda `fallido`, la tarea `fallida` y el Legajo sigue
      `aprobado`; un nuevo `POST /contrato` crea una tarea nueva y puede
      completar. No se crea un Contrato roto ni se pierde la aprobación.
- [x] Tests en la costura API HTTP + worker contra PostgreSQL real con
      `ProveedorFalso`/`OcrFalso` y reloj inyectado: flujo con excepción,
      resolución, aprobación, contrato y descarga; gates 409; aprobación
      duplicada; rechazo; espera sin worker; crash entre aprobación y
      generación; crash durante generación; duplicados concurrentes; fallo y
      reintento de generación. Pasan en CI.

## Cierre (2026-12-22)

**Implementación (worktree `p6-18`, rama `feat/p6-18`, base `feat/docagent-p6` `6a8cccb`):**
- `e241215` — `GeneradorContrato.generar(..., al_confirmar=...)` invoca el
  callback dentro de la transacción que registra Contrato/Paso/Auditoría (el
  worker confirma la tarea con fencing en la misma transacción);
  `GeneradorContrato.registrar_fallo_generacion` registra Paso `generacion`
  `fallido` (`generacion@1`, hash de entradas, intento incremental, error
  saneado `ErrorPaso`) + Auditoría `paso_fallido` sin tocar el estado del
  Legajo; `contrato/repositorio.py` actualiza el Paso en reintentos (intento
  nuevo) e inserta en camino feliz P3 (intento 1, contrato intacto).
- `83c4246` — `durable/worker.py`: `Worker` acepta `Procesador` y/o
  `GeneradorContrato` y `tipo` opcional; reclama `procesar_legajo` y
  `generar_contrato` (por defecto ambos si están los dos ejecutores). Generación:
  ejecuta `GeneradorContrato.generar` bajo `con_guardia` (fencing/verificación
  de arriendo al abrir la transacción, lock `FOR UPDATE` del Legajo vía
  `bloquear_legajo`), confirma tarea/intento en la misma transacción del
  Contrato o en transacción fenced si ya estaba `contrato_generado`; fallo →
  Paso `generacion` fallido + tarea fallida + Legajo `aprobado`; vencido →
  fencing sin escrituras. `durable/orquestador.py`: `encolar_generacion_contrato`
  y `generar_contrato_durable` validan estado como P3 (`aprobado` encola/une y
  espera; `contrato_generado` devuelve existente sin tarea; otro estado 409 sin
  tarea; `aprobado` sin Snapshot 409 `snapshot_no_encontrado`), serializan con
  lock de Legajo + índice único parcial; mapean fallo de tarea a `ErrorDominio`
  con código/estado P3 o `generacion_fallida` 500. `api/rutas_legajos.py` y
  `api/rutas_ui.py` usan el camino durable; `cli.py` construye el worker con
  ambos ejecutores (sirve `docagent worker` de Compose sin cambios de compose).
- `6438410` — `tests/test_durable_contrato_postgres.py` (12 tests PG: flujo
  R10→resolver→aprobar→contrato→descargas, 409 por estado, aprobación duplicada
  y rechazo terminal, espera sin arriendo/reinicio/otro Legajo en
  `requiere_revision`/`listo_para_aprobacion`/`aprobado`, concurrencia de POST,
  cliente que deja de esperar, reinicio entre aprobar y contrato, arriendo
  vencido durante Generación con worker 2+fencing, fallo de conversión y de
  dato faltante con reintento, UI durable) y ajuste del test PG de 16 para
  ejecutar la Generación con worker.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>/src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent
  pytest -q`: **`686 passed, 4 deselected, 1 warning in 587.51s (0:09:47)`** —
  incluye suite P3 SQLite y tests PG de 16 + 18.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 101 source files`**
- `git merge feat/docagent-p6`: **`Already up to date.`** (la rama base seguía
  en `6a8cccb`; `feat/p6-17` tenía commits propios aún no integrados a la base).
- Sin claves reales ni red externa; datos sintéticos.

**Límites y pendientes para 19/20/21:**
- La Generación no llama al Proveedor ni consume presupuesto: la tarea
  `generar_contrato` se crea con `limite_presupuesto_usd = NULL` y no hay
  reservas/liquidación (ledger de 19 aplica al procesamiento).
- `trace_id` de Generación sigue siendo el UUID hex de 32 caracteres del intento
  (propagado por `ContextVar` a Auditoría), sin OTel SDK/spans/carrier W3C
  (`trazas_legajo` sin uso hasta 20).
- La re-verificación inline de `resolver_excepcion` sigue siendo la de P3
  (síncrona en el request, sin tarea durable nueva), como pide el ticket; no se
  agregó entidad ni endpoints de aprobación.
- Si al integrar 17 cambia el worker/repositorio de tareas, revisar el dispatch
  de tipos y los reintentos automáticos: 18 no agrega reintentos de Generación;
  un fallo requiere un `POST /contrato` explícito posterior.
