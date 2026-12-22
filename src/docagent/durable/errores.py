"""Errores del modo durable (fencing y espera de la API)."""

from __future__ import annotations

from docagent.dominio import ErrorDominio
from docagent.errores_persistidos import sanear_detalles_error

__all__ = [
    "ErrorArriendoVencido",
    "ErrorEsperaDurable",
    "ErrorIntentosAgotados",
    "sanear_detalles_error",
]


class ErrorArriendoVencido(RuntimeError):
    """El worker ya no posee el arriendo vigente (dueño/época/vencimiento)."""

    codigo = "arriendo_vencido"

    def __init__(self, mensaje: str = "El arriendo de la tarea ya no está vigente.") -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class ErrorEsperaDurable(ErrorDominio):
    """La API agotó la espera de la tarea durable; el worker sigue trabajando."""

    codigo_por_defecto = "procesamiento_en_curso"
    estado_http_por_defecto = 504
    mensaje_por_defecto = "El procesamiento durable sigue en curso."


class ErrorIntentosAgotados(ErrorDominio):
    """El Paso en curso ya consumió el máximo de intentos (p. ej. arriendo vencido)."""

    codigo_por_defecto = "intentos_agotados"
    mensaje_por_defecto = (
        "El Paso agotó el máximo de intentos configurado; no se reejecutó."
    )
