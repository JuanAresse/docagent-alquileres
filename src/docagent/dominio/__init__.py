"""Vocabulario y errores de dominio de DocAgent."""

from docagent.dominio.errores import (
    ErrorConflicto,
    ErrorDominio,
    ErrorNoDisponible,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
)
from docagent.dominio.estados import (
    CalidadDocumento,
    Confianza,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    TipoArchivo,
    TipoDocumento,
)

__all__ = [
    "CalidadDocumento",
    "Confianza",
    "ErrorConflicto",
    "ErrorDominio",
    "ErrorNoDisponible",
    "ErrorNoEncontrado",
    "ErrorValidacionDominio",
    "EstadoLegajo",
    "EstadoPaso",
    "NombrePaso",
    "TipoArchivo",
    "TipoDocumento",
]
