"""Modelos Pydantic de la Verificación: hechos, referencias, Hallazgos, Excepciones y waivers."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from docagent.canonico import serializar_canonico, sha256_hex
from docagent.dominio import (
    CalidadDocumento,
    CausaConfianzaBaja,
    Confianza,
    EstadoExcepcion,
    OrigenCampo,
    OrigenHallazgo,
    ResultadoHallazgo,
    TipoDocumento,
)


class Referencia(BaseModel):
    """Referencia canónica de un Hallazgo o waiver: documento/campo o tipo de documento.

    Se serializa sin claves nulas (``{documento_id, campo}`` o
    ``{tipo_documento}``) para que la clave canónica de referencias sea estable.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    documento_id: int | None = None
    campo: str | None = None
    tipo_documento: TipoDocumento | None = None

    @model_validator(mode="after")
    def _validar_forma(self) -> Referencia:
        if self.tipo_documento is not None:
            if self.documento_id is not None or self.campo is not None:
                raise ValueError(
                    "La referencia por tipo de documento no admite documento_id ni campo."
                )
        elif self.documento_id is None and self.campo is None:
            raise ValueError("La referencia debe indicar documento_id/campo o tipo_documento.")
        if self.campo is not None and not self.campo.strip():
            raise ValueError("El campo de una referencia no puede estar vacío.")
        return self

    def como_dict(self) -> dict[str, Any]:
        """Dict JSON-serializable con solo las claves informadas."""
        datos: dict[str, Any] = {}
        if self.documento_id is not None:
            datos["documento_id"] = self.documento_id
        if self.campo is not None:
            datos["campo"] = self.campo
        if self.tipo_documento is not None:
            datos["tipo_documento"] = self.tipo_documento.value
        return datos

    @model_serializer(mode="plain")
    def _serializar(self) -> dict[str, Any]:
        return self.como_dict()


TipoReferencia = Referencia | Mapping[str, Any]


def canonicalizar_referencias(referencias: Sequence[TipoReferencia]) -> list[Referencia]:
    """Lista canónica de referencias: validadas, sin duplicados y ordenadas de forma estable."""
    unicas: dict[str, Referencia] = {}
    for item in referencias:
        referencia = item if isinstance(item, Referencia) else Referencia.model_validate(dict(item))
        unicas.setdefault(serializar_canonico(referencia.como_dict()), referencia)
    return [unicas[clave] for clave in sorted(unicas)]


def normalizar_referencias(referencias: Sequence[TipoReferencia]) -> list[dict[str, Any]]:
    """Referencias canónicas como lista de dicts sin claves nulas."""
    return [referencia.como_dict() for referencia in canonicalizar_referencias(referencias)]


def serializar_referencias(referencias: Sequence[TipoReferencia]) -> str:
    """JSON canónico de la lista de referencias (para ``referencias_json``)."""
    return serializar_canonico(normalizar_referencias(referencias))


def clave_referencias(referencias: Sequence[TipoReferencia]) -> str:
    """SHA-256 hex del JSON canónico de las referencias (clave única de waiver)."""
    return sha256_hex(serializar_referencias(referencias).encode("utf-8"))


def referencias_desde_json(texto: str) -> list[Referencia]:
    """Reconstruye referencias persistidas desde su JSON canónico."""
    datos: Any = json.loads(texto)
    if not isinstance(datos, list):
        raise ValueError("Las referencias persistidas deben ser una lista JSON.")
    return canonicalizar_referencias([Referencia.model_validate(item) for item in datos])


class EvidenciaHecho(BaseModel):
    """Evidencia verificada de un Campo extraído (no interviene en las reglas)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pagina: int = Field(ge=1)
    fragmento: str
    bbox: tuple[float, float, float, float] | None = None


class CampoHecho(BaseModel):
    """Campo extraído de un Documento tal como lo consume el Verificador."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    valor: str | None = None
    confianza: Confianza | None = None
    origen: OrigenCampo | None = None
    causa_baja: CausaConfianzaBaja | None = None
    candidatos: dict[str, str] | None = None
    evidencia: EvidenciaHecho | None = None


class DocumentoHecho(BaseModel):
    """Documento con su Clasificación y los Campos extraídos de ese Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza_clasificacion: Confianza
    campos: dict[str, CampoHecho] = Field(default_factory=dict)


class Hechos(BaseModel):
    """Entrada pura del Verificador: Documentos con sus Campos extraídos."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    documentos: list[DocumentoHecho] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ids_unicos(self) -> Hechos:
        ids = [documento.id for documento in self.documentos]
        if len(ids) != len(set(ids)):
            raise ValueError("Los Documentos de los hechos deben tener id único.")
        return self


class Hallazgo(BaseModel):
    """Resultado puro de una Regla de verificación o de Clasificación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    regla_id: str
    version_reglas: str
    resultado: ResultadoHallazgo
    explicacion: str
    referencias: list[Referencia]
    valores_comparados: dict[str, Any] = Field(default_factory=dict)
    waiver_aplicado: bool = False
    origen: OrigenHallazgo


class HallazgoRegistrado(Hallazgo):
    """Hallazgo persistido en la tabla ``hallazgos`` (vista de repositorio)."""

    id: int
    legajo_id: str
    intento: int
    creado_en: datetime


class Excepcion(BaseModel):
    """Excepción persistida (Hallazgo no conforme que requiere revisión humana)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    hallazgo_id: int
    regla_id: str
    version_reglas: str
    intento: int
    estado: EstadoExcepcion
    explicacion: str
    referencias: list[Referencia]
    valores_comparados: dict[str, Any] = Field(default_factory=dict)
    creado_en: datetime
    actualizado_en: datetime


class WaiverActivo(BaseModel):
    """Waiver mínimo que consume el Verificador puro y el hash de entradas."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    regla_id: str
    referencias: list[Referencia] = Field(min_length=1)


class Waiver(BaseModel):
    """Waiver persistido en la tabla ``waivers`` (aceptación justificada)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    regla_id: str
    referencias: list[Referencia]
    clave_referencias: str
    motivo: str
    operador: str
    creado_en: datetime

    def como_activo(self) -> WaiverActivo:
        return WaiverActivo(regla_id=self.regla_id, referencias=self.referencias)


class ResultadoPasada(BaseModel):
    """Resultado de persistir una pasada de Verificación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    hallazgos: list[HallazgoRegistrado]
    excepciones: list[Excepcion]
    excepciones_superadas: int = 0


__all__ = [
    "CampoHecho",
    "DocumentoHecho",
    "EvidenciaHecho",
    "Excepcion",
    "Hallazgo",
    "HallazgoRegistrado",
    "Hechos",
    "Referencia",
    "ResultadoPasada",
    "TipoReferencia",
    "Waiver",
    "WaiverActivo",
    "canonicalizar_referencias",
    "clave_referencias",
    "normalizar_referencias",
    "referencias_desde_json",
    "serializar_referencias",
]
