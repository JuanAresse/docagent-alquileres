"""Capa de persistencia: base SQLite, migraciones versionadas y fábrica por URL."""

from docagent.db.base_datos import BaseDatos, ErrorMigracion, crear_base_datos
from docagent.db.url import UrlBaseDatosInvalida, parsear_url_sqlite

__all__ = [
    "BaseDatos",
    "ErrorMigracion",
    "UrlBaseDatosInvalida",
    "crear_base_datos",
    "parsear_url_sqlite",
]
