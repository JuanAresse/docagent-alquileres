# 19: Presupuesto por legajo con reservas, liquidación y corte sin sobregiro

**What to build:** El presupuesto máximo por legajo de P3 se vuelve una garantía
durable. Cada `Legajo` tiene una cuenta en USD exactos (`Decimal` /
`NUMERIC(12,6)`) con límite tomado de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0,25 USD
de demo). Antes de cada llamada paga al Proveedor —incluidos los reintentos de
reparación de JSON de P3— el worker reserva una cota máxima garantizada; si no
cabe, no llama y falla con `presupuesto_excedido`. Al confirmar, liquida al
costo real y registra `UsoProveedor`; si el cobro es incierto, la reserva queda
no liquidada y sigue contando. El límite acumula todas las tareas y reintentos
explícitos del Legajo.

**Blocked by:**
- 17 — Reintentos con backoff y jitter, errores tipados y espera persistida.
- 10 — Uso del Proveedor con tokens/costo/latencia, presupuesto por legajo y
  por corrida, error `presupuesto_excedido`, `trace_id` y contrato de errores.

**Status:** ready-for-agent

**Nota:** ticket de la extensión P6 (Fase A en `workstreams/p6-long-running/`), publicado en este tracker para su implementación en un follow-up de P6. No lo implementa la Fase B de P3 (tickets 01–15).

- [ ] El ledger de presupuesto P6 usa USD exactos con 6 decimales (`Decimal` en
      Python, `NUMERIC(12,6)` en PostgreSQL; nunca punto flotante). El límite
      vigente del Legajo se toma de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` y se
      registra en la tarea; el tope por corrida de P3 sigue aplicando en
      Evaluaciones y no se reemplaza.
- [ ] Antes de cada llamada efectiva al Proveedor (cada invocación real, no solo
      cada Paso; las respuestas cacheadas por 04 no son llamadas pagas), el
      wrapper obtiene del adaptador una estimación máxima garantizada y, en una
      transacción que bloquea la cuenta del Legajo,
      verifica `liquidado + reservado + no_liquidado + estimación ≤ límite`.
      Si entra, crea una reserva `abierta` por `(intento, llamada_clave)` única
      y llama fuera de la transacción; si no entra, no se hace la llamada.
- [ ] Denegación: se registra el intento con `presupuesto_denegado`, el Paso
      queda `fallido` con código `presupuesto_excedido`, el Legajo en
      `error_procesamiento` y la tarea en `presupuesto_agotado` (terminal, sin
      reintento automático), con evento de Auditoría. No se invoca al Proveedor
      ni se crean datos parciales.
- [ ] Liquidación: cuando la llamada responde con costo real conocido, en la
      misma transacción con fencing que confirma el avance del Paso se actualiza
      la reserva a `liquidada` por el costo real (≤ estimación por contrato del
      adaptador), se libera la diferencia y se inserta `UsoProveedor` de P3 con
      tokens, modelo, precio/versión, latencia y `trace_id`. Una reserva no se
      liquida dos veces.
- [ ] Fallos: si el adaptador confirma que no hubo cobro (p. ej. 429,
      validación antes de ejecutar), la reserva pasa a `liberada`; si informa
      costo real, se liquida aunque la respuesta sea inválida; si el cobro es
      incierto (timeout, conexión cortada, 5xx sin uso, o worker muere/pierde el
      arriendo), pasa a `no_liquidada` y sigue descontada. El reintento debe
      reservar de nuevo y puede ser denegado.
- [ ] Caída entre reservar y confirmar: al reclamar el arriendo vencido, las
      reservas abiertas del intento abandonado pasan a `no_liquidada`; el
      invariante `liquidado + abierto + no_liquidado ≤ límite` se cumple en
      todas las transiciones. El reporte separa liquidado, no liquidado,
      abierto y liberado.
- [ ] Reintento explícito: un `POST /procesar` desde `error_procesamiento` crea
      una tarea nueva con el límite vigente de configuración, pero el ledger
      del Legajo conserva lo liquidado y no liquidado de tareas anteriores. Si
      el límite no aumentó, la próxima reserva vuelve a ser denegada.
- [ ] El adaptador del Proveedor expone/valida una cota máxima garantizada; un
      costo real mayor que la estimación se detecta como anomalía de contrato,
      se registra y no se permite continuar con sobregiro silencioso. Tests de
      contrato con servidor HTTP falso y `ProveedorFalso` con costos
      sintéticos.
- [ ] La lectura de ejecución del Legajo expone límite, liquidado, reservado,
      no liquidado, liberado, costo real y detalle por reserva/llamada sin PII.
- [ ] Tests contra PostgreSQL real con reloj inyectado: entra exacto en el
      límite, no entra (sin llamada), liquidación y saldo liberado, error sin
      cobro que libera, timeout incierto que no libera, caída entre reserva y
      confirmación, reintento que agota, reintento explícito que vuelve a
      denegar sin ampliar límite, invariante verificado en cada transición.
      Los tests de presupuesto del modo en proceso de P3 siguen verdes.
