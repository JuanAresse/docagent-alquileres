-- 0006_resoluciones_humanas.sql - Resoluciones humanas (asignar valor,
-- aceptacion justificada y rechazo del Legajo) con Operador, motivo y valores
-- anterior/nuevo (ADR 0002, ADR 0004, ADR 0005, ADR 0007).
-- SQL portable: timestamps y valores canonicos como texto; booleanos no aplican.

CREATE TABLE resoluciones_humanas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    excepcion_id INTEGER REFERENCES excepciones (id) ON DELETE RESTRICT,
    accion TEXT NOT NULL CHECK (accion IN (
        'asignar_valor',
        'aceptar_justificada',
        'rechazo'
    )),
    regla_id TEXT,
    documento_id INTEGER REFERENCES documentos (id) ON DELETE RESTRICT,
    campo TEXT,
    valor_anterior TEXT,
    valor_nuevo TEXT,
    motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
    operador TEXT NOT NULL CHECK (length(trim(operador)) > 0),
    creado_en TEXT NOT NULL
);

CREATE INDEX idx_resoluciones_legajo ON resoluciones_humanas (legajo_id, id);
CREATE INDEX idx_resoluciones_excepcion ON resoluciones_humanas (excepcion_id);
