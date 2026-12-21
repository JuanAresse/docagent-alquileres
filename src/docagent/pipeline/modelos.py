"""Modelos persistidos del pipeline: Pasos, Clasificación por Documento y uso."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from docagent.dominio import (
    CalidadDocumento,
    Confianza,
    EstadoPaso,
    NombrePaso,
    TipoDocumento,
)


class ErrorPaso(BaseModel):
    """Error saneado de un Paso (sin contenido ni valores personales, ADR 0005)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    codigo: str
    mensaje: str
    transitorio: bool | None = None
    cobro_confirmado: bool | None = None


class Paso(BaseModel):
    """Paso persistido de un Legajo (vista de repositorio)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    paso: NombrePaso
    estado: EstadoPaso
    version_paso: str
    hash_entradas: str
    intento: int
    iniciado_en: datetime | None
    terminado_en: datetime | None
    error: ErrorPaso | None
    resultado: dict[str, Any] | None
    creado_en: datetime
    actualizado_en: datetime


class ClasificacionDocumento(BaseModel):
    """Clasificación persistida de un Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    documento_id: int
    legajo_id: str
    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza: Confianza
    proveedor: str
    modelo: str
    version_prompt: str
    creado_en: datetime
    actualizado_en: datetime


class UsoProveedorRegistrado(BaseModel):
    """Fila persistida de ``uso_proveedor`` (una por llamada al Proveedor)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    paso: NombrePaso
    documento_id: int | None
    proveedor: str
    modelo: str
    version_prompt: str
    tokens_entrada: int
    tokens_salida: int
    costo_estimado_usd: Decimal
    latencia_ms: int
    trace_id: str | None
    creado_en: datetime
