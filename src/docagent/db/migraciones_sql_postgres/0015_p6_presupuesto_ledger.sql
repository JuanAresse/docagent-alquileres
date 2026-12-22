-- 0015_p6_presupuesto_ledger.sql — Ledger de presupuesto por Legajo (ticket 19).
-- Append-only: no edita 0011-0014. Agrega el resultado de intento
-- `presupuesto_denegado`, metadatos/detalle a `reservas_presupuesto` y vínculo
-- con `uso_proveedor` (precio/versión, origen del costo y reserva liquidada).

ALTER TABLE intentos_tarea
    DROP CONSTRAINT IF EXISTS intentos_tarea_resultado_check;

ALTER TABLE intentos_tarea
    ADD CONSTRAINT intentos_tarea_resultado_check
    CHECK (
        resultado IS NULL OR resultado IN (
            'completado',
            'abandonado',
            'error_transitorio',
            'error_permanente',
            'intentos_agotados',
            'presupuesto_agotado',
            'presupuesto_denegado'
        )
    );

ALTER TABLE reservas_presupuesto
    ADD COLUMN paso TEXT CHECK (
        paso IS NULL OR paso IN (
            'recepcion',
            'clasificacion',
            'extraccion',
            'verificacion',
            'generacion'
        )
    ),
    ADD COLUMN documento_id BIGINT REFERENCES documentos (id) ON DELETE RESTRICT,
    ADD COLUMN operacion TEXT CHECK (
        operacion IS NULL OR operacion IN ('clasificar', 'extraer')
    ),
    ADD COLUMN proveedor TEXT,
    ADD COLUMN modelo TEXT,
    ADD COLUMN version_prompt TEXT,
    ADD COLUMN version_precio TEXT,
    ADD COLUMN liberado_usd NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (liberado_usd >= 0),
    ADD COLUMN anomalia_contrato BOOLEAN NOT NULL DEFAULT FALSE;

ALTER TABLE reservas_presupuesto
    ADD CONSTRAINT reservas_presupuesto_liquidada_costo_check
    CHECK (estado <> 'liquidada' OR costo_real_usd IS NOT NULL);

ALTER TABLE reservas_presupuesto
    ADD CONSTRAINT reservas_presupuesto_costo_solo_liquidada_check
    CHECK (costo_real_usd IS NULL OR estado = 'liquidada');

ALTER TABLE reservas_presupuesto
    ADD CONSTRAINT reservas_presupuesto_liberado_cota_check
    CHECK (liberado_usd <= estimado_usd);

CREATE INDEX idx_reservas_presupuesto_estado
    ON reservas_presupuesto (estado, legajo_id);

ALTER TABLE uso_proveedor
    ADD COLUMN version_precio TEXT,
    ADD COLUMN costo_origen TEXT,
    ADD COLUMN reserva_id BIGINT REFERENCES reservas_presupuesto (id) ON DELETE RESTRICT;

CREATE UNIQUE INDEX uq_uso_proveedor_reserva
    ON uso_proveedor (reserva_id)
    WHERE reserva_id IS NOT NULL;

-- Cuenta de presupuesto por Legajo: fila dedicada que se bloquea con FOR UPDATE
-- en cada transición del ledger, sin acoplarse al lock de la fila de legajos.
CREATE TABLE cuentas_presupuesto (
    legajo_id TEXT PRIMARY KEY REFERENCES legajos (id) ON DELETE RESTRICT,
    creado_en TIMESTAMPTZ NOT NULL,
    actualizado_en TIMESTAMPTZ NOT NULL
);
