"""Contexto de traza mínimo (sin OTel obligatorio) para Auditoría y uso.

El worker durable fija un ``trace_id`` por intento en un ``ContextVar``; los
llamadores de P3 siguen pasando ``"trace_id": None`` y Auditoría/uso lo
completan sin cambiar firmas ni agregar claves. En modo en proceso el contexto
queda en ``None`` (tests P3 intactos). El ticket 20 reemplaza la generación por
el ``trace_id`` del span OTel activo.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

_TRACE_ID_ACTUAL: ContextVar[str | None] = ContextVar("docagent_trace_id", default=None)


def trace_id_actual() -> str | None:
    """``trace_id`` activo en el contexto actual, o ``None``."""
    return _TRACE_ID_ACTUAL.get()


def nuevo_trace_id() -> str:
    """Genera un ``trace_id`` hexadecimal de 32 caracteres (formato W3C)."""
    return uuid4().hex


@contextmanager
def con_trace_id(valor: str | None) -> Iterator[None]:
    """Fija ``valor`` como ``trace_id`` activo durante el bloque."""
    token = _TRACE_ID_ACTUAL.set(valor)
    try:
        yield
    finally:
        _TRACE_ID_ACTUAL.reset(token)
