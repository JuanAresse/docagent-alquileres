"""Interfaz del Proveedor intercambiable (ADR 0009, contrato P3-D3).

El pipeline solo conoce este Protocol; el adaptador se elige por configuración
(``DOCAGENT_PROVEEDOR``): ``ProveedorFalso`` en tests/demo y OpenCode Go en el
ticket 10. El ticket 04 usa ``extraer(documento, tipo)``.

Ticket 19 agrega de forma aditiva ``ProveedorConPresupuesto``: un adaptador que
puede garantizar una cota máxima de costo en USD por llamada lógica (incluidos
sus reintentos internos). Los adaptadores P3 existentes que no la implementan
siguen cumpliendo ``Proveedor``; el wrapper durable los rechaza antes de llamar
si no hay estimación.
"""

from __future__ import annotations

from decimal import Decimal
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


@runtime_checkable
class ProveedorConPresupuesto(Proveedor, Protocol):
    """Proveedor que expone una cota máxima garantizada de costo por llamada paga.

    ``estimar_costo_maximo`` debe devolver en USD exactos (``Decimal``) el costo
    máximo que puede cobrar una invocación lógica de ``clasificar``/``extraer``,
    incluyendo todos sus intentos HTTP internos. El costo real informado en
    ``Resultado.uso`` o en ``ErrorProveedor.costo_real_usd`` no debe superarla.
    """

    def estimar_costo_maximo(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None = None,
    ) -> Decimal:
        """Cota máxima en USD para la llamada lógica ``operacion``."""
        ...


def estimar_costo_maximo_de(
    proveedor: Proveedor,
    operacion: str,
    documento: DocumentoEntrada,
    tipo: TipoDocumento | None = None,
) -> Decimal | None:
    """Llama a ``estimar_costo_maximo`` si el adaptador lo implementa; si no, ``None``."""
    metodo = getattr(proveedor, "estimar_costo_maximo", None)
    if not callable(metodo):
        return None
    valor: object = metodo(operacion, documento, tipo)
    if not isinstance(valor, Decimal):
        return None
    return valor
