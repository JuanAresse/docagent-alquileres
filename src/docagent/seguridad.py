"""Saneo de errores para stderr/logs sin credenciales ni detalles crudos de drivers.

Los mensajes de psycopg u otros drivers pueden incluir la URL de conexión,
usuario o contraseña (incluso percent-encoded). Los bordes de CLI/API nunca
imprimen ``str(exc)`` de esos errores: emiten el tipo y, como mucho, un código
estable y el mensaje controlado de errores de dominio, redactando secretos y
userinfo de URLs (ADR 0005).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from docagent.dominio import ErrorDominio

_RE_URL_CON_CREDENCIALES = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^\s/@]+@")
_RE_PAR_CLAVE_SECRETA = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\s*([=:])\s*[^\s,;]+"
)
_RE_CODIGO_SEGURO = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")


def redactar_credenciales(texto: str, secretos: Iterable[str] = ()) -> str:
    """Reemplaza secretos conocidos, userinfo de URLs y pares clave=valor sensibles."""
    limpio = texto
    for secreto in secretos:
        if secreto:
            limpio = limpio.replace(secreto, "***")
    limpio = _RE_URL_CON_CREDENCIALES.sub(r"\1***@", limpio)
    return _RE_PAR_CLAVE_SECRETA.sub(r"\1\2***", limpio)


def describir_error_seguro(exc: BaseException, *, secretos: Iterable[str] = ()) -> str:
    """Descripción estable y sin PII/credenciales de una excepción.

    - ``ErrorDominio``: tipo, código y mensaje controlado (redactado).
    - Resto (psycopg, sqlite, OSError, ...): solo el nombre del tipo y un código
      corto si existe; jamás ``str(exc)``, que puede traer URL/contraseña.
    """
    nombre = type(exc).__name__
    codigo = getattr(exc, "codigo", None)
    if isinstance(exc, ErrorDominio):
        mensaje = redactar_credenciales(exc.mensaje, secretos)
        if isinstance(codigo, str) and codigo:
            return f"{nombre} [{codigo}]: {mensaje}"
        return f"{nombre}: {mensaje}"
    if isinstance(codigo, str) and _RE_CODIGO_SEGURO.fullmatch(codigo):
        return f"{nombre} [{codigo}]"
    return nombre


__all__ = ["describir_error_seguro", "redactar_credenciales"]
