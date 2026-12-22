"""Modelos de la revisión humana (HITL): Resolución humana y Snapshot aprobado."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from docagent.dominio import AccionResolucion, TipoDocumento


class ResolucionHumana(BaseModel):
    """Decisión humana persistida: asignar valor, aceptar justificada o rechazo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    excepcion_id: int | None = None
    accion: AccionResolucion
    regla_id: str | None = None
    documento_id: int | None = None
    campo: str | None = None
    valor_anterior: str | None = None
    valor_nuevo: str | None = None
    motivo: str
    operador: str
    creado_en: datetime


class DocumentoSnapshot(BaseModel):
    """Documento del paquete dentro del contenido del Snapshot aprobado."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    documento_id: int = Field(ge=1)
    tipo: TipoDocumento
    campos: dict[str, str]


class CampoCorregido(BaseModel):
    """Referencia a un campo con valor canónico fijado por corrección humana."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    documento_id: int = Field(ge=1)
    campo: str = Field(min_length=1)


class ContenidoSnapshot(BaseModel):
    """Contenido hasheable del Snapshot aprobado (sin ``legajo_id``).

    Incluye ``version`` (1), la Fecha de referencia, los Documentos del paquete
    ordenados por ``documento_id`` con sus campos de valor no nulo y la lista
    (posiblemente vacía) de campos corregidos por humanos, ordenada por
    ``(documento_id, campo)``. Los documentos ``otro`` se excluyen.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1
    fecha_referencia: date
    documentos: list[DocumentoSnapshot]
    campos_corregidos: list[CampoCorregido] = Field(default_factory=list)


class SnapshotAprobado(BaseModel):
    """Snapshot aprobado persistido: versión inmutable con hash del contenido."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    version: int = Field(ge=1)
    hash_contenido: str
    contenido: ContenidoSnapshot
    aprobado_por: str
    aprobado_en: datetime
    creado_en: datetime

    @model_validator(mode="after")
    def _version_coherente(self) -> Self:
        if self.version != self.contenido.version:
            raise ValueError("La versión del Snapshot no coincide con la de su contenido.")
        return self


__all__ = [
    "CampoCorregido",
    "ContenidoSnapshot",
    "DocumentoSnapshot",
    "ResolucionHumana",
    "SnapshotAprobado",
]
