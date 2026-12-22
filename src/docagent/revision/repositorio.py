"""Repositorio de la revisión humana: resoluciones, corrección de campos y estado.

SQL portable (ADR 0007): los valores canónicos y timestamps son texto. Las
funciones con ``con`` se componen con la transacción del servicio de revisión;
``obtener_resoluciones`` abre su propia lectura.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from docagent.db import BaseDatos
from docagent.dominio import (
    AccionResolucion,
    ErrorValidacionDominio,
    EstadoExcepcion,
    EstadoLegajo,
    TipoDocumento,
)
from docagent.reloj import parsear_utc
from docagent.revision.modelos import ResolucionHumana
from docagent.verificacion.modelos import (
    Excepcion,
    referencias_desde_json,
)

_SELECT_RESOLUCION = (
    "SELECT id, legajo_id, excepcion_id, accion, regla_id, documento_id, campo, "
    "valor_anterior, valor_nuevo, motivo, operador, creado_en FROM resoluciones_humanas"
)

_SELECT_EXCEPCION = (
    "SELECT e.id, e.legajo_id, e.hallazgo_id, e.regla_id, e.version_reglas, e.intento, "
    "e.estado, e.creado_en, e.actualizado_en, h.explicacion, h.referencias_json, "
    "h.valores_json FROM excepciones e JOIN hallazgos h ON h.id = e.hallazgo_id "
    "WHERE e.legajo_id = ? AND e.id = ?"
)


def _resolucion_desde_fila(fila: sqlite3.Row) -> ResolucionHumana:
    excepcion_cruda = fila["excepcion_id"]
    regla_cruda = fila["regla_id"]
    documento_crudo = fila["documento_id"]
    campo_crudo = fila["campo"]
    anterior_crudo = fila["valor_anterior"]
    nuevo_crudo = fila["valor_nuevo"]
    return ResolucionHumana(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        excepcion_id=None if excepcion_cruda is None else int(excepcion_cruda),
        accion=AccionResolucion(str(fila["accion"])),
        regla_id=None if regla_cruda is None else str(regla_cruda),
        documento_id=None if documento_crudo is None else int(documento_crudo),
        campo=None if campo_crudo is None else str(campo_crudo),
        valor_anterior=None if anterior_crudo is None else str(anterior_crudo),
        valor_nuevo=None if nuevo_crudo is None else str(nuevo_crudo),
        motivo=str(fila["motivo"]),
        operador=str(fila["operador"]),
        creado_en=parsear_utc(str(fila["creado_en"])),
    )


def guardar_resolucion(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    excepcion_id: int | None,
    accion: AccionResolucion,
    regla_id: str | None,
    documento_id: int | None,
    campo: str | None,
    valor_anterior: str | None,
    valor_nuevo: str | None,
    motivo: str,
    operador: str,
    momento_txt: str,
) -> ResolucionHumana:
    """Inserta una Resolución humana en la transacción ``con`` y la devuelve."""
    accion_txt = accion.value if isinstance(accion, AccionResolucion) else str(accion)
    if accion_txt not in {item.value for item in AccionResolucion}:
        raise ErrorValidacionDominio(
            "La acción de la resolución no es válida.", codigo="accion_invalida"
        )
    motivo_limpio = motivo.strip() if isinstance(motivo, str) else ""
    if not motivo_limpio:
        raise ErrorValidacionDominio(
            "El motivo de la resolución es obligatorio.", codigo="motivo_obligatorio"
        )
    operador_limpio = operador.strip() if isinstance(operador, str) else ""
    if not operador_limpio:
        raise ErrorValidacionDominio(
            "El operador de la resolución es obligatorio.", codigo="operador_obligatorio"
        )
    cursor = con.execute(
        "INSERT INTO resoluciones_humanas (legajo_id, excepcion_id, accion, regla_id, "
        "documento_id, campo, valor_anterior, valor_nuevo, motivo, operador, creado_en) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            legajo_id,
            excepcion_id,
            accion_txt,
            regla_id,
            documento_id,
            campo,
            valor_anterior,
            valor_nuevo,
            motivo_limpio,
            operador_limpio,
            momento_txt,
        ),
    )
    ultimo = cursor.lastrowid
    if ultimo is None:
        raise RuntimeError("La inserción de la resolución no devolvió un identificador.")
    return ResolucionHumana(
        id=int(ultimo),
        legajo_id=legajo_id,
        excepcion_id=excepcion_id,
        accion=AccionResolucion(accion_txt),
        regla_id=regla_id,
        documento_id=documento_id,
        campo=campo,
        valor_anterior=valor_anterior,
        valor_nuevo=valor_nuevo,
        motivo=motivo_limpio,
        operador=operador_limpio,
        creado_en=parsear_utc(momento_txt),
    )


def obtener_resoluciones(db: BaseDatos, legajo_id: str) -> list[ResolucionHumana]:
    """Resoluciones humanas persistidas del Legajo, en orden de creación."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_RESOLUCION} WHERE legajo_id = ? ORDER BY id ASC", (legajo_id,)
        ).fetchall()
    return [_resolucion_desde_fila(fila) for fila in filas]


def obtener_estado_legajo(con: sqlite3.Connection, legajo_id: str) -> EstadoLegajo | None:
    """Estado persistido del Legajo, o ``None`` si no existe."""
    fila = con.execute("SELECT estado FROM legajos WHERE id = ?", (legajo_id,)).fetchone()
    if fila is None:
        return None
    return EstadoLegajo(str(fila["estado"]))


def obtener_excepcion_para_revision(
    con: sqlite3.Connection, legajo_id: str, excepcion_id: int
) -> Excepcion | None:
    """Excepción del Legajo (con explicación, referencias y valores del Hallazgo)."""
    fila = con.execute(_SELECT_EXCEPCION, (legajo_id, excepcion_id)).fetchone()
    if fila is None:
        return None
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
        referencias=referencias_desde_json(str(fila["referencias_json"])),
        valores_comparados=valores,
        creado_en=parsear_utc(str(fila["creado_en"])),
        actualizado_en=parsear_utc(str(fila["actualizado_en"])),
    )


def obtener_tipo_documento(
    con: sqlite3.Connection, *, legajo_id: str, documento_id: int
) -> TipoDocumento | None:
    """Tipo clasificado del Documento si pertenece al Legajo; ``None`` si no."""
    fila = con.execute(
        "SELECT c.tipo FROM documentos d LEFT JOIN clasificaciones_documento c "
        "ON c.documento_id = d.id WHERE d.legajo_id = ? AND d.id = ?",
        (legajo_id, documento_id),
    ).fetchone()
    if fila is None or fila["tipo"] is None:
        return None
    return TipoDocumento(str(fila["tipo"]))


def corregir_campo_extraido(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    documento_id: int,
    campo: str,
    valor: str,
    momento_txt: str,
) -> str | None:
    """Fija el valor canónico corregido por humano y devuelve el valor anterior.

    Conserva la Evidencia existente si la fila ya existía; limpia candidatos,
    causa y confianza baja, y marca origen ``correccion_humana`` con confianza
    ``alta``. Si el campo no tenía fila (extracción ausente), la crea.
    """
    fila = con.execute(
        "SELECT id, valor FROM campos_extraidos "
        "WHERE legajo_id = ? AND documento_id = ? AND campo = ?",
        (legajo_id, documento_id, campo),
    ).fetchone()
    if fila is None:
        con.execute(
            "INSERT INTO campos_extraidos (legajo_id, documento_id, campo, valor, "
            "confianza, origen, causa_baja, candidatos_json, evidencia_json, creado_en, "
            "actualizado_en) VALUES (?, ?, ?, ?, 'alta', 'correccion_humana', NULL, NULL, "
            "NULL, ?, ?)",
            (legajo_id, documento_id, campo, valor, momento_txt, momento_txt),
        )
        return None
    anterior = None if fila["valor"] is None else str(fila["valor"])
    con.execute(
        "UPDATE campos_extraidos SET valor = ?, confianza = 'alta', origen = "
        "'correccion_humana', causa_baja = NULL, candidatos_json = NULL, actualizado_en = ? "
        "WHERE id = ?",
        (valor, momento_txt, int(fila["id"])),
    )
    return anterior


def marcar_excepcion_resuelta(
    con: sqlite3.Connection, *, legajo_id: str, excepcion_id: int, momento_txt: str
) -> None:
    """Marca la Excepción como ``resuelta`` (historial) en la transacción actual."""
    con.execute(
        "UPDATE excepciones SET estado = 'resuelta', actualizado_en = ? "
        "WHERE legajo_id = ? AND id = ?",
        (momento_txt, legajo_id, excepcion_id),
    )


def marcar_legajo_rechazado(
    con: sqlite3.Connection, *, legajo_id: str, momento_txt: str
) -> None:
    """Pasa el Legajo a ``rechazado`` (terminal) en la transacción actual."""
    con.execute(
        "UPDATE legajos SET estado = 'rechazado', actualizado_en = ? WHERE id = ?",
        (momento_txt, legajo_id),
    )


def actualizar_legajo(
    con: sqlite3.Connection, *, legajo_id: str, momento_txt: str
) -> None:
    """Actualiza ``actualizado_en`` del Legajo en la transacción actual."""
    con.execute(
        "UPDATE legajos SET actualizado_en = ? WHERE id = ?", (momento_txt, legajo_id)
    )


__all__ = [
    "actualizar_legajo",
    "corregir_campo_extraido",
    "guardar_resolucion",
    "marcar_excepcion_resuelta",
    "marcar_legajo_rechazado",
    "obtener_estado_legajo",
    "obtener_excepcion_para_revision",
    "obtener_resoluciones",
    "obtener_tipo_documento",
]
