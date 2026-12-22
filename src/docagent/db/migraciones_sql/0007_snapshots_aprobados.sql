-- 0007_snapshots_aprobados.sql - Snapshots aprobados inmutables y versionados
-- (ADR 0002, ADR 0004, ADR 0007, ADR 0008, ADR 0010).
-- SQL portable: timestamps, hashes y contenido JSON canónico como texto;
-- los triggers de inmutabilidad son sintaxis SQLite (como en 0001).

CREATE TABLE snapshots_aprobados (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    version INTEGER NOT NULL CHECK (version >= 1),
    hash_contenido TEXT NOT NULL CHECK (length(hash_contenido) = 64),
    contenido_json TEXT NOT NULL,
    aprobado_por TEXT NOT NULL CHECK (length(trim(aprobado_por)) > 0),
    aprobado_en TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (legajo_id, version)
);

CREATE INDEX idx_snapshots_aprobados_legajo ON snapshots_aprobados (legajo_id, version);

CREATE TRIGGER snapshots_aprobados_sin_update
BEFORE UPDATE ON snapshots_aprobados
BEGIN
    SELECT RAISE(ABORT, 'snapshots_aprobados es inmutable: UPDATE prohibido');
END;

CREATE TRIGGER snapshots_aprobados_sin_delete
BEFORE DELETE ON snapshots_aprobados
BEGIN
    SELECT RAISE(ABORT, 'snapshots_aprobados es inmutable: DELETE prohibido');
END;
