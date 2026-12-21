"""Fábrica del Proveedor según ``DOCAGENT_PROVEEDOR`` (ADR 0009)."""

from __future__ import annotations

from docagent.config import Settings
from docagent.dominio import ErrorNoDisponible
from docagent.proveedores.falso import ProveedorFalso
from docagent.proveedores.interfaz import Proveedor


def crear_proveedor(settings: Settings) -> Proveedor:
    """Devuelve el Proveedor configurado; en este ticket solo existe ``falso``."""
    if settings.proveedor == "falso":
        return ProveedorFalso(
            modelo_clasificacion=settings.modelo_clasificacion,
            modelo_extraccion=settings.modelo_extraccion,
        )
    raise ErrorNoDisponible(
        "El Proveedor 'opencode-go' todavía no está implementado (ticket 10).",
        codigo="proveedor_no_disponible",
    )
