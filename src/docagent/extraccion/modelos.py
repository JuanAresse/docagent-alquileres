"""Modelos de la Extracción: valores OCR, resultado del Cruce y Campo extraído."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from docagent.dominio import (
    CausaConfianzaBaja,
    Confianza,
    OrigenCampo,
)
from docagent.proveedores.modelos import EvidenciaPropuesta


class CampoOcr(BaseModel):
    """Campo extraído por los parsers OCR desde el texto reconocido.

    ``valor_normalizado`` es el valor canónico del catálogo v1, ``pagina`` la
    página 1-based donde aparece y ``fragmento`` el texto visible del valor en
    esa página (para verificar su Evidencia contra el texto OCR).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    valor_normalizado: str
    pagina: int = Field(ge=1)
    fragmento: str


class ResultadoCruce(BaseModel):
    """Resultado puro del Cruce OCR y la Confianza derivada para un campo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    campo: str
    valor: str | None = None
    confianza: Confianza | None = None
    origen: OrigenCampo | None = None
    causa_baja: CausaConfianzaBaja | None = None
    candidatos: dict[str, str] | None = None
    evidencia: EvidenciaPropuesta | None = None
    motivo_proveedor: str | None = None
    motivo_ocr: str | None = None


class CampoExtraido(BaseModel):
    """Fila persistida de ``campos_extraidos`` (vista de repositorio)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    documento_id: int
    campo: str
    valor: str | None = None
    confianza: Confianza | None = None
    origen: OrigenCampo | None = None
    causa_baja: CausaConfianzaBaja | None = None
    candidatos: dict[str, str] | None = None
    evidencia: EvidenciaPropuesta | None = None
    creado_en: datetime
    actualizado_en: datetime


__all__ = ["CampoExtraido", "CampoOcr", "ResultadoCruce"]
