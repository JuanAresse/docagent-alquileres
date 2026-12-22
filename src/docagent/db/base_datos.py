"""Base de datos SQLite (WAL) con conexiones por operación y transacciones.

``transaccion()`` abre una transacción ``BEGIN IMMEDIATE`` y confirma o revierte
al salir; si se anida dentro de otra transacción en el mismo hilo usa
``SAVEPOINT``, de modo que un módulo (p. ej. Auditoría) puede componerse con la
transacción de otro sin perder atomicidad (ADR 0006/0008, P3-D2).

``conexion()`` abre una conexión nueva en modo autocommit para lecturas o DDL
puntual; no se usa para escrituras multi-sentencia.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from docagent.db.migraciones import ErrorMigracion
from docagent.db.migraciones import aplicar_migraciones as _aplicar_migraciones
from docagent.db.url import parsear_url_sqlite
from docagent.reloj import Reloj, reloj_utc

__all__ = ["BaseDatos", "ErrorMigracion", "crear_base_datos"]


class _EstadoHilo(threading.local):
    pila: list[sqlite3.Connection] | None = None


class BaseDatos:
    """Acceso a una base SQLite en archivo (modo WAL)."""

    def __init__(self, ruta: Path) -> None:
        self._ruta = Path(ruta)
        self._local = _EstadoHilo()

    @property
    def ruta(self) -> Path:
        return self._ruta

    def _abrir(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self._ruta), timeout=5.0, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA busy_timeout = 5000")
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("PRAGMA journal_mode = WAL")
        except BaseException:
            con.close()
            raise
        return con

    @contextmanager
    def conexion(self) -> Iterator[sqlite3.Connection]:
        """Conexión nueva en autocommit; se cierra al salir."""
        con = self._abrir()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def lectura(self) -> Iterator[sqlite3.Connection]:
        """Conexión en transacción de lectura con snapshot consistente.

        Útil cuando una verificación hace varias consultas que deben ver el
        mismo estado (p. ej. eventos + ancla de Auditoría). Cualquier escritura
        hecha dentro del bloque se revierte al salir.
        """
        con = self._abrir()
        try:
            con.execute("BEGIN")
            yield con
        finally:
            with suppress(sqlite3.Error):
                if con.in_transaction:
                    con.execute("ROLLBACK")
            con.close()

    @contextmanager
    def transaccion(self) -> Iterator[sqlite3.Connection]:
        """Transacción de escritura; anidable con SAVEPOINT en el mismo hilo."""
        pila = self._local.pila
        if pila:
            con = pila[-1]
            nombre = f"docagent_sp_{len(pila)}"
            con.execute(f"SAVEPOINT {nombre}")
            pila.append(con)
            try:
                yield con
            except BaseException:
                try:
                    con.execute(f"ROLLBACK TO SAVEPOINT {nombre}")
                    con.execute(f"RELEASE SAVEPOINT {nombre}")
                finally:
                    pila.pop()
                raise
            else:
                try:
                    con.execute(f"RELEASE SAVEPOINT {nombre}")
                finally:
                    pila.pop()
            return

        con = self._abrir()
        self._local.pila = [con]
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            if con.in_transaction:
                con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                with suppress(sqlite3.Error):
                    con.execute("ROLLBACK")
            raise
        finally:
            self._local.pila = None
            con.close()

    def aplicar_migraciones(self, *, reloj: Reloj = reloj_utc) -> list[int]:
        """Crea el directorio si falta y aplica las migraciones pendientes."""
        self._ruta.parent.mkdir(parents=True, exist_ok=True)
        con = self._abrir()
        try:
            return _aplicar_migraciones(con, reloj=reloj)
        finally:
            con.close()

    def ping(self) -> bool:
        """True si la base existe, responde y tiene el esquema migrado."""
        if not self._ruta.is_file():
            return False
        try:
            with self.conexion() as con:
                con.execute("SELECT 1").fetchone()
                con.execute("SELECT COUNT(*) FROM migraciones").fetchone()
        except (sqlite3.Error, OSError):
            return False
        return True


def crear_base_datos(url: str) -> BaseDatos:
    """Fábrica según ``DOCAGENT_DB_URL``; en v1 solo SQLite por archivo."""
    return BaseDatos(parsear_url_sqlite(url))
