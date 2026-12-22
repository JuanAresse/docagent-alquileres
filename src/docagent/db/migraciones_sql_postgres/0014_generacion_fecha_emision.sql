-- 0014_generacion_fecha_emision.sql — Fecha de emisión estable por tarea de
-- Generación. Append-only: no edita 0011; 0012 corresponde a reintentos y 0013
-- a paso iniciado (ticket 17). La columna es NULL para tareas de procesamiento y
-- la fija el encolado de generar_contrato con el reloj inyectado, para
-- reutilizarla en todos los intentos/reclamos de la misma tarea.

ALTER TABLE tareas_durables ADD COLUMN fecha_emision DATE;
