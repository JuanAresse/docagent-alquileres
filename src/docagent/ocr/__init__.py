"""Interfaz del **Motor OCR** (stub del ticket 03; el ticket 04 agrega Tesseract/OcrFalso).

El contrato mínimo es ``ocr(documento) -> TextoPorPagina`` (texto y cajas por
página). En este ticket solo existe para poder inyectar el motor en tests vía
``create_app(..., ocr=...)`` / ``Servicios.ocr``; el Paso Extracción lo usa a
partir del ticket 04.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from docagent.proveedores.modelos import DocumentoEntrada


class PaginaOcr(BaseModel):
    """Texto reconocido en una página (el ticket 04 suma las cajas/bbox)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numero: int = Field(ge=1)
    texto: str
    ancho: float | None = Field(default=None, gt=0)
    alto: float | None = Field(default=None, gt=0)


class TextoPorPagina(BaseModel):
    """Resultado del Motor OCR para un Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paginas: list[PaginaOcr] = Field(default_factory=list)


@runtime_checkable
class MotorOcr(Protocol):
    """Contrato mínimo de un motor OCR intercambiable."""

    @property
    def nombre(self) -> str:
        """Identificador del motor (``tesseract``, ``falso``)."""
        ...

    @property
    def version(self) -> str:
        """Versión del motor o de su fixture."""
        ...

    def ocr(self, documento: DocumentoEntrada) -> TextoPorPagina:
        """Devuelve el texto y las cajas por página del Documento."""
        ...


__all__ = ["MotorOcr", "PaginaOcr", "TextoPorPagina"]
