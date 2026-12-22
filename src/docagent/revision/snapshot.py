"""Construcción pura, serialización canónica y hash del contenido del Snapshot aprobado.

El contenido del Snapshot aprobado incluye solo datos aprobados y la Fecha de
referencia (no ``legajo_id``), de modo que su hash SHA-256 dependa únicamente de
lo aprobado. Los Documentos del paquete (dni, recibo_sueldo,
contrato_alquiler) se ordenan por ``documento_id``; los Documentos ``otro`` se
excluyen del contenido. Los campos incluyen solo valores canónicos no nulos
(extraídos o corregidos por humanos) y ``campos_corregidos`` registra, ordenados
por ``(documento_id, campo)``, los campos cuyo origen es ``correccion_humana``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date

from pydantic import ValidationError

from docagent.canonico import serializar_canonico, sha256_hex
from docagent.dominio import (
    ErrorConflicto,
    ErrorValidacionDominio,
    OrigenCampo,
    TipoDocumento,
)
from docagent.extraccion.campos import modelo_de_tipo
from docagent.extraccion.modelos import CampoExtraido
from docagent.ingreso.modelos import Documento
from docagent.pipeline.modelos import ClasificacionDocumento
from docagent.revision.modelos import (
    CampoCorregido,
    ContenidoSnapshot,
    DocumentoSnapshot,
)


def serializar_contenido(contenido: ContenidoSnapshot) -> str:
    """JSON canónico UTF-8 del contenido (claves ordenadas, sin espacios)."""
    return serializar_canonico(contenido.model_dump(mode="json"))


def calcular_hash_contenido(contenido: ContenidoSnapshot) -> str:
    """SHA-256 hexadecimal del JSON canónico del contenido."""
    return sha256_hex(serializar_contenido(contenido).encode("utf-8"))


def construir_contenido_snapshot(
    *,
    fecha_referencia: date,
    documentos: Sequence[Documento],
    clasificaciones: Mapping[int, ClasificacionDocumento],
    campos: Sequence[CampoExtraido],
) -> ContenidoSnapshot:
    """Arma el contenido versión 1 del Snapshot a partir de los datos persistidos.

    Es una función pura: no lee ni escribe la base. Incluye todos los Documentos
    clasificados del paquete ordenados por ``documento_id``, con sus campos de
    valor no nulo y nombre ordenado; los Documentos ``otro`` se excluyen. Si un
    Documento no tiene Clasificación persistida (estado inconsistente) falla con
    ``ErrorConflicto`` en lugar de aprobar datos incompletos. Los campos
    agregados por tipo de documento se validan contra el modelo tipado del
    catálogo (``modelo_de_tipo``): un valor canónico inválido falla ruidosamente
    con ``ErrorValidacionDominio`` código ``snapshot_invalido`` (ADR 0004).
    """
    campos_por_documento: dict[int, dict[str, str]] = {}
    corregidos_por_documento: dict[int, set[str]] = {}
    for campo in campos:
        if campo.valor is None:
            continue
        campos_por_documento.setdefault(campo.documento_id, {})[campo.campo] = campo.valor
        if campo.origen is OrigenCampo.CORRECCION_HUMANA:
            corregidos_por_documento.setdefault(campo.documento_id, set()).add(campo.campo)

    documentos_snapshot: list[DocumentoSnapshot] = []
    corregidos: list[CampoCorregido] = []
    campos_por_tipo: dict[TipoDocumento, dict[str, str]] = {}
    for documento in sorted(documentos, key=lambda item: item.id):
        clasificacion = clasificaciones.get(documento.id)
        if clasificacion is None:
            raise ErrorConflicto(
                "El documento no tiene Clasificación persistida.",
                codigo="documento_sin_clasificar",
            )
        if clasificacion.tipo is TipoDocumento.OTRO:
            continue
        campos_documento = dict(sorted(campos_por_documento.get(documento.id, {}).items()))
        agregados = campos_por_tipo.setdefault(clasificacion.tipo, {})
        for nombre_campo, valor_campo in campos_documento.items():
            existente = agregados.get(nombre_campo)
            if existente is not None and existente != valor_campo:
                raise ErrorValidacionDominio(
                    "El Snapshot tiene valores en conflicto para un mismo campo del "
                    f"catálogo: {nombre_campo}.",
                    codigo="snapshot_invalido",
                )
            agregados[nombre_campo] = valor_campo
        documentos_snapshot.append(
            DocumentoSnapshot(
                documento_id=documento.id,
                tipo=clasificacion.tipo,
                campos=campos_documento,
            )
        )
        for nombre_campo in sorted(corregidos_por_documento.get(documento.id, set())):
            corregidos.append(CampoCorregido(documento_id=documento.id, campo=nombre_campo))

    for tipo, campos_tipo in campos_por_tipo.items():
        modelo = modelo_de_tipo(tipo)
        if modelo is None:
            continue
        try:
            modelo.model_validate(campos_tipo)
        except ValidationError as exc:
            invalidos = sorted(
                {
                    str(error.get("loc", ("",))[0])
                    for error in exc.errors()
                    if error.get("loc")
                }
            )
            detalle = f": {', '.join(invalidos)}" if invalidos else ""
            raise ErrorValidacionDominio(
                "Los campos del Snapshot no cumplen el catálogo tipado"
                f" para el tipo {tipo.value}{detalle}.",
                codigo="snapshot_invalido",
            ) from None

    return ContenidoSnapshot(
        version=1,
        fecha_referencia=fecha_referencia,
        documentos=documentos_snapshot,
        campos_corregidos=corregidos,
    )


__all__ = [
    "calcular_hash_contenido",
    "construir_contenido_snapshot",
    "serializar_contenido",
]
