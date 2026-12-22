"""Modelos de la revisión humana (HITL): Resolución humana persistida."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from docagent.dominio import AccionResolucion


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


__all__ = ["ResolucionHumana"]
