# 0016 — Contexto OTel persistido por legajo y spans nuevos por intento y por Paso

**Estado:** aceptado en Fase A (21/12/2026), integrado como ADR 0016 de DocAgent e implementado en P6 (tickets 16–22, 22/12/2026); corresponde a P6 y no a la Fase B de P3 (`src/docagent/observabilidad.py`, `proveedores/instrumentacion.py`, `durable/trazas.py`).

## Contexto

P3 ya reserva un campo `trace_id` en `UsoProveedor` y en los eventos de
Auditoría (ADR 0006 y tickets 03/10 de P3), pero la ejecución durable cruza
procesos (API → worker), reintentos, arriendos vencidos, una espera humana
potencialmente larga y una Generación posterior. El contexto OTel en memoria
(`contextvars`) se pierde al cambiar de proceso o reiniciar; reutilizar un span
terminado o dejar un span abierto durante horas produce trazas inválidas y
difíciles de leer. Hay que propagar el contexto sin filtrar PII.

## Decisión

1. **Carrier W3C persistido por Legajo.** Al encolar la primera tarea de
   procesamiento, dentro del span activo de la API se inyecta el contexto W3C
   con el propagador de OTel y se persisten solo `traceparent` y, si existe,
   `tracestate` en una traza de Legajo. Se descarta `baggage` (el propagador por
   defecto de Python puede incluirlo; no se guarda). Si el request de
   `/aprobar` tiene una traza activa, se guarda el carrier de esa decisión; al
   pedir `/contrato` se registra el carrier de la solicitud. Solo se guardan
   claves de traza, nunca datos personales.
2. **Span nuevo por intento de tarea y por Paso.** Cada intento abre un span
   nuevo (`span_id` nuevo) en el mismo `trace_id` del Legajo, usando como padre
   el contexto remoto extraído del carrier persistido —aunque el worker arranque
   en otro proceso— con links al intento anterior y, si corresponde, al span de
   la decisión de aprobación (que puede estar en otra traza; los links no
   fusionan trazas). Cada Paso ejecutado abre un span hijo
   `docagent.paso.<paso>`. Nunca se reutiliza un span terminado ni se depende
   de `contextvars` entre procesos. Los spans de intento se cierran al liberar
   el arriendo; no quedan abiertos durante backoff, espera de aprobación ni
   entre tareas.
3. **Spans GenAI.** Cada llamada al Proveedor abre un span hijo `CLIENT`
   `gen_ai.client.inference` con las convenciones GenAI de OTel fijadas en
   **v0.1.0** (release del 21/11/2026, estado *Development*): atributos
   requeridos `gen_ai.operation.name`, `gen_ai.provider.name` y
   `gen_ai.request.model` (condicional); recomendados de tokens
   (`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`), respuesta y
   `error.type` en fallos. La captura de prompts, mensajes o respuestas queda
   deshabilitada (`NO_CONTENT`). No se usa `gen_ai.conversation.id` con un
   UUID/trace id de relleno. Los atributos propios usan prefijo `docagent.*`
   (legajo, tarea, paso, intento, checkpoint, arriendo, presupuesto). No hay
   semconv publicada para colas PostgreSQL, arriendos ni aprobaciones: es
   modelado propio, no conformidad pretendida con mensajería.
4. **`trace_id` en P3.** El worker propaga el `trace_id` actual a
   `UsoProveedor.trace_id` y a los eventos de Auditoría de P3 mediante las
   interfaces de P3, sin escribir tablas directamente. La cadena de hashes de
   Auditoría sigue siendo válida.
5. **Sin PII ni contenido.** Prohibido en spans, logs, errores y eventos:
   texto de documentos, nombres, CUIL, montos, firmas, prompts, respuestas o
   claves. Solo IDs internos, hashes, conteos, costos, duraciones, códigos de
   error y metadatos de modelo.
6. **Exportación no bloqueante y no fuente de verdad.** En pruebas se usa un
   `TracerProvider` aislado con `SimpleSpanProcessor(InMemorySpanExporter())`;
   en ejecución, exportador OTLP por lotes hacia un colector OTel opcional en
   Compose, con `service.name` distinto para API y worker. Si el exportador
   falla o no hay colector, la tarea completa igual. La base y el harness son la
   fuente de verdad; las trazas (sujetas a muestreo) no se usan como prueba de
   completitud.

## Alternativas consideradas

- **Confiar en el contexto en memoria del worker:** se pierde tras un reinicio,
  un cambio de proceso o la espera de aprobación.
- **Un solo span para toda la tarea:** quedaría abierto horas o días (incluida
  la espera humana), con duraciones engañosas y riesgo de spans huérfanos si el
  worker muere.
- **Una traza nueva por reintento o por tarea de generación:** rompe la
  continuidad que se quiere demostrar; los intentos y la aprobación quedarían
  inconexos.
- **Usar semconv de mensajería como contrato para la cola en PostgreSQL:** no
  existe un perfil publicado para tablas PostgreSQL y esas convenciones están
  en *Development*. Se toma la idea general de spans productor/consumidor y
  links como modelado propio.
- **Guardar prompts o respuestas en atributos:** viola privacidad y aumenta
  costo de observabilidad; en v0.1.0 la captura de contenido es opt-in y se
  deja en `NO_CONTENT`.
- **Usar el `trace_id` como identificador de conversación GenAI:** los docs de
  GenAI desaconsejan expresamente usar un UUID o trace id de relleno.

## Consecuencias

- La versión de convenciones GenAI (v0.1.0, *Development*) y los nombres de
  atributos se fijan en dependencias/tests y se documenta que pueden cambiar;
  lo que no esté en esa versión usa atributo propio. Nunca se editan a mano
  `traceparent` ni el flag de muestreo.
- Los intentos guardan `trace_id`/`span_id` para auditoría y para enlazar el
  siguiente intento; P3 `UsoProveedor`/Auditoría reciben el `trace_id`.
- Las pruebas verifican un mismo `trace_id` a través de reintentos, reinicio de
  worker, aprobación y generación; `span_id` nuevos; links; spans GenAI con
  atributos y sin contenido; ausencia de PII; exportador caído no bloquea.
- El costo operativo es bajo y el colector queda opcional; no se agrega una
  dependencia de infraestructura al camino crítico.
