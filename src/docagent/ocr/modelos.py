"""Modelos del resultado OCR: páginas con texto y dimensiones opcionales."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PaginaOcr(BaseModel):
    """Texto reconocido en una página y sus dimensiones en píxeles (si se conocen)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numero: int = Field(ge=1)
    texto: str
    ancho: float | None = Field(default=None, gt=0)
    alto: float | None = Field(default=None, gt=0)


class TextoPorPagina(BaseModel):
    """Resultado del Motor OCR para un Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paginas: list[PaginaOcr] = Field(default_factory=list)


__all__ = ["PaginaOcr", "TextoPorPagina"]
