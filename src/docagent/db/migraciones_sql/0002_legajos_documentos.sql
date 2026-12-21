-- 0002_legajos_documentos.sql — Legajos, Documentos y su Procedencia.
-- ADR 0007: SQL portable; en v1 los originales viven en disco direccionados
-- por SHA-256 y la base guarda la Procedencia y la referencia al hash.

CREATE TABLE legajos (
    id TEXT PRIMARY KEY,
    estado TEXT NOT NULL CHECK (estado IN (
        'ingresado',
        'en_procesamiento',
        'requiere_revision',
        'listo_para_aprobacion',
        'error_procesamiento',
        'aprobado',
        'contrato_generado',
        'rechazado'
    )),
    operador TEXT NOT NULL,
    fecha_recepcion TEXT NOT NULL,
    fecha_referencia TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);

CREATE TABLE documentos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    legajo_id TEXT NOT NULL REFERENCES legajos (id) ON DELETE RESTRICT,
    nombre_original TEXT NOT NULL,
    tamano INTEGER NOT NULL CHECK (tamano > 0),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    tipo_archivo TEXT NOT NULL CHECK (tipo_archivo IN ('pdf', 'png', 'jpg')),
    paginas INTEGER NOT NULL CHECK (paginas >= 1),
    creado_en TEXT NOT NULL,
    UNIQUE (legajo_id, sha256)
);

CREATE INDEX idx_documentos_legajo ON documentos (legajo_id);
CREATE INDEX idx_documentos_sha256 ON documentos (sha256);
CREATE INDEX idx_legajos_estado ON legajos (estado);
