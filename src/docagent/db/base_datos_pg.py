"""Backend PostgreSQL (psycopg 3) con shim DB-API compatible con SQLite.

Traduce ``?`` a ``%s`` fuera de literales/comentarios, devuelve filas híbridas
(por nombre o índice), expone ``lastrowid`` (vía ``lastval()``) para los tests y
repositorios que lo usan, y mantiene autocommit afuera de ``transaccion()`` /
``lectura()`` igual que SQLite.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
from psycopg.pq import TransactionStatus

from docagent.db.base_datos import BaseDatos, Conexion
from docagent.db.migraciones import aplicar_migraciones_postgres
from docagent.db.url import parsear_url_postgresql
from docagent.reloj import Reloj, reloj_utc

__all__ = [
    "BaseDatosPostgreSQL",
    "FilaPG",
    "traducir_placeholders",
]


class FilaPG:
    """Fila híbrida: ``fila["columna"]``, ``fila[0]``, ``dict(fila)`` y ``tuple(fila)``."""

    __slots__ = ("_indice", "_nombres", "_valores")

    def __init__(self, nombres: tuple[str, ...], valores: tuple[Any, ...]) -> None:
        self._nombres = nombres
        self._valores = valores
        self._indice = {nombre: indice for indice, nombre in enumerate(nombres)}

    def __getitem__(self, clave: Any) -> Any:
        if isinstance(clave, str):
            return self._valores[self._indice[clave]]
        return self._valores[clave]

    def keys(self) -> tuple[str, ...]:
        return self._nombres

    def values(self) -> tuple[Any, ...]:
        return self._valores

    def items(self) -> list[tuple[str, Any]]:
        return list(zip(self._nombres, self._valores, strict=True))

    def get(self, clave: str, default: Any = None) -> Any:
        indice = self._indice.get(clave)
        return default if indice is None else self._valores[indice]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._valores)

    def __len__(self) -> int:
        return len(self._valores)

    def __repr__(self) -> str:
        return f"FilaPG({dict(self.items())!r})"


def traducir_placeholders(sql: str) -> str:
    """Reemplaza ``?`` por ``%s`` fuera de literales, identificadores y comentarios."""
    resultado: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        c = sql[i]
        if c == "'":
            inicio = i
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                if sql[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                i += 1
            resultado.append(sql[inicio:i])
            continue
        if c == '"':
            inicio = i
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            resultado.append(sql[inicio:i])
            continue
        if c == "-" and i + 1 < n and sql[i + 1] == "-":
            fin = sql.find("\n", i)
            if fin == -1:
                resultado.append(sql[i:])
                break
            resultado.append(sql[i : fin + 1])
            i = fin + 1
            continue
        if c == "/" and i + 1 < n and sql[i + 1] == "*":
            fin = sql.find("*/", i + 2)
            if fin == -1:
                resultado.append(sql[i:])
                break
            resultado.append(sql[i : fin + 2])
            i = fin + 2
            continue
        if c == "$":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            if j < n and sql[j] == "$":
                marca = sql[i : j + 1]
                fin = sql.find(marca, j + 1)
                if fin != -1:
                    resultado.append(sql[i : fin + len(marca)])
                    i = fin + len(marca)
                    continue
            resultado.append(c)
            i += 1
            continue
        if c == "?":
            resultado.append("%s")
            i += 1
            continue
        resultado.append(c)
        i += 1
    return "".join(resultado)


class _CursorPG:
    dialecto = "postgresql"

    def __init__(
        self,
        con: _ConexionPG,
        raw: psycopg.Cursor[Any],
        *,
        es_insert: bool,
    ) -> None:
        self._con = con
        self._raw = raw
        self._es_insert = es_insert
        self._lastrowid: int | None = None
        descripcion = raw.description
        self._nombres: tuple[str, ...] = (
            tuple(str(col.name) for col in descripcion) if descripcion else ()
        )

    def _fila(self, valores: Any) -> FilaPG:
        return FilaPG(self._nombres, tuple(valores))

    def fetchone(self) -> FilaPG | None:
        fila = self._raw.fetchone()
        if fila is None:
            return None
        return self._fila(fila)

    def fetchall(self) -> list[FilaPG]:
        return [self._fila(fila) for fila in self._raw.fetchall()]

    def __iter__(self) -> Iterator[FilaPG]:
        return iter(self.fetchall())

    @property
    def rowcount(self) -> int:
        return int(self._raw.rowcount)

    @property
    def lastrowid(self) -> int | None:
        if not self._es_insert:
            return self._lastrowid
        if self._lastrowid is None:
            fila = self._con._raw.execute("SELECT lastval()").fetchone()
            self._lastrowid = None if fila is None else int(fila[0])
        return self._lastrowid

    def close(self) -> None:
        self._raw.close()


class _ConexionPG:
    dialecto = "postgresql"

    def __init__(self, raw: psycopg.Connection[Any]) -> None:
        self._raw = raw

    @property
    def in_transaction(self) -> bool:
        estado = self._raw.info.transaction_status
        return estado != TransactionStatus.IDLE

    def execute(self, sql: str, parametros: Any = None) -> _CursorPG:
        if parametros is None:
            sql_pg = sql
        else:
            sql_pg = traducir_placeholders(sql)
        es_insert = sql_pg.lstrip().upper().startswith("INSERT")
        cursor_raw = self._raw.cursor()
        try:
            if parametros is None:
                cursor_raw.execute(sql_pg)
            else:
                cursor_raw.execute(sql_pg, parametros)
        except BaseException:
            cursor_raw.close()
            raise
        return _CursorPG(self, cursor_raw, es_insert=es_insert)

    def close(self) -> None:
        self._raw.close()


class BaseDatosPostgreSQL(BaseDatos):
    """Acceso a PostgreSQL vía psycopg 3 con la interfaz de ``BaseDatos``."""

    dialecto = "postgresql"
    _errores_supresion = (psycopg.Error,)

    def __init__(self, url: str) -> None:
        super().__init__()
        self._url = parsear_url_postgresql(url)

    def _abrir(self) -> _ConexionPG:
        raw = psycopg.connect(self._url, autocommit=True, connect_timeout=5)
        return _ConexionPG(raw)

    def _begin(self, con: Any) -> None:
        con.execute("BEGIN")

    def _begin_lectura(self, con: Any) -> None:
        con.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

    @property
    def url(self) -> str:
        return self._url

    def aplicar_migraciones(self, *, reloj: Reloj = reloj_utc) -> list[int]:
        with self.conexion() as con:
            return aplicar_migraciones_postgres(con, reloj=reloj)

    def ping(self) -> bool:
        try:
            with self.conexion() as con:
                con.execute("SELECT 1").fetchone()
                con.execute("SELECT COUNT(*) FROM migraciones").fetchone()
        except (psycopg.Error, OSError):
            return False
        return True
