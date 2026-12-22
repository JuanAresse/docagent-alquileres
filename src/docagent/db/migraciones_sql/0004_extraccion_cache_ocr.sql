-- 0004_extraccion_cache_ocr.sql - Campos extraídos con Evidencia/Confianza y
-- caché por Documento de Extracción y OCR (ADR 0003, ADR 0004, ADR 0006, ADR 0007).
-- SQL portable: los JSON se guardan como texto canónico.

CREATE TABLE campos_extraidos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    documento_id INTEGER NOT NULL REFERENCES documentos (id) ON DELETE RESTRICT,
    campo TEXT NOT NULL,
    valor TEXT,
    confianza TEXT CHECK (confianza IS NULL OR confianza IN ('alta', 'media', 'baja')),
    origen TEXT CHECK (origen IS NULL OR origen IN (
        'proveedor',
        'ocr',
        'correccion_humana'
    )),
    causa_baja TEXT CHECK (causa_baja IS NULL OR causa_baja IN (
        'discrepancia_fuentes',
        'evidencia_no_verificable',
        'campo_ausente'
    )),
    candidatos_json TEXT,
    evidencia_json TEXT,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL,
    UNIQUE (documento_id, campo)
);

CREATE INDEX idx_campos_extraidos_legajo ON campos_extraidos (legajo_id);

CREATE TABLE cache_extraccion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    tipo TEXT NOT NULL CHECK (tipo IN ('dni', 'recibo_sueldo', 'contrato_alquiler', 'otro')),
    proveedor TEXT NOT NULL,
    modelo TEXT NOT NULL,
    version_prompt TEXT NOT NULL,
    propuesta_json TEXT NOT NULL,
    uso_json TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (sha256, tipo, proveedor, modelo, version_prompt)
);

CREATE TABLE cache_ocr (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    motor TEXT NOT NULL,
    version TEXT NOT NULL,
    paginas_json TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (sha256, motor, version)
);
