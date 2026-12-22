"""Fábrica del Motor OCR según ``DOCAGENT_OCR`` (``tesseract`` | ``falso``)."""

from __future__ import annotations

from docagent.config import Settings
from docagent.dominio import ErrorNoDisponible
from docagent.ocr.falso import OcrFalso
from docagent.ocr.interfaz import MotorOcr
from docagent.ocr.tesseract import TesseractOcr


def crear_ocr(settings: Settings, *, motor: str | None = None) -> MotorOcr:
    """Construye el Motor OCR configurado sin invocar binarios externos."""
    eleccion = motor if motor is not None else settings.ocr
    if eleccion == "falso":
        return OcrFalso(fixtures=settings.fixtures_ocr)
    if eleccion == "tesseract":
        return TesseractOcr(idioma=settings.ocr_idioma)
    raise ErrorNoDisponible(
        f"El Motor OCR '{eleccion}' no está disponible.",
        codigo="ocr_no_disponible",
    )


__all__ = ["crear_ocr"]
