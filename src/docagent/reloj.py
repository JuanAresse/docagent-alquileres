"""Reloj inyectable: todas las fechas/horas del dominio se manejan en UTC."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

Reloj = Callable[[], datetime]


def reloj_utc() -> datetime:
    """Reloj por defecto: instante actual con zona horaria UTC."""
    return datetime.now(UTC)


def asegurar_utc(momento: datetime) -> datetime:
    """Exige un datetime con zona horaria y lo convierte a UTC."""
    if momento.tzinfo is None or momento.utcoffset() is None:
        raise ValueError("El reloj debe devolver una fecha con zona horaria (UTC).")
    return momento.astimezone(UTC)


def formatear_utc(momento: datetime) -> str:
    """Formato ISO 8601 UTC estable (microsegundos, sufijo Z)."""
    return asegurar_utc(momento).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parsear_utc(texto: str) -> datetime:
    """Interpreta un timestamp ISO 8601 UTC guardado en la base."""
    return asegurar_utc(datetime.fromisoformat(texto))
