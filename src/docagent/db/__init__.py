"""Capa de persistencia: SQLite, PostgreSQL durable, migraciones y fábrica por URL."""

from docagent.db.base_datos import (
    BaseDatos,
    BaseDatosSQLite,
    ErrorMigracion,
    crear_base_datos,
)
from docagent.db.url import (
    UrlBaseDatosInvalida,
    es_url_postgresql,
    parsear_url_postgresql,
    parsear_url_sqlite,
)

__all__ = [
    "BaseDatos",
    "BaseDatosSQLite",
    "ErrorMigracion",
    "UrlBaseDatosInvalida",
    "crear_base_datos",
    "es_url_postgresql",
    "parsear_url_postgresql",
    "parsear_url_sqlite",
]
