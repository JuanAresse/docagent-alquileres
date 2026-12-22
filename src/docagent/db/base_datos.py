"""Base de datos con ``transaccion()``, ``lectura()`` y conexiones por operación.

``BaseDatos`` define la interfaz común (SQLite y PostgreSQL). En SQLite
(``BaseDatosSQLite``) ``transaccion()`` abre ``BEGIN IMMEDIATE`` y anida con
``SAVEPOINT``; en PostgreSQL (``BaseDatosPostgreSQL``) usa ``BEGIN`` y
``SAVEPOINT`` igual de transparente. La pila de conexiones es por hilo, de modo
que un módulo (Auditoría, repositorios) se compone con la transacción del
llamador sin firmas nuevas: ``transaccion()`` anida con ``SAVEPOINT`` y
``lectura()`` reutiliza la conexión activa del hilo (si no hay transacción
abierta, abre una conexión de lectura con su propio snapshot).

Además, ``unidad_de_trabajo(con)`` inyecta una conexión externa como pila
activa y ``con_guardia(guardia)`` instala una guardia que se ejecuta al abrir
cada transacción externa (la usa el worker durable para el fencing del arriendo
en la misma conexión de la confirmación del Paso).
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Protocol

from docagent.db.migraciones import ErrorMigracion
from docagent.db.migraciones import aplicar_migraciones as _aplicar_migraciones
from docagent.db.url import (
    es_url_postgresql,
    parsear_url_postgresql,
    parsear_url_sqlite,
    validar_url_base_datos,
)
from docagent.reloj import Reloj, reloj_utc

__all__ = [
    "BaseDatos",
    "BaseDatosSQLite",
    "Conexion",
    "Cursor",
    "ErrorMigracion",
    "Fila",
    "crear_base_datos",
]


class Fila(Protocol):
    """Fila con acceso por nombre de columna o por índice."""

    def __getitem__(self, clave: Any) -> Any: ...


class Cursor(Protocol):
    """Cursor DB-API mínimo usado por los repositorios."""

    lastrowid: int | None
    rowcount: int

    def fetchone(self) -> Any: ...
    def fetchall(self) -> list[Any]: ...


class Conexion(Protocol):
    """Conexión DB-API mínima usada por los repositorios y transacciones."""

    @property
    def in_transaction(self) -> bool: ...

    def execute(self, sql: str, parametros: Any = ...) -> Any: ...
    def close(self) -> None: ...


Guardia = Callable[[Conexion], None]


class _EstadoHilo(threading.local):
    pila: list[Conexion] | None = None
    guardia: Guardia | None = None


class BaseDatos:
    """Interfaz común de base con transacciones anidables por SAVEPOINT."""

    dialecto: str = "base"
    _errores_supresion: tuple[type[BaseException], ...] = (Exception,)

    def __init__(self) -> None:
        self._local = _EstadoHilo()

    @property
    def es_postgresql(self) -> bool:
        return self.dialecto == "postgresql"

    def _abrir(self) -> Any:
        raise NotImplementedError

    def _begin(self, con: Any) -> None:
        raise NotImplementedError

    def _begin_lectura(self, con: Any) -> None:
        raise NotImplementedError

    def _commit(self, con: Any) -> None:
        con.execute("COMMIT")

    def _rollback(self, con: Any) -> None:
        con.execute("ROLLBACK")

    @contextmanager
    def conexion(self) -> Iterator[Conexion]:
        """Conexión nueva en autocommit; se cierra al salir."""
        con = self._abrir()
        try:
            yield con
        finally:
            con.close()

    @contextmanager
    def lectura(self) -> Iterator[Conexion]:
        """Conexión en transacción de lectura con snapshot consistente.

        Si el hilo ya tiene una transacción activa (``transaccion()`` o
        ``unidad_de_trabajo()``), reutiliza esa conexión: las lecturas ven las
        escrituras aún no confirmadas del llamador y no abren una transacción
        de lectura independiente.
        """
        pila = self._local.pila
        if pila:
            yield pila[-1]
            return
        con = self._abrir()
        try:
            self._begin_lectura(con)
            yield con
        finally:
            with suppress(*self._errores_supresion):
                if con.in_transaction:
                    self._rollback(con)
            con.close()

    @contextmanager
    def transaccion(self) -> Iterator[Conexion]:
        """Transacción de escritura; anidable con SAVEPOINT en el mismo hilo.

        Si hay una guardia instalada con ``con_guardia`` (fencing durable), se
        ejecuta dentro de la transacción externa después de abrirla y antes de
        exponer la conexión; si la guardia falla se revierte todo.
        """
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
            self._begin(con)
            guardia = self._local.guardia
            if guardia is not None:
                guardia(con)
            yield con
            if con.in_transaction:
                self._commit(con)
        except BaseException:
            if con.in_transaction:
                with suppress(*self._errores_supresion):
                    self._rollback(con)
            raise
        finally:
            self._local.pila = None
            con.close()

    @contextmanager
    def unidad_de_trabajo(self, con: Conexion) -> Iterator[Conexion]:
        """Inyecta una conexión externa como unidad de trabajo del hilo.

        Las llamadas anidadas a ``transaccion()`` usan SAVEPOINT sobre ``con``;
        el llamador conserva la propiedad del BEGIN/COMMIT/ROLLBACK.
        """
        pila_previa = self._local.pila
        self._local.pila = [con]
        try:
            yield con
        finally:
            self._local.pila = pila_previa

    @contextmanager
    def con_guardia(self, guardia: Guardia | None) -> Iterator[None]:
        """Instala una guardia para las transacciones externas del hilo."""
        previa = self._local.guardia
        self._local.guardia = guardia
        try:
            yield
        finally:
            self._local.guardia = previa

    def aplicar_migraciones(self, *, reloj: Reloj = reloj_utc) -> list[int]:
        raise NotImplementedError

    def ping(self) -> bool:
        raise NotImplementedError


class BaseDatosSQLite(BaseDatos):
    """Acceso a una base SQLite en archivo (modo WAL)."""

    dialecto = "sqlite"
    _errores_supresion = (sqlite3.Error,)

    def __init__(self, ruta: Path) -> None:
        super().__init__()
        self._ruta = Path(ruta)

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

    def _begin(self, con: sqlite3.Connection) -> None:
        con.execute("BEGIN IMMEDIATE")

    def _begin_lectura(self, con: sqlite3.Connection) -> None:
        con.execute("BEGIN")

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
    """Fábrica según ``DOCAGENT_DB_URL``: SQLite o PostgreSQL."""
    validar_url_base_datos(url)
    if url.startswith("sqlite:///"):
        return BaseDatosSQLite(parsear_url_sqlite(url))
    if es_url_postgresql(url):
        from docagent.db.base_datos_pg import BaseDatosPostgreSQL

        return BaseDatosPostgreSQL(parsear_url_postgresql(url))
    raise AssertionError("url validada sin backend")  # pragma: no cover
