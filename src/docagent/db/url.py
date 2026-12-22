"""Parseo de ``DOCAGENT_DB_URL``.

Se admiten dos motores: SQLite por archivo (``sqlite:///<ruta>``) para el modo
en proceso de P3 y PostgreSQL (``postgresql://...`` / ``postgres://...``) para el
modo durable de P6. El resto de la capa de base usa SQL portable detrás de
``BaseDatos``/``crear_base_datos``.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote, urlsplit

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


def construir_url_postgresql(
    *,
    host: str,
    puerto: int | str,
    nombre: str,
    usuario: str,
    password: str,
) -> str:
    """Arma una URL PostgreSQL percent-encodeando usuario, contraseña y base.

    Permite contraseñas válidas con caracteres reservados de URI (``/``, ``%``,
    ``@``, ``:``, etc.) sin romper la URL ni cambiar las credenciales. El host
    IPv6 se encierra entre corchetes si hace falta.
    """
    host_limpio = host.strip()
    nombre_limpio = nombre.strip()
    usuario_limpio = usuario.strip()
    if not host_limpio:
        raise UrlBaseDatosInvalida("El host PostgreSQL (DOCAGENT_DB_HOST) no puede estar vacío.")
    if not nombre_limpio:
        raise UrlBaseDatosInvalida(
            "El nombre de la base PostgreSQL (DOCAGENT_DB_NAME) no puede estar vacío."
        )
    if not usuario_limpio:
        raise UrlBaseDatosInvalida(
            "El usuario PostgreSQL (DOCAGENT_DB_USER) no puede estar vacío."
        )
    if password == "":
        raise UrlBaseDatosInvalida(
            "La contraseña PostgreSQL (DOCAGENT_DB_PASSWORD) no puede estar vacía."
        )
    if isinstance(puerto, bool):
        raise UrlBaseDatosInvalida("El puerto PostgreSQL (DOCAGENT_DB_PORT) debe ser un entero.")
    if isinstance(puerto, int):
        numero_puerto = puerto
    elif isinstance(puerto, str) and puerto.strip().isdigit():
        numero_puerto = int(puerto.strip())
    else:
        raise UrlBaseDatosInvalida(
            "El puerto PostgreSQL (DOCAGENT_DB_PORT) debe ser un entero entre 1 y 65535."
        )
    if not 1 <= numero_puerto <= 65535:
        raise UrlBaseDatosInvalida(
            "El puerto PostgreSQL (DOCAGENT_DB_PORT) debe estar entre 1 y 65535."
        )
    if host_limpio.startswith("[") and host_limpio.endswith("]"):
        host_url = host_limpio
    elif ":" in host_limpio:
        host_url = f"[{host_limpio}]"
    else:
        host_url = host_limpio
    usuario_url = quote(usuario_limpio, safe="")
    password_url = quote(password, safe="")
    nombre_url = quote(nombre_limpio, safe="")
    return f"postgresql://{usuario_url}:{password_url}@{host_url}:{numero_puerto}/{nombre_url}"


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
