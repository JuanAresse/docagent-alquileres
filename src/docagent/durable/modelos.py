"""Modelos de tareas durables, intentos y su vista de ejecución por API."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

from docagent.dominio import NombrePaso

if TYPE_CHECKING:
    from opentelemetry.trace import Span


class TipoTarea(StrEnum):
    PROCESAR_LEGAJO = "procesar_legajo"
    GENERAR_CONTRATO = "generar_contrato"


class EstadoTarea(StrEnum):
    EN_COLA = "en_cola"
    EJECUTANDO = "ejecutando"
    COMPLETADA = "completada"
    FALLIDA = "fallida"
    PRESUPUESTO_AGOTADO = "presupuesto_agotado"


class EstadoIntento(StrEnum):
    EJECUTANDO = "ejecutando"
    COMPLETADO = "completado"
    FALLIDO = "fallido"
    ABANDONADO = "abandonado"


@dataclass(frozen=True)
class TareaDurable:
    id: int
    tipo: TipoTarea
    legajo_id: str
    estado: EstadoTarea
    epoca: int
    dueno: str | None
    arriendo_vencimiento: datetime | None
    disponible_desde: datetime
    limite_presupuesto_usd: Decimal | None
    creado_en: datetime
    actualizado_en: datetime
    terminado_en: datetime | None
    causa: str | None = None
    fecha_emision: date | None = None


@dataclass(frozen=True)
class Intento:
    id: int
    tarea_id: int
    numero: int
    dueno: str
    epoca: int
    estado: EstadoIntento
    trace_id: str
    iniciado_en: datetime
    terminado_en: datetime | None
    ultimo_latido_en: datetime
    error_json: str | None
    resultado: str | None = None
    paso: NombrePaso | None = None
    disponible_en: datetime | None = None
    codigo_error: str | None = None
    span_id: str | None = None


@dataclass(frozen=True)
class TareaReclamada:
    tarea: TareaDurable
    intento_id: int
    intento_numero: int
    trace_id: str
    span_id: str | None = None
    span: Span | None = None


class IntentoEjecucion(BaseModel):
    """Intento de ejecución expuesto por ``GET /api/legajos/{id}/ejecucion``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    numero: int
    estado: EstadoIntento
    resultado: str | None = None
    epoca: int
    trace_id: str
    iniciado_en: datetime
    terminado_en: datetime | None = None
    duracion_segundos: float | None = None
    ultimo_latido_en: datetime
    error_codigo: str | None = None
    disponible_en: datetime | None = None
    paso: NombrePaso | None = None


class TareaEjecucion(BaseModel):
    """Tarea durable con sus intentos, sin datos personales."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    tipo: TipoTarea
    estado: EstadoTarea
    epoca: int
    disponible_desde: datetime
    arriendo_vencimiento: datetime | None = None
    creado_en: datetime
    actualizado_en: datetime
    terminado_en: datetime | None = None
    causa: str | None = None
    intentos: list[IntentoEjecucion]


class EjecucionLegajo(BaseModel):
    """Respuesta aditiva de ``GET /api/legajos/{id}/ejecucion``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    modo: Literal["en_proceso", "durable"]
    tareas: list[TareaEjecucion]
