"""Repositorio de Verificación: Hallazgos, Excepciones y waivers (SQL portable, ADR 0007).

Funciones pensadas para el pipeline y para la resolución humana (ticket 06):

- ``persistir_pasada(con, ...)`` / ``registrar_pasada(db, ...)``: persisten una
  pasada de Verificación en una transacción; marcan como ``superada`` toda
  Excepción ``abierta`` de intentos anteriores (las ``resuelta`` se conservan),
  insertan todos los Hallazgos del intento y abren una Excepción por cada
  Hallazgo no conforme no cubierto por waiver.
- ``obtener_hallazgos_ultimo_intento(db, legajo_id)``,
  ``obtener_hallazgos(db, legajo_id, intento=None)``.
- ``obtener_excepciones_abiertas(db, legajo_id)``,
  ``obtener_excepciones(db, legajo_id)`` (historial completo ordenado).
- ``crear_waiver(db, ...)`` / ``guardar_waiver(con, ...)``: validan regla,
  motivo y referencias, canonicalizan las referencias y persisten el waiver.
- ``obtener_waivers_activos(db, legajo_id)`` y ``obtener_waivers(db, legajo_id)``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.dominio import (
    ErrorConflicto,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
    EstadoExcepcion,
    OrigenHallazgo,
    ResultadoHallazgo,
)
from docagent.reloj import Reloj, asegurar_utc, formatear_utc, parsear_utc, reloj_utc
from docagent.verificacion.modelos import (
    Excepcion,
    Hallazgo,
    HallazgoRegistrado,
    ResultadoPasada,
    TipoReferencia,
    Waiver,
    WaiverActivo,
    canonicalizar_referencias,
    clave_referencias,
    referencias_desde_json,
    serializar_referencias,
)
from docagent.verificacion.verificador import (
    REGLAS_CATALOGO,
    REGLAS_SIN_WAIVER,
)

_SELECT_HALLAZGO = (
    "SELECT id, legajo_id, intento, regla_id, version_reglas, resultado, explicacion, "
    "referencias_json, valores_json, waiver_aplicado, origen, creado_en FROM hallazgos"
)

_SELECT_EXCEPCION = (
    "SELECT e.id, e.legajo_id, e.hallazgo_id, e.regla_id, e.version_reglas, e.intento, "
    "e.estado, e.creado_en, e.actualizado_en, h.explicacion, h.referencias_json, "
    "h.valores_json FROM excepciones e JOIN hallazgos h ON h.id = e.hallazgo_id"
)

_SELECT_WAIVER = (
    "SELECT id, legajo_id, regla_id, referencias_json, clave_referencias, motivo, "
    "operador, creado_en FROM waivers"
)


def _decimal_bool(valor: object) -> bool:
    return bool(int(str(valor)))


def _hallazgo_registrado_desde_fila(fila: sqlite3.Row) -> HallazgoRegistrado:
    referencias = referencias_desde_json(str(fila["referencias_json"]))
    valores_crudos: Any = json.loads(str(fila["valores_json"]))
    valores = valores_crudos if isinstance(valores_crudos, dict) else {}
    return HallazgoRegistrado(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        intento=int(fila["intento"]),
        regla_id=str(fila["regla_id"]),
        version_reglas=str(fila["version_reglas"]),
        resultado=ResultadoHallazgo(str(fila["resultado"])),
        explicacion=str(fila["explicacion"]),
        referencias=referencias,
        valores_comparados=valores,
        waiver_aplicado=_decimal_bool(fila["waiver_aplicado"]),
        origen=OrigenHallazgo(str(fila["origen"])),
        creado_en=parsear_utc(str(fila["creado_en"])),
    )


def _excepcion_desde_fila(fila: sqlite3.Row) -> Excepcion:
    referencias = referencias_desde_json(str(fila["referencias_json"]))
    valores_crudos: Any = json.loads(str(fila["valores_json"]))
    valores = valores_crudos if isinstance(valores_crudos, dict) else {}
    return Excepcion(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        hallazgo_id=int(fila["hallazgo_id"]),
        regla_id=str(fila["regla_id"]),
        version_reglas=str(fila["version_reglas"]),
        intento=int(fila["intento"]),
        estado=EstadoExcepcion(str(fila["estado"])),
        explicacion=str(fila["explicacion"]),
        referencias=referencias,
        valores_comparados=valores,
        creado_en=parsear_utc(str(fila["creado_en"])),
        actualizado_en=parsear_utc(str(fila["actualizado_en"])),
    )


def _waiver_desde_fila(fila: sqlite3.Row) -> Waiver:
    return Waiver(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        regla_id=str(fila["regla_id"]),
        referencias=referencias_desde_json(str(fila["referencias_json"])),
        clave_referencias=str(fila["clave_referencias"]),
        motivo=str(fila["motivo"]),
        operador=str(fila["operador"]),
        creado_en=parsear_utc(str(fila["creado_en"])),
    )


def _ultimo_id(cursor: sqlite3.Cursor) -> int:
    fila = cursor.fetchone()
    if fila is None:
        raise RuntimeError("La inserción no devolvió un identificador.")
    return int(fila[0])


def persistir_pasada(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    intento: int,
    version_reglas: str,
    hallazgos: Sequence[Hallazgo],
    momento_txt: str,
) -> ResultadoPasada:
    """Persiste una pasada de Verificación dentro de la transacción ``con``.

    Supera las Excepciones ``abierta`` de intentos anteriores (conservando las
    ``resuelta`` y todo el historial), inserta los Hallazgos del intento y abre
    una Excepción por cada Hallazgo no conforme no cubierto por waiver.
    """
    if intento < 1:
        raise ErrorValidacionDominio(
            "El intento de verificación debe ser un entero mayor o igual a 1.",
            codigo="intento_invalido",
        )
    for hallazgo in hallazgos:
        if hallazgo.version_reglas != version_reglas:
            raise ErrorValidacionDominio(
                "Los hallazgos no corresponden a la versión de reglas indicada.",
                codigo="version_reglas_incoherente",
            )
    existente = con.execute(
        "SELECT 1 FROM hallazgos WHERE legajo_id = ? AND intento = ? LIMIT 1",
        (legajo_id, intento),
    ).fetchone()
    if existente is not None:
        raise ErrorConflicto(
            "Ya existe una pasada de verificación con ese intento.",
            codigo="intento_verificacion_duplicado",
        )
    cursor_superadas = con.execute(
        "UPDATE excepciones SET estado = ?, actualizado_en = ? "
        "WHERE legajo_id = ? AND estado = ? AND intento < ?",
        (
            EstadoExcepcion.SUPERADA.value,
            momento_txt,
            legajo_id,
            EstadoExcepcion.ABIERTA.value,
            intento,
        ),
    )
    excepciones_superadas = max(int(cursor_superadas.rowcount), 0)
    creado_en = parsear_utc(momento_txt)
    registrados: list[HallazgoRegistrado] = []
    nuevas_excepciones: list[Excepcion] = []
    for hallazgo in hallazgos:
        referencias_json = serializar_referencias(hallazgo.referencias)
        valores_json = serializar_canonico(hallazgo.valores_comparados)
        cursor = con.execute(
            "INSERT INTO hallazgos (legajo_id, intento, regla_id, version_reglas, resultado, "
            "explicacion, referencias_json, valores_json, waiver_aplicado, origen, creado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                legajo_id,
                intento,
                hallazgo.regla_id,
                hallazgo.version_reglas,
                hallazgo.resultado.value,
                hallazgo.explicacion,
                referencias_json,
                valores_json,
                1 if hallazgo.waiver_aplicado else 0,
                hallazgo.origen.value,
                momento_txt,
            ),
        )
        hallazgo_id = _ultimo_id(cursor)
        registrado = HallazgoRegistrado(
            id=hallazgo_id,
            legajo_id=legajo_id,
            intento=intento,
            regla_id=hallazgo.regla_id,
            version_reglas=hallazgo.version_reglas,
            resultado=hallazgo.resultado,
            explicacion=hallazgo.explicacion,
            referencias=hallazgo.referencias,
            valores_comparados=hallazgo.valores_comparados,
            waiver_aplicado=hallazgo.waiver_aplicado,
            origen=hallazgo.origen,
            creado_en=creado_en,
        )
        registrados.append(registrado)
        if (
            hallazgo.resultado is ResultadoHallazgo.CONFORME
            or hallazgo.waiver_aplicado
        ):
            continue
        cursor_exc = con.execute(
            "INSERT INTO excepciones (legajo_id, hallazgo_id, regla_id, version_reglas, "
            "intento, estado, creado_en, actualizado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (
                legajo_id,
                hallazgo_id,
                hallazgo.regla_id,
                hallazgo.version_reglas,
                intento,
                EstadoExcepcion.ABIERTA.value,
                momento_txt,
                momento_txt,
            ),
        )
        excepcion_id = _ultimo_id(cursor_exc)
        nuevas_excepciones.append(
            Excepcion(
                id=excepcion_id,
                legajo_id=legajo_id,
                hallazgo_id=hallazgo_id,
                regla_id=hallazgo.regla_id,
                version_reglas=hallazgo.version_reglas,
                intento=intento,
                estado=EstadoExcepcion.ABIERTA,
                explicacion=hallazgo.explicacion,
                referencias=hallazgo.referencias,
                valores_comparados=hallazgo.valores_comparados,
                creado_en=creado_en,
                actualizado_en=creado_en,
            )
        )
    return ResultadoPasada(
        hallazgos=registrados,
        excepciones=nuevas_excepciones,
        excepciones_superadas=excepciones_superadas,
    )


def registrar_pasada(
    db: BaseDatos,
    *,
    legajo_id: str,
    intento: int,
    version_reglas: str,
    hallazgos: Sequence[Hallazgo],
    momento_txt: str,
) -> ResultadoPasada:
    """Igual que :func:`persistir_pasada` abriendo su propia transacción."""
    with db.transaccion() as con:
        return persistir_pasada(
            con,
            legajo_id=legajo_id,
            intento=intento,
            version_reglas=version_reglas,
            hallazgos=hallazgos,
            momento_txt=momento_txt,
        )


def obtener_hallazgos(
    db: BaseDatos, legajo_id: str, intento: int | None = None
) -> list[HallazgoRegistrado]:
    """Hallazgos del Legajo (todos o de un intento), en orden de inserción."""
    with db.lectura() as con:
        if intento is None:
            filas = con.execute(
                f"{_SELECT_HALLAZGO} WHERE legajo_id = ? ORDER BY intento ASC, id ASC",
                (legajo_id,),
            ).fetchall()
        else:
            filas = con.execute(
                f"{_SELECT_HALLAZGO} WHERE legajo_id = ? AND intento = ? ORDER BY id ASC",
                (legajo_id, intento),
            ).fetchall()
    return [_hallazgo_registrado_desde_fila(fila) for fila in filas]


def obtener_hallazgos_ultimo_intento(
    db: BaseDatos, legajo_id: str
) -> list[HallazgoRegistrado]:
    """Hallazgos del mayor intento de Verificación persistido para el Legajo."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_HALLAZGO} WHERE legajo_id = ? AND intento = ("
            "SELECT MAX(intento) FROM hallazgos WHERE legajo_id = ?) ORDER BY id ASC",
            (legajo_id, legajo_id),
        ).fetchall()
    return [_hallazgo_registrado_desde_fila(fila) for fila in filas]


def obtener_excepciones(db: BaseDatos, legajo_id: str) -> list[Excepcion]:
    """Todas las Excepciones del Legajo (historial) ordenadas por intento e id."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_EXCEPCION} WHERE e.legajo_id = ? ORDER BY e.intento ASC, e.id ASC",
            (legajo_id,),
        ).fetchall()
    return [_excepcion_desde_fila(fila) for fila in filas]


def obtener_excepciones_abiertas(db: BaseDatos, legajo_id: str) -> list[Excepcion]:
    """Excepciones en estado ``abierta`` del Legajo, ordenadas por id."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_EXCEPCION} WHERE e.legajo_id = ? AND e.estado = ? ORDER BY e.id ASC",
            (legajo_id, EstadoExcepcion.ABIERTA.value),
        ).fetchall()
    return [_excepcion_desde_fila(fila) for fila in filas]


def guardar_waiver(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    regla_id: str,
    referencias: Sequence[TipoReferencia],
    motivo: str,
    operador: str,
    momento_txt: str,
) -> Waiver:
    """Valida y persiste un waiver en la transacción ``con``.

    ``R01``, ``R10`` y ``R11`` no admiten waiver; motivo, operador y
    referencias son obligatorios. Las referencias se guardan en forma canónica
    junto con su ``clave_referencias`` (SHA-256 del JSON canónico).
    """
    if regla_id not in REGLAS_CATALOGO:
        raise ErrorValidacionDominio(
            f"La regla '{regla_id}' no existe en el catálogo reglas@1.",
            codigo="regla_desconocida",
        )
    if regla_id in REGLAS_SIN_WAIVER:
        raise ErrorValidacionDominio(
            f"La regla '{regla_id}' no admite waiver: requiere corregir el dato o "
            "rechazar el Legajo.",
            codigo="regla_sin_waiver",
        )
    canonica = canonicalizar_referencias(referencias)
    if not canonica:
        raise ErrorValidacionDominio(
            "El waiver debe indicar al menos una referencia.",
            codigo="referencias_obligatorias",
        )
    motivo_limpio = motivo.strip() if isinstance(motivo, str) else ""
    if not motivo_limpio:
        raise ErrorValidacionDominio(
            "El motivo del waiver es obligatorio.", codigo="motivo_obligatorio"
        )
    operador_limpio = operador.strip() if isinstance(operador, str) else ""
    if not operador_limpio:
        raise ErrorValidacionDominio(
            "El operador que crea el waiver es obligatorio.",
            codigo="operador_obligatorio",
        )
    fila_legajo = con.execute(
        "SELECT 1 FROM legajos WHERE id = ?", (legajo_id,)
    ).fetchone()
    if fila_legajo is None:
        raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
    referencias_json = serializar_referencias(canonica)
    clave = clave_referencias(canonica)
    existente = con.execute(
        "SELECT 1 FROM waivers WHERE legajo_id = ? AND regla_id = ? AND clave_referencias = ?",
        (legajo_id, regla_id, clave),
    ).fetchone()
    if existente is not None:
        raise ErrorConflicto(
            "Ya existe un waiver activo para esa regla y referencias.",
            codigo="waiver_duplicado",
        )
    cursor = con.execute(
        "INSERT INTO waivers (legajo_id, regla_id, referencias_json, clave_referencias, "
        "motivo, operador, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (legajo_id, regla_id, referencias_json, clave, motivo_limpio, operador_limpio, momento_txt),
    )
    return Waiver(
        id=_ultimo_id(cursor),
        legajo_id=legajo_id,
        regla_id=regla_id,
        referencias=canonica,
        clave_referencias=clave,
        motivo=motivo_limpio,
        operador=operador_limpio,
        creado_en=parsear_utc(momento_txt),
    )


def crear_waiver(
    db: BaseDatos,
    *,
    legajo_id: str,
    regla_id: str,
    referencias: Sequence[TipoReferencia],
    motivo: str,
    operador: str,
    momento_txt: str | None = None,
    reloj: Reloj = reloj_utc,
) -> Waiver:
    """Crea un waiver en una transacción propia (para el ticket 06 y tests)."""
    momento = formatear_utc(asegurar_utc(reloj())) if momento_txt is None else momento_txt
    with db.transaccion() as con:
        return guardar_waiver(
            con,
            legajo_id=legajo_id,
            regla_id=regla_id,
            referencias=referencias,
            motivo=motivo,
            operador=operador,
            momento_txt=momento,
        )


def obtener_waivers(db: BaseDatos, legajo_id: str) -> list[Waiver]:
    """Waivers persistidos del Legajo en orden de creación."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_WAIVER} WHERE legajo_id = ? ORDER BY id ASC", (legajo_id,)
        ).fetchall()
    return [_waiver_desde_fila(fila) for fila in filas]


def obtener_waivers_activos(db: BaseDatos, legajo_id: str) -> list[WaiverActivo]:
    """Waivers activos del Legajo en la forma mínima que consume el Verificador."""
    return [waiver.como_activo() for waiver in obtener_waivers(db, legajo_id)]


__all__ = [
    "crear_waiver",
    "guardar_waiver",
    "obtener_excepciones",
    "obtener_excepciones_abiertas",
    "obtener_hallazgos",
    "obtener_hallazgos_ultimo_intento",
    "obtener_waivers",
    "obtener_waivers_activos",
    "persistir_pasada",
    "registrar_pasada",
]
