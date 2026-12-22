"""Ayudas de dialecto SQL y bloqueos para PostgreSQL (sin cambios en SQLite)."""

from __future__ import annotations

from typing import Any

from docagent.db.base_datos import Conexion, Cursor


def es_postgres(con: Any) -> bool:
    """True si la conexión es el shim PostgreSQL (las SQLite no tienen atributo)."""
    return getattr(con, "dialecto", "sqlite") == "postgresql"


def sql_for_update(con: Any) -> str:
    """Sufijo ``FOR UPDATE`` solo en PostgreSQL."""
    return " FOR UPDATE" if es_postgres(con) else ""


def bloquear_legajo(con: Any, legajo_id: str) -> None:
    """Bloquea la fila del Legajo en PostgreSQL para serializar transiciones."""
    if es_postgres(con):
        con.execute("SELECT id FROM legajos WHERE id = ? FOR UPDATE", (legajo_id,))


def bloquear_auditoria(con: Any, legajo_id: str) -> None:
    """Serializa la cadena de Auditoría por legajo en PostgreSQL."""
    if es_postgres(con):
        con.execute(
            "SELECT pg_advisory_xact_lock(hashtext(?))",
            (f"docagent_auditoria:{legajo_id}",),
        )


def insertar_con_id(con: Conexion, sql: str, parametros: tuple[Any, ...] = ()) -> int:
    """Ejecuta un ``INSERT`` agregando ``RETURNING id`` (SQLite y PostgreSQL)."""
    consulta = f"{sql.rstrip().rstrip(';')} RETURNING id"
    fila = con.execute(consulta, parametros).fetchone()
    if fila is None:
        raise RuntimeError("La inserción no devolvió un identificador.")
    return int(fila[0])


def fila_insertada_id(cursor: Cursor) -> int:
    """Lee el id de un cursor de ``INSERT ... RETURNING id``."""
    fila = cursor.fetchone()
    if fila is None:
        raise RuntimeError("La inserción no devolvió un identificador.")
    return int(fila[0])
