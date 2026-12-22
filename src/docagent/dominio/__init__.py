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
    CausaConfianzaBaja,
    Confianza,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    OrigenCampo,
    TipoArchivo,
    TipoDocumento,
)

__all__ = [
    "CalidadDocumento",
    "CausaConfianzaBaja",
    "Confianza",
    "ErrorConflicto",
    "ErrorDominio",
    "ErrorNoDisponible",
    "ErrorNoEncontrado",
    "ErrorValidacionDominio",
    "EstadoLegajo",
    "EstadoPaso",
    "NombrePaso",
    "OrigenCampo",
    "TipoArchivo",
    "TipoDocumento",
]
