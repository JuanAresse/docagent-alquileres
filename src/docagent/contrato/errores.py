"""Errores de dominio de la Generación del Contrato generado."""

from __future__ import annotations

from docagent.dominio import ErrorDominio


class ErrorConversionPdf(ErrorDominio):
    """Falla tipada de la conversión DOCX→PDF (binario ausente, timeout o fallo)."""

    codigo_por_defecto = "pdf_conversion_fallida"
    estado_http_por_defecto = 500
    mensaje_por_defecto = "No se pudo convertir el contrato a PDF."


__all__ = ["ErrorConversionPdf"]
