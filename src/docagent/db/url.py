"""Parseo de ``DOCAGENT_DB_URL``.

En v1 solo se admite SQLite por archivo (``sqlite:///<ruta>``). El resto de la
capa de base usa SQL portable y queda detrás de ``BaseDatos``/``crear_base_datos``
para sumar PostgreSQL más adelante sin cambiar el dominio.
"""

from __future__ import annotations

from pathlib import Path

PREFIJO_SQLITE = "sqlite:///"


class UrlBaseDatosInvalida(ValueError):
    """La URL de base no es válida o usa un motor todavía no soportado."""


def parsear_url_sqlite(url: str) -> Path:
    """Devuelve la ruta de archivo de una URL ``sqlite:///<ruta>``."""
    if not url.startswith(PREFIJO_SQLITE):
        esquema = url.split(":", 1)[0] if ":" in url else "(sin esquema)"
        raise UrlBaseDatosInvalida(
            f"URL de base no soportada ({esquema!r}). En v1 use sqlite:///<ruta-de-archivo>; "
            "PostgreSQL todavía no está soportado."
        )
    ruta_texto = url[len(PREFIJO_SQLITE) :].strip()
    if not ruta_texto or ruta_texto == ":memory:":
        raise UrlBaseDatosInvalida(
            "La URL sqlite:/// debe indicar un archivo (no vacío ni :memory:)."
        )
    return Path(ruta_texto)
