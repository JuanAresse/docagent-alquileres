# 0015 — Presupuesto por legajo en USD exactos con reservas conservadoras

**Estado:** aceptado en Fase A (21/12/2026), integrado como ADR 0015 de DocAgent e implementado en P6 (tickets 16–22, 22/12/2026); corresponde a P6 y no a la Fase B de P3 (`src/docagent/durable/presupuesto.py`).

## Contexto

P3 ya define `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0,25 USD de demo) y
`DOCAGENT_PRESUPUESTO_USD_CORRIDA` (3,00 USD de demo), registra el uso estimado
por llamada en `UsoProveedor` y corta con `presupuesto_excedido` cuando la
estimación acumulada supera el tope (tickets 03, 10 y 11 de P3). Ese control
compara antes de llamar, pero no es una reserva atómica que sobreviva a una
caída entre la llamada y el registro del uso, ni contabiliza el gasto incierto
de un timeout. Los reintentos y crashes pueden multiplicar el costo.

## Decisión

1. **Alcance por Legajo, acumulativo.** El límite es por `Legajo` y acumula
   todas las tareas de procesamiento y reintentos explícitos. Es el presupuesto
   máximo por tarea del alcance P6 (cada tarea procesa un legajo). El límite se
   toma de `DOCAGENT_PRESUPUESTO_USD_LEGAJO` (0,25 USD por defecto de demo) y se
   registra en cada tarea; los valores para un cliente real son decisión
   pendiente del owner. El tope por corrida de P3 sigue aplicando a las
   Evaluaciones y no se reemplaza.
2. **Unidad exacta.** USD con 6 decimales (micro-USD), `Decimal` en Python y
   `NUMERIC(12,6)` en PostgreSQL; nunca punto flotante.
3. **Reserva antes de cada llamada paga.** Antes de cada invocación efectiva al
   Proveedor (incluidos los reintentos de reparación de JSON de P3) el wrapper
   obtiene del adaptador una **estimación máxima garantizada** (precio
   versionado por el máximo de tokens de entrada/salida configurado). En una
   transacción corta que bloquea la cuenta del Legajo se verifica
   `liquidado + reservado + no_liquidado + estimación ≤ límite`; si entra, se
   crea una reserva `abierta` única por `(intento, llamada_clave)` y se llama
   fuera de la transacción. Si no entra, no se llama: el intento queda
   denegado, el Paso `fallido` con `presupuesto_excedido`, el Legajo en
   `error_procesamiento`, la tarea en `presupuesto_agotado` (terminal, sin
   reintento automático) y se registra Auditoría.
4. **Liquidación en la transacción fenced del Documento.** Cuando la llamada
   responde con costo real conocido, la reserva queda pendiente y `Procesador`
   la liquida en la misma transacción fenced que persiste el caché del
   Documento e inserta `UsoProveedor` con tokens/modelo/precio/latencia/
   `trace_id` (por Documento; la confirmación del Paso ocurre al final en su
   propia transacción fenced), actualizando la reserva a `liquidada` por el
   costo real y liberando la diferencia no usada. En fallos, la reserva se
   resuelve en una transacción fenced antes de propagar el error.
5. **Fallos y cobro incierto.** Si el adaptador confirma que no hubo cobro
   (429, validación antes de ejecutar), la reserva pasa a `liberada`. Si hay
   costo real informado, se liquida aunque la respuesta sea inválida. Si el
   cobro es incierto (timeout, conexión cortada, 5xx sin uso o arriendo vencido),
   la reserva pasa a `no_liquidada` y sigue descontada; el reintento debe
   reservar de nuevo y puede ser denegado. Al reclamar un arriendo vencido, las
   reservas abiertas del intento abandonado pasan a `no_liquidada`.
6. **Reintento explícito.** Un `POST /procesar` desde `error_procesamiento` crea
   una tarea nueva con el límite vigente, pero el ledger del Legajo conserva
   lo liquidado y no liquidado de tareas anteriores. Si el límite no aumentó,
   la próxima reserva vuelve a ser denegada. No hay recarga automática ni
   endpoint de ampliación en v1.
7. **Contrato del estimador y anomalía visible.** El adaptador del Proveedor
   garantiza que el costo real no supera la estimación máxima. Antes de cada
   llamada se garantiza `liquidado + reservado + no_liquidado + estimación ≤
   límite`; si no entra, no se llama. Un costo real mayor que la estimación se
   detecta como anomalía de contrato: se registra, audita y expone, se liquida
   al costo real y se corta la tarea sin reintento automático ni llamadas
   posteriores; `comprometido` puede superar el límite por ese cargo conocido y
   queda visible (nunca se continúa con sobregiro silencioso). En modo en
   proceso se conserva la guardia de P3; en modo durable el ledger P6 es la
   autoridad y la guardia de P3 se satisface a través de él.

## Alternativas consideradas

- **Contabilizar solo después de la respuesta (guardia de P3 actual):** una
  llamada concurrente o un crash después del cobro permiten superar el tope; no
  cumple «máximo por tarea».
- **Límite de tokens en lugar de dinero:** no controla el costo real cuando
  cambian modelo, precio o mezcla de entrada/salida; sirve dentro de la
  estimación, no como tope económico.
- **Límite de gasto en la cuenta del proveedor:** es global, no por legajo, y no
  necesariamente en tiempo real.
- **Liberar reservas de intentos abandonados:** subestimaría el gasto y
  permitiría sobregiros si el proveedor cobró; se prefiere una cota
  conservadora y visible.
- **Punto flotante (`float`/`double`) o `money`:** introduce redondeo y
  dependencia de configuración regional; se usan `Decimal`/`NUMERIC`.

## Consecuencias

- El costo contabilizado puede ser algo mayor que el gasto real cuando hay
  reservas no liquidadas; se informa como cota superior (liquidado, no
  liquidado, abierto y liberado por separado).
- El adaptador del Proveedor y P3 deben exponer una estimación máxima
  garantizada y permitir observar cada llamada efectiva (incluidos reintentos
  de JSON inválido); si no, 19 incluye el ajuste en el adaptador.
- Los tests usan USD sintéticos y `ProveedorFalso`/servidor HTTP falso, y
  verifican el invariante normal (`liquidado + abierto + no_liquidado ≤ límite`)
  antes de reservar/en cada transición sin anomalía, el borde «entra exacto», la
  denegación sin llamada, la reserva no liquidada tras caída, el reintento
  explícito que vuelve a denegar y la anomalía de contrato (costo real >
  estimación) visible que corta la tarea. Los tests de presupuesto de P3 siguen
  verdes.
