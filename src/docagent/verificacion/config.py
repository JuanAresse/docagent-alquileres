"""Configuración versionada de las Reglas de verificación (``reglas@1``, ADR 0011).

Los parámetros viven en un modelo Pydantic ``frozen`` con campos extra
prohibidos; cambiarlos no cambia el código y quedan registrados (versión y
parámetros serializados canónicos) en el resultado del Paso Verificación, en
la Auditoría y en el hash de entradas del Paso.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from docagent.canonico import serializar_canonico

VERSION_REGLAS = "reglas@1"

FACTOR_INGRESO_MINIMO_POR_DEFECTO = Decimal("3")
MAX_ANTIGUEDAD_RECIBO_DIAS_POR_DEFECTO = 60
TOLERANCIA_INGRESO_DECLARADO_POR_DEFECTO = Decimal("0.05")


def decimal_canonico(valor: Decimal) -> str:
    """Texto decimal canónico y estable (sin ceros finales ni exponente)."""
    normalizado = valor.normalize()
    if normalizado == 0:
        return "0"
    return format(normalizado, "f")


class ConfigReglas(BaseModel):
    """Parámetros de las reglas ``reglas@1`` (valores por defecto de demo)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = VERSION_REGLAS
    factor_ingreso_minimo: Decimal = FACTOR_INGRESO_MINIMO_POR_DEFECTO
    max_antiguedad_recibo_dias: int = MAX_ANTIGUEDAD_RECIBO_DIAS_POR_DEFECTO
    tolerancia_ingreso_declarado: Decimal = TOLERANCIA_INGRESO_DECLARADO_POR_DEFECTO

    @field_validator("version")
    @classmethod
    def _version_no_vacia(cls, valor: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ValueError("La versión de reglas no puede estar vacía.")
        return limpio

    @field_validator("factor_ingreso_minimo")
    @classmethod
    def _factor_positivo(cls, valor: Decimal) -> Decimal:
        if not valor.is_finite() or valor <= 0:
            raise ValueError(
                "El factor de ingreso mínimo debe ser un decimal finito mayor que cero."
            )
        return valor

    @field_validator("tolerancia_ingreso_declarado")
    @classmethod
    def _tolerancia_no_negativa(cls, valor: Decimal) -> Decimal:
        if not valor.is_finite() or valor < 0:
            raise ValueError(
                "La tolerancia de ingreso declarado debe ser un decimal finito "
                "mayor o igual a cero."
            )
        return valor

    @field_validator("max_antiguedad_recibo_dias")
    @classmethod
    def _antiguedad_no_negativa(cls, valor: int) -> int:
        if valor < 0:
            raise ValueError(
                "La antigüedad máxima del recibo debe ser un entero mayor o igual a cero."
            )
        return valor

    def parametros_canonicos(self) -> dict[str, Any]:
        """Parámetros serializables de forma canónica (sin la versión)."""
        return {
            "factor_ingreso_minimo": decimal_canonico(self.factor_ingreso_minimo),
            "max_antiguedad_recibo_dias": self.max_antiguedad_recibo_dias,
            "tolerancia_ingreso_declarado": decimal_canonico(self.tolerancia_ingreso_declarado),
        }

    def como_dict(self) -> dict[str, Any]:
        """Versión y parámetros de reglas listos para persistir o auditar."""
        return {"version": self.version, **self.parametros_canonicos()}

    def serializar(self) -> str:
        """JSON canónico de la configuración completa (versión + parámetros)."""
        return serializar_canonico(self.como_dict())


__all__ = [
    "FACTOR_INGRESO_MINIMO_POR_DEFECTO",
    "MAX_ANTIGUEDAD_RECIBO_DIAS_POR_DEFECTO",
    "TOLERANCIA_INGRESO_DECLARADO_POR_DEFECTO",
    "VERSION_REGLAS",
    "ConfigReglas",
    "decimal_canonico",
]
