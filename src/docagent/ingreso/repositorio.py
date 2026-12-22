"""Lecturas del repositorio de Legajos y Documentos (SQL portable, ADR 0007)."""

from __future__ import annotations

from datetime import date

from docagent.db import BaseDatos
from docagent.db.base_datos import Fila
from docagent.dominio import ErrorNoEncontrado, EstadoLegajo, TipoArchivo
from docagent.ingreso.modelos import Documento, Legajo
from docagent.reloj import parsear_utc


def obtener_legajo(db: BaseDatos, legajo_id: str) -> Legajo:
    """Devuelve el Legajo persistido o lanza 404 de dominio si no existe."""
    with db.lectura() as con:
        fila = con.execute(
            "SELECT id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en FROM legajos WHERE id = ?",
            (legajo_id,),
        ).fetchone()
    if fila is None:
        raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
    return Legajo(
        id=str(fila["id"]),
        estado=EstadoLegajo(str(fila["estado"])),
        operador=str(fila["operador"]),
        fecha_recepcion=parsear_utc(str(fila["fecha_recepcion"])),
        fecha_referencia=date.fromisoformat(str(fila["fecha_referencia"])),
        creado_en=parsear_utc(str(fila["creado_en"])),
        actualizado_en=parsear_utc(str(fila["actualizado_en"])),
    )


def documentos_de_legajo(db: BaseDatos, legajo_id: str) -> list[Documento]:
    """Documentos del Legajo ordenados por id, con su Procedencia persistida."""
    with db.lectura() as con:
        filas = con.execute(
            "SELECT id, legajo_id, nombre_original, tamano, sha256, tipo_archivo, "
            "paginas, operador, creado_en FROM documentos WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
    return [_documento_desde_fila(fila) for fila in filas]


def _tipo_archivo(valor: object) -> TipoArchivo:
    texto = str(valor)
    if texto == "pdf":
        return "pdf"
    if texto == "png":
        return "png"
    if texto == "jpg":
        return "jpg"
    raise ValueError(f"tipo_archivo inválido en la base: {texto}")


def _documento_desde_fila(fila: Fila) -> Documento:
    return Documento(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        nombre_original=str(fila["nombre_original"]),
        tamano=int(fila["tamano"]),
        sha256=str(fila["sha256"]),
        tipo_archivo=_tipo_archivo(fila["tipo_archivo"]),
        paginas=int(fila["paginas"]),
        operador=str(fila["operador"]),
        creado_en=parsear_utc(str(fila["creado_en"])),
    )
