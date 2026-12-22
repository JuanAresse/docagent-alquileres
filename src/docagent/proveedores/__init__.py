"""Módulo **Proveedor**: interfaz intercambiable, modelos y ProveedorFalso."""

from docagent.proveedores.errores import (
    ErrorExtraccionNoDisponible,
    ErrorFalloSimulado,
    ErrorFixtureAusente,
    ErrorPresupuestoExcedido,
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
from docagent.proveedores.opencode import ProveedorOpenCodeGo

__all__ = [
    "VERSION_PROMPT_CLASIFICACION",
    "VERSION_PROMPT_EXTRACCION",
    "CampoPropuesto",
    "DocumentoEntrada",
    "ErrorExtraccionNoDisponible",
    "ErrorFalloSimulado",
    "ErrorFixtureAusente",
    "ErrorPresupuestoExcedido",
    "ErrorProveedor",
    "EvidenciaPropuesta",
    "FixtureDocumento",
    "PropuestaClasificacion",
    "PropuestaExtraccion",
    "Proveedor",
    "ProveedorFalso",
    "ProveedorOpenCodeGo",
    "Resultado",
    "UsoProveedor",
    "crear_proveedor",
]
