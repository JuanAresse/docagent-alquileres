# 19: Presupuesto por legajo con reservas, liquidación y corte sin sobregiro

**What to build:** El presupuesto máximo por legajo de P3 se vuelve una garantía
durable. Cada `Legajo` tiene una cuenta en USD exactos (`Decimal` /
`NUMERIC(12,6)`) con límite tomado de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0,25 USD
de demo). Antes de cada llamada lógica paga al Proveedor (`clasificar`/`extraer`,
incluidos sus reintentos internos de reparación de JSON de P3, cubiertos por la
cota) el worker reserva una cota máxima garantizada; si no cabe, no llama y
falla con `presupuesto_excedido`. Al confirmar, liquida al costo real y registra
`UsoProveedor`; si el cobro es incierto, la reserva queda no liquidada y sigue
contando. El límite acumula todas las tareas y reintentos explícitos del Legajo.
Un costo real mayor a la estimación se detecta como anomalía de contrato
visible, se liquida al costo real y corta la tarea sin sobregiro silencioso.

**Blocked by:**
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 10 — Uso del Proveedor con tokens/costo/latencia, presupuesto por legajo y
  por corrida, error `presupuesto_excedido`, `trace_id` y contrato de errores.

**Status:** resolved

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] El ledger de presupuesto P6 usa USD exactos con 6 decimales (`Decimal` en
      Python, `NUMERIC(12,6)` en PostgreSQL; nunca punto flotante). El límite
      vigente del Legajo se toma de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` y se
      registra en la tarea; el tope por corrida de P3 sigue aplicando en
      Evaluaciones y no se reemplaza.
- [x] Antes de cada llamada lógica paga al Proveedor (`clasificar`/`extraer`, no
      solo cada Paso; las respuestas cacheadas por 04 no son llamadas pagas), que
      incluye hasta `MAX_INTENTOS_JSON` intentos HTTP internos de reparación JSON
      cubiertos por la cota (ver nota de desviación), el wrapper obtiene del
      adaptador una estimación máxima garantizada y, en una transacción que
      bloquea la cuenta del Legajo, verifica
      `liquidado + reservado + no_liquidado + estimación ≤ límite`. Si entra,
      crea una reserva `abierta` por `(intento, llamada_clave)` única y llama
      fuera de la transacción; si no entra, no se hace la llamada.
- [x] Denegación: se registra el intento con `presupuesto_denegado`, el Paso
      queda `fallido` con código `presupuesto_excedido`, el Legajo en
      `error_procesamiento` y la tarea en `presupuesto_agotado` (terminal, sin
      reintento automático), con evento de Auditoría. No se invoca al Proveedor
      ni se crean datos parciales.
- [x] Liquidación: cuando la llamada responde con costo real conocido, la
      reserva queda pendiente y `Procesador` la liquida en la misma transacción
      fenced atómica de caché + uso + reserva por Documento (el Paso se confirma
      al final en su propia transacción fenced): la reserva pasa a `liquidada`
      por el costo real (≤ estimación por contrato del adaptador), se libera la
      diferencia y se inserta `UsoProveedor` de P3 con tokens, modelo,
      precio/versión, latencia y `trace_id`. En fallos, la reserva se resuelve en
      una transacción fenced antes de propagar el error. Una reserva no se
      liquida dos veces.
- [x] Fallos: si el adaptador confirma que no hubo cobro (p. ej. 429,
      validación antes de ejecutar), la reserva pasa a `liberada`; si informa
      costo real, se liquida aunque la respuesta sea inválida; si el cobro es
      incierto (timeout, conexión cortada, 5xx sin uso, o worker muere/pierde el
      arriendo), pasa a `no_liquidada` y sigue descontada. El reintento debe
      reservar de nuevo y puede ser denegado.
- [x] Caída entre reservar y confirmar: al reclamar el arriendo vencido, las
      reservas abiertas del intento abandonado pasan a `no_liquidada`; antes de
      llamar se garantiza `liquidado + reservado_abierto + no_liquidado +
      estimado ≤ límite` y, sin anomalía de contrato, `liquidado + abierto +
      no_liquidado ≤ límite` en las transiciones. La anomalía (costo real >
      estimación) es la excepción explícita y visible: se liquida al costo real,
      corta la tarea y puede dejar `comprometido > límite` por ese cargo
      conocido (expuesto en `/ejecucion`). El reporte separa liquidado, no
      liquidado, abierto y liberado.
- [x] Reintento explícito: un `POST /procesar` desde `error_procesamiento` crea
      una tarea nueva con el límite vigente de configuración, pero el ledger
      del Legajo conserva lo liquidado y no liquidado de tareas anteriores. Si
      el límite no aumentó, la próxima reserva vuelve a ser denegada.
- [x] El adaptador del Proveedor expone/valida una cota máxima garantizada; un
      costo real mayor que la estimación se detecta como anomalía de contrato
      (`anomalia_contrato_presupuesto`), se registra, audita y expone, se liquida
      al costo real y corta la tarea sin reintento automático ni llamadas
      posteriores: `comprometido` puede superar el límite por el cargo conocido y
      queda visible; nunca se continúa con sobregiro silencioso. Tests de
      contrato con servidor HTTP falso y `ProveedorFalso` con costos
      sintéticos.
- [x] La lectura de ejecución del Legajo expone límite, liquidado, reservado,
      no liquidado, liberado, costo real y detalle por reserva/llamada sin PII.
- [x] Tests contra PostgreSQL real con reloj inyectado: entra exacto en el
      límite, no entra (sin llamada), liquidación y saldo liberado, error sin
      cobro que libera, timeout incierto que no libera, caída entre reserva y
      confirmación, reintento que agota, reintento explícito que vuelve a
      denegar sin ampliar límite, invariante normal verificado antes de reservar
      y en cada transición sin anomalía, y anomalía de contrato visible que
      liquida al costo real y corta la tarea. Los tests de presupuesto del modo
      en proceso de P3 siguen verdes.

## Cierre (2026-12-22)

**Implementación (worktree `p6-19`, rama `feat/p6-19`, base `feat/docagent-p6` `ed2aae5`):**
- `2de61c5` — contrato aditivo `ProveedorConPresupuesto`/`estimar_costo_maximo_de`
  compatible con P3; `ProveedorFalso` con costos/estimaciones sintéticas por
  operación/llamada (default 0 intacto); `ProveedorOpenCodeGo` estima por
  `max_paginas_envio * 8192 + 1024` tokens de entrada y `max_tokens` de salida,
  con tabla de precios versionada (`precios@<hash>`) multiplicada por
  `MAX_INTENTOS_JSON` (cubre los 3 intentos HTTP de reparación JSON) y redondeo
  hacia arriba a 6 decimales; `respuesta_invalida` informa `uso`/`costo_real_usd`;
  timeout/conexión/5xx marcan `cobro_incierto=True` y 429/4xx no; `UsoProveedor`
  suma `version_precio`/`costo_origen`; `ErrorPresupuestoDenegado` distingue la
  denegación por reserva del `presupuesto_agotado` legado de 17.
- `3152e86` — migración PG append-only `0015_p6_presupuesto_ledger.sql`
  (`intentos_tarea.resultado` con `presupuesto_denegado`, columnas de detalle/
  `liberado_usd`/`anomalia_contrato` en `reservas_presupuesto`, checks de
  consistencia, `uso_proveedor.version_precio`/`costo_origen`/`reserva_id` con
  índice único por reserva, tabla `cuentas_presupuesto` bloqueada `FOR UPDATE`);
  módulo `durable/presupuesto.py` con reserva atómica
  `liquidado + abierto + no_liquidado + estimado <= límite`, liquidación/
  liberación/no_liquidada idempotentes, anomalía real>estimación auditada y
  corte, wrapper `ProveedorPresupuestado` en el worker durable (solo modo
  durable; P3 en proceso conserva su guardia), cierre conservador de reservas
  abiertas al fallar/abandonar, `presupuesto_denegado` + Auditoría, y
  `/ejecucion` aditiva con `presupuesto` (límite, liquidado, abierto, no
  liquidado, liberado, costo real total, disponible, anomalías y detalle por
  reserva/llamada sin PII).
- `9079c6f` — `tests/test_durable_presupuesto_postgres.py` (17 tests PG
  deterministas con reloj inyectado, sin sleeps para plazos, schema único por
  test e invariante verificado contra SQL y API en cada transición): borde
  exacto, denegación sin llamada/estados/auditoría, liquidación con saldo
  liberado, 429 y 4xx que liberan, timeout/conexión/5xx que no liberan y
  reintento que deniega, caída entre reserva y confirmación con arriendo
  vencido y worker 2, reintento explícito que conserva ledger y vuelve a
  denegar / con límite ampliado que completa, fallo con costo real que liquida
  e inserta uso, reserva que no se liquida dos veces (idempotencia + índice
  único), anomalía de contrato, caché que no reserva y contrato OpenCode
  durable (éxito y 429 con `Retry-After`) contra servidor HTTP falso;
  `tests/test_presupuesto_adaptador.py` (8 tests unitarios del contrato de
  estimación/costos sintéticos/errores) y ajuste mínimo de
  `tests/test_durable_api_postgres.py` (campo aditivo `presupuesto: null` en
  en_proceso) y `tests/test_db_postgres.py` (versiones desde
  `versiones_migraciones_postgres()`, 0014 pendiente del ticket 18).

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`, PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- `git merge feat/docagent-p6`: `Already up to date.` en `ed2aae5` (el merge de
  18 con su migración `0014` aún no estaba en `feat/docagent-p6` al cerrar).
- `pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=postgresql://docagent:docagent@127.0.0.1:55432/docagent`:
  **`746 passed, 4 deselected, 1 warning in 641.45s (0:10:41)`** — suite P3
  SQLite intacta + 17 tests PG nuevos + tests PG de 16/17 + 8 tests unitarios
  de contrato del adaptador.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 103 source files`**

**Límites y pendientes para 20/21 y merger:**
- Al mergear 18 (migración `0014`) con esta rama hay que resolver conflictos en
  `durable/{worker,modelos,repositorio}.py`, `tests/ayudas_durable.py`,
  `tests/test_durable_api_postgres.py` y `tests/test_db_postgres.py`
  preservando el wrapper de presupuesto de 19 y la Generación durable/fecha de
  emisión de 18; en `test_db_postgres.py` dejar la lista contigua `1..16`.
- El contrato de estimación de OpenCode Go usa cotas conservadoras de diseño
  (8192 tokens de entrada por página + 1024 de prompt; `max_tokens` de salida;
  x3 intentos JSON) y precios versionados por hash; no se validó contra
  tokenización real del proveedor ni con clave real (sin métricas inventadas).
  Si el modelo no tiene precio en la tabla se falla con `proveedor_sin_precio`
  sin reservar ni llamar. Un `list_cost` real mayor a la cota se registra como
  anomalía y corta la tarea.
- 20 (OTel): el `trace_id` sigue siendo UUID hex por intento en `ContextVar`;
  el wrapper/`insertar_uso_proveedor` y la Auditoría ya consumen
  `trace_id_actual()`, y la liquidación ocurre en la tx fenced del cacheo por
  Documento; al reemplazar por OTel conservar esas interfaces y abrir el span
  GenAI alrededor de la llamada lógica del wrapper.
- No hay endpoint de ampliación de límite ni recarga automática (v1): el
  reintento explícito usa el `DOCAGENT_PRESUPUESTO_USD_LEGAJO` vigente al crear
  la tarea nueva; el ledger del Legajo conserva lo liquidado/no liquidado.

## Post-merge con ticket 18 (2026-12-22)

**Merge:** `d11769d` — `merge: feat/docagent-p6 (ticket 18) preservando presupuesto de 19`
(integra `60c7dab` / migración `0014_generacion_fecha_emision.sql`).

**Conflictos resueltos preservando ambos tickets:**
- `src/docagent/durable/repositorio.py`: imports combinados (`date` de 18 +
  `Decimal` de 19); se conservan `fecha_emision`, `crear_o_unir_tarea(...,
  fecha_emision=...)`, `obtener_error_tarea` y el ledger/cierre de reservas de
  19 en `obtener_ejecucion` y transiciones.
- `src/docagent/durable/worker.py` (auto-merge con corrección semántica): el
  dispatch por `TipoTarea.GENERAR_CONTRATO` va antes de envolver el Proveedor;
  `ProveedorPresupuestado` se aplica solo a tareas de procesamiento y usa
  `_requerir_procesador()`, al igual que la auditoría `presupuesto_denegado`.
  Se preservan `preparar_generacion`/Paso `generacion` en_curso, detalles P3
  saneados, `fecha_emision` y limpieza fencing-safe de 18, y el estado
  `presupuesto_agotado` de 17/19.
- `tests/ayudas_durable.py`: se conservan `presupuesto_usd_legajo` (19) y
  `convertidor_pdf` + `GeneradorContrato` en `crear_worker` (18).
- `tests/test_db_postgres.py`: espera versiones PG contiguas `1..15`
  (`list(range(1, 16))`) y conserva la verificación de `fecha_emision`.
- Migraciones verificadas en orden `0001..0015` (incluye `0014` y `0015`);
  no existe `0025_p6*`; `0011..0014` no fueron editadas.

**Evidencia post-merge (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- Tests relevantes:
  `tests/test_durable_presupuesto_postgres.py`,
  `tests/test_durable_contrato_postgres.py`,
  `tests/test_durable_api_postgres.py`,
  `tests/test_durable_reintentos_postgres.py`,
  `tests/test_db_postgres.py`, `tests/test_presupuesto_adaptador.py`,
  `tests/test_contrato_api.py`:
  primera corrida **`86 passed, 2 failed in 615.81s`** con 2 fallos
  transitorios de entorno (504 por lentitud y `OperationalError`
  `WSAEADDRINUSE`/puerto local Windows); ambos tests aislados pasaron:
  **`2 passed, 1 warning in 25.22s`** → total efectivo **88 passed**.
- Suite completa PG (`pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=...`):
  **`771 passed, 1 failed, 5 deselected, 1 warning in 923.38s (0:15:23)`**;
  el único fallo (`test_espera_en_listo_y_aprobado_sin_worker_ni_arriendo_y_otro_procesa`)
  fue `OperationalError` transitorio de conexión local Windows
  (`WSAEADDRINUSE`) y al repetirlo aislado pasó:
  **`1 passed, 1 warning in 19.54s`** → **772 passed** efectivos.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 103 source files`**

**Pendientes para 20/21:** sin cambios respecto de los límites anteriores;
el merge de 18 quedó resuelto y las migraciones aplican `1..15` en orden.

## Correcciones revisión Codex (2026-12-22)

Revisión independiente `workstreams/p6-long-running/notes/codex-review-19.md`:
4 P1 + 1 P2 confirmados y corregidos con TDD en dos commits.

**Commits:**
- `5c31aa0` — `fix(proveedores): conserva uso previo, distingue costo desconocido y acota entradas`
- `0d57c56` — `fix(durable): histórico sin reserva en ledger, costo desconocido no liquida y totales consistentes`

**Decisiones de contrato (aditivas, compatibles con P3):**
- `ErrorProveedor` suma campos opcionales `costo_real_usd`, `uso`,
  `costo_conocido` y `cobro_incierto` (ya existía) y el método `con_uso(uso)`
  que copia el error preservando subclase/código/transitoriedad/`Retry-After`.
  `a_dict()` conserva las 4 claves del contrato P3. `UsoProveedor` suma
  `costo_conocido: bool = True`.
- **P1 cargos previos:** `ProveedorOpenCodeGo._solicitar` adjunta el uso
  acumulado de intentos JSON previos a errores posteriores (429, 5xx,
  timeout/conexión y corte de presupuesto de corrida) con `con_uso`. El
  wrapper liquida el costo real conocido e inserta `UsoProveedor` agregado
  enlazado a la reserva; si el acumulado es incierto marca `no_liquidada`
  conservando el estimado y registra el uso conocido previo enlazado sin
  doble conteo.
- **P1 costo desconocido:** `_parsear_usage` devuelve `costo_conocido=False`
  cuando falta metadata de usage válida o el modelo no tiene precio y no hay
  `list_cost`. `list_cost=0` explícito sigue siendo costo conocido 0; usage
  con tokens + precio de tabla sigue liquidando. En durable, costo desconocido
  deja la reserva `no_liquidada` (no liquida 0 ni libera) y registra el
  `UsoProveedor` enlazado (`costo_conocido=false`), sin doble conteo con el
  histórico. P3 en proceso conserva el comportamiento previo de registrar 0
  con warning.
- **P1 cota máxima:** límites efectivos antes de enviar: imagen PNG/JPG
  <= 2560 px de lado y <= 6.000.000 píxeles (modelo conservador 85 + 170 por
  tile 512x512 = 4335 tokens/página <= 5120), PDF validado con pypdf a DPI
  72..200 (rasterizado también validado antes del HTTP), prompt
  sistema+usuario <= 4096 bytes UTF-8 (tokens <= bytes). `estimar_costo_maximo`
  valida documento y prompt antes de reservar y usa
  `max_paginas_envio * 5120 + 4096` de entrada + `max_tokens` de salida ×3
  intentos JSON. Documento/configuración fuera de límites falla antes de
  reservar/llamar con `documento_excede_limite`, `documento_invalido` o
  `prompt_excede_limite`.
- **P1 histórico:** migración PG append-only
  `0016_p6_presupuesto_costo_conocido.sql` (`uso_proveedor.costo_conocido` +
  índice parcial `legajo_id WHERE reserva_id IS NULL`).
  `calcular_comprometido`/`reservar_presupuesto` suman los `uso_proveedor` sin
  `reserva_id` como `historico_usd`; `/ejecucion` expone `historico_usd` y lo
  incluye en `liquidado_usd`/`costo_real_total_usd`/`comprometido_usd` sin
  contar filas con `reserva_id` (sin doble conteo).
- **P2 totales consistentes:** `obtener_ejecucion()` calcula los totales desde
  las mismas filas de detalle de reservas y de histórico leídas en la misma
  transacción de lectura (`db.lectura()`), sin consultas separadas.
- Se ajustaron fixtures de tests que usaban bytes PNG falsos a PNG válidos
  (`PNG_1X1`) porque el adaptador ahora valida dimensiones antes de llamar;
  no se cambió el contrato HTTP ni las aserciones de uso/resumen.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- Tests relevantes post-fix (presupuesto PG, contrato/generación, API durable,
  reintentos, DB PG, adaptador, contrato API, OpenCode/falso):
  primera corrida **`181 passed, 5 failed in 674.59s`**; los 5 fallos fueron
  transitorios de entorno Windows (`OperationalError`/`WSAEADDRINUSE` y 504
  por lentitud de conexión); rerun aislado de los 5:
  **`5 passed, 1 warning in 68.09s`** → **186 passed efectivos**.
- Suite completa PG (`pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=...`):
  **`782 passed, 1 failed, 5 deselected, 3 warnings in 981.22s (0:16:21)`**;
  el fallo único (`test_no_entra_en_el_limite_deniega_sin_llamar_ni_crear_reserva`)
  fue `OperationalError` transitorio `WSAEADDRINUSE` al construir la respuesta
  HTTP tras completar el worker; rerun aislado:
  **`1 passed, 1 warning in 10.22s`** → **783 passed efectivos**.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 103 source files`**
- Migraciones verificadas `0001..0016` en orden (0014 de 18, 0015 de 19,
  0016 de la revisión Codex); `0011..0015` sin editar; no existe `0025_p6*`.

**Límites y pendientes para 20/21:**
- Las cotas de tokens son conservadoras de diseño (sin tokenizador real); las
  imágenes/PDF fuera de límites se rechazan en vez de redimensionarse. Un
  `documento_invalido` en bytes no interpretables es intencional para no llamar
  sin cota garantizada.
- 20 (OTel): el `trace_id` sigue siendo UUID hex por intento en `ContextVar`;
  wrapper/`insertar_uso_proveedor`/Auditoría ya consumen `trace_id_actual()` y
  la liquidación ocurre en la tx fenced del cacheo por Documento; al migrar a
  OTel conservar esas interfaces y el span GenAI alrededor de la llamada lógica.
- Los tests PG siguen mostrando fallos transitorios de puertos locales Windows
  (`WSAEADDRINUSE`) bajo carga de suite; se documentó cada rerun aislado.

## Correcciones revisión Codex r2 (2026-12-22)

Re-revisión `workstreams/p6-long-running/notes/codex-review-19-r2.md`: 1 P1 + 1
P2 confirmados y corregidos con TDD.

**Commits:**
- `2c01a5a` — `fix(proveedores): conserva usage y costo conocido en respuestas HTTP 5xx`
- `f98b978` — `fix(durable): detecta anomalía con cargo previo conocido y error incierto`

**Decisiones:**
- **P1 anomalía con error incierto:** si un intento previo con JSON inválido
  dejó un cargo conocido `> estimado` y el intento siguiente falla con cobro
  incierto (timeout/conexión/5xx sin usage), la reserva se liquida por el costo
  conocido (`liquidada`, `anomalia_contrato=true`, `liberado_usd=0`,
  `costo_real_usd=conocido`), se registra `UsoProveedor` enlazado y el evento
  `anomalia_contrato_presupuesto` con `remanente_incierto=true`; el ledger
  comprometido refleja el cargo conocido (puede superar la estimación y se
  expone en `/ejecucion`). El error sube como
  `anomalia_contrato_presupuesto` permanente: tarea `fallida` con causa
  homónima, sin reintento automático ni llamadas posteriores. Se documenta que
  el remanente del intento incierto no se suma aparte (modelo «liquidada por
  conocido + remanente incierto documentado»). Si el conocido `<= estimado`, se
  mantiene la reserva `no_liquidada` conservadora y no se marca anomalía.
- **P2 5xx con usage:** `_post_chat` parsea el cuerpo JSON del 5xx con
  `_parsear_usage`; si hay `usage` válido con `list_cost` o precio de tabla,
  adjunta `UsoProveedor`/`costo_real_usd`/`costo_conocido=True` al
  `ErrorProveedor` conservando `transitorio=True`, código
  `proveedor_error_servidor`, `Retry-After` y las 4 claves de `a_dict()`
  (`cobro_confirmado=True`, `cobro_incierto=False`); si no hay usage/costo
  válido sigue `cobro_incierto=True` y la reserva `no_liquidada`. El wrapper
  liquida el costo conocido e inserta el uso enlazado, permitiendo el reintento;
  `_solicitar` combina el uso del 5xx con intentos previos y actualiza
  `costo_corrida_usd`/resumen de uso.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- Tests dirigidos (adaptador/OpenCode/falso + PG presupuesto nuevo):
  **`86 passed, 17 deselected, 2 warnings in 75.59s (0:01:15)`**.
- Suite completa PG (`pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=...`):
  **`790 passed, 5 deselected, 2 warnings in 1001.41s (0:16:41)`** (sin fallos
  transitorios en esta corrida).
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 103 source files`**
- Migraciones sin cambios nuevos: última `0016`; `0011..0015` sin editar; no
  existe `0025_p6*`.

**Límites/pendientes 20/21:** sin cambios; el remanente incierto de un error
posterior queda documentado en la anomalía/auditoría (no se estima una segunda
carga); 20 conserva `trace_id` UUID hex hasta migrar a OTel; los fallos
transitorios `WSAEADDRINUSE` de Windows siguen siendo de entorno.

## Correcciones revisión Codex r3 (2026-12-22)

Re-revisión `workstreams/p6-long-running/notes/codex-review-19-r3.md`: 1 P1
confirmado y corregido con TDD.

**Commit:**
- `e89e74b` — `fix(durable): detecta anomalía con resultado sin usage y cargo previo conocido`

**Decisión/corrección:**
- En `ProveedorPresupuestado._llamar`, antes de aceptar un resultado con
  `resultado.uso.costo_conocido == False`, se compara el cargo conocido
  acumulado (`resultado.uso.costo_estimado_usd`, que ya suma intentos JSON
  previos) contra `reserva.estimado_usd`. Si el conocido es mayor, se registra
  anomalía de contrato por el mismo camino que r2: reserva `liquidada` por el
  costo conocido con `anomalia_contrato=true`, `liberado_usd=0`, `UsoProveedor`
  enlazado, evento/log `anomalia_contrato_presupuesto` con
  `remanente_incierto=true`, y la tarea se corta con
  `anomalia_contrato_presupuesto` sin continuar el pipeline (el Paso siguiente
  queda pendiente y no hay reintento automático).
- Si el conocido `<= estimado`, se mantiene la reserva `no_liquidada`
  conservadora y el resultado válido continúa como antes (se registra el
  `UsoProveedor` enlazado con `costo_conocido=false`).
- Test unitario del adaptador: JSON inválido con `list_cost` + respuesta final
  válida sin usage conserva el costo/tokens acumulados y marca
  `costo_conocido=False`. Tests PG deterministas: conocido > estimado +
  resultado válido sin usage → anomalía, Extracción pendiente, ledger con
  sobregiro conocido y sin reintento; conocido ≤ estimado + resultado válido
  sin usage → sin anomalía, reserva `no_liquidada`, pipeline completado.

**Evidencia real (Windows, `.venv` principal, `PYTHONPATH=<worktree>\src`,
PostgreSQL 17.12 en `127.0.0.1:55432`, schema único por test):**
- Tests dirigidos nuevos/adaptador:
  **`22 passed, 24 deselected, 2 warnings in 31.46s`**.
- Suite completa PG (`pytest -q` con `DOCAGENT_TEST_POSTGRES_URL=...`):
  **`789 passed, 4 failed, 5 deselected, 3 warnings in 991.77s (0:16:31)`**;
  los 4 fallos fueron transitorios de entorno Windows (`OperationalError`/
  `WSAEADDRINUSE` y timeouts de espera por lentitud de conexión);
  rerun aislado de los 4: **`4 passed, 1 warning in 54.36s`** → **793 passed
  efectivos**.
- `ruff check .`: **`All checks passed!`**
- `mypy` (strict, `src`): **`Success: no issues found in 103 source files`**
- `git merge feat/docagent-p6`: `Already up to date.` en `60c7dab` (20 aún no
  mergeado). Migraciones sin cambios: última `0016`; no existe `0025_p6*`.

**Límites/pendientes 20/21:** sin cambios; el remanente incierto del resultado
sin usage queda documentado en la anomalía/auditoría; 20 conserva `trace_id`
UUID hex hasta OTel; los fallos transitorios `WSAEADDRINUSE` de Windows siguen
siendo de entorno.

## Nota de decisión de diseño y ajuste de redacción (revisión final, 2026-12-22)

- **Reintentos internos de reparación JSON de OpenCode:** se contabilizan y
  estiman como **una sola llamada lógica** (`clasificar`/`extraer`): una
  reserva de presupuesto (cota × `MAX_INTENTOS_JSON`), un span
  `gen_ai.client.inference` y un `UsoProveedor` agregado que acumula los
  intentos JSON previos. No se crean reservas ni spans individuales por cada
  intento HTTP.
- **Tensión con la spec (`spec.md:473-475`):** la spec pedía que cada reintento
  de JSON inválido tuviera «su reserva, uso y span propios»; se acepta como
  **desviación de diseño/limitación documentada** (la estimación conservadora
  por llamada lógica cubre los hasta 3 intentos HTTP y el costo conocido se
  acumula en el `UsoProveedor` agregado).
- **Ajuste H4 (invariante):** antes de llamar se garantiza `liquidado +
  reservado_abierto + no_liquidado + estimado ≤ límite`; sin anomalía de
  contrato se mantiene `liquidado + abierto + no_liquidado ≤ límite`. Un costo
  real mayor a la estimación se detecta como anomalía de contrato
  (`anomalia_contrato_presupuesto`), se registra/loguea/audita/expone, se
  liquida al costo real y corta la tarea sin reintento automático ni llamadas
  posteriores; `comprometido` puede superar el límite por ese cargo conocido y
  queda visible en `/ejecucion`. Nunca se continúa gastando en silencio.
- **Ajuste H5 (ubicación de la liquidación):** en el camino exitoso la reserva
  queda pendiente y se liquida en la misma transacción fenced atómica de caché +
  uso + reserva por Documento (`Procesador._clasificar`/`_extraer` →
  `ProveedorPresupuestado.confirmar_uso_en_transaccion`); la confirmación del
  Paso ocurre al final en su propia transacción fenced. En fallos, la reserva se
  resuelve en una transacción fenced antes de propagar el error.

## Comments

- **2026-12-24 — Cierre registrado (merge del PR #1, 2026-12-22).**
  Ticket 19 (`feat/p6-19`) mergeado en `feat/docagent-p6`/PR #1: head del PR
  `ac169fd`, merge a `main` `b309137` (22/12/2026). Commits de implementación
  `2de61c5`, `3152e86`, `9079c6f`, `a5645d5` y fixes Codex r1–r3. Evidencia de
  cierre en `## Cierre` y correcciones: suite completa PG `790 passed,
  5 deselected` (fix r2) y `789 passed` con 4 fallos transitorios de puertos
  Windows rerun aislados OK (r3); tests dirigidos de presupuesto y
  `ruff check .` OK. CI del PR (`51142338076`) y post-merge en `main`
  (`51144902220`): verde en los 3 jobs.
