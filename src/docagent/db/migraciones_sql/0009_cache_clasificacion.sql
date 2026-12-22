-- 0009_cache_clasificacion.sql — caché de Clasificación por Documento.
-- Misma disciplina que cache_extraccion (ADR 0006, ADR 0009): clave = hash del
-- Documento + proveedor + modelo + versión de prompt; guarda la propuesta cruda
-- y el uso de la llamada lógica. SQL portable: los JSON se guardan como texto.

CREATE TABLE cache_clasificacion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    proveedor TEXT NOT NULL,
    modelo TEXT NOT NULL,
    version_prompt TEXT NOT NULL,
    propuesta_json TEXT NOT NULL,
    uso_json TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    UNIQUE (sha256, proveedor, modelo, version_prompt)
);
