"""Modelos Pydantic de la Generación: Contrato generado y contexto de plantilla."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ContextoContrato(BaseModel):
    """Valores visibles ya formateados que alimentan la plantilla ``contrato_locacion@1``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    locador_nombre: str
    locatario_nombre: str
    numero_dni: str
    inmueble_domicilio: str
    monto_alquiler: str
    moneda: str
    fecha_inicio: str
    fecha_fin: str
    fecha_firma: str
    ingreso_neto: str
    empleador: str
    ingreso_declarado: str
    fecha_emision: str


class ContratoGenerado(BaseModel):
    """Contrato generado persistido: versión, plantilla, Snapshot, hashes y Operador."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    version: int = Field(ge=1)
    plantilla: str
    snapshot_version: int = Field(ge=1)
    snapshot_hash: str
    docx_sha256: str
    pdf_sha256: str
    generado_por: str
    generado_en: datetime
    creado_en: datetime


__all__ = ["ContextoContrato", "ContratoGenerado"]
