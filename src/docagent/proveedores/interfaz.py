"""Interfaz del Proveedor intercambiable (ADR 0009, contrato P3-D3).

El pipeline solo conoce este Protocol; el adaptador se elige por configuración
(``DOCAGENT_PROVEEDOR``): ``ProveedorFalso`` en tests/demo y OpenCode Go en el
ticket 10. El ticket 04 usa ``extraer(documento, tipo)``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from docagent.dominio import TipoDocumento
from docagent.proveedores.modelos import (
    DocumentoEntrada,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Resultado,
)


@runtime_checkable
class Proveedor(Protocol):
    """Contrato mínimo de un Proveedor de Clasificación y Extracción."""

    @property
    def nombre(self) -> str:
        """Identificador del adaptador (``falso``, ``opencode-go``)."""
        ...

    @property
    def modelo_clasificacion(self) -> str:
        """Modelo configurado para Clasificación."""
        ...

    @property
    def modelo_extraccion(self) -> str:
        """Modelo configurado para Extracción."""
        ...

    @property
    def version_prompt_clasificacion(self) -> str:
        """Versión del prompt de Clasificación (p. ej. ``clasificacion@1``)."""
        ...

    @property
    def version_prompt_extraccion(self) -> str:
        """Versión del prompt de Extracción (p. ej. ``extraccion@1``)."""
        ...

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        """Clasifica un Documento; lanza ``ErrorProveedor`` si falla."""
        ...

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        """Extrae campos de un Documento del tipo indicado (se usa desde el ticket 04)."""
        ...
