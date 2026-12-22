"""Contratos Pydantic del Proveedor: documentos de entrada, propuestas y uso.

La salida del Proveedor se valida con modelos ``frozen`` y ``extra="forbid"``
(ADR 0004). ``PropuestaExtraccion`` transporta campos crudos por nombre
canónico con su Evidencia (página, fragmento y bbox opcional).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from docagent.dominio import CalidadDocumento, Confianza, TipoArchivo, TipoDocumento

VERSION_PROMPT_CLASIFICACION = "clasificacion@1"
VERSION_PROMPT_EXTRACCION = "extraccion@1"


class DocumentoEntrada(BaseModel):
    """Documento que recibe el Proveedor: metadatos mínimos y bytes originales."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    id: int
    sha256: str
    tipo_archivo: TipoArchivo
    paginas: int = Field(ge=1)
    contenido: bytes


class UsoProveedor(BaseModel):
    """Uso informado por una llamada al Proveedor (sin contenido del documento)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    proveedor: str
    modelo: str
    version_prompt: str
    tokens_entrada: int = Field(ge=0)
    tokens_salida: int = Field(ge=0)
    costo_estimado_usd: Decimal = Field(ge=0)
    latencia_ms: int = Field(ge=0)
    version_precio: str | None = None
    costo_origen: str | None = None
    costo_conocido: bool = True


class PropuestaClasificacion(BaseModel):
    """Tipo de documento, Calidad y confianza de la Clasificación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza: Confianza


class EvidenciaPropuesta(BaseModel):
    """Evidencia de un campo propuesto: página, fragmento visible y bbox opcional.

    ``bbox`` es ``(x0, y0, x1, y1)`` en píxeles/unidades de la página citada;
    ``None`` cuando el Proveedor no la informa. La verificación de que el
    fragmento aparece en el texto OCR de la página y de que el bbox cae dentro
    de las dimensiones de la página vive en ``docagent.extraccion.cruce``.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)

    pagina: int = Field(ge=1)
    fragmento: str
    bbox: tuple[float, float, float, float] | None = None


class CampoPropuesto(BaseModel):
    """Valor crudo de un campo (por nombre canónico) con su Evidencia."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valor: str
    evidencia: EvidenciaPropuesta


class PropuestaExtraccion(BaseModel):
    """Propuesta de Extracción del Proveedor: campos crudos con Evidencia.

    El Proveedor devuelve valores crudos por nombre canónico (por ejemplo
    ``"$ 1.234.567,89"`` o ``"20 de agosto de 2028"``); la normalización al
    formato canónico, el Cruce OCR y la Confianza corren en el pipeline.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    campos: dict[str, CampoPropuesto] = Field(default_factory=dict)


class Resultado[T](BaseModel):
    """Propuesta validada del Proveedor junto con el uso de la llamada."""

    model_config = ConfigDict(frozen=True, extra="forbid", arbitrary_types_allowed=True)

    propuesta: T
    uso: UsoProveedor


class FixtureDocumento(BaseModel):
    """Respuesta determinista del ProveedorFalso para un Documento (clave = sha256)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    clasificacion: PropuestaClasificacion
    extraccion: PropuestaExtraccion | None = None


def fixture_desde_crudo(valor: FixtureDocumento | dict[str, Any]) -> FixtureDocumento:
    """Valida un fixture pasado como ``FixtureDocumento`` o como diccionario."""
    if isinstance(valor, FixtureDocumento):
        return valor
    return FixtureDocumento.model_validate(valor)
