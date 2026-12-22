"""Repositorio de Extracción: campos extraídos con Evidencia y caché por Documento."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.dominio import (
    CausaConfianzaBaja,
    Confianza,
    OrigenCampo,
    TipoDocumento,
)
from docagent.extraccion.modelos import CampoExtraido, ResultadoCruce
from docagent.ocr import TextoPorPagina
from docagent.proveedores import (
    EvidenciaPropuesta,
    PropuestaExtraccion,
    Resultado,
    UsoProveedor,
)
from docagent.reloj import parsear_utc


def _json(valor: Any) -> str:
    return serializar_canonico(valor)


def guardar_cache_extraccion(
    con: sqlite3.Connection,
    *,
    sha256: str,
    tipo: TipoDocumento,
    proveedor: str,
    modelo: str,
    version_prompt: str,
    resultado: Resultado[PropuestaExtraccion],
    creado_en: str,
) -> None:
    """Persiste la propuesta cruda y su uso en ``cache_extraccion`` (misma transacción)."""
    propuesta_json = _json(resultado.propuesta.model_dump(mode="json"))
    uso_json = _json(resultado.uso.model_dump(mode="json"))
    con.execute(
        "INSERT INTO cache_extraccion (sha256, tipo, proveedor, modelo, version_prompt, "
        "propuesta_json, uso_json, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (sha256, tipo, proveedor, modelo, version_prompt) DO UPDATE SET "
        "propuesta_json = excluded.propuesta_json, uso_json = excluded.uso_json",
        (
            sha256,
            tipo.value,
            proveedor,
            modelo,
            version_prompt,
            propuesta_json,
            uso_json,
            creado_en,
        ),
    )


def leer_cache_extraccion(
    db: BaseDatos,
    *,
    sha256: str,
    tipo: TipoDocumento,
    proveedor: str,
    modelo: str,
    version_prompt: str,
) -> Resultado[PropuestaExtraccion] | None:
    """Devuelve el Resultado cacheado para la clave exacta, o ``None``."""
    with db.lectura() as con:
        fila = con.execute(
            "SELECT propuesta_json, uso_json FROM cache_extraccion "
            "WHERE sha256 = ? AND tipo = ? AND proveedor = ? AND modelo = ? "
            "AND version_prompt = ?",
            (sha256, tipo.value, proveedor, modelo, version_prompt),
        ).fetchone()
    if fila is None:
        return None
    propuesta = PropuestaExtraccion.model_validate(json.loads(str(fila["propuesta_json"])))
    uso = UsoProveedor.model_validate(json.loads(str(fila["uso_json"])))
    return Resultado[PropuestaExtraccion](propuesta=propuesta, uso=uso)


def guardar_cache_ocr(
    con: sqlite3.Connection,
    *,
    sha256: str,
    motor: str,
    version: str,
    texto: TextoPorPagina,
    creado_en: str,
) -> None:
    """Persiste el texto OCR por página en ``cache_ocr`` (misma transacción)."""
    con.execute(
        "INSERT INTO cache_ocr (sha256, motor, version, paginas_json, creado_en) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT (sha256, motor, version) DO UPDATE SET "
        "paginas_json = excluded.paginas_json",
        (
            sha256,
            motor,
            version,
            _json(texto.model_dump(mode="json")),
            creado_en,
        ),
    )


def leer_cache_ocr(
    db: BaseDatos, *, sha256: str, motor: str, version: str
) -> TextoPorPagina | None:
    """Devuelve el ``TextoPorPagina`` cacheado para la clave exacta, o ``None``."""
    with db.lectura() as con:
        fila = con.execute(
            "SELECT paginas_json FROM cache_ocr WHERE sha256 = ? AND motor = ? AND version = ?",
            (sha256, motor, version),
        ).fetchone()
    if fila is None:
        return None
    return TextoPorPagina.model_validate(json.loads(str(fila["paginas_json"])))


def guardar_campos_documento(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    documento_id: int,
    resultados: Sequence[ResultadoCruce],
    momento_txt: str,
) -> None:
    """UPSERT de una fila por campo del catálogo del documento y limpia filas obsoletas."""
    campos_vigentes = [resultado.campo for resultado in resultados]
    for resultado in resultados:
        candidatos_json = (
            None
            if resultado.candidatos is None
            else _json(dict(resultado.candidatos))
        )
        evidencia_json = (
            None
            if resultado.evidencia is None
            else _json(resultado.evidencia.model_dump(mode="json"))
        )
        con.execute(
            "INSERT INTO campos_extraidos (legajo_id, documento_id, campo, valor, "
            "confianza, origen, causa_baja, candidatos_json, evidencia_json, "
            "creado_en, actualizado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (documento_id, campo) DO UPDATE SET "
            "legajo_id = excluded.legajo_id, valor = excluded.valor, "
            "confianza = excluded.confianza, origen = excluded.origen, "
            "causa_baja = excluded.causa_baja, candidatos_json = excluded.candidatos_json, "
            "evidencia_json = excluded.evidencia_json, actualizado_en = excluded.actualizado_en",
            (
                legajo_id,
                documento_id,
                resultado.campo,
                resultado.valor,
                None if resultado.confianza is None else resultado.confianza.value,
                None if resultado.origen is None else resultado.origen.value,
                None if resultado.causa_baja is None else resultado.causa_baja.value,
                candidatos_json,
                evidencia_json,
                momento_txt,
                momento_txt,
            ),
        )
    if campos_vigentes:
        marcadores = ", ".join("?" for _ in campos_vigentes)
        con.execute(
            f"DELETE FROM campos_extraidos WHERE documento_id = ? "
            f"AND campo NOT IN ({marcadores})",
            (documento_id, *campos_vigentes),
        )
    else:
        con.execute("DELETE FROM campos_extraidos WHERE documento_id = ?", (documento_id,))


def _campo_desde_fila(fila: sqlite3.Row) -> CampoExtraido:
    candidatos_crudo: Any = (
        None if fila["candidatos_json"] is None else json.loads(str(fila["candidatos_json"]))
    )
    evidencia_cruda: Any = (
        None if fila["evidencia_json"] is None else json.loads(str(fila["evidencia_json"]))
    )
    confianza = None if fila["confianza"] is None else Confianza(str(fila["confianza"]))
    origen = None if fila["origen"] is None else OrigenCampo(str(fila["origen"]))
    causa = None if fila["causa_baja"] is None else CausaConfianzaBaja(str(fila["causa_baja"]))
    return CampoExtraido(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        documento_id=int(fila["documento_id"]),
        campo=str(fila["campo"]),
        valor=None if fila["valor"] is None else str(fila["valor"]),
        confianza=confianza,
        origen=origen,
        causa_baja=causa,
        candidatos=candidatos_crudo if isinstance(candidatos_crudo, dict) else None,
        evidencia=(
            EvidenciaPropuesta.model_validate(evidencia_cruda)
            if evidencia_cruda is not None
            else None
        ),
        creado_en=parsear_utc(str(fila["creado_en"])),
        actualizado_en=parsear_utc(str(fila["actualizado_en"])),
    )


def obtener_campos_extraidos(db: BaseDatos, legajo_id: str) -> list[CampoExtraido]:
    """Campos extraídos del Legajo ordenados por ``documento_id`` y nombre de campo."""
    with db.lectura() as con:
        filas = con.execute(
            "SELECT id, legajo_id, documento_id, campo, valor, confianza, origen, "
            "causa_baja, candidatos_json, evidencia_json, creado_en, actualizado_en "
            "FROM campos_extraidos WHERE legajo_id = ? ORDER BY documento_id ASC, campo ASC",
            (legajo_id,),
        ).fetchall()
    return [_campo_desde_fila(fila) for fila in filas]


__all__ = [
    "guardar_cache_extraccion",
    "guardar_cache_ocr",
    "guardar_campos_documento",
    "leer_cache_extraccion",
    "leer_cache_ocr",
    "obtener_campos_extraidos",
]
