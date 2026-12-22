"""Migraciones SQL versionadas y su tabla de control.

Cada archivo ``NNNN_nombre.sql`` en ``migraciones_sql/`` es una migración
aplicada una sola vez, en orden de versión, dentro de una transacción junto con
su fila en ``migraciones``. Una migración ya aplicada no se edita: si cambia su
contenido (SHA-256) o la base tiene una versión que el código no conoce, se
falla con ``ErrorMigracion``.
"""

from __future__ import annotations

import hashlib
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docagent.reloj import Reloj, formatear_utc, reloj_utc

DIRECTORIO_MIGRACIONES = Path(__file__).resolve().parent / "migraciones_sql"
DIRECTORIO_MIGRACIONES_POSTGRES = (
    Path(__file__).resolve().parent / "migraciones_sql_postgres"
)

TABLA_CONTROL_SQL = """
CREATE TABLE IF NOT EXISTS migraciones (
    version INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    aplicada_en TEXT NOT NULL
)
"""


class ErrorMigracion(RuntimeError):
    """Falla al descubrir, validar o aplicar migraciones."""


@dataclass(frozen=True)
class Migracion:
    version: int
    nombre: str
    ruta: Path

    @property
    def sql(self) -> str:
        return self.ruta.read_text(encoding="utf-8")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.ruta.read_bytes()).hexdigest()


def descubrir_migraciones(directorio: Path | None = None) -> list[Migracion]:
    """Lee y ordena por versión los archivos ``NNNN_nombre.sql``."""
    base = directorio if directorio is not None else DIRECTORIO_MIGRACIONES
    migraciones: list[Migracion] = []
    versiones_vistas: set[int] = set()
    for ruta in sorted(base.glob("*.sql")):
        partes = ruta.stem.split("_", 1)
        if len(partes) != 2 or not partes[0].isdigit() or not partes[1].strip():
            raise ErrorMigracion(f"Nombre de migración inválido: {ruta.name}")
        version = int(partes[0])
        if version <= 0:
            raise ErrorMigracion(f"La versión de migración debe ser positiva: {ruta.name}")
        if version in versiones_vistas:
            raise ErrorMigracion(f"Versión de migración duplicada: {version}")
        versiones_vistas.add(version)
        migraciones.append(Migracion(version=version, nombre=partes[1], ruta=ruta))
    migraciones.sort(key=lambda migracion: migracion.version)
    return migraciones


def _literal_sql(valor: str) -> str:
    return valor.replace("'", "''")


def aplicar_migraciones(
    con: Any,
    *,
    migraciones: list[Migracion] | None = None,
    reloj: Reloj = reloj_utc,
) -> list[int]:
    """Aplica las migraciones pendientes SQLite y devuelve sus versiones."""

    disponibles = migraciones if migraciones is not None else descubrir_migraciones()
    aplicadas = _leer_y_validar_aplicadas(con, disponibles)
    nuevas: list[int] = []
    for migracion in disponibles:
        if migracion.version in aplicadas:
            continue
        momento = formatear_utc(reloj())
        script = (
            "BEGIN IMMEDIATE;\n"
            f"{migracion.sql.rstrip()}\n"
            "INSERT INTO migraciones (version, nombre, sha256, aplicada_en) VALUES ("
            f"{migracion.version}, '{_literal_sql(migracion.nombre)}', "
            f"'{_literal_sql(migracion.sha256)}', '{_literal_sql(momento)}');\n"
            "COMMIT;\n"
        )
        try:
            con.executescript(script)
        except Exception as exc:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise ErrorMigracion(
                f"Falló la migración {migracion.version} ({migracion.nombre}): {exc}"
            ) from exc
        nuevas.append(migracion.version)
    return nuevas


def _leer_y_validar_aplicadas(
    con: Any, disponibles: list[Migracion]
) -> dict[int, tuple[str, str]]:
    por_version = {migracion.version: migracion for migracion in disponibles}
    con.execute(TABLA_CONTROL_SQL)
    aplicadas: dict[int, tuple[str, str]] = {}
    for fila in con.execute("SELECT version, nombre, sha256 FROM migraciones"):
        aplicadas[int(fila[0])] = (str(fila[1]), str(fila[2]))

    for version, (nombre, sha) in sorted(aplicadas.items()):
        migracion = por_version.get(version)
        if migracion is None:
            raise ErrorMigracion(
                f"La base tiene aplicada la migración {version} ({nombre}) "
                "que no existe en el código."
            )
        if migracion.nombre != nombre or migracion.sha256 != sha:
            raise ErrorMigracion(
                f"La migración {version} ({nombre}) cambió después de aplicada; "
                "agregue una migración nueva en lugar de editar una ya aplicada."
            )
    return aplicadas


# Advisory lock de sesión PostgreSQL para serializar migraciones concurrentes
# (API y worker arrancan a la vez en Compose/CI). Se libera al terminar o al
# cerrar la conexión.
_CLAVE_LOCK_MIGRACIONES_PG = int.from_bytes(b"docagent", "big")


def aplicar_migraciones_postgres(
    con: Any,
    *,
    migraciones: list[Migracion] | None = None,
    reloj: Reloj = reloj_utc,
) -> list[int]:
    """Aplica las migraciones PostgreSQL pendientes (una transacción por archivo).

    Toma un advisory lock de sesión para que dos procesos (p. ej. API y worker
    al arrancar o varios workers) no apliquen la misma migración a la vez.
    """
    disponibles = (
        migraciones
        if migraciones is not None
        else descubrir_migraciones(DIRECTORIO_MIGRACIONES_POSTGRES)
    )
    con.execute(
        "SELECT pg_advisory_lock(?)", (_CLAVE_LOCK_MIGRACIONES_PG,)
    ).fetchone()
    try:
        aplicadas = _leer_y_validar_aplicadas(con, disponibles)
        nuevas: list[int] = []
        for migracion in disponibles:
            if migracion.version in aplicadas:
                continue
            momento = formatear_utc(reloj())
            try:
                con.execute("BEGIN")
                con.execute(migracion.sql)
                con.execute(
                    "INSERT INTO migraciones (version, nombre, sha256, aplicada_en) "
                    "VALUES (?, ?, ?, ?)",
                    (migracion.version, migracion.nombre, migracion.sha256, momento),
                )
                con.execute("COMMIT")
            except Exception as exc:
                if con.in_transaction:
                    with suppress(Exception):
                        con.execute("ROLLBACK")
                raise ErrorMigracion(
                    f"Falló la migración {migracion.version} ({migracion.nombre}): {exc}"
                ) from exc
            nuevas.append(migracion.version)
        return nuevas
    finally:
        with suppress(Exception):
            con.execute(
                "SELECT pg_advisory_unlock(?)", (_CLAVE_LOCK_MIGRACIONES_PG,)
            ).fetchone()


def versiones_migraciones_postgres() -> list[int]:
    """Versiones de migraciones PostgreSQL disponibles en el código."""
    return [
        migracion.version
        for migracion in descubrir_migraciones(DIRECTORIO_MIGRACIONES_POSTGRES)
    ]
