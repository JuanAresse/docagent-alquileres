"""Lecturas del repositorio del pipeline (SQL portable, ADR 0007)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion, Fila
from docagent.dominio import (
    CalidadDocumento,
    Confianza,
    EstadoPaso,
    NombrePaso,
    TipoDocumento,
)
from docagent.pipeline.modelos import (
    ClasificacionDocumento,
    ErrorPaso,
    Paso,
    UsoProveedorRegistrado,
)
from docagent.proveedores import (
    PropuestaClasificacion,
    Resultado,
    UsoProveedor,
)
from docagent.reloj import parsear_utc

_ORDEN_PASOS_SQL = (
    "CASE paso "
    "WHEN 'recepcion' THEN 1 "
    "WHEN 'clasificacion' THEN 2 "
    "WHEN 'extraccion' THEN 3 "
    "WHEN 'verificacion' THEN 4 "
    "WHEN 'generacion' THEN 5 "
    "ELSE 99 END"
)

_SELECT_PASO = (
    "SELECT legajo_id, paso, estado, version_paso, hash_entradas, intento, "
    "iniciado_en, terminado_en, error_json, resultado_json, creado_en, actualizado_en "
    "FROM pasos"
)


def _fecha_opcional(valor: object) -> Any:
    return None if valor is None else parsear_utc(str(valor))


def _json_opcional(valor: object) -> Any:
    return None if valor is None else json.loads(str(valor))


def paso_desde_fila(fila: Fila) -> Paso:
    error_crudo: Any = _json_opcional(fila["error_json"])
    resultado_crudo: Any = _json_opcional(fila["resultado_json"])
    return Paso(
        legajo_id=str(fila["legajo_id"]),
        paso=NombrePaso(str(fila["paso"])),
        estado=EstadoPaso(str(fila["estado"])),
        version_paso=str(fila["version_paso"]),
        hash_entradas=str(fila["hash_entradas"]),
        intento=int(fila["intento"]),
        iniciado_en=_fecha_opcional(fila["iniciado_en"]),
        terminado_en=_fecha_opcional(fila["terminado_en"]),
        error=ErrorPaso.model_validate(error_crudo) if error_crudo is not None else None,
        resultado=resultado_crudo if isinstance(resultado_crudo, dict) else None,
        creado_en=parsear_utc(str(fila["creado_en"])),
        actualizado_en=parsear_utc(str(fila["actualizado_en"])),
    )


def obtener_pasos(db: BaseDatos, legajo_id: str) -> list[Paso]:
    """Pasos del Legajo en orden del pipeline."""
    with db.lectura() as con:
        filas = con.execute(
            f"{_SELECT_PASO} WHERE legajo_id = ? ORDER BY {_ORDEN_PASOS_SQL}",
            (legajo_id,),
        ).fetchall()
    return [paso_desde_fila(fila) for fila in filas]


def obtener_clasificaciones(
    db: BaseDatos, legajo_id: str
) -> dict[int, ClasificacionDocumento]:
    """Clasificaciones del Legajo indexadas por ``documento_id``."""
    with db.lectura() as con:
        filas = con.execute(
            "SELECT documento_id, legajo_id, tipo, calidad, confianza, proveedor, modelo, "
            "version_prompt, creado_en, actualizado_en "
            "FROM clasificaciones_documento WHERE legajo_id = ? ORDER BY documento_id ASC",
            (legajo_id,),
        ).fetchall()
    return {
        int(fila["documento_id"]): ClasificacionDocumento(
            documento_id=int(fila["documento_id"]),
            legajo_id=str(fila["legajo_id"]),
            tipo=TipoDocumento(str(fila["tipo"])),
            calidad=CalidadDocumento(str(fila["calidad"])),
            confianza=Confianza(str(fila["confianza"])),
            proveedor=str(fila["proveedor"]),
            modelo=str(fila["modelo"]),
            version_prompt=str(fila["version_prompt"]),
            creado_en=parsear_utc(str(fila["creado_en"])),
            actualizado_en=parsear_utc(str(fila["actualizado_en"])),
        )
        for fila in filas
    }


def guardar_cache_clasificacion(
    con: Conexion,
    *,
    sha256: str,
    proveedor: str,
    modelo: str,
    version_prompt: str,
    resultado: Resultado[PropuestaClasificacion],
    creado_en: str,
) -> None:
    """Persiste la propuesta cruda y su uso en ``cache_clasificacion``."""
    con.execute(
        "INSERT INTO cache_clasificacion (sha256, proveedor, modelo, version_prompt, "
        "propuesta_json, uso_json, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (sha256, proveedor, modelo, version_prompt) DO UPDATE SET "
        "propuesta_json = excluded.propuesta_json, uso_json = excluded.uso_json",
        (
            sha256,
            proveedor,
            modelo,
            version_prompt,
            serializar_canonico(resultado.propuesta.model_dump(mode="json")),
            serializar_canonico(resultado.uso.model_dump(mode="json")),
            creado_en,
        ),
    )


def leer_cache_clasificacion(
    db: BaseDatos,
    *,
    sha256: str,
    proveedor: str,
    modelo: str,
    version_prompt: str,
) -> Resultado[PropuestaClasificacion] | None:
    """Devuelve el Resultado de Clasificación cacheado para la clave exacta, o ``None``."""
    with db.lectura() as con:
        fila = con.execute(
            "SELECT propuesta_json, uso_json FROM cache_clasificacion "
            "WHERE sha256 = ? AND proveedor = ? AND modelo = ? AND version_prompt = ?",
            (sha256, proveedor, modelo, version_prompt),
        ).fetchone()
    if fila is None:
        return None
    propuesta = PropuestaClasificacion.model_validate(
        json.loads(str(fila["propuesta_json"]))
    )
    uso = UsoProveedor.model_validate(json.loads(str(fila["uso_json"])))
    return Resultado[PropuestaClasificacion](propuesta=propuesta, uso=uso)


def obtener_uso(db: BaseDatos, legajo_id: str) -> list[UsoProveedorRegistrado]:
    """Llamadas al Proveedor registradas para el Legajo, en orden de inserción."""
    with db.lectura() as con:
        filas = con.execute(
            "SELECT legajo_id, paso, documento_id, proveedor, modelo, version_prompt, "
            "tokens_entrada, tokens_salida, costo_estimado_usd, latencia_ms, trace_id, creado_en "
            "FROM uso_proveedor WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
    return [
        UsoProveedorRegistrado(
            legajo_id=str(fila["legajo_id"]),
            paso=NombrePaso(str(fila["paso"])),
            documento_id=(
                None if fila["documento_id"] is None else int(fila["documento_id"])
            ),
            proveedor=str(fila["proveedor"]),
            modelo=str(fila["modelo"]),
            version_prompt=str(fila["version_prompt"]),
            tokens_entrada=int(fila["tokens_entrada"]),
            tokens_salida=int(fila["tokens_salida"]),
            costo_estimado_usd=Decimal(str(fila["costo_estimado_usd"])),
            latencia_ms=int(fila["latencia_ms"]),
            trace_id=None if fila["trace_id"] is None else str(fila["trace_id"]),
            creado_en=parsear_utc(str(fila["creado_en"])),
        )
        for fila in filas
    ]
