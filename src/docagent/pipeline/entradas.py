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
from docagent.ingreso import Documento
from docagent.ocr import MotorOcr
from docagent.pipeline.modelos import ClasificacionDocumento
from docagent.proveedores import Proveedor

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
    documentos: Sequence[Documento], fecha_referencia: date
) -> str:
    """Hash de entradas de Verificación.

    Stub del ticket 03: el ticket 05 reemplaza ``extraccion`` por los Campos
    extraídos persistidos y la versión de reglas vigente.
    """
    return _hash(
        {
            "reglas": "reglas@1",
            "fecha_referencia": fecha_referencia.isoformat(),
            "documentos": _resumen_documentos(documentos),
            "extraccion": None,
        }
    )
