# 17: Reintentos con backoff y jitter, errores tipados y espera persistida

**What to build:** El worker de P6 clasifica los errores del Proveedor y
reintenta los transitorios (timeout, conexión, 429, 5xx) con backoff
exponencial y Full Jitter sin retener el worker ni marcar el Paso como fallido
mientras queden intentos. La espera vive en `disponible_desde`; un `Retry-After`
del proveedor actúa como piso. Un error permanente o agotar el máximo de
intentos deja el Paso `fallido`, el Legajo en `error_procesamiento` y la tarea
`fallida`; un reintento explícito de P3 retoma desde el Paso fallido. Los
reintentos de reparación de JSON inválido de P3 siguen ocurriendo dentro del
Paso, cada uno como llamada paga observable.

**Blocked by:**
- 16 — Tarea durable de procesamiento en PostgreSQL con arriendo, fencing y
  recuperación.
- 10 — Proveedor OpenCode Go con prompts, errores de Paso mapeados, uso/costo
  y `trace_id` reservado; servidor HTTP falso para contrato.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [ ] Los errores tipados del Proveedor de 10 (`codigo`, `transitorio`,
      `cobro_confirmado`) se clasifican en transitorios (timeout, conexión, 429,
      5xx), permanentes (validación, 4xx no reintentables, JSON inválido tras
      los reintentos de P3) y presupuesto denegado. El mapeo usa los códigos
      estables y no depende de texto libre.
- [ ] El adaptador del Proveedor no reintenta errores de transporte por su
      cuenta: el worker es la única capa que reintenta timeouts/429/5xx. Los
      reintentos de JSON inválido de P3 (hasta 2) pertenecen a la misma
      ejecución del Paso y cada llamada queda individualmente observable para
      presupuesto y traza. Un test con servidor HTTP falso verifica que no hay
      reintentos ocultos.
- [ ] Ante error transitorio con intentos disponibles: se cierra el intento con
      resultado `error_transitorio`, se calcula el próximo `disponible_desde`
      con backoff exponencial y Full Jitter (base/tope configurables, azar y
      reloj inyectables), se respeta `Retry-After` como piso dentro del tope, se
      libera el arriendo y la tarea vuelve a `en_cola`. El worker no duerme ni
      retiene la tarea; mientras espera puede tomar otras.
- [ ] Durante la ventana de reintento el Paso sigue `en_curso` y el Legajo en
      `en_procesamiento`; no se persisten resultados parciales del Paso. Al
      reintentar, el Paso se ejecuta desde su inicio y al completarse confirma
      exactamente un resultado.
- [ ] El estado de espera sobrevive reinicios de API y worker: una tarea no se
      toma antes de `disponible_desde`; un crash durante la espera no pierde el
      plazo ni adelanta el reintento.
- [ ] Los intentos abandonados por vencimiento de arriendo cuentan para el
      máximo de intentos del Paso; al agotarlo, la tarea pasa a `fallida` con
      causa `intentos_agotados`, el Paso a `fallido` y el Legajo a
      `error_procesamiento`, con error saneado y evento de Auditoría.
- [ ] Un error permanente no se reintenta: la misma transacción de fallo deja
      Paso `fallido`, Legajo `error_procesamiento` y tarea `fallida`, sin datos
      parciales ni reintento automático.
- [ ] Un `POST /procesar` explícito desde `error_procesamiento` crea una tarea
      nueva que retoma desde el Paso fallido (incrementando su intento según
      P3), sin reejecutar Pasos completados; el contrato de respuesta de la API
      se conserva.
- [ ] La API de ejecución (o el detalle aditivo) lista los intentos de la tarea
      con número, resultado, código de error, `disponible_en`, duración y
      referencia al Paso; la lectura no expone PII ni claves.
- [ ] Tests deterministas con `ProveedorFalso` configurable y reloj/azar
      inyectados: timeout y luego éxito, 429 con `Retry-After`, 5xx hasta agotar,
      error permanente sin reintento, crash durante backoff, dos tareas donde
      una espera y la otra avanza, dos workers sin doble confirmación. Pasan en
      CI contra PostgreSQL real.
