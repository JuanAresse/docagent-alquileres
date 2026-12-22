# Evaluación de durabilidad P6 — DocAgent

Reporte generado exclusivamente desde el JSON crudo de durabilidad (`12eebaeaf8761dce6af362a43bbf169556e13711`). No contiene métricas hardcodeadas: cada tabla y cifra se deriva del JSON versionado.

## Definiciones de métricas

- **Completada tras caída / éxito del escenario**: una repetición cuenta como completada (`k`) solo si todas sus verificaciones pasan (`ok=true`), incluido el estado final esperado, los invariantes de presupuesto, fencing y unicidad. Las proporciones se reportan con intervalo de confianza Wilson al 95 %; con N chico el intervalo es ancho y se explicita N.
- **Tiempo de reclamo**: en escenarios deterministas es el avance de reloj inyectado desde la falla simulada hasta que otro worker reclama la tarea (segundos simulados, sin `sleep`). En SIGKILL real es el tiempo de pared en milisegundos entre la muerte del proceso y el inicio del intento 2, medido con los timestamps UTC persistidos.
- **Tiempo de reanudación**: tiempo simulado (deterministas) o real en ms (SIGKILL) desde la falla hasta que la tarea/legajo termina. Se reportan N, mediana y máximo; con N chico no se presenta un p95 como concluyente.
- **Duplicados**: filas de más respecto de lo esperado por escenario para tareas, Pasos, Contratos y snapshots, más llamadas al Proveedor repetidas por la ventana at-least-once (crash después de llamar y antes de confirmar). Los reintentos por error del Proveedor no se cuentan como llamadas duplicadas.
- **Presupuesto**: sumas del ledger del Legajo en USD exactos (6 decimales): liquidado, no liquidado, liberado y abierto; `invariante_presupuesto` exige `liquidado + abierto + no_liquidado <= límite`. Una reserva abierta al vencer el arriendo pasa a `no_liquidada` y sigue descontada.
- **Benchmark**: milisegundos por fase y total por legajo con `perf_counter`; milisegundos por Paso (con timestamps de reloj real persistidos en `pasos`); transacciones/consultas extra (delta de `pg_stat_database` con `pg_stat_force_next_flush()` en PostgreSQL; callback SQLite en el brazo SQLite). Se reportan mediana y máximo por brazo; no es un SLA.
- **No regresión**: comparación exacta, tras normalizar solo volátiles (timestamps, IDs internos, trace_ids y latencias), de estado final, documentos, campos, Pasos, Hallazgos, Excepciones, Snapshot (hash y contenido normalizado), Contratos (texto y hashes DOCX/PDF) y uso por Paso entre modo en proceso SQLite y modo durable PostgreSQL + worker. Cualquier diferencia cuenta en `diferencias_total`.
- **OTel**: mismo `trace_id` entre reintentos, reinicio, aprobación y generación; `span_id` nuevos por intento/Paso; links al intento anterior y a la aprobación; spans GenAI `gen_ai.client.inference` v0.1.0 con captura `NO_CONTENT`; cero PII.
- **SIGKILL real**: worker en subproceso real muerto con `SIGKILL` (Linux/POSIX) durante Extracción y durante Generación; el worker 2 retoma tras vencer el arriendo real y completa con Pasos/Contrato únicos, presupuesto y estados esperados. En Windows se omite y se marca explícitamente.

## Condiciones

- Fecha de corrida (UTC): `2026-12-22T14:11:12Z`.
- Commit registrado: `12eebaeaf8761dce6af362a43bbf169556e13711`.
- Esquema del JSON crudo: `durabilidad-p6@1`.
- N configurado: escenarios deterministas N=3 por escenario; SIGKILL N=3 por escenario; benchmark 3 repeticiones medidas y 1 pasada(s) de warm-up descartada(s).
- Medición local del harness; no es un SLA ni una garantía de producción.

### Entorno

| Variable | Valor |
|---|---|
| ci | False |
| cpu | AMD Ryzen 7 5700U with Radeon Graphics |
| cpu_count | 16 |
| docagent | 0.1.0 |
| docker | True |
| fecha_utc | 2026-12-22T14:11:13.017932+00:00 |
| maquina | x86_64 |
| nota | Medición local; no es un SLA ni una comparación entre proveedores. |
| os | Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.41 |
| perf_counter.implementacion | clock_gettime(CLOCK_MONOTONIC) |
| perf_counter.monotonic | True |
| perf_counter.resolucion | 1e-09 |
| postgresql.fsync | on |
| postgresql.shared_buffers | 128MB |
| postgresql.synchronous_commit | on |
| postgresql.version | PostgreSQL 17.12 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit |
| python | 3.12.16 |
| release | 6.6.87.2-microsoft-standard-WSL2 |
| sistema | Linux |
| tempdir | /tmp |

### Configuración del harness

| Parámetro | Valor |
|---|---|
| arriendo_segundos | 30.0 |
| backoff_base_segundos | 4.0 |
| backoff_tope_segundos | 60.0 |
| benchmark_espera_intervalo_segundos | 0.01 |
| benchmark_sondeo_segundos | 0.01 |
| costo_sintetico_usd | 0.01 |
| dataset_dir | data/sintetico/v1 |
| espera_intervalo_segundos | 0.005 |
| espera_segundos | 60.0 |
| heartbeat_segundos | 10.0 |
| max_intentos_paso | 3 |
| n_escenarios | 3 |
| n_sigkill | 3 |
| pases_warmup_benchmark | 1 |
| presupuesto_usd_corrida | 3.00 |
| presupuesto_usd_legajo | 0.25 |
| reloj_fijo | 2026-12-22T12:00:00Z |
| repeticiones_benchmark | 3 |
| semilla | 20261222 |
| sigkill_arriendo_segundos | 2.0 |
| sigkill_espera_maxima_segundos | 25.0 |
| sigkill_heartbeat_segundos | 0.5 |
| simulador_tasas | campo_omitido=0.0, clasificacion=0.0, ocr=0.0, valor_erroneo=0.0 |
| uniform_azar | punto_medio(a, b) = (a + b) / 2 (determinista) |

### Dataset

| Campo | Valor |
|---|---|
| campos_esperados | 582 |
| directorio | data/sintetico/v1 |
| documentos | 122 |
| hash_manifiesto | eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6 |
| legajo_sintetico_escenarios | dev-001 |
| legajos | 30 |
| split | eval |
| version | sintetico-v1 |

## Escenarios deterministas

Ejecutados con reloj y azar inyectables (sin `sleep` para simular plazos), `ProveedorFalso` con costos sintéticos, `OcrFalso`, `ConvertidorPdfFalso`, PostgreSQL real con schema aislado por repetición, app y worker reales.

- Escenarios versionados: 25; repeticiones totales: 75; tasa de éxito global: 75/75 = 100.0 % (IC 95 % 95.1–100.0 %).

| Escenario | N | Completadas (IC95 Wilson) | Reclamo med/máx (s) | Reanudación med/máx (s) | Duplicados máx | Llamadas máx | Costo liq / no-liq / lib (USD) |
|---|---|---|---|---|---|---|---|
| caida_entre_pasos | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| caida_extraccion_antes_reservar | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| caida_extraccion_despues_reservar | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0.03 / 0 |
| caida_extraccion_despues_llamar | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=1 | 9 | 0.24 / 0.03 / 0 |
| caida_extraccion_despues_confirmar_documento | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| arriendo_vencido_fencing | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=1 | 9 | 0.24 / 0.03 / 0 |
| dos_workers_compitiendo | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| timeout_reintento | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 2.0 / 2.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 9 | 0.24 / 0.03 / 0 |
| rate_limit_retry_after | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 5.0 / 5.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 9 | 0.24 / 0 / 0.03 |
| 5xx_agotado | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 6.0 / 6.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 3 | 0 / 0.09 / 0 |
| error_permanente | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 1 | 0 / 0 / 0.03 |
| backoff_persiste_reinicio | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 2.0 / 2.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 9 | 0.24 / 0.03 / 0 |
| procesar_duplicado_secuencial | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| procesar_duplicado_concurrente | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| contrato_duplicado_secuencial | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| contrato_duplicado_concurrente | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| flujo_excepcion_resolucion_contrato | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| aprobacion_duplicada_409 | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| rechazo_terminal | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| crash_entre_aprobacion_y_generacion | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 0.0 / 0.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| caida_generacion | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 31.0 / 31.0 | 31.0 / 31.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| presupuesto_exacto | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 8 | 0.24 / 0 / 0 |
| presupuesto_insuficiente | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | — | tareas=0, pasos=0, contratos=0, llamadas=0 | 7 | 0.21 / 0 / 0 |
| presupuesto_no_liquidada_reintento_explicito | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 2.0 / 2.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 9 | 0.24 / 0.03 / 0 |
| otel_trazabilidad_completa | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | — | 2.0 / 2.0 | tareas=0, pasos=0, contratos=0, llamadas=0 | 9 | 0.24 / 0.03 / 0 |

Todas las verificaciones deterministas pasaron (ver detalle por repetición en el JSON).

## Presupuesto por legajo

Escenarios de presupuesto: reserva exacta, denegación sin llamada, reserva no liquidada tras timeout y reintento explícito con el mismo límite y con límite ampliado. Todos verifican el invariante en cada transición.

| Escenario | N | Tareas agotadas | Invariante OK | No liquidadas máx | Reservas abiertas máx | Liquidado (USD) | No liquidado (USD) | Liberado (USD) | Llamadas totales |
|---|---|---|---|---|---|---|---|---|---|
| caida_extraccion_despues_reservar | 3 | 0 | 3/3 | 1 | 0 | 0.24 | 0.03 | 0 | 24 |
| presupuesto_exacto | 3 | 0 | 3/3 | 0 | 0 | 0.24 | 0 | 0 | 24 |
| presupuesto_insuficiente | 3 | 3 | 3/3 | 0 | 0 | 0.21 | 0 | 0 | 21 |
| presupuesto_no_liquidada_reintento_explicito | 3 | 3 | 3/3 | 1 | 0 | 0.24 | 0.03 | 0 | 27 |

- `presupuesto_no_liquidada_reintento_explicito` (detalle del JSON): denegaciones=2, límite inicial=USD 0.01, límite ampliado=USD 0.09, no liquidado conservado=USD 0.01.

## Duplicados y semántica at-least-once

La ejecución es at-least-once: un crash entre la llamada al Proveedor y la confirmación del checkpoint puede repetir esa llamada. Las métricas separan llamadas al Proveedor duplicadas de tareas/Pasos/Contratos duplicados.

Totales de duplicados en escenarios deterministas: tareas=0, pasos=0, contratos=0, snapshots=0, llamadas_proveedor=6.

- `caida_extraccion_despues_llamar`: llamadas_proveedor duplicados totales=3 en N=3 (máximo por repetición=1).
- `arriendo_vencido_fencing`: llamadas_proveedor duplicados totales=3 en N=3 (máximo por repetición=1).

Los escenarios `caida_extraccion_despues_llamar` y `arriendo_vencido_fencing` verifican la llamada duplicada esperada en la ventana at-least-once y que el fencing impide escrituras dobles; los duplicados de tareas/Pasos/Contratos/snapshots quedan en 0.

## Trazabilidad OTel

| Verificación OTel | Valor observado |
|---|---|
| trace_id único por Legajo | sí |
| trace_ids distintos | 1 |
| intentos registrados | 3 |
| span_ids de intentos distintos | 3 |
| spans totales exportados (2 providers in-memory) | 21 |
| spans de intento procesar / generar | 2 / 1 |
| spans de Paso | 5 |
| spans GenAI | 9 |
| GenAI con error timeout | 1 |
| GenAI NO_CONTENT sin contenido | True |
| link a intento anterior | True |
| link a aprobación | True |
| fugas de PII detectadas | 0 |
| orígenes de trazas persistidas | procesar, aprobar, contrato |
| trace_ids en uso_proveedor | 85d9c7b917ef33e907d47759394b70e0 |
| spans de intento/Paso abiertos al finalizar | 0 |

## Prueba real SIGKILL (Linux/POSIX)

Disponible y ejecutada realmente en este entorno (Linux / Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.41): tasa global 6/6 = 100.0 % (IC 95 % 61.0–100.0 %); N por escenario=3.

| Escenario SIGKILL | N | Completadas (IC95 Wilson) | Reclamo med/máx (ms) | Reanudación med/máx (ms) | Exit code worker 1 | Resultado verificado |
|---|---|---|---|---|---|---|
| sigkill_extraccion | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 1823.8 / 1874.8 | 3929.6 / 4099.5 | -9 | contratos=0, pasos=4, contratos_dup=0 |
| sigkill_generacion | 3 | 3/3 = 100.0 % (IC 95 % 43.9–100.0 %) | 1741.6 / 1859.8 | 2121.3 / 3419.2 | -9 | contratos=1, pasos=5, contratos_dup=0 |

Los tiempos son de pared reales contra PostgreSQL real: incluyen el vencimiento del arriendo corto configurado y el procesamiento del worker 2. El worker 1 se mata con `SIGKILL` mientras espera bloqueado en un wrapper lento inyectado por el script del harness (sin hooks en `src/`).

## Benchmark de overhead

Mismo conjunto eval con `ProveedorFalso`/`OcrFalso`/`ConvertidorPdfFalso` y `ConfigSimulador` sin perturbaciones. Warm-up descartado: 1 pasada(s) completa(s) por brazo; 3 repeticiones medidas. Es una medición local, no un SLA.

- Entorno: Linux / Linux-6.6.87.2-microsoft-standard-WSL2-x86_64-with-glibc2.41, CPU: AMD Ryzen 7 5700U with Radeon Graphics (16 hilos), Python 3.12.16, Docker=True, CI=False, tmp=/tmp.
- PostgreSQL: PostgreSQL 17.12 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit; fsync=on, synchronous_commit=on.
- Reloj: `perf_counter` (clock_gettime(CLOCK_MONOTONIC), resolución 1e-09).
- Método transacciones PG: Delta de pg_stat_database sobre la base actual con pg_stat_force_next_flush() antes/después de la pasada medida; incluye las lecturas de estadísticas y la actividad de API/worker.
- Método SQLite: sqlite3 set_trace_callback sobre BaseDatosSQLite instrumentada: sentencias totales, SELECT, escrituras y BEGIN/COMMIT/ROLLBACK.
- Nota: en P3 en proceso (A/B) el Paso `generacion` registra el mismo timestamp de inicio y fin en `pasos`, por eso su tiempo por Paso en la tabla es 0 ms; el costo real de la Generación se ve en la fase `Generacion` medida con `perf_counter`.

- `A_en_proceso_sqlite`: P3 en proceso sobre SQLite (stack P3, sin worker ni cola).
- `B_en_proceso_postgresql`: P3 en proceso sobre PostgreSQL directo (BaseDatosPostgreSQL inyectada, sin worker, cola ni arriendo).
- `C_durable_postgresql_worker`: Modo durable PostgreSQL + worker real (API espera la tarea; worker con heartbeat).

### Milisegundos por legajo y fase (mediana / máximo por brazo)

| Brazo | Recepción | Procesamiento | Aprobación | Generación (contrato+descargas) | Total legajo |
|---|---|---|---|---|---|
| A_en_proceso_sqlite | 63.3 / 135.7 | 697.8 / 1110.8 | 76.0 / 101.7 | 184.0 / 312.3 | 771.9 / 1628.4 |
| B_en_proceso_postgresql | 113.3 / 449.5 | 3123.6 / 3757.3 | 457.0 / 528.6 | 308.2 / 338.4 | 3325.7 / 4214.3 |
| C_durable_postgresql_worker | 123.4 / 285.6 | 3427.7 / 3791.1 | 467.7 / 732.1 | 553.6 / 636.6 | 3658.2 / 4910.3 |

### Milisegundos por Paso (reloj real persistido; mediana / máximo)

| Brazo | Clasificación | Extracción | Verificación | Generación |
|---|---|---|---|---|
| A_en_proceso_sqlite | 104.2 / 201.6 | 185.2 / 361.4 | 26.4 / 350.7 | 0.0 / 0.0 |
| B_en_proceso_postgresql | 306.9 / 501.0 | 464.3 / 559.0 | 90.3 / 102.2 | 0.0 / 0.0 |
| C_durable_postgresql_worker | 507.7 / 786.5 | 680.0 / 822.3 | 97.1 / 133.3 | 236.2 / 316.3 |

### Transacciones / consultas extra

| Brazo | Sentencias SQL / xact_commit (med/máx) | SELECT / xact_rollback (med/máx) | Escritura / tup_returned (med/máx) | BEGIN / tup_inserted (med/máx) |
|---|---|---|---|---|
| A_en_proceso_sqlite | 20252 / 20252 | 4949 / 4949 | 4373 / 4373 | 4706 / 4706 |
| B_en_proceso_postgresql | 5443 / 5444 | 4040 / 4040 | 1190615 / 1204507 | 3290 / 3293 |
| C_durable_postgresql_worker | 9873 / 9897 | 6658 / 6681 | 2326990 / 2338436 | 3745 / 3747 |

### Llamadas al Proveedor y tareas/Intentos/reservas (por pasada)

| Brazo | Reps | Llamadas Proveedor | Tareas | Intentos | Reservas | Duración pasada (s) |
|---|---|---|---|---|---|---|
| A_en_proceso_sqlite | 3 | 234 / 234 | 0 / 0 | 0 / 0 | 0 / 0 | 28.62 / 29.42 |
| B_en_proceso_postgresql | 3 | 234 / 234 | 0 / 0 | 0 / 0 | 0 / 0 | 112.82 / 112.89 |
| C_durable_postgresql_worker | 3 | 234 / 234 | 40 / 40 | 40 / 40 | 234 / 234 | 124.51 / 124.80 |

## No regresión funcional (split eval)

### `tasas_0`

- Dataset: split `eval`, versión `sintetico-v1`, manifiesto `eb53fed59e7ca6fdea0357dc8037dc46589aa9c2ac842112c44e34484cde4aa6`, 30 legajos, 122 documentos, 582 campos esperados.
- Modos comparados: `en_proceso_sqlite` (llamadas Proveedor=234, tiempo=26.757 s), `durable_postgres_worker` (llamadas Proveedor=234, tiempo=126.503 s).
- Resultado: **30/30 legajos comparados sin diferencias** (`diferencias_total=0`).
- Política de aprobación/contratos: Se aprueba (POST /aprobar) y genera contrato (POST /contrato) solo cuando el Legajo queda en listo_para_aprobacion; los Legajos en requiere_revision no se aprueban ni generan Contrato en la comparación (la compuerta humana de P3 no se automatiza).
- Comparados: campos=756, contratos=10, documentos=122, excepciones=113, hallazgos=420, legajos=30, pasos=130, snapshots=10, uso_por_paso=60.
- Estados finales (iguales en ambos modos): contrato_generado=10, requiere_revision=20; snapshots=10; contratos=10.

Detalle por legajo (idéntico en ambos modos):

| Legajo | Estado final | Docs | Campos | Hallazgos | Excepciones abiertas | Snapshot hash (12) | Contratos | Hashes DOCX/PDF (8) |
|---|---|---|---|---|---|---|---|---|
| eval-001 | contrato_generado | 4 | 27 | 14 | 0 | 02744ad8dafb | 1 | v1:dce4b7e4/e490277d |
| eval-002 | contrato_generado | 4 | 27 | 14 | 0 | 3ee4cbe9e5ff | 1 | v1:29be0b7e/a706e6f0 |
| eval-003 | contrato_generado | 4 | 27 | 14 | 0 | 364c237ec5fd | 1 | v1:6619167c/346526fb |
| eval-004 | contrato_generado | 4 | 27 | 14 | 0 | 8a37db3aae10 | 1 | v1:2c39e2cd/5534b677 |
| eval-005 | contrato_generado | 4 | 27 | 14 | 0 | ae0755ed578c | 1 | v1:e1009783/a96d5d32 |
| eval-006 | contrato_generado | 4 | 27 | 14 | 0 | 0ec15149fb3c | 1 | v1:ec279d60/36b868f0 |
| eval-007 | contrato_generado | 4 | 27 | 14 | 0 | dfb827d1e2cb | 1 | v1:ceebd150/6177ade2 |
| eval-008 | contrato_generado | 4 | 27 | 14 | 0 | 8f19049e00fd | 1 | v1:65c45c0a/57d0b426 |
| eval-009 | contrato_generado | 4 | 27 | 14 | 0 | 45154839a509 | 1 | v1:1519a45a/54870c45 |
| eval-010 | contrato_generado | 4 | 27 | 14 | 0 | 2ecf7b31d1a0 | 1 | v1:cb6e0623/0e77ec36 |
| eval-011 | requiere_revision | 4 | 21 | 14 | 11 | — | 0 | — |
| eval-012 | requiere_revision | 3 | 21 | 14 | 9 | — | 0 | — |
| eval-013 | requiere_revision | 4 | 18 | 14 | 9 | — | 0 | — |
| eval-014 | requiere_revision | 3 | 18 | 14 | 8 | — | 0 | — |
| eval-015 | requiere_revision | 3 | 15 | 14 | 10 | — | 0 | — |
| eval-016 | requiere_revision | 3 | 15 | 14 | 9 | — | 0 | — |
| eval-017 | requiere_revision | 5 | 27 | 14 | 5 | — | 0 | — |
| eval-018 | requiere_revision | 5 | 27 | 14 | 6 | — | 0 | — |
| eval-019 | requiere_revision | 5 | 27 | 14 | 6 | — | 0 | — |
| eval-020 | requiere_revision | 5 | 27 | 14 | 6 | — | 0 | — |
| eval-021 | requiere_revision | 5 | 27 | 14 | 5 | — | 0 | — |
| eval-022 | requiere_revision | 4 | 27 | 14 | 4 | — | 0 | — |
| eval-023 | requiere_revision | 4 | 27 | 14 | 3 | — | 0 | — |
| eval-024 | requiere_revision | 4 | 27 | 14 | 4 | — | 0 | — |
| eval-025 | requiere_revision | 4 | 27 | 14 | 4 | — | 0 | — |
| eval-026 | requiere_revision | 4 | 27 | 14 | 2 | — | 0 | — |
| eval-027 | requiere_revision | 4 | 27 | 14 | 2 | — | 0 | — |
| eval-028 | requiere_revision | 4 | 27 | 14 | 2 | — | 0 | — |
| eval-029 | requiere_revision | 4 | 27 | 14 | 3 | — | 0 | — |
| eval-030 | requiere_revision | 5 | 27 | 14 | 5 | — | 0 | — |

## Smoke real opcional

- Estado: **pendiente de clave OpenCode Go**.
- Comando separado (no corre en CI ni por defecto): `python scripts/smoke_real_p6.py`.
- Si no existe `OPENCODE_API_KEY`, termina con estado «pendiente de clave OpenCode Go» y código 0 sin llamar a la red. Si existe, permite un legajo sintético acotado con presupuesto explícito y registra `usage.opencode` sin imprimir la clave.
- `make eval-real` se mantiene sin cambios de contrato.

## Límites honestos

- **At-least-once**: no hay exactly-once; un crash entre la llamada paga y el checkpoint puede repetir la llamada al Proveedor. El harness mide e informa esas llamadas duplicadas por separado; el fencing impide escrituras dobles de dominio.
- **N chico**: N por escenario es acotado (ver configuración). Las proporciones llevan IC 95 % Wilson, que es ancho con N chico; para tiempos se muestran mediana y máximo y no un p95 concluyente.
- **Proveedor falso**: los escenarios deterministas y el benchmark usan `ProveedorFalso`/`OcrFalso`/`ConvertidorPdfFalso` con costo 0 (o costos sintéticos en presupuesto); no miden costo, calidad ni latencia de un LLM real.
- **Medición local, no SLA**: el benchmark y los tiempos SIGKILL son de este entorno (fecha, commit, hardware, PostgreSQL y contenedor registrados arriba). No constituyen un acuerdo de nivel de servicio ni una comparación de proveedores.
- **Sin alta disponibilidad**: PostgreSQL y worker son procesos únicos locales; no se prueba failover, replicación ni pérdida de la base.
- **SIGKILL sólo Linux/POSIX**: en Windows no existe `SIGKILL` y la prueba se marca como omitida; la ejecución real se hace en Linux/CI/Docker. Los escenarios deterministas simulan la muerte con pausas, vencimiento de arriendo por reloj inyectable y fencing, por lo que no sustituyen la prueba real.
- **Conexiones y overhead**: el modo durable abre conexiones por operación; el overhead medido incluye ese costo y el sondeo del worker/API con la configuración declarada, y no debe extrapolarse sin volver a medir.
