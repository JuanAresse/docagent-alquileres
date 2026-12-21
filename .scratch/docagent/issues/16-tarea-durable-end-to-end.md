# 16: Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y recuperación

**What to build:** DocAgent suma un modo durable (`DOCAGENT_EJECUCION=durable`)
en el que `POST /api/legajos/{id}/procesar` encola o se une a una tarea durable
y un worker separado ejecuta los Pasos de P3 (Clasificación → Extracción →
Verificación) usando el registro de Pasos como checkpoint. El worker toma la
tarea con `FOR UPDATE SKIP LOCKED`, renueva un arriendo con heartbeat y confirma
cada Paso dentro de una transacción con fencing; si muere, otro worker retoma
desde el primer Paso incompleto sin repetir los completados. La API conserva su
contrato y el modo en proceso con SQLite sigue disponible para los tests de P3.

**Blocked by:**
- 01 — esqueleto FastAPI, configuración, migraciones, Auditoría, CI y Compose.
- 03 — persistencia de Paso con clave de idempotencia, `ProveedorFalso`,
  Clasificación y `POST /procesar` idempotente/reanudable.
- 04 — Extracción, Evidencia, Cruce OCR, Confianza y caché por Documento.
- 05 — Verificación determinística, Hallazgos/Excepciones y estados finales
  del procesamiento.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [ ] `DOCAGENT_EJECUCION=en_proceso|durable` validado al arrancar (por defecto
      `en_proceso`); en modo durable `DOCAGENT_DB_URL` exige PostgreSQL y la API
      y el worker validan conexión/migraciones. El modo en proceso con SQLite y
      los tests actuales de P3 siguen pasando.
- [ ] Migraciones y capa SQL de P6 en PostgreSQL: tablas de tareas durables,
      intentos y traza del legajo; adaptación de las tablas/triggers de P3
      necesarias para el modo durable (incluida la inmutabilidad de Auditoría y
      Snapshot) sin cambiar el dominio. Los tests de P3 corren también contra
      PostgreSQL en el job de P6.
- [ ] `POST /api/legajos/{id}/procesar` en modo durable: valida el estado como
      P3 (`ingresado`, `en_procesamiento`, `error_procesamiento`; 409 en otro),
      encola una tarea `procesar_legajo` o se une a la activa, pasa el Legajo a
      `en_procesamiento` y espera el resultado para responder con el mismo
      contrato de P3. Dos pedidos concurrentes crean una sola tarea activa; si
      el cliente corta, la tarea sigue; un reintento se une a la activa.
- [ ] Tabla de tareas con a lo sumo una tarea activa (`en_cola`/`ejecutando`)
      por `(tipo, legajo_id)`; estados de tarea `en_cola`, `ejecutando`,
      `completada`, `fallida`. Sin estado de tarea para aprobación.
- [ ] Worker separado (`docagent worker` o equivalente) que reclama tareas
      elegibles con `FOR UPDATE SKIP LOCKED`, asigna dueño/época/vencimiento,
      registra intento y late mientras trabaja. Con dos workers, cada tarea se
      ejecuta bajo un solo arriendo a la vez.
- [ ] El worker ejecuta los Pasos de P3 con su misma lógica y claves; un Paso
      `completado` es el checkpoint y no se reejecuta ni vuelve a llamar al
      Proveedor. Un Paso `en_curso` huérfano o `fallido` se retoma desde su
      inicio. La lógica de Pasos no se duplica entre modo en proceso y durable.
- [ ] Toda confirmación de Paso (resultado, estado del Legajo, `UsoProveedor`,
      evento de Auditoría con `trace_id` y avance de la tarea) ocurre en una
      transacción que bloquea la fila de la tarea y exige dueño, época y
      arriendo vigentes. Un worker vencido recibe rechazo de fencing y no deja
      escrituras de dominio ni de auditoría.
- [ ] Al morir el worker a mitad de un Paso, al vencer el arriendo otro worker
      toma la tarea, marca el intento anterior como abandonado y completa el
      procesamiento; los Pasos ya completados no se repiten y el Legajo termina
      en `requiere_revision` o `listo_para_aprobacion` según P3.
- [ ] Si un Paso falla sin reintento automático (esta entrega), la transacción
      deja el Paso `fallido`, el Legajo en `error_procesamiento` y la tarea
      `fallida`; un `POST /procesar` posterior crea una tarea nueva y retoma
      desde el Paso fallido. Un Legajo `rechazado` no crea tarea (409 de P3).
- [ ] El stack durable se levanta con Compose (override/perfil P6 con
      PostgreSQL de healthcheck y volumen, API y worker; sin pisar el Compose de
      13, que 22 integra al compose final). Un legajo sintético se procesa
      con `ProveedorFalso`/`OcrFalso` y la demo local muestra recuperación tras
      matar y reiniciar el worker.
- [ ] Tests en la costura API HTTP + worker contra PostgreSQL real, con reloj
      inyectable: alta/unión concurrente, dos workers, vencimiento de arriendo,
      fencing, reanudación sin repetir Pasos completados, fallo y reintento
      explícito, estados finales y contrato de respuesta de la API. Pasan en CI.
- [ ] Sin claves ni valores personales en logs, errores, auditoría ni archivos
      versionados; la espera de la API no bloquea el event loop.
