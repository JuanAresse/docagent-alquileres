"""Recepción de un Legajo: valida, almacena originales, deduplica y audita.

Interfaz pública del módulo **Ingreso**:

``recibir_legajo(archivos, fecha_referencia?, ...) -> LegajoRecepcion``

- Valida formatos/tamaño por extensión y magic bytes (y PDF con pypdf).
- En subida directa, cualquier archivo inválido produce 422 sin crear Legajo
  ni guardar binarios; en ZIP los no admitidos se informan en ``ignorados``.
- Guarda cada original una sola vez en ``DOCAGENT_DATA_DIR/objetos/<sha256>``.
- Colapsa Duplicados del mismo envío por SHA-256 (un solo Documento, el resto
  en ``duplicados``).
- Persiste Legajo, Documentos, Procedencia y eventos de Auditoría en una sola
  transacción.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from uuid import uuid4

from docagent.almacen import AlmacenContenido
from docagent.auditoria import Auditoria
from docagent.db import BaseDatos
from docagent.dominio import ErrorConflicto, ErrorValidacionDominio, EstadoLegajo
from docagent.ingreso import motivos
from docagent.ingreso.archivos import (
    ArchivoInvalido,
    DocumentoValidado,
    ZipIlegible,
    es_zip,
    expandir_zip,
    extension_de,
    limite_contenedor_zip_bytes,
    max_bytes_desde_mb,
    validar_archivo,
)
from docagent.ingreso.modelos import (
    ArchivoEntrante,
    ArchivoIgnorado,
    DocumentoRecepcion,
    DuplicadoDescartado,
    LegajoRecepcion,
)
from docagent.reloj import Reloj, asegurar_utc, formatear_utc

logger = logging.getLogger("docagent.ingreso")

CODIGO_ARCHIVOS_INVALIDOS = "archivos_invalidos"
MOTIVO_DUPLICADO = "duplicado_en_legajo"


def _detalle_archivo(nombre: str, motivo: str) -> dict[str, str]:
    return {"nombre": nombre, "motivo": motivo, "mensaje": motivos.mensaje_motivo(motivo)}


def _error_sin_archivos() -> ErrorValidacionDominio:
    return ErrorValidacionDominio(
        motivos.MOTIVOS_TEXTO[motivos.SIN_ARCHIVOS],
        codigo=motivos.SIN_ARCHIVOS,
        detalles=[
            {
                "campo": "archivos",
                "motivo": motivos.SIN_ARCHIVOS,
                "mensaje": motivos.mensaje_motivo(motivos.SIN_ARCHIVOS),
            }
        ],
    )


def _error_validacion(
    mensaje: str, *, codigo: str, detalles: list[dict[str, str]]
) -> ErrorValidacionDominio:
    return ErrorValidacionDominio(mensaje, codigo=codigo, detalles=detalles)


def _resolver_archivos(
    archivos: Sequence[ArchivoEntrante], max_bytes: int
) -> tuple[list[DocumentoValidado], list[ArchivoIgnorado]]:
    """Convierte la carga en Documentos validados e ignorados (ZIP o sueltos)."""
    if len(archivos) == 1 and es_zip(archivos[0].contenido):
        unico = archivos[0]
        if len(unico.contenido) > limite_contenedor_zip_bytes(max_bytes):
            raise _error_validacion(
                motivos.MOTIVOS_TEXTO[motivos.TAMANO_EXCEDIDO],
                codigo=CODIGO_ARCHIVOS_INVALIDOS,
                detalles=[_detalle_archivo(unico.nombre, motivos.TAMANO_EXCEDIDO)],
            )
        try:
            resultado = expandir_zip(unico.contenido, max_bytes=max_bytes)
        except ZipIlegible:
            raise _error_validacion(
                motivos.MOTIVOS_TEXTO[motivos.ZIP_INVALIDO],
                codigo=motivos.ZIP_INVALIDO,
                detalles=[_detalle_archivo(unico.nombre, motivos.ZIP_INVALIDO)],
            ) from None
        if not resultado.documentos:
            raise _error_validacion(
                motivos.MOTIVOS_TEXTO[motivos.SIN_DOCUMENTOS_ADMITIDOS],
                codigo=motivos.SIN_DOCUMENTOS_ADMITIDOS,
                detalles=[
                    _detalle_archivo(ignorado.nombre, ignorado.motivo)
                    for ignorado in resultado.ignorados
                ],
            )
        return resultado.documentos, resultado.ignorados

    if len(archivos) > 1 and any(es_zip(archivo.contenido) for archivo in archivos):
        detalles = [
            _detalle_archivo(archivo.nombre, motivos.ZIP_MEZCLADO)
            for archivo in archivos
            if es_zip(archivo.contenido)
        ]
        raise _error_validacion(
            motivos.MOTIVOS_TEXTO[motivos.ZIP_MEZCLADO],
            codigo=motivos.ZIP_MEZCLADO,
            detalles=detalles,
        )

    if len(archivos) == 1:
        unico = archivos[0]
        if unico.contenido and extension_de(unico.nombre) == ".zip":
            raise _error_validacion(
                motivos.MOTIVOS_TEXTO[motivos.ZIP_INVALIDO],
                codigo=motivos.ZIP_INVALIDO,
                detalles=[_detalle_archivo(unico.nombre, motivos.ZIP_INVALIDO)],
            )

    candidatos: list[DocumentoValidado] = []
    rechazados: list[dict[str, str]] = []
    for archivo in archivos:
        try:
            candidatos.append(validar_archivo(archivo.nombre, archivo.contenido, max_bytes))
        except ArchivoInvalido as exc:
            rechazados.append(_detalle_archivo(archivo.nombre, exc.motivo))
    if rechazados:
        raise _error_validacion(
            "Uno o más archivos no son válidos.",
            codigo=CODIGO_ARCHIVOS_INVALIDOS,
            detalles=rechazados,
        )
    return candidatos, []


def recibir_legajo(
    archivos: Sequence[ArchivoEntrante],
    *,
    fecha_referencia: date | None = None,
    operador: str,
    db: BaseDatos,
    auditoria: Auditoria,
    reloj: Reloj,
    data_dir: Path,
    max_tamano_archivo_mb: int = 20,
    legajo_id: str | None = None,
) -> LegajoRecepcion:
    """Recibe un Legajo desde archivos sueltos o un ZIP y devuelve su resumen.

    ``legajo_id`` es opcional; si se omite se genera un UUID hexadecimal. El
    seed de demo lo usa para crear Legajos con identificadores deterministas e
    idempotentes.
    """
    operador_norm = operador.strip()
    if not operador_norm:
        raise ErrorValidacionDominio(
            "El operador es obligatorio.",
            codigo="operador_invalido",
        )
    if legajo_id is not None:
        legajo_solicitado = legajo_id.strip()
        if not legajo_solicitado:
            raise ErrorValidacionDominio(
                "El identificador de legajo no puede estar vacío.",
                codigo="legajo_id_invalido",
            )
        with db.lectura() as con:
            existente = con.execute(
                "SELECT 1 FROM legajos WHERE id = ?", (legajo_solicitado,)
            ).fetchone()
        if existente is not None:
            raise ErrorConflicto(
                "Ya existe un legajo con ese identificador.",
                codigo="legajo_ya_existente",
            )
    else:
        legajo_solicitado = uuid4().hex
    if not archivos:
        raise _error_sin_archivos()

    max_bytes = max_bytes_desde_mb(max_tamano_archivo_mb)
    candidatos, ignorados = _resolver_archivos(archivos, max_bytes)

    unicos: list[DocumentoValidado] = []
    duplicados_pendientes: list[tuple[str, DocumentoValidado]] = []
    por_hash: dict[str, DocumentoValidado] = {}
    for candidato in candidatos:
        existente = por_hash.get(candidato.sha256)
        if existente is not None:
            duplicados_pendientes.append((candidato.nombre_original, existente))
        else:
            por_hash[candidato.sha256] = candidato
            unicos.append(candidato)

    almacen = AlmacenContenido(data_dir)
    for documento in unicos:
        almacen.guardar(documento.contenido)

    momento = asegurar_utc(reloj())
    fecha_recepcion_txt = formatear_utc(momento)
    fecha_referencia_efectiva = (
        fecha_referencia if fecha_referencia is not None else momento.date()
    )
    fecha_referencia_txt = fecha_referencia_efectiva.isoformat()
    legajo_id = legajo_solicitado
    estado_inicial = EstadoLegajo.INGRESADO.value

    documentos_resp: list[DocumentoRecepcion] = []
    duplicados_resp: list[DuplicadoDescartado] = []
    ids_por_hash: dict[str, int] = {}
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos "
            "(id, estado, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                legajo_id,
                estado_inicial,
                operador_norm,
                fecha_recepcion_txt,
                fecha_referencia_txt,
                fecha_recepcion_txt,
                fecha_recepcion_txt,
            ),
        )
        for documento in unicos:
            cursor = con.execute(
                "INSERT INTO documentos "
                "(legajo_id, nombre_original, tamano, sha256, tipo_archivo, paginas, "
                "operador, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    legajo_id,
                    documento.nombre_original,
                    documento.tamano,
                    documento.sha256,
                    documento.tipo_archivo,
                    documento.paginas,
                    operador_norm,
                    fecha_recepcion_txt,
                ),
            )
            ultimo_id = cursor.lastrowid
            if ultimo_id is None:
                raise RuntimeError("La base no devolvió el id del Documento insertado.")
            documento_id = int(ultimo_id)
            ids_por_hash[documento.sha256] = documento_id
            documentos_resp.append(
                DocumentoRecepcion(
                    id=documento_id,
                    nombre_original=documento.nombre_original,
                    tamano=documento.tamano,
                    sha256=documento.sha256,
                    tipo_archivo=documento.tipo_archivo,
                    paginas=documento.paginas,
                    operador=operador_norm,
                )
            )
        duplicados_resp = [
            DuplicadoDescartado(nombre_original=nombre, sha256=documento.sha256)
            for nombre, documento in duplicados_pendientes
        ]

        payload_legajo: dict[str, object] = {
            "estado": estado_inicial,
            "fecha_recepcion": fecha_recepcion_txt,
            "fecha_referencia": fecha_referencia_txt,
            "cantidad_documentos": len(documentos_resp),
            "cantidad_duplicados": len(duplicados_resp),
            "cantidad_ignorados": len(ignorados),
            "documentos": [
                {
                    "documento_id": doc.id,
                    "sha256": doc.sha256,
                    "tamano": doc.tamano,
                    "tipo_archivo": doc.tipo_archivo,
                    "paginas": doc.paginas,
                }
                for doc in documentos_resp
            ],
            "duplicados": [
                {
                    "documento_id": ids_por_hash[dup.sha256],
                    "sha256": dup.sha256,
                    "motivo": MOTIVO_DUPLICADO,
                }
                for dup in duplicados_resp
            ],
            "ignorados": [{"motivo": ignorado.motivo} for ignorado in ignorados],
        }
        auditoria.registrar(
            legajo_id,
            "legajo_recibido",
            operador_norm,
            {**payload_legajo, "trace_id": None},
        )
        for doc in documentos_resp:
            auditoria.registrar(
                legajo_id,
                "documento_registrado",
                operador_norm,
                {
                    "documento_id": doc.id,
                    "sha256": doc.sha256,
                    "tamano": doc.tamano,
                    "tipo_archivo": doc.tipo_archivo,
                    "paginas": doc.paginas,
                    "trace_id": None,
                },
            )
        for _nombre_duplicado, documento in duplicados_pendientes:
            # El nombre original nunca se persiste en Auditoría (ADR 0005).
            auditoria.registrar(
                legajo_id,
                "duplicado_descartado",
                operador_norm,
                {
                    "documento_id": ids_por_hash[documento.sha256],
                    "sha256": documento.sha256,
                    "tamano": documento.tamano,
                    "tipo_archivo": documento.tipo_archivo,
                    "paginas": documento.paginas,
                    "motivo": MOTIVO_DUPLICADO,
                    "trace_id": None,
                },
            )

    logger.info(
        "legajo_recibido",
        extra={
            "datos": {
                "legajo_id": legajo_id,
                "cantidad_documentos": len(documentos_resp),
                "cantidad_duplicados": len(duplicados_resp),
                "cantidad_ignorados": len(ignorados),
            }
        },
    )
    return LegajoRecepcion(
        id=legajo_id,
        estado=EstadoLegajo.INGRESADO,
        operador=operador_norm,
        fecha_recepcion=momento,
        fecha_referencia=fecha_referencia_efectiva,
        documentos=documentos_resp,
        duplicados=duplicados_resp,
        ignorados=ignorados,
    )
