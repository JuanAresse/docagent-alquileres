"""Verificación inyectable de arriendo antes de cada intento HTTP del Proveedor.

Módulo neutral (no importa ``docagent.durable``): el wrapper durable
``ProveedorPresupuestado`` instala un callback que lanza ``ErrorArriendoVencido``
si el worker perdió el arriendo. ``ProveedorOpenCodeGo._solicitar`` lo invoca
antes de cada intento HTTP interno (incluidos los reintentos de reparación de
JSON). En modo en proceso, Evaluaciones y uso directo del adaptador no hay
callback instalado: el default es no-op y el comportamiento P3 no cambia.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

VerificadorArriendo = Callable[[], None]

_verificador_arriendo: ContextVar[VerificadorArriendo | None] = ContextVar(
    "docagent_verificador_arriendo", default=None
)


def verificar_arriendo_actual() -> None:
    """Ejecuta el verificador de arriendo activo (no-op si no hay ninguno)."""
    verificador = _verificador_arriendo.get()
    if verificador is not None:
        verificador()


@contextmanager
def con_verificador_arriendo(
    verificador: VerificadorArriendo | None,
) -> Iterator[None]:
    """Instala ``verificador`` durante el bloque; al salir restaura el anterior."""
    token = _verificador_arriendo.set(verificador)
    try:
        yield
    finally:
        _verificador_arriendo.reset(token)


__all__ = [
    "VerificadorArriendo",
    "con_verificador_arriendo",
    "verificar_arriendo_actual",
]
