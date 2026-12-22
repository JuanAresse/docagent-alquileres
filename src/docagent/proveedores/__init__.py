"""Módulo **Proveedor**: interfaz intercambiable, modelos y ProveedorFalso."""

from docagent.proveedores.errores import (
    ErrorExtraccionNoDisponible,
    ErrorFalloSimulado,
    ErrorFixtureAusente,
    ErrorProveedor,
)
from docagent.proveedores.fabrica import crear_proveedor
from docagent.proveedores.falso import ProveedorFalso
from docagent.proveedores.interfaz import Proveedor
from docagent.proveedores.modelos import (
    VERSION_PROMPT_CLASIFICACION,
    VERSION_PROMPT_EXTRACCION,
    CampoPropuesto,
    DocumentoEntrada,
    EvidenciaPropuesta,
    FixtureDocumento,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Resultado,
    UsoProveedor,
)

__all__ = [
    "VERSION_PROMPT_CLASIFICACION",
    "VERSION_PROMPT_EXTRACCION",
    "CampoPropuesto",
    "DocumentoEntrada",
    "ErrorExtraccionNoDisponible",
    "ErrorFalloSimulado",
    "ErrorFixtureAusente",
    "ErrorProveedor",
    "EvidenciaPropuesta",
    "FixtureDocumento",
    "PropuestaClasificacion",
    "PropuestaExtraccion",
    "Proveedor",
    "ProveedorFalso",
    "Resultado",
    "UsoProveedor",
    "crear_proveedor",
]
