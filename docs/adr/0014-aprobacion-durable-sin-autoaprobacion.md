# 0014 — La aprobación humana es la compuerta durable de P3; la Generación es una tarea durable aparte

**Estado:** aceptado en Fase A (21/12/2026), integrado como ADR 0014 de DocAgent e implementado en P6 (tickets 16–22, 22/12/2026); corresponde a P6 y no a la Fase B de P3 (`src/docagent/durable/orquestador.py`, `worker.py`).

## Contexto

P3 ya define que ningún `Legajo` pasa a `aprobado` sin una acción humana
explícita (ADR 0002 de P3), que un Legajo sin Excepciones queda
`listo_para_aprobacion` y que el `Snapshot aprobado` inmutable es la única
fuente de datos del `Contrato generado` (ADR 0010 de P3). Los estados,
resoluciones humanas, Excepciones y Snapshot se persisten en la base; el
Operador resuelve, aprueba o rechaza por los endpoints/UI existentes. P6 debe
hacer durable la espera y la reanudación sin duplicar esa entidad ni habilitar
aprobación automática, y sin retener un worker durante horas o días.

## Decisión

1. **No crear una entidad, tabla ni endpoints de «Aprobación» en P6.** La
   compuerta de aprobación es la de P3: estados persistidos del `Legajo`,
   `Excepción`, `Resolución humana`, `Snapshot aprobado`, `Rechazo` y Auditoría.
   Las acciones `resolver`, `aprobar` y `rechazar` siguen siendo las de P3, con
   el Operador configurado (`DOCAGENT_OPERADOR`), gates 409, Snapshot inmutable
   único y rechazo terminal.
2. **Sin worker retenido mientras se espera.** Cuando el procesamiento termina
   en `requiere_revision` o `listo_para_aprobacion`, la tarea durable de
   procesamiento queda `completada` y sin arriendo. No existe estado de tarea
   «esperando aprobación»: la espera vive en el estado persistido del Legajo y
   puede durar indefinidamente sin afectar la cola.
3. **Sin auto-aprobación ni vencimiento.** Ninguna tarea, reintento, caída o
   timeout aprueba. Si la API o el worker mueren, el Legajo conserva su estado,
   Excepciones y Snapshot; un Legajo `rechazado` no se procesa, aprueba ni
   genera.
4. **La Generación es una tarea durable separada, posterior a la aprobación.**
   `POST /api/legajos/{id}/contrato` en `aprobado` encola o se une a una tarea
   `generar_contrato` y espera el resultado; en `contrato_generado` P3 devuelve
   el Contrato existente sin crear tarea; en otro estado responde 409 sin
   tarea. El worker ejecuta el Paso de Generación de P3 leyendo exclusivamente
   el `Snapshot aprobado` y la plantilla versionada. La Generación es idempotente
   por `(snapshot, plantilla)` y usa escritura atómica/ruta determinística
   (ADR 0013).
5. **Reanudación tras aprobación.** Un crash o reinicio de API/worker entre
   `aprobar` y `POST /contrato`, o durante la Generación, no pierde el Snapshot
   ni la aprobación: la Generación se completa al reintentar o al vencer el
   arriendo, produciendo un único `Contrato generado`. Si la Generación falla,
   el Legajo sigue `aprobado`, el Paso de Generación queda `fallido` y la tarea
   `fallida`; un nuevo `POST /contrato` crea otra tarea.

## Alternativas consideradas

- **Entidad y endpoints de aprobación propios de P6:** duplicarían estados,
  actores y reglas de P3 (Snapshot, Auditoría, gates) y abrirían la puerta a
  dos verdades sobre qué está aprobado.
- **Sostener un request HTTP o un worker con la tarea tomada mientras el
  humano decide:** no sobrevive a timeouts/reinicios, desperdicia capacidad y
  un revisor lento bloquea la cola.
- **Aprobar automáticamente tras un timeout o reintento:** viola la regla de
  negocio de P3 y del research.
- **Encadenar la Generación automáticamente al aprobar:** cambiaría el flujo y
  la API de P3 (`POST /contrato` explícito, con gates y respuesta propia); P6
  no lo hace en v1. Si el producto lo quisiera, sería un cambio de P3 con su
  propio ticket.
- **Temporal signals / Step Functions task token:** resolverían la espera, pero
  se descartó el motor externo en ADR 0012; los estados persistidos de P3
  ya cumplen la función para este alcance.

## Consecuencias

- P6 no toca la máquina de estados del Legajo ni la API de aprobación; los tests
  de «sin aprobación automática» de P3 siguen siendo la garantía de dominio y
  P6 agrega pruebas de caída/reinicio alrededor de la compuerta.
- La demora humana no cuenta como latencia de P6; el tiempo de reanudación tras
  aprobación se mide desde el commit de `/aprobar` (o desde `POST /contrato`)
  hasta el Contrato generado cuando se inyecta una caída.
- La Generación es un Paso de P3 más, con su registro de `Paso`; no tiene
  llamadas pagas al Proveedor en v1, por lo que el ledger de presupuesto aplica
  al procesamiento.
