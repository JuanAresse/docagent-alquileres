-- 0010_documento_operador.sql — Operador en la Procedencia de cada Documento.
-- Agrega la columna y completa filas existentes con el operador de su Legajo.

ALTER TABLE documentos ADD COLUMN operador TEXT;

UPDATE documentos
SET operador = (
    SELECT legajos.operador
    FROM legajos
    WHERE legajos.id = documentos.legajo_id
)
WHERE operador IS NULL;
