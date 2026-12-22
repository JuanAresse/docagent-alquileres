-- 0001_auditoria.sql — Auditoría append-only (puerto PostgreSQL fiel de P3).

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

CREATE FUNCTION eventos_auditoria_sin_update_fn()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'eventos_auditoria es append-only: UPDATE prohibido'
        USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER eventos_auditoria_sin_update
BEFORE UPDATE ON eventos_auditoria
FOR EACH ROW EXECUTE FUNCTION eventos_auditoria_sin_update_fn();

CREATE FUNCTION eventos_auditoria_sin_delete_fn()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'eventos_auditoria es append-only: DELETE prohibido'
        USING ERRCODE = '23514';
END;
$$;

CREATE TRIGGER eventos_auditoria_sin_delete
BEFORE DELETE ON eventos_auditoria
FOR EACH ROW EXECUTE FUNCTION eventos_auditoria_sin_delete_fn();
