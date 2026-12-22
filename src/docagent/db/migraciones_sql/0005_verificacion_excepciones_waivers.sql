-- 0005_verificacion_excepciones_waivers.sql - Hallazgos, Excepciones y waivers de
-- la Verificacion determinista (ADR 0002, ADR 0004, ADR 0007, ADR 0011).
-- SQL portable: los JSON se guardan como texto canonico y los booleanos como 0/1.

CREATE TABLE hallazgos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    intento INTEGER NOT NULL CHECK (intento >= 1),
    regla_id TEXT NOT NULL,
    version_reglas TEXT NOT NULL,
    resultado TEXT NOT NULL CHECK (resultado IN (
        'conforme',
        'discrepancia',
        'no_verificable'
    )),
    explicacion TEXT NOT NULL,
    referencias_json TEXT NOT NULL,
    valores_json TEXT NOT NULL,
    waiver_aplicado INTEGER NOT NULL DEFAULT 0 CHECK (waiver_aplicado IN (0, 1)),
    origen TEXT NOT NULL CHECK (origen IN ('verificacion', 'clasificacion')),
    creado_en TEXT NOT NULL,
    UNIQUE (legajo_id, intento, regla_id)
);

CREATE INDEX idx_hallazgos_legajo ON hallazgos (legajo_id, intento);

CREATE TABLE excepciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    hallazgo_id INTEGER NOT NULL REFERENCES hallazgos (id) ON DELETE RESTRICT,
    regla_id TEXT NOT NULL,
    version_reglas TEXT NOT NULL,
    intento INTEGER NOT NULL CHECK (intento >= 1),
    estado TEXT NOT NULL CHECK (estado IN ('abierta', 'resuelta', 'superada')),
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL,
    UNIQUE (hallazgo_id)
);

CREATE INDEX idx_excepciones_legajo ON excepciones (legajo_id, estado);

CREATE TABLE waivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    regla_id TEXT NOT NULL,
    referencias_json TEXT NOT NULL,
    clave_referencias TEXT NOT NULL,
    motivo TEXT NOT NULL,
    operador TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (legajo_id, regla_id, clave_referencias)
);

CREATE INDEX idx_waivers_legajo ON waivers (legajo_id);
