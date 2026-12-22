# 0013 — Ejecución at-least-once: checkpoints = Pasos de P3, arriendo con fencing y efectos idempotentes

**Estado:** aceptado en Fase A (21/12/2026), integrado como ADR 0013 de DocAgent e implementado en P6 (tickets 16–22, 22/12/2026); corresponde a P6 y no a la Fase B de P3 (`src/docagent/durable/worker.py`, `repositorio.py`).

## Contexto

Un worker puede morir antes de llamar al Proveedor, después de que el proveedor
cobró pero antes de guardar el resultado, o después de escribir un archivo pero
antes del commit. Si el heartbeat falla, otro worker puede tomar la tarea
mientras el primero sigue vivo. P3 ya persiste Pasos con clave de idempotencia
`(legajo, paso, hash de entradas, versión)` y declara que un Paso `completado`
no se reejecuta ni vuelve a llamar al Proveedor, mientras uno `fallido` o
`en_curso` huérfano se reintenta desde su inicio (ADR 0006 de P3). Hay que
definir qué se garantiza y cómo se impide que un worker vencido escriba.

## Decisión

1. **Ejecución at-least-once.** No se promete exactly-once para llamadas al
   Proveedor ni para el procesamiento. Un crash en la ventana entre el despacho
   de la llamada paga y la confirmación puede repetir esa llamada; la reserva de
   presupuesto (ADR 0015) acota el gasto y las métricas cuentan por separado
   «llamadas duplicadas» de «tareas/Pasos/Contratos duplicados».
2. **Checkpoint = Paso `completado` de P3.** No hay una segunda tabla de
   checkpoints: el worker usa el registro de Pasos de P3 (resultado, versión,
   hash de entradas, clave de idempotencia). Al reanudar, retoma desde el primer
   Paso no completado; un `en_curso` huérfano o `fallido` se ejecuta de nuevo
   desde su inicio.
3. **Arriendo con época y fencing transaccional.** La tarea durable tiene dueño,
   época y vencimiento. Cada confirmación (Paso, `UsoProveedor`, Auditoría,
   estado del Legajo, liquidación de presupuesto y avance de la tarea) ocurre en
   una transacción que bloquea la fila de la tarea, exige dueño/época/arriendo
   vigentes y escribe el dominio de P3 dentro de esa misma transacción. Si el
   fencing falla, se revierte todo: un worker vencido no deja escrituras de
   dominio ni de auditoría.
4. **Heartbeat independiente del paso en curso.** Un latido renueva el arriendo
   solo si dueño y época coinciden; corre en una tarea asíncrona para que una
   llamada lenta al Proveedor o LibreOffice no lo bloquee. Si el worker muere o
   se cuelga, el arriendo vence y otro worker toma la tarea; las reservas
   abiertas del intento abandonado pasan a no liquidadas.
5. **Efectos externos idempotentes.** La Generación usa la clave de P3
   `(snapshot aprobado, plantilla versionada)`, ruta determinística por
   `(legajo, snapshot_hash, plantilla)`, escritura atómica (temporal + rename) y
   registro único de `ContratoGenerado`. Repetir la Generación devuelve el mismo
   contrato y no crea filas ni archivos adicionales.
6. **Reclamo seguro.** La toma usa `FOR UPDATE SKIP LOCKED` en una transacción
   corta y actualiza estado con `WHERE` de estado esperado, verificando filas
   afectadas; dos workers no obtienen la misma tarea.

## Alternativas consideradas

- **Exactly-once con transacción distribuida:** el proveedor de modelos y el
  sistema de archivos no participan de una transacción con PostgreSQL. Exigirlo
  sería una promesa falsa o requeriría coordinación externa fuera de alcance.
- **Mantener la fila de la tarea bloqueada durante toda la llamada al
  Proveedor:** evita que otro worker la tome, pero abre una transacción larga
  durante segundos o minutos (el manual de PostgreSQL lo desaconseja), agota el
  pool y, si el worker muere, el bloqueo persiste hasta que la base cierra la
  sesión. El arriendo con heartbeat y fencing evita ese lock largo.
- **Guardar el resultado del Paso y el avance de la tarea en transacciones
  separadas:** produce estados parciales: un Paso completado sin uso registrado,
  uso duplicado o tarea que repite un Paso ya hecho. La transacción con fencing
  mantiene consistencia.
- **Tabla de checkpoints propia de P6:** duplicaría la verdad de P3 (Pasos y
  resultados) y podría desincronizarse. Se usa el registro de Pasos de P3.
- **Bloquear por legajo en memoria del worker:** no sobrevive reinicios ni
  coordina procesos; no reemplaza el arriendo persistido.

## Consecuencias

- Los repositorios/servicios de P3 deben poder ejecutar sus escrituras de Paso,
  uso, auditoría y estado dentro de la transacción que abre P6 (conexión o
  unidad de trabajo inyectada). Si hoy no lo permiten, 16 incluye ese
  prefactor mínimo sin cambiar dominio ni API.
- Un crash en la ventana crítica de una llamada paga puede duplicar esa llamada;
  es un límite declarado y presupuestado, no un bug.
- Las pruebas deben inyectar fallas antes/después de reservar, llamar y
  confirmar, con arriendo vencido y con dos workers; la muerte real de worker se
  prueba con `SIGKILL` contra PostgreSQL real.
- La generación de archivos debe tolerar un archivo huérfano de un intento
  fenced: se sobrescribe con el mismo nombre lógico, nunca se duplica.
