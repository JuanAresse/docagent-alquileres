# 20: Propagación de contexto OTel entre API, worker, reintentos, aprobación y generación

**What to build:** Un Legajo conserva su contexto de traza W3C desde el primer
`POST /procesar` durable hasta la Generación posterior a la aprobación. Cada
intento de tarea, cada Paso y cada llamada al Proveedor abren spans nuevos en
esa misma traza, enlazados cuando corresponde, aunque el worker esté en otro
proceso o hayan pasado horas. Los campos `trace_id` de `UsoProveedor` y
Auditoría de P3 se completan. Nada de PII, prompts ni respuestas en spans o
logs.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 18 — Compuerta de aprobación durable de P3 y Generación como tarea
  durable.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [ ] Al encolar la primera tarea de procesamiento, dentro del span activo de la
      API se inyecta el contexto W3C y se persisten en la traza del Legajo solo
      `traceparent` y, si existe, `tracestate`; se descarta `baggage`. Al
      aprobar con una traza activa se guarda el carrier de esa decisión; al
      pedir el contrato se registra el carrier de esa solicitud.
- [ ] Todos los intentos de procesamiento (primer intento, reintentos tras
      error, tomas tras arriendo vencido) y de Generación comparten el mismo
      `trace_id` del Legajo, aunque el worker arranque sin contexto en memoria.
      Cada intento abre un span nuevo con `span_id` nuevo, usando el contexto
      persistido como padre; nunca se reutiliza un span terminado ni se depende
      de `contextvars` entre procesos.
- [ ] Los spans de intentos posteriores agregan links (al crearse) al intento
      anterior; la Generación agrega además un link al span de la decisión de
      aprobación cuando existe (aunque esté en otra traza; los links no fusionan
      trazas). Cada Paso ejecutado abre un span hijo
      `docagent.paso.<clasificacion|extraccion|verificacion|generacion>`.
      Ningún span de intento queda abierto durante backoff, espera de
      aprobación o entre tareas.
- [ ] Cada llamada al Proveedor abre un span hijo `CLIENT`
      `gen_ai.client.inference` con las convenciones GenAI v0.1.0 fijadas
      (publicada el 21/11/2026, estado Development): atributos requeridos
      `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`;
      recomendados de tokens (`gen_ai.usage.input_tokens`,
      `gen_ai.usage.output_tokens`), respuesta y `error.type` en fallos. La
      captura de prompts/mensajes/respuestas queda deshabilitada
      (`NO_CONTENT`). Atributos propios con prefijo `docagent.*` (legajo, tarea,
      paso, intento, checkpoint, arriendo, presupuesto). No se finge
      conformidad con semconv de mensajería ni se usa `gen_ai.conversation.id`
      con un UUID de relleno.
- [ ] El `trace_id` actual se propaga a `UsoProveedor.trace_id` y a los eventos
      de Auditoría de P3 (a través de las interfaces de P3, sin escribir tablas
      directamente); la cadena de hashes de Auditoría sigue siendo válida.
      Tests de P3 que ya verifican campos `trace_id` reservados siguen pasando.
- [ ] Prueba de privacidad: spans, logs, errores, eventos de auditoría y
      `UsoProveedor` no contienen valores de campos personales, texto de
      documentos, prompts, respuestas ni claves; solo IDs, hashes, conteos,
      costos, duraciones, códigos y metadatos de modelo.
- [ ] En pruebas se usa un `TracerProvider` aislado con `SimpleSpanProcessor` e
      `InMemorySpanExporter`: se verifica un mismo `trace_id` a través de
      reintento, reinicio de worker en otro proceso, aprobación y generación;
      `span_id` distintos por intento; links correctos; spans GenAI con
      atributos y sin contenido; `trace_id` en P3.
- [ ] Si el exportador OTel falla o no hay colector, la tarea completa igual y
      el resultado de dominio no cambia. La suite no usa las trazas como prueba
      de completitud.
- [ ] En Compose, un servicio colector OTel opcional (perfil de
      observabilidad) recibe OTLP con `service.name` distinto para API y worker;
      el flujo por defecto sigue funcionando sin él.
