-- 0013_p6_paso_iniciado.sql — Marca de inicio efectivo del Paso en el intento.
-- Append-only: permite distinguir un intento abandonado antes de incrementar
-- pasos.intento (debe consumir cupo al reclamar) de uno ya contabilizado.

ALTER TABLE intentos_tarea
    ADD COLUMN paso_iniciado BOOLEAN NOT NULL DEFAULT FALSE;
