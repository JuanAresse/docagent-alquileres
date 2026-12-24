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

**Status:** resolved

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

## Corrección revisión Codex (2026-12-22)

Revisión independiente en `workstreams/p6-long-running/notes/codex-review-18.md`:
dos hallazgos P2 confirmados contra el repo y corregidos.

- **P2 temporales huérfanos tras crash** (`ed81e5c`): `GeneradorContrato`
  limpia dentro de la transacción fenced (con lock del Legajo, y también en la
  transacción de fallo) los `.tmp` huérfanos de intentos previos con el patrón
  exacto de `_crear_temporal` (`.contrato.docx.*.tmp` / `.contrato.pdf.*.tmp`)
  en el directorio de la versión del Legajo, nunca archivos publicados ni fuera
  de `data_dir`; el temporal del intento actual se limpia en todos los caminos
  de salida del proceso vivo. Límite documentado en `generar`: un worker zombie
  que cree un temporal después de perder el arriendo y muera antes de su
  `finally` podría dejar un `.tmp` si el Contrato ya fue publicado por el
  ganador, pero nunca borra ni pisa los archivos publicados del ganador.
- **P2 fecha de emisión inestable entre intentos** (`ed81e5c`): migración PG
  append-only `0014_generacion_fecha_emision.sql` (columna
  `tareas_durables.fecha_emision DATE`; 0012/0013 son de 17); el encolado de
  `generar_contrato` fija la fecha con el reloj inyectado y todos los intentos/
  reclamos de esa tarea la reutilizan en `GeneradorContrato.generar(...,
  fecha_emision=...)` y en `registrar_fallo_generacion`/hash de entradas. Un
  `POST /contrato` explícito tras fallo crea tarea nueva con la fecha vigente.
- **Tests** (`871a894`): PG deterministas para crash tras crear temporales
  (worker 2 limpia huérfanos, completa con archivos correctos, worker vencido
  no toca tablas ni archivos del ganador, no limpia otros legajos ni fuera de
  `data_dir`), cruce de medianoche con arriendo vencido (mismos hashes DOCX/PDF,
  misma `fecha_emision`, un Contrato) y reintento explícito con fecha nueva;
  además el fallo de conversión limpia huérfanos previos. `test_db_postgres`
  valida la columna y las versiones de migración descubiertas.

**Evidencia de la corrección (2026-12-22, Windows, `.venv` principal,
`PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`):**
- Suite dirigida `pytest -q tests/test_durable_contrato_postgres.py
  tests/test_durable_api_postgres.py tests/test_contrato_api.py
  tests/test_contrato_plantilla.py tests/test_db_postgres.py`:
  **`54 passed, 1 warning in 263.78s (0:04:23)`**.
- Suite completa `pytest -q` (con `DOCAGENT_TEST_POSTGRES_URL`): se corrió dos
  veces; en ambas **`688 passed, 1 failed, 4 deselected`** (603.38s y 558.56s)
  con un fallo transitorio distinto por corrida de conexión local Windows
  `psycopg.OperationalError: Address already in use (0x00002740/10048)` al abrir
  una conexión al PostgreSQL de pruebas (no de lógica: ambos tests pasaron
  después en la suite dirigida y el primero también en rerun aislado).
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**
  (tras merge con 17).
- **Merge con `feat/docagent-p6` (`ed2aae5`, ticket 17):** commit de merge
  `1f893d1`; conflictos resueltos preservando reintentos/backoff/estados de 17
  en `modelos.py`, `repositorio.py`, `worker.py`, `ayudas_durable.py` y
  `test_db_postgres.py` junto con el dispatch por `TipoTarea`, la fecha de
  emisión estable y la limpieza de temporales de 18. Migraciones aplicadas
  `[1..14]` (0012/0013 de 17, `0014_generacion_fecha_emision.sql` de 18).
- Post-merge, tests relevantes:
  - `tests/test_durable_contrato_postgres.py tests/test_db_postgres.py`:
    **`23 passed, 1 warning in 190.96s`**.
  - `tests/test_durable_api_postgres.py tests/test_durable_reintentos_postgres.py
    tests/test_reintentos.py tests/test_contrato_api.py
    tests/test_contrato_plantilla.py`: **`49 passed, 1 warning`** y un fallo
    transitorio de conexión Windows `WSAEADDRINUSE` en un hilo de polling;
    `test_error_ocr_transitorio_reintenta_extraccion_y_reutiliza_cache_proveedor`
    pasó aislado (**`1 passed in 12.04s`**).
  - `tests/test_cli.py tests/test_config.py tests/test_proveedor_falso.py
    tests/test_proveedor_opencode.py tests/test_aprobacion_api.py` + los 3 tests
    nuevos de corrección: **`175 passed, 1 warning in 59.45s`**.
- Sin claves reales ni red externa; datos sintéticos.

## Corrección re-revisión Codex r2 (2026-12-22)

Re-revisión en `workstreams/p6-long-running/notes/codex-review-18-r2.md`:
dos P2 válidos en la limpieza de `GeneradorContrato`, corregidos con tests
primero.

- **P2 limpieza fuera de fencing podía borrar archivos confirmados del
  ganador** (`fb3ea7b`): se eliminó `_limpiar_archivos(escritos)` tras el
  rollback sin locks. Ante fallo de transacción o de COMMIT, la limpieza corre
  en una nueva transacción bajo el mismo `con_guardia` del worker y con
  `bloquear_legajo`; si el fencing rechaza (arriendo vencido) no borra nada y
  el reemplazo se encarga; si existe Contrato confirmado (estado
  `contrato_generado` o fila en `contratos_generados`) no borra archivos. Solo
  elimina `contrato.docx`/`contrato.pdf` dentro de `data_dir`; registra y
  suprime errores de limpieza para no enmascarar el error original (probado con
  fallo de COMMIT y con limpieza que lanza excepción).
- **P2 publicados sin fila no se limpiaban si fallaba la recuperación**
  (`fb3ea7b`): `registrar_fallo_generacion` verifica dentro de la transacción
  fenced con lock del Legajo que no exista Contrato confirmado que referencie
  esos paths y, si no lo hay, limpia también `contrato.docx`/`contrato.pdf` no
  confirmados además de los `.tmp` huérfanos; si hay Contrato confirmado nunca
  borra. Log `archivos_generacion_limpiados` sin PII; el evento `paso_fallido`
  ya se registra vía Auditoría.
- **Tests** (`9c5379d`): PG deterministas para (a) worker 1 publica y su tx
  falla/rollback, queda pausado y vencido, worker 2 publica y confirma su
  Contrato, worker 1 reanuda → archivos del ganador intactos, mismas descargas y
  hashes, fencing rechazado; (b) mismo fallo sin ganador → publicados no
  confirmados borrados y reintento sano completa; (c) publicados sin fila +
  `.tmp` huérfanos y recuperación que falla en conversión → sin huérfanos,
  Legajo `aprobado`, Paso `generacion` fallido, tarea fallida y reintento sano
  publica correctamente; (d) fallo sobre Contrato confirmado no borra archivos;
  (e) fallo de COMMIT limpia no confirmados y un error de limpieza no enmascara
  el error original.

**Evidencia r2 (2026-12-22, Windows, `.venv` principal,
`PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`):**
- Suite dirigida `pytest -q tests/test_durable_contrato_postgres.py
  tests/test_contrato_api.py tests/test_contrato_plantilla.py
  tests/test_contrato_ui.py`: **`47 passed, 1 warning in 284.74s (0:04:44)`**.
- Tests nuevos de la corrección (5): **`5 passed, 1 warning in 61.88s`**.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**
- Suite completa `pytest -q` (con `DOCAGENT_TEST_POSTGRES_URL`):
  **`738 passed, 3 failed, 4 deselected, 4 warnings in 771.67s (0:12:51)`**;
  los 3 fallos fueron transitorios de conexión local Windows
  `psycopg.OperationalError: Address already in use (0x00002740/10048)` en tests
  distintos, no de lógica, y los 3 pasaron aislados:
  **`3 passed, 1 warning in 27.05s`**.
- `git merge feat/docagent-p6`: **`Already up to date.`** (incluye ticket 17).

## Corrección revisión Codex r3 (2026-12-22)

Tercera revisión en `workstreams/p6-long-running/notes/codex-review-18-r3.md`:
tres P2 confirmados y corregidos con TDD.

- **P2 no sobrescribir Paso completado si hay Contrato confirmado**
  (`17996a9`, `0aa1e5c`): `registrar_fallo_generacion(...)` devuelve `bool` y,
  si dentro de la transacción con lock existe Contrato confirmado (estado
  `contrato_generado` o fila en `contratos_generados`), es no-op de dominio
  (`False`): no toca fila `pasos`, no audita `paso_fallido`, no borra archivos y
  no invoca `al_confirmar`. El worker no marca la tarea fallida y devuelve
  resultado fencing/no-op. Test ampliado verifica Paso completado con mismo
  `resultado`/`intento`/`hash_entradas`, sin evento `paso_fallido`, tarea y
  Auditoría intactas, archivos/hashes y descargas íntegros.
- **P2 preservar `detalles` estructurados en respuestas durables**
  (`0aa1e5c`): `sanear_detalles_error` (en `durable/errores.py`) conserva solo
  claves seguras (`campo`/`codigo`/`tipo`/`motivo`) y descarta valores libres.
  El worker persiste los `detalles` saneados en el `error_json` del intento de
  tarea; `_error_desde_tarea` los sanea de nuevo y los pasa a
  `ErrorDominio(..., detalles=...)`. Test PG/HTTP con Snapshot sin `numero_dni`:
  respuesta durable 422 con mismo `codigo`/`mensaje`/`detalles` que P3
  (`[{"campo": "numero_dni"}]`) y sin datos sensibles en respuesta ni
  `error_json` persistido; test puro del saneador.
- **P2 persistir Paso `generacion` `en_curso` y asociación al intento antes de
  renderizar** (`17996a9`, `0aa1e5c`): `GeneradorContrato.preparar_generacion`
  corre en transacción fenced con guardia/lock del Legajo antes de renderizar,
  crea/actualiza `pasos.generacion` `en_curso` con `generacion@1`, hash de
  entradas desde Snapshot + `fecha_emision` estable, intento incrementado
  (1 si no existía; N+1 tras intento previo `en_curso`/`fallido`), audita
  `paso_iniciado` y llama `al_iniciar` para asociar `paso='generacion'` +
  `paso_iniciado=TRUE` al intento de tarea en la misma transacción; si ya hay
  Contrato confirmado devuelve `None` sin degradar nada. `registrar_paso_generacion`
  confirma la fila `en_curso` propia conservando el intento (camino directo P3
  sigue insertando intento 1); `registrar_fallo_paso_generacion` marca `fallido`
  conservando el intento iniciado (o crea intento 1 si no había fila). Test PG de
  crash/arriendo vencido durante conversión verifica Paso `en_curso` intento 1
  asociado al intento abandonado, luego `completado` intento 2, mismo hash,
  un Contrato y mismos hashes de archivos.

**Evidencia r3 (2026-12-22, Windows, `.venv` principal,
`PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`):**
- Suite dirigida `pytest -q tests/test_durable_contrato_postgres.py
  tests/test_contrato_api.py tests/test_contrato_plantilla.py
  tests/test_contrato_ui.py`: **`48 passed, 1 warning in 283.62s (0:04:43)`**.
- Suite dirigida `pytest -q tests/test_durable_api_postgres.py
  tests/test_reintentos.py tests/test_db_postgres.py`:
  **`22 passed, 1 warning in 75.07s (0:01:15)`**.
- Suite completa `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL`:
  **`742 passed, 4 deselected, 1 warning in 738.49s (0:12:18)`**.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**
- `git merge feat/docagent-p6`: **`Already up to date.`** (incluye ticket 17).

## Corrección revisión Codex r4 (2026-12-22)

Cuarta revisión en `workstreams/p6-long-running/notes/codex-review-18-r4.md`:
dos P2 confirmados y corregidos con TDD.

- **P2 timestamps reales del Paso `generacion`** (`0087584`):
  `registrar_paso_generacion` y `registrar_fallo_paso_generacion` ya no
  sobrescriben `iniciado_en` al actualizar una fila existente; conservan el
  inicio registrado por `preparar_generacion` y fijan `terminado_en` con el
  momento de confirmación/fallo. En inserción directa (camino P3 sin fila
  previa) ambos timestamps son el mismo momento. `GeneradorContrato.generar`
  captura el momento final después de renderizar/convertir y crear temporales
  (usado para `terminado_en`, `generado_en`, contrato y Auditoría), y
  `registrar_fallo_generacion` captura el momento del fallo. Tests PG con
  `RelojControlable` y conversor que avanza 5 s: éxito durable
  `iniciado_en=09:30:00`, `terminado_en=09:30:05`, `generado_en` final; fallo
  `iniciado_en=09:30:00`, `terminado_en=09:30:05`; camino directo P3 inserta
  intento 1 con `iniciado_en == terminado_en`.
- **P2 PDF reproducible con LibreOffice real** (`0087584`): se inspeccionó el
  diff real de dos conversiones consecutivas en `docagent:local` (LibreOffice
  26.8.3.1): cambiaban fechas XMP (`dc:date`, `xmp:CreateDate/ModifyDate/
  MetadataDate`), `/CreationDate` en Info, `/ID` del trailer y `/DocChecksum`.
  Nuevo `_normalizar_pdf` puro en `generador.py` aplicado a todo PDF antes de
  hashear/publicar: fija fechas ISO-8601 XMP y `D:...` de `/CreationDate`/
  `/ModDate` a 2000-01-01 UTC, fija `/ID` con SHA-256 del contenido enmascarado
  (sin ID ni DocChecksum) y fija `/DocChecksum` con el mismo digest, todo con
  reemplazos de igual longitud para preservar offsets/xref; no reescribe
  streams. Límite documentado: otros campos variables futuros del conversor o
  formatos de fecha no reconocidos podrían cambiar el hash; el PDF normalizado
  se verifica válido y extraíble con pypdf.
- **Tests** (`86a5b74`): `tests/test_contrato_reproducible.py` con stub que
  devuelve el mismo PDF con distinto `/ID`/fechas → `generar` da mismos
  `docx_sha256`/`pdf_sha256`/bytes/hashes en dos legajos, PDF válido con
  `PdfReader` y texto golden; test puro de XMP/PDF dates/ID/DocChecksum y
  longitudes; test de integración marcado `integracion` que corre dos
  conversiones reales de LibreOffice en `docagent:local` y verifica mismo hash
  normalizado; tests PG de timestamps.

**Evidencia r4 (2026-12-22, Windows, `.venv` principal,
`PYTHONPATH=<worktree>/src`, PostgreSQL 17.12 en `127.0.0.1:55432`):**
- `pytest -q tests/test_contrato_api.py tests/test_contrato_plantilla.py
  tests/test_contrato_ui.py tests/test_contrato_reproducible.py
  tests/test_durable_contrato_postgres.py`: **`52 passed, 1 failed, 1 warning in
  309.41s (0:05:09)`**; el fallo fue transitorio Windows
  `Address already in use (0x00002740/10048)` en
  `test_crash_tras_crear_temporales...`, que pasó aislado:
  **`1 passed, 1 warning in 12.21s`**.
- `pytest -q tests/test_contrato_reproducible.py
  tests/test_durable_contrato_postgres.py -k "reproducible or normalizar_pdf or
  timestamps_paso"`: **`5 passed, 1 warning in 32.16s`**.
- Integración real LibreOffice en Docker (`-m integracion
  tests/test_contrato_integracion.py::test_libreoffice_real_pdf_normalizado_es_reproducible_entre_conversiones`):
  **`1 passed in 10.26s`**.
- `pytest -q tests/test_smoke_directo.py tests/test_db_postgres.py
  tests/test_contrato_integracion.py::test_libreoffice_real_pdf_normalizado_es_reproducible_entre_conversiones`
  (segundo comando sin `DOCAGENT_TEST_POSTGRES_URL`, por eso 7 skips de PG):
  **`4 passed, 7 skipped, 1 deselected, 1 warning in 16.35s`**.
- Suite completa `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL`:
  **`747 passed, 5 deselected, 1 warning in 770.08s (0:12:50)`**.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 102 source files`**
- `git merge feat/docagent-p6`: **`Already up to date.`**

## Comments

- **2026-12-24 — Cierre registrado (merge del PR #1, 2026-12-22).**
  Ticket 18 (`feat/p6-18`) mergeado en `feat/docagent-p6`/PR #1: head del PR
  `ac169fd`, merge a `main` `b309137` (22/12/2026). Commits de implementación
  `e241215`, `83c4246`, `6438410`, `24f773b` y fixes Codex r1–r4. Evidencia de
  cierre en `## Cierre` y correcciones: suite completa PG `747 passed,
  5 deselected`, suites dirigidas y verificación de PDF reproducible con
  LibreOffice real en Docker; `ruff check .` y `mypy` OK. CI del PR
  (`51142338076`) y post-merge en `main` (`51144902220`): verde en los 3 jobs.
