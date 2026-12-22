-- 0003_pasos_clasificacion_uso.sql — Pasos del pipeline, Clasificación por
-- Documento y uso del Proveedor (ADR 0004, ADR 0006, ADR 0008, ADR 0009).
-- SQL portable (ADR 0007): sin tipos propietarios; los costos se guardan como
-- texto decimal canónico para no perder precisión.

CREATE TABLE pasos (
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    paso TEXT NOT NULL CHECK (paso IN (
        'recepcion',
        'clasificacion',
        'extraccion',
        'verificacion',
        'generacion'
    )),
    estado TEXT NOT NULL CHECK (estado IN (
        'pendiente',
        'en_curso',
        'completado',
        'fallido'
    )),
    version_paso TEXT NOT NULL,
    hash_entradas TEXT NOT NULL,
    intento INTEGER NOT NULL DEFAULT 0 CHECK (intento >= 0),
    iniciado_en TEXT,
    terminado_en TEXT,
    error_json TEXT,
    resultado_json TEXT,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL,
    UNIQUE (legajo_id, paso)
);

CREATE TABLE clasificaciones_documento (
    documento_id INTEGER PRIMARY KEY REFERENCES documentos (id) ON DELETE RESTRICT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    tipo TEXT NOT NULL CHECK (tipo IN (
        'dni',
        'recibo_sueldo',
        'contrato_alquiler',
        'otro'
    )),
    calidad TEXT NOT NULL CHECK (calidad IN (
        'legible',
        'rotado',
        'borroso',
        'ilegible'
    )),
    confianza TEXT NOT NULL CHECK (confianza IN ('alta', 'media', 'baja')),
    proveedor TEXT NOT NULL,
    modelo TEXT NOT NULL,
    version_prompt TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);

CREATE TABLE uso_proveedor (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    paso TEXT NOT NULL CHECK (paso IN (
        'recepcion',
        'clasificacion',
        'extraccion',
        'verificacion',
        'generacion'
    )),
    documento_id INTEGER REFERENCES documentos (id) ON DELETE RESTRICT,
    proveedor TEXT NOT NULL,
    modelo TEXT NOT NULL,
    version_prompt TEXT NOT NULL,
    tokens_entrada INTEGER NOT NULL CHECK (tokens_entrada >= 0),
    tokens_salida INTEGER NOT NULL CHECK (tokens_salida >= 0),
    costo_estimado_usd TEXT NOT NULL,
    latencia_ms INTEGER NOT NULL CHECK (latencia_ms >= 0),
    trace_id TEXT,
    creado_en TEXT NOT NULL
);

CREATE INDEX idx_pasos_legajo ON pasos (legajo_id);
CREATE INDEX idx_clasificaciones_legajo ON clasificaciones_documento (legajo_id);
CREATE INDEX idx_uso_proveedor_legajo ON uso_proveedor (legajo_id);
