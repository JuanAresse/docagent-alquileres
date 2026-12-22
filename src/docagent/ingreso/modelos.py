"""Modelos Pydantic y entradas de la Recepción (contrato de datos, ADR 0004)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

from docagent.dominio import EstadoLegajo, TipoArchivo


@dataclass(frozen=True)
class ArchivoEntrante:
    """Archivo recibido en la carga, antes de validar (nombre + bytes)."""

    nombre: str
    contenido: bytes


class ArchivoIgnorado(BaseModel):
    """Entrada de un ZIP que no se incorporó al Legajo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    nombre: str
    motivo: str


class DocumentoRecepcion(BaseModel):
    """Documento registrado en la respuesta de ``POST /api/legajos``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    nombre_original: str
    tamano: int
    sha256: str
    tipo_archivo: TipoArchivo
    paginas: int
    operador: str


class DuplicadoDescartado(BaseModel):
    """Archivo repetido dentro del mismo legajo (mismo SHA-256)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    nombre_original: str
    sha256: str


class LegajoRecepcion(BaseModel):
    """Respuesta 201 de ``POST /api/legajos``: Legajo recién recibido."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    estado: EstadoLegajo
    operador: str
    fecha_recepcion: datetime
    fecha_referencia: date
    documentos: list[DocumentoRecepcion]
    duplicados: list[DuplicadoDescartado]
    ignorados: list[ArchivoIgnorado]


class Documento(BaseModel):
    """Documento persistido con su Procedencia (vista de repositorio)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    legajo_id: str
    nombre_original: str
    tamano: int
    sha256: str
    tipo_archivo: TipoArchivo
    paginas: int
    operador: str
    creado_en: datetime


class Legajo(BaseModel):
    """Legajo persistido (vista de repositorio)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    estado: EstadoLegajo
    operador: str
    fecha_recepcion: datetime
    fecha_referencia: date
    creado_en: datetime
    actualizado_en: datetime
