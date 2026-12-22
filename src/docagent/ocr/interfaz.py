"""Interfaz del **Motor OCR** intercambiable (ADR 0003, P3-D1)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from docagent.ocr.modelos import TextoPorPagina
from docagent.proveedores.modelos import DocumentoEntrada


@runtime_checkable
class MotorOcr(Protocol):
    """Contrato mínimo de un motor OCR: ``ocr(documento) -> TextoPorPagina``."""

    @property
    def nombre(self) -> str:
        """Identificador del motor (``tesseract``, ``falso``)."""
        ...

    @property
    def version(self) -> str:
        """Versión del motor o de su fixture."""
        ...

    def ocr(self, documento: DocumentoEntrada) -> TextoPorPagina:
        """Devuelve el texto y las dimensiones por página del Documento."""
        ...


__all__ = ["MotorOcr"]
