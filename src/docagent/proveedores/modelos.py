"""Contratos Pydantic del Proveedor: documentos de entrada, propuestas y uso.

La salida del Proveedor se valida con modelos ``frozen`` y ``extra="forbid"``
(ADR 0004). ``PropuestaExtraccion`` es un stub documentado en este ticket: el
ticket 04 lo reemplaza por el catálogo de campos tipados con Evidencia.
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


class PropuestaClasificacion(BaseModel):
    """Tipo de documento, Calidad y confianza de la Clasificación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza: Confianza


class PropuestaExtraccion(BaseModel):
    """Stub del contrato de Extracción (el ticket 04 agrega campos tipados y Evidencia).

    En este ticket solo transporta ``campos`` crudos por nombre canónico para
    que el ProveedorFalso pueda entregar fixtures de Extracción; el Paso
    Extracción todavía no se ejecuta.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    campos: dict[str, str] = Field(default_factory=dict)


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
