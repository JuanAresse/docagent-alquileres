-- 0008_contratos_generados.sql - Contratos generados (DOCX/PDF) versionados e
-- inmutables (ADR 0004, ADR 0006, ADR 0007, ADR 0008, ADR 0010).
-- SQL portable: timestamps, hashes y metadatos como texto; los triggers de
-- inmutabilidad son sintaxis SQLite (como en 0001 y 0007). La tabla `pasos`
-- de 0003 ya admite el paso 'generacion'; no se modifica.

CREATE TABLE contratos_generados (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version >= 1),
    plantilla TEXT NOT NULL CHECK (length(trim(plantilla)) > 0),
    snapshot_version INTEGER NOT NULL CHECK (snapshot_version >= 1),
    snapshot_hash TEXT NOT NULL CHECK (length(snapshot_hash) = 64),
    docx_sha256 TEXT NOT NULL CHECK (length(docx_sha256) = 64),
    pdf_sha256 TEXT NOT NULL CHECK (length(pdf_sha256) = 64),
    generado_por TEXT NOT NULL CHECK (length(trim(generado_por)) > 0),
    generado_en TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (legajo_id, version)
);

CREATE INDEX idx_contratos_generados_legajo ON contratos_generados (legajo_id, version);

CREATE TRIGGER contratos_generados_sin_update
BEFORE UPDATE ON contratos_generados
BEGIN
    SELECT RAISE(ABORT, 'contratos_generados es inmutable: UPDATE prohibido');
END;

CREATE TRIGGER contratos_generados_sin_delete
BEFORE DELETE ON contratos_generados
BEGIN
    SELECT RAISE(ABORT, 'contratos_generados es inmutable: DELETE prohibido');
END;
