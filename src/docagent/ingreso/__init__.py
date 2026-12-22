"""Módulo **Ingreso**: Recepción de Legajos (validación, almacén y Procedencia)."""

from docagent.ingreso.archivos import (
    es_zip,
    limite_contenedor_zip_bytes,
    limite_total_zip_bytes,
    max_bytes_desde_mb,
    parsear_fecha_referencia,
)
from docagent.ingreso.modelos import (
    ArchivoEntrante,
    ArchivoIgnorado,
    Documento,
    DocumentoRecepcion,
    DuplicadoDescartado,
    Legajo,
    LegajoRecepcion,
)
from docagent.ingreso.motivos import MOTIVOS_TEXTO, mensaje_motivo
from docagent.ingreso.recepcion import recibir_legajo
from docagent.ingreso.repositorio import documentos_de_legajo, obtener_legajo

__all__ = [
    "MOTIVOS_TEXTO",
    "ArchivoEntrante",
    "ArchivoIgnorado",
    "Documento",
    "DocumentoRecepcion",
    "DuplicadoDescartado",
    "Legajo",
    "LegajoRecepcion",
    "documentos_de_legajo",
    "es_zip",
    "limite_contenedor_zip_bytes",
    "limite_total_zip_bytes",
    "max_bytes_desde_mb",
    "mensaje_motivo",
    "obtener_legajo",
    "parsear_fecha_referencia",
    "recibir_legajo",
]
