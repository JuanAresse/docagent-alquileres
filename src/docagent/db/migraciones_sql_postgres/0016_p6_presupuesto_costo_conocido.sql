-- 0016_p6_presupuesto_costo_conocido.sql — Append-only (revisión Codex 19):
-- distingue costo real conocido vs desconocido en uso_proveedor y acelera la
-- consulta de cargos históricos sin reserva (legajos previos a 0015).

ALTER TABLE uso_proveedor
    ADD COLUMN costo_conocido BOOLEAN NOT NULL DEFAULT TRUE;

CREATE INDEX idx_uso_proveedor_legajo_sin_reserva
    ON uso_proveedor (legajo_id)
    WHERE reserva_id IS NULL;
