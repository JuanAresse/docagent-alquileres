# 0006 — Estado persistido por Paso e idempotencia: diseño preparado para P6

Cada **Paso** del pipeline (Recepción, Clasificación, Extracción, Verificación,
Generación) persiste su estado (`pendiente`, `en_curso`, `completado`,
`fallido`), su versión, el hash de sus entradas y su resultado; el runner es
idempotente y reanuda desde el primer paso incompleto. La v1 lo ejecuta en el
proceso de la app, pero el estado vive en la base y no en memoria, para que P6
(cola durable, worker, reintentos, presupuesto, propagación OTel, pruebas de
falla) se agregue encima sin cambiar el modelo de dominio.

## Considered Options

- Orquestación en memoria: más simple, pero un fallo a mitad del pipeline
  pierde el avance y bloquea la extensión long-running.
- Cola y worker desde la v1: infraestructura antes de tener flujo completo y
  evaluaciones; el research lo desaconseja para la Ficha 6 antes de tiempo.
- Un framework de orquestación (Temporal, LangGraph): dependencia pesada para
  un pipeline de pasos lineales; P6 decidirá si suma un worker propio.

## Consequences

- Clave de idempotencia de un Paso: (legajo, paso, hash de entradas, versión
  del paso). Un paso `completado` con la misma clave no se vuelve a ejecutar ni
  llama de nuevo al **Proveedor**; uno `fallido` o `en_curso` huérfano se
  reintenta desde su inicio.
- Los eventos de **Auditoría** y los registros de uso del **Proveedor** reservan
  un campo `trace_id` para la propagación de trazas de P6.
- La aprobación humana y la aprobación del **Snapshot aprobado** son estados
  persistidos, no sesiones en memoria: sobreviven a un reinicio.
- Los efectos externos (llamadas al **Proveedor**, archivos generados) se
  direccionan por la clave de idempotencia para que un reintento no duplique
  resultados.
- **Caché por Documento en Clasificación y Extracción:** la propuesta del
  **Proveedor** y su uso se persisten por `(sha256 del Documento, proveedor,
  modelo, versión de prompt)` (y tipo en Extracción) en la misma transacción
  que la fila de `uso_proveedor`, Documento por Documento, antes de pasar al
  siguiente. Un fallo a mitad de cualquiera de los dos Pasos conserva el uso ya
  pagado de los documentos anteriores y el reintento no repite esas llamadas;
  el mismo Documento (mismo hash) en otro **Legajo** reutiliza la caché sin
  nuevo costo. La guardia de presupuesto por Legajo suma el uso persistido y,
  por lo tanto, contabiliza lo pagado antes del fallo. Los resultados de los
  Pasos informan llamadas reales (`llamadas_proveedor`) y aciertos de caché
  (`cache_hits_clasificacion` / `cache_hits_extraccion`).
- P6 no necesita tocar la máquina de estados del **Legajo** ni la API pública;
  su Fase A (21/12/2026) define las dependencias P3-D1 a P3-D6 que esta spec
  mapea en «Preparación para P6».
- P6 agrega un `db` PostgreSQL para el modo durable (`DOCAGENT_EJECUCION=durable`)
  con cola, arriendo/fencing, reintentos, reservas de presupuesto y OTel; el SQL
  de P3 debe ser portable (ADR 0007). Que el compose deploy-ready final use
  PostgreSQL es la extensión P6 (ADR 0012), implementada en los tickets 16–22.
