"""Modelos Pydantic de la API del Legajo (contrato de datos, ADR 0004).

``DetalleLegajo`` es el contrato de ``GET /api/legajos/{id}`` y de la respuesta
de ``POST /api/legajos/{id}/procesar``. Los tickets 04-08 lo extienden con
campos nuevos (campos extraídos, hallazgos, excepciones, snapshot, contratos)
sin cambiar los existentes.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from docagent.dominio import (
    CalidadDocumento,
    Confianza,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    TipoArchivo,
    TipoDocumento,
)
from docagent.pipeline.modelos import ErrorPaso


class ClasificacionDetalle(BaseModel):
    """Tipo, Calidad y confianza de la Clasificación de un Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza: Confianza
    proveedor: str
    modelo: str
    version_prompt: str


class DocumentoDetalle(BaseModel):
    """Documento con su Procedencia y su Clasificación (``null`` si no se clasificó)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    nombre_original: str
    tamano: int
    sha256: str
    tipo_archivo: TipoArchivo
    paginas: int
    creado_en: datetime
    clasificacion: ClasificacionDetalle | None = None


class PasoDetalle(BaseModel):
    """Paso del pipeline con su estado, clave de idempotencia y error saneado."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: NombrePaso
    estado: EstadoPaso
    version_paso: str
    hash_entradas: str
    intento: int
    iniciado_en: datetime | None
    terminado_en: datetime | None
    error: ErrorPaso | None = None
    resultado: dict[str, Any] | None = None


class UsoPorPaso(BaseModel):
    """Uso acumulado del Proveedor en un Paso."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: NombrePaso
    llamadas: int
    tokens_entrada: int
    tokens_salida: int
    costo_estimado_usd: Decimal
    latencia_ms: int


class UsoAcumulado(BaseModel):
    """Uso acumulado del Proveedor en el Legajo (tokens, costo y latencia)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    llamadas: int
    tokens_entrada: int
    tokens_salida: int
    costo_estimado_usd: Decimal
    latencia_ms: int
    por_paso: list[UsoPorPaso]


class DetalleLegajo(BaseModel):
    """Detalle completo del Legajo tal como lo devuelve la API."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    estado: EstadoLegajo
    operador: str
    fecha_recepcion: datetime
    fecha_referencia: date
    creado_en: datetime
    actualizado_en: datetime
    documentos: list[DocumentoDetalle]
    pasos: list[PasoDetalle]
    uso_proveedor: UsoAcumulado
