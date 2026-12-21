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

- [ ] Al completar el procesamiento, la tarea queda `completada` y el Legajo en
      `requiere_revision` o `listo_para_aprobacion` según P3; no hay tarea
      activa ni arriendo mientras el Legajo espera revisión o aprobación.
- [ ] Un Legajo esperando revisión o aprobación no bloquea al worker: otros
      Legajos se procesan y completan normalmente. La espera sobrevive
      reinicios de API y worker sin cambiar el estado del Legajo.
- [ ] Las acciones `POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver`,
      `POST /api/legajos/{id}/aprobar` y `POST /api/legajos/{id}/rechazar`
      conservan exactamente el comportamiento de P3 en modo durable: actor
      Operador configurado, motivo obligatorio, gates 409, Snapshot inmutable
      único, rechazo terminal y Auditoría. Ningún camino de P6 ni del worker
      crea un Snapshot o pasa un Legajo a `aprobado`.
- [ ] Repetir `aprobar` en `aprobado` (o aprobar con Excepciones abiertas,
      Pasos incompletos o estado incorrecto) devuelve 409 de P3 sin crear un
      segundo Snapshot ni tarea; un Legajo `rechazado` no encola Generación.
- [ ] `POST /api/legajos/{id}/contrato` en modo durable:
      - en `aprobado`, encola una tarea `generar_contrato` o se une a la activa
        y espera el resultado para responder con el contrato de P3;
      - en `contrato_generado`, devuelve el Contrato existente de P3 sin crear
        tarea, archivos ni registros;
      - en cualquier otro estado devuelve 409 de P3 sin crear tarea.
- [ ] Dos `POST /contrato` concurrentes sobre el mismo Legajo en `aprobado`
      crean una sola tarea activa; ambos reciben el mismo Contrato. Si el
      cliente corta, el worker completa la Generación.
- [ ] El worker ejecuta la Generación de P3 únicamente desde el Snapshot
      aprobado y la plantilla versionada; persiste el Contrato generado, los
      hashes, el estado `contrato_generado` y el evento de Auditoría en la
      transacción con fencing. Un worker vencido no puede confirmar el
      Contrato.
- [ ] Crash o reinicio de API/worker entre `aprobar` y `POST /contrato`: el
      Legajo sigue `aprobado` con su Snapshot y la Generación funciona al
      pedido. Crash del worker a mitad de la Generación: al vencer el arriendo
      otro worker retoma el Paso de Generación desde su inicio y produce
      exactamente un Contrato (mismos hashes, sin filas ni archivos duplicados).
- [ ] Si la Generación falla (error de render, dato faltante, conversión), el
      Paso de Generación queda `fallido`, la tarea `fallida` y el Legajo sigue
      `aprobado`; un nuevo `POST /contrato` crea una tarea nueva y puede
      completar. No se crea un Contrato roto ni se pierde la aprobación.
- [ ] Tests en la costura API HTTP + worker contra PostgreSQL real con
      `ProveedorFalso`/`OcrFalso` y reloj inyectado: flujo con excepción,
      resolución, aprobación, contrato y descarga; gates 409; aprobación
      duplicada; rechazo; espera sin worker; crash entre aprobación y
      generación; crash durante generación; duplicados concurrentes; fallo y
      reintento de generación. Pasan en CI.
