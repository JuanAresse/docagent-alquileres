"""Vocabulario y errores de dominio de DocAgent."""

from docagent.dominio.errores import (
    ErrorConflicto,
    ErrorDominio,
    ErrorNoDisponible,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
)
from docagent.dominio.estados import (
    AccionResolucion,
    CalidadDocumento,
    CausaConfianzaBaja,
    Confianza,
    EstadoExcepcion,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    OrigenCampo,
    OrigenHallazgo,
    ResultadoHallazgo,
    TipoArchivo,
    TipoDocumento,
)

__all__ = [
    "AccionResolucion",
    "CalidadDocumento",
    "CausaConfianzaBaja",
    "Confianza",
    "ErrorConflicto",
    "ErrorDominio",
    "ErrorNoDisponible",
    "ErrorNoEncontrado",
    "ErrorValidacionDominio",
    "EstadoExcepcion",
    "EstadoLegajo",
    "EstadoPaso",
    "NombrePaso",
    "OrigenCampo",
    "OrigenHallazgo",
    "ResultadoHallazgo",
    "TipoArchivo",
    "TipoDocumento",
]
