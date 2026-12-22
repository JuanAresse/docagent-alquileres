"""Parseo de ``DOCAGENT_DB_URL``.

Se admiten dos motores: SQLite por archivo (``sqlite:///<ruta>``) para el modo
en proceso de P3 y PostgreSQL (``postgresql://...`` / ``postgres://...``) para el
modo durable de P6. El resto de la capa de base usa SQL portable detrás de
``BaseDatos``/``crear_base_datos``.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

PREFIJO_SQLITE = "sqlite:///"
ESQUEMAS_POSTGRESQL = frozenset({"postgresql", "postgres"})


class UrlBaseDatosInvalida(ValueError):
    """La URL de base no es válida o usa un motor no soportado."""


def parsear_url_sqlite(url: str) -> Path:
    """Devuelve la ruta de archivo de una URL ``sqlite:///<ruta>``."""
    if not url.startswith(PREFIJO_SQLITE):
        esquema = url.split(":", 1)[0] if ":" in url else "(sin esquema)"
        raise UrlBaseDatosInvalida(
            f"URL de base no soportada ({esquema!r}). Use sqlite:///<ruta-de-archivo> "
            "para el modo en proceso o postgresql://... para el modo durable."
        )
    ruta_texto = url[len(PREFIJO_SQLITE) :].strip()
    if not ruta_texto or ruta_texto == ":memory:":
        raise UrlBaseDatosInvalida(
            "La URL sqlite:/// debe indicar un archivo (no vacío ni :memory:)."
        )
    return Path(ruta_texto)


def es_url_postgresql(url: str) -> bool:
    """True si la URL usa el esquema PostgreSQL (``postgresql://`` o ``postgres://``)."""
    try:
        partes = urlsplit(url)
    except ValueError:
        return False
    return partes.scheme.lower() in ESQUEMAS_POSTGRESQL


def parsear_url_postgresql(url: str) -> str:
    """Valida una URL PostgreSQL y la devuelve tal cual para libpq."""
    try:
        partes = urlsplit(url)
    except ValueError as exc:
        raise UrlBaseDatosInvalida("URL de base PostgreSQL inválida.") from exc
    if partes.scheme.lower() not in ESQUEMAS_POSTGRESQL:
        raise UrlBaseDatosInvalida(
            "La URL debe usar el esquema postgresql:// o postgres:// para PostgreSQL."
        )
    if not partes.hostname:
        raise UrlBaseDatosInvalida("La URL PostgreSQL debe indicar un host.")
    if not partes.path or partes.path == "/":
        raise UrlBaseDatosInvalida("La URL PostgreSQL debe indicar el nombre de la base.")
    return url


def validar_url_base_datos(url: str) -> str:
    """Valida que ``url`` sea SQLite por archivo o PostgreSQL bien formada."""
    if url.startswith(PREFIJO_SQLITE):
        parsear_url_sqlite(url)
        return url
    if es_url_postgresql(url):
        return parsear_url_postgresql(url)
    esquema = url.split(":", 1)[0] if ":" in url else "(sin esquema)"
    raise UrlBaseDatosInvalida(
        f"URL de base no soportada ({esquema!r}). Use sqlite:///<ruta-de-archivo> "
        "o postgresql://... ."
    )
