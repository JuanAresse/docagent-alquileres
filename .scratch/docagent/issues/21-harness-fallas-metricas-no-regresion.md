# 21: Harness de inyección de fallas, métricas de durabilidad y no regresión

**What to build:** Un harness reproducible ejecuta escenarios de falla
versionados contra el modo durable (proveedor falso, reloj y azar inyectables;
muerte real de worker con `SIGKILL` en Linux para la recuperación), produce
resultados crudos y un reporte con tasa de tareas completadas tras caída,
tiempo de reanudación, duplicados, tareas que exceden presupuesto y overhead de
latencia. Compara el pipeline en modo en proceso contra modo durable con los
mismos legajos sintéticos para verificar que P3 no cambió de resultado.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 18 — Compuerta de aprobación durable de P3 y Generación como tarea
  durable.
- 19 — Presupuesto por legajo con reservas, liquidación y corte sin
  sobregiro.
- 20 — Propagación de contexto OTel entre API, worker, reintentos,
  aprobación y generación.
- 09 — Dataset sintético de 50 legajos (20 `dev`, 30 `eval`) con Ground truth.
- 11 — Arnés de Evaluación y reporte determinista con `ProveedorFalso`.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [x] Escenarios deterministas versionados, ejecutables con un comando local y
      en CI sin red ni claves: caída simulada entre Pasos y dentro de un Paso
      antes/después de reservar, llamar y confirmar; arriendo vencido con
      fencing; dos workers compitiendo; timeout y 429 con `Retry-After`; 5xx
      agotado; error permanente; backoff que sobrevive reinicio; `POST /procesar`
      y `POST /contrato` duplicados secuenciales y concurrentes; flujo de
      excepción → resolución → aprobación → contrato; aprobación duplicada 409;
      rechazo terminal; crash entre aprobación y generación; crash durante
      generación; presupuesto exacto, insuficiente, con reserva no liquidada y
      reintento explícito; trazabilidad OTel completa sin PII.
- [x] Prueba de recuperación con muerte real: un worker en subproceso es
      terminado con `SIGKILL` contra PostgreSQL real durante Extracción y otra
      durante Generación; un segundo worker retoma al vencer el arriendo y
      completa. Verifica Pasos completados una sola vez, un solo Contrato,
      presupuesto y estados. Corre en CI Linux y se reproduce con Compose.
- [x] El harness registra por escenario y repetición: estado final de tarea y
      Legajo, tiempos de reclamo y reanudación, llamadas al Proveedor, costo
      liquidado/no liquidado/liberado, Contratos generados, snapshots y
      `trace_id`; los datos crudos quedan versionados o son reproducibles con
      semilla y configuración.
- [x] Reporte reproducible `docs/evaluacion-durabilidad-p6.md` (generado desde
      los JSON crudos) con definiciones de métricas, N por escenario,
      configuración (TTL de arriendo, heartbeat, backoff, máximo de intentos,
      presupuesto), commit, entorno y límites. Proporciones con IC 95 % Wilson
      cuando corresponde; con N chico se muestran muestras o mediana/máximo y no
      se presenta un p95 como concluyente. No se escriben resultados antes de
      correr la suite.
- [x] No regresión funcional: los 30 legajos del split `eval` de P3 se procesan
      con el mismo `ProveedorFalso`/`OcrFalso` en modo en proceso (SQLite) y en
      modo durable (PostgreSQL + worker); se comparan clasificación, extracción,
      verificación, Hallazgos/Excepciones, straight-through, resultado de
      aprobación y texto/hashes del Contrato generado. Cualquier diferencia
      falla la suite; los tests y el reporte determinista de P3 siguen verdes.
- [x] Benchmark de overhead con el mismo conjunto y proveedor falso: (a) modo
      en proceso sobre PostgreSQL vs. modo durable PostgreSQL + worker; (b) modo
      en proceso SQLite (stack P3) vs. modo durable PostgreSQL + worker. Reporta
      milisegundos agregados por Legajo y por Paso, transacciones/consultas
      extra y entorno (hardware/CI, versión de PostgreSQL, fsync). No se usa
      como SLA.
- [x] Comando de smoke real documentado y opcional: si existe
      `OPENCODE_API_KEY`, corre un legajo sintético acotado con presupuesto
      explícito; si no, termina marcado «pendiente de clave OpenCode Go» sin
      romper CI ni bloquear el reporte determinista. Los comandos de 12
      (`make eval-real`) siguen funcionando.
- [x] Las pruebas no usan `sleep` para simular vencimientos ni backoff; el reloj
      es inyectable. La prueba de proceso real usa timeouts acotados, limpia
      procesos y no deja archivos temporales huérfanos.
