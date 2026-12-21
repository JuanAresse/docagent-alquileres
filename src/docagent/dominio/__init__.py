"""Vocabulario y errores de dominio de DocAgent."""

from docagent.dominio.errores import (
    ErrorConflicto,
    ErrorDominio,
    ErrorNoDisponible,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
)
from docagent.dominio.estados import EstadoLegajo, TipoArchivo

__all__ = [
    "ErrorConflicto",
    "ErrorDominio",
    "ErrorNoDisponible",
    "ErrorNoEncontrado",
    "ErrorValidacionDominio",
    "EstadoLegajo",
    "TipoArchivo",
]
