"""Módulo **Motor OCR**: interfaz, modelos, OcrFalso, TesseractOcr y fábrica.

El contrato es ``ocr(documento: DocumentoEntrada) -> TextoPorPagina`` con
páginas ``PaginaOcr(numero, texto, ancho?, alto?)``. ``TesseractOcr`` es el
adaptador real (corre en la imagen Docker con ``tesseract``, ``tesseract-ocr-spa``
y ``poppler-utils``); ``OcrFalso`` responde desde fixtures por SHA-256 y es el
camino por defecto de los tests. La selección es ``DOCAGENT_OCR``
(``tesseract`` por defecto | ``falso``) inyectable por ``create_app(..., ocr=...)``.
"""

from docagent.ocr.errores import ErrorOcr
from docagent.ocr.fabrica import crear_ocr
from docagent.ocr.falso import OcrFalso
from docagent.ocr.interfaz import MotorOcr
from docagent.ocr.modelos import PaginaOcr, TextoPorPagina
from docagent.ocr.tesseract import TesseractOcr

__all__ = [
    "ErrorOcr",
    "MotorOcr",
    "OcrFalso",
    "PaginaOcr",
    "TesseractOcr",
    "TextoPorPagina",
    "crear_ocr",
]
