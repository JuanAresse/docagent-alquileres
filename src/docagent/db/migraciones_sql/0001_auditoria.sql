-- 0001_auditoria.sql — Auditoría append-only con cadena de hashes por legajo.
-- ADR 0007 (SQL portable, SQLite en v1) y ADR 0008 (cadena + ancla).
-- Los triggers son sintaxis SQLite; un backend PostgreSQL sumará los suyos.

CREATE TABLE eventos_auditoria (
    legajo_id TEXT NOT NULL,
    secuencia INTEGER NOT NULL CHECK (secuencia >= 1),
    tipo_evento TEXT NOT NULL,
    actor TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    hash_anterior TEXT,
    hash_evento TEXT NOT NULL,
    ocurrido_en TEXT NOT NULL,
    PRIMARY KEY (legajo_id, secuencia)
);

CREATE TABLE anclas_auditoria (
    legajo_id TEXT PRIMARY KEY,
    ultimo_hash TEXT NOT NULL,
    cantidad_eventos INTEGER NOT NULL CHECK (cantidad_eventos >= 1),
    actualizada_en TEXT NOT NULL
);

CREATE TRIGGER eventos_auditoria_sin_update
BEFORE UPDATE ON eventos_auditoria
BEGIN
    SELECT RAISE(ABORT, 'eventos_auditoria es append-only: UPDATE prohibido');
END;

CREATE TRIGGER eventos_auditoria_sin_delete
BEFORE DELETE ON eventos_auditoria
BEGIN
    SELECT RAISE(ABORT, 'eventos_auditoria es append-only: DELETE prohibido');
END;
