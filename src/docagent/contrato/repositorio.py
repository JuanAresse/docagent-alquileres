"""Repositorio de la Generación: Contratos generados y Paso ``generacion``.

SQL portable (ADR 0007): timestamps y hashes como texto. Las funciones con
``con`` se componen con la transacción del ``GeneradorContrato``; las lecturas
abren su propia transacción de lectura.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from docagent.canonico import serializar_canonico
from docagent.contrato.modelos import ContratoGenerado
from docagent.db import BaseDatos
from docagent.dominio import (
    ErrorValidacionDominio,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
)
from docagent.reloj import parsear_utc

FormatoContrato = Literal["docx", "pdf"]

_SELECT_CONTRATO = (
    "SELECT id, legajo_id, version, plantilla, snapshot_version, snapshot_hash, "
    "docx_sha256, pdf_sha256, generado_por, generado_en, creado_en "
    "FROM contratos_generados"
)


def _contrato_desde_fila(fila: sqlite3.Row) -> ContratoGenerado:
    return ContratoGenerado(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        version=int(fila["version"]),
        plantilla=str(fila["plantilla"]),
        snapshot_version=int(fila["snapshot_version"]),
        snapshot_hash=str(fila["snapshot_hash"]),
        docx_sha256=str(fila["docx_sha256"]),
        pdf_sha256=str(fila["pdf_sha256"]),
        generado_por=str(fila["generado_por"]),
        generado_en=parsear_utc(str(fila["generado_en"])),
        creado_en=parsear_utc(str(fila["creado_en"])),
    )


def directorio_contrato(data_dir: Path, legajo_id: str, version: int) -> Path:
    """Directorio destino ``<data_dir>/contratos/<legajo_id>/v<version>``."""
    if (
        not isinstance(legajo_id, str)
        or not legajo_id.strip()
        or "/" in legajo_id
        or "\\" in legajo_id
        or "\x00" in legajo_id
        or legajo_id in {".", ".."}
    ):
        raise ErrorValidacionDominio(
            "El identificador de legajo no es válido para almacenar el contrato.",
            codigo="legajo_id_invalido",
        )
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ErrorValidacionDominio(
            "La versión del contrato debe ser un entero mayor o igual a 1.",
            codigo="version_invalida",
        )
    return Path(data_dir) / "contratos" / legajo_id / f"v{version}"


def ruta_archivo_contrato(
    data_dir: Path, legajo_id: str, version: int, formato: FormatoContrato
) -> Path:
    """Ruta del archivo DOCX o PDF generado, direccionada por legajo y versión."""
    if formato not in ("docx", "pdf"):
        raise ErrorValidacionDominio(
            "El formato del contrato debe ser 'docx' o 'pdf'.", codigo="formato_invalido"
        )
    return directorio_contrato(data_dir, legajo_id, version) / f"contrato.{formato}"


def guardar_contrato(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    version: int,
    plantilla: str,
    snapshot_version: int,
    snapshot_hash: str,
    docx_sha256: str,
    pdf_sha256: str,
    generado_por: str,
    momento_txt: str,
) -> ContratoGenerado:
    """Inserta la fila inmutable del Contrato generado en la transacción ``con``."""
    cursor = con.execute(
        "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
        "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
        "generado_en, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            legajo_id,
            version,
            plantilla,
            snapshot_version,
            snapshot_hash,
            docx_sha256,
            pdf_sha256,
            generado_por,
            momento_txt,
            momento_txt,
        ),
    )
    ultimo = cursor.lastrowid
    if ultimo is None:
        raise RuntimeError("La inserción del Contrato generado no devolvió un identificador.")
    return ContratoGenerado(
        id=int(ultimo),
        legajo_id=legajo_id,
        version=version,
        plantilla=plantilla,
        snapshot_version=snapshot_version,
        snapshot_hash=snapshot_hash,
        docx_sha256=docx_sha256,
        pdf_sha256=pdf_sha256,
        generado_por=generado_por,
        generado_en=parsear_utc(momento_txt),
        creado_en=parsear_utc(momento_txt),
    )


def registrar_paso_generacion(
    con: sqlite3.Connection,
    *,
    legajo_id: str,
    version_paso: str,
    hash_entradas: str,
    resultado: dict[str, Any],
    momento_txt: str,
) -> None:
    """Registra el Paso ``generacion`` completado (intento 1) en la transacción ``con``."""
    con.execute(
        "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, intento, "
        "iniciado_en, terminado_en, error_json, resultado_json, creado_en, actualizado_en) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?, NULL, ?, ?, ?)",
        (
            legajo_id,
            NombrePaso.GENERACION.value,
            EstadoPaso.COMPLETADO.value,
            version_paso,
            hash_entradas,
            momento_txt,
            momento_txt,
            serializar_canonico(resultado),
            momento_txt,
            momento_txt,
        ),
    )


def marcar_legajo_contrato_generado(
    con: sqlite3.Connection, *, legajo_id: str, momento_txt: str
) -> None:
    """Pasa el Legajo a ``contrato_generado`` y actualiza ``actualizado_en``."""
    con.execute(
        "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
        (EstadoLegajo.CONTRATO_GENERADO.value, momento_txt, legajo_id),
    )


def obtener_contratos(db: BaseDatos, legajo_id: str) -> list[ContratoGenerado]:
    """Contratos generados del Legajo en orden de versión ascendente."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_CONTRATO} WHERE legajo_id = ? ORDER BY version ASC, id ASC",
            (legajo_id,),
        ).fetchall()
    return [_contrato_desde_fila(fila) for fila in filas]


def obtener_contrato(
    db: BaseDatos, legajo_id: str, version: int
) -> ContratoGenerado | None:
    """Contrato del Legajo para una versión, o ``None`` si no existe."""
    with db.lectura() as con:
        fila = con.execute(
            f"{_SELECT_CONTRATO} WHERE legajo_id = ? AND version = ?",
            (legajo_id, version),
        ).fetchone()
    if fila is None:
        return None
    return _contrato_desde_fila(fila)


def obtener_ultimo_contrato(db: BaseDatos, legajo_id: str) -> ContratoGenerado | None:
    """Último Contrato generado del Legajo (mayor versión), o ``None``."""
    with db.lectura() as con:
        fila = con.execute(
            f"{_SELECT_CONTRATO} WHERE legajo_id = ? ORDER BY version DESC, id DESC LIMIT 1",
            (legajo_id,),
        ).fetchone()
    if fila is None:
        return None
    return _contrato_desde_fila(fila)


def obtener_ultimo_contrato_en_transaccion(
    con: sqlite3.Connection, legajo_id: str
) -> ContratoGenerado | None:
    """Último Contrato del Legajo dentro de la transacción ``con``."""
    fila = con.execute(
        f"{_SELECT_CONTRATO} WHERE legajo_id = ? ORDER BY version DESC, id DESC LIMIT 1",
        (legajo_id,),
    ).fetchone()
    if fila is None:
        return None
    return _contrato_desde_fila(fila)


def existe_contrato_en_transaccion(
    con: sqlite3.Connection, *, legajo_id: str, version: int
) -> bool:
    fila = con.execute(
        "SELECT 1 FROM contratos_generados WHERE legajo_id = ? AND version = ? LIMIT 1",
        (legajo_id, version),
    ).fetchone()
    return fila is not None


def leer_resultado_paso(con: sqlite3.Connection, legajo_id: str) -> dict[str, Any] | None:
    """Resultado JSON del Paso ``generacion`` si existe (uso de diagnóstico/tests)."""
    fila = con.execute(
        "SELECT resultado_json FROM pasos WHERE legajo_id = ? AND paso = ?",
        (legajo_id, NombrePaso.GENERACION.value),
    ).fetchone()
    if fila is None or fila["resultado_json"] is None:
        return None
    datos: Any = json.loads(str(fila["resultado_json"]))
    return datos if isinstance(datos, dict) else None


__all__ = [
    "FormatoContrato",
    "directorio_contrato",
    "existe_contrato_en_transaccion",
    "guardar_contrato",
    "leer_resultado_paso",
    "marcar_legajo_contrato_generado",
    "obtener_contrato",
    "obtener_contratos",
    "obtener_ultimo_contrato",
    "obtener_ultimo_contrato_en_transaccion",
    "registrar_paso_generacion",
    "ruta_archivo_contrato",
]
