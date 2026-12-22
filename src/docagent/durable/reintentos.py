"""Política de reintentos con backoff exponencial y Full Jitter (ticket 17).

Funciones puras: el reloj, el azar y los parámetros se inyectan. El worker
durable persiste ``disponible_desde`` y nunca duerme durante el backoff.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from docagent.reloj import asegurar_utc

Uniform = Callable[[float, float], float]


def uniform_por_defecto(a: float, b: float) -> float:
    """Generador de azar por defecto (``random.uniform``)."""
    return random.uniform(a, b)


def _validar_parametros(intento: int, base_segundos: float, tope_segundos: float) -> None:
    if isinstance(intento, bool) or intento < 1:
        raise ValueError("intento debe ser un entero mayor o igual a 1.")
    for nombre, valor in (
        ("base_segundos", base_segundos),
        ("tope_segundos", tope_segundos),
    ):
        if not math.isfinite(float(valor)) or valor <= 0:
            raise ValueError(f"{nombre} debe ser un número finito mayor que cero.")


def calcular_delay_reintento(
    intento: int,
    *,
    base_segundos: float,
    tope_segundos: float,
    uniform: Uniform = uniform_por_defecto,
    retry_after_segundos: float | None = None,
) -> float:
    """Segundos de espera para el intento fallido ``intento`` (1-based).

    Full Jitter: ``uniform(0, min(tope, base * 2 ** (intento - 1)))``.
    ``Retry-After`` actúa como piso dentro del tope:
    ``min(tope, max(jitter, max(0, retry_after)))``.
    """
    _validar_parametros(intento, base_segundos, tope_segundos)
    cota = min(float(tope_segundos), float(base_segundos) * (2 ** (intento - 1)))
    jitter = float(uniform(0.0, cota))
    if retry_after_segundos is not None:
        piso = max(0.0, float(retry_after_segundos))
        return float(min(float(tope_segundos), max(jitter, piso)))
    return float(jitter)


def calcular_disponible_en(
    ahora: datetime,
    intento: int,
    *,
    base_segundos: float,
    tope_segundos: float,
    uniform: Uniform = uniform_por_defecto,
    retry_after_segundos: float | None = None,
) -> tuple[float, datetime]:
    """Devuelve ``(delay_segundos, ahora + delay)`` con la política Full Jitter."""
    momento = asegurar_utc(ahora)
    delay = calcular_delay_reintento(
        intento,
        base_segundos=base_segundos,
        tope_segundos=tope_segundos,
        uniform=uniform,
        retry_after_segundos=retry_after_segundos,
    )
    return delay, momento + timedelta(seconds=delay)


@dataclass(frozen=True)
class PoliticaReintentos:
    """Parámetros inmutables de reintentos de un Paso durable."""

    max_intentos: int = 5
    base_segundos: float = 1.0
    tope_segundos: float = 60.0
    uniform: Uniform = field(default=uniform_por_defecto, repr=False, compare=False)

    def __post_init__(self) -> None:
        if isinstance(self.max_intentos, bool) or self.max_intentos < 1:
            raise ValueError("max_intentos debe ser un entero mayor o igual a 1.")
        _validar_parametros(1, self.base_segundos, self.tope_segundos)

    def delay(
        self, intento: int, retry_after_segundos: float | None = None
    ) -> float:
        return calcular_delay_reintento(
            intento,
            base_segundos=self.base_segundos,
            tope_segundos=self.tope_segundos,
            uniform=self.uniform,
            retry_after_segundos=retry_after_segundos,
        )

    def disponible_en(
        self,
        ahora: datetime,
        intento: int,
        retry_after_segundos: float | None = None,
    ) -> tuple[float, datetime]:
        return calcular_disponible_en(
            ahora,
            intento,
            base_segundos=self.base_segundos,
            tope_segundos=self.tope_segundos,
            uniform=self.uniform,
            retry_after_segundos=retry_after_segundos,
        )


__all__ = [
    "PoliticaReintentos",
    "Uniform",
    "calcular_delay_reintento",
    "calcular_disponible_en",
    "uniform_por_defecto",
]
