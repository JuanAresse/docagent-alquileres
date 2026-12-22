"""Versiones de Paso y hash canónico de entradas (clave de idempotencia, ADR 0006).

La clave de idempotencia de un Paso es
``(legajo_id, paso, hash_entradas, version_paso)``. ``hash_entradas`` se
calcula sobre JSON canónico (ADR 0004) de las entradas que afectan el
resultado: Documentos persistidos, Fecha de referencia y, cuando corresponde,
Proveedor/modelo/versión de prompt y Motor OCR.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from docagent.canonico import serializar_canonico, sha256_hex
from docagent.extraccion.campos import VERSION_CATALOGO_CAMPOS
from docagent.extraccion.modelos import CampoExtraido
from docagent.ingreso import Documento
from docagent.ocr import MotorOcr
from docagent.pipeline.modelos import ClasificacionDocumento
from docagent.proveedores import Proveedor
from docagent.verificacion.config import ConfigReglas
from docagent.verificacion.modelos import (
    WaiverActivo,
    canonicalizar_referencias,
    serializar_referencias,
)

VERSION_RECEPCION = "recepcion@1"
VERSION_CLASIFICACION = "clasificacion@1"
VERSION_EXTRACCION = "extraccion@1"
VERSION_VERIFICACION = "verificacion@1"
VERSION_GENERACION = "generacion@1"


def _hash(payload: Mapping[str, Any]) -> str:
    return sha256_hex(serializar_canonico(dict(payload)).encode("utf-8"))


def _resumen_documentos(documentos: Sequence[Documento]) -> list[dict[str, Any]]:
    return [
        {
            "id": documento.id,
            "sha256": documento.sha256,
            "tipo_archivo": documento.tipo_archivo,
            "paginas": documento.paginas,
        }
        for documento in documentos
    ]


def hash_entradas_recepcion(documentos: Sequence[Documento], fecha_referencia: date) -> str:
    return _hash(
        {
            "documentos": _resumen_documentos(documentos),
            "fecha_referencia": fecha_referencia.isoformat(),
        }
    )


def hash_entradas_clasificacion(
    documentos: Sequence[Documento], proveedor: Proveedor
) -> str:
    return _hash(
        {
            "documentos": _resumen_documentos(documentos),
            "proveedor": proveedor.nombre,
            "modelo": proveedor.modelo_clasificacion,
            "version_prompt": proveedor.version_prompt_clasificacion,
        }
    )


def hash_entradas_extraccion(
    documentos: Sequence[Documento],
    clasificaciones: Mapping[int, ClasificacionDocumento],
    proveedor: Proveedor,
    ocr: MotorOcr | None,
) -> str:
    resumen_clasificaciones = [
        {
            "documento_id": clasificacion.documento_id,
            "tipo": clasificacion.tipo.value,
            "calidad": clasificacion.calidad.value,
            "confianza": clasificacion.confianza.value,
        }
        for clasificacion in sorted(
            clasificaciones.values(), key=lambda item: item.documento_id
        )
    ]
    return _hash(
        {
            "documentos": _resumen_documentos(documentos),
            "clasificaciones": resumen_clasificaciones,
            "proveedor": proveedor.nombre,
            "modelo": proveedor.modelo_extraccion,
            "version_prompt": proveedor.version_prompt_extraccion,
            "ocr": (
                None if ocr is None else {"nombre": ocr.nombre, "version": ocr.version}
            ),
            "catalogo": VERSION_CATALOGO_CAMPOS,
        }
    )


def hash_entradas_verificacion(
    documentos: Sequence[Documento],
    clasificaciones: Mapping[int, ClasificacionDocumento],
    campos: Sequence[CampoExtraido],
    fecha_referencia: date,
    config_reglas: ConfigReglas,
    waivers: Sequence[WaiverActivo] = (),
) -> str:
    """Hash canónico de entradas de Verificación.

    Incluye Documentos, Clasificaciones, Campos extraídos con su valor y
    Confianza, Fecha de referencia, versión y parámetros de ``reglas@1`` y
    waivers activos (regla + referencias canónicas). Cambiar cualquiera de
    ellos cambia la clave de idempotencia y dispara una nueva pasada.
    """
    resumen_clasificaciones = [
        {
            "documento_id": clasificacion.documento_id,
            "tipo": clasificacion.tipo.value,
            "calidad": clasificacion.calidad.value,
            "confianza": clasificacion.confianza.value,
        }
        for clasificacion in sorted(
            clasificaciones.values(), key=lambda item: item.documento_id
        )
    ]
    resumen_campos = [
        {
            "documento_id": campo.documento_id,
            "campo": campo.campo,
            "valor": campo.valor,
            "confianza": None if campo.confianza is None else campo.confianza.value,
            "origen": None if campo.origen is None else campo.origen.value,
            "causa_baja": None if campo.causa_baja is None else campo.causa_baja.value,
            "candidatos": campo.candidatos,
        }
        for campo in sorted(campos, key=lambda item: (item.documento_id, item.campo))
    ]
    waivers_unicos: dict[str, dict[str, Any]] = {}
    for waiver in waivers:
        item: dict[str, Any] = {
            "regla_id": waiver.regla_id,
            "referencias": serializar_referencias(
                canonicalizar_referencias(waiver.referencias)
            ),
        }
        waivers_unicos.setdefault(serializar_canonico(item), item)
    resumen_waivers = [waivers_unicos[clave] for clave in sorted(waivers_unicos)]
    return _hash(
        {
            "reglas": config_reglas.como_dict(),
            "fecha_referencia": fecha_referencia.isoformat(),
            "documentos": _resumen_documentos(documentos),
            "clasificaciones": resumen_clasificaciones,
            "campos": resumen_campos,
            "waivers": resumen_waivers,
        }
    )


def hash_entradas_generacion(
    *, snapshot_hash: str, plantilla: str, fecha_emision: date
) -> str:
    """Hash canónico de entradas de Generación: Snapshot, plantilla y fecha de emisión."""
    return _hash(
        {
            "plantilla": plantilla,
            "snapshot_hash": snapshot_hash,
            "fecha_emision": fecha_emision.isoformat(),
        }
    )
