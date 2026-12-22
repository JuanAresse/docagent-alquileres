"""Servicio ``GeneradorContrato``: DOCX/PDF desde el Snapshot aprobado (ADR 0010).

Interfaz pública:
- ``GeneradorContrato.generar(legajo_id) -> ContratoGenerado``
- ``GeneradorContrato.descargar(legajo_id, version, formato) -> bytes``

Reglas:
- Solo se genera en estado ``aprobado``; en ``contrato_generado`` la llamada es
  idempotente y devuelve el Contrato existente sin regenerar archivos, sin
  llamar al conversor PDF y sin crear Pasos ni eventos.
- Los datos salen exclusivamente de ``obtener_snapshot_aprobado`` (nunca de
  ``campos_extraidos``).
- El render y la conversión ocurren antes de tocar la base; los archivos se
  escriben con temporales en el directorio destino + ``os.replace`` y recién
  entonces se registra, en una sola transacción, el Paso ``generacion``, la
  fila de ``contratos_generados``, el cambio de estado y la Auditoría.
- Si la transacción falla se borran los archivos recién escritos (compensación)
  y se propaga el error. Límite conocido: un crash del proceso entre el
  ``os.replace`` de los archivos y el commit de la base puede dejar archivos
  huérfanos sin fila; P6 endurece esta ventana.
- Los logs solo llevan ids, versión, plantilla y hashes (ADR 0005).
"""

from __future__ import annotations

import logging
import os
import tempfile
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path

from docagent.auditoria import Auditoria
from docagent.canonico import sha256_hex
from docagent.contrato.documentos import ConvertidorPdf
from docagent.contrato.errores import ErrorConversionPdf
from docagent.contrato.modelos import ContratoGenerado
from docagent.contrato.plantilla import (
    VERSION_PLANTILLA,
    construir_contexto,
    renderizar_docx,
)
from docagent.contrato.repositorio import (
    FormatoContrato,
    existe_contrato_en_transaccion,
    guardar_contrato,
    marcar_legajo_contrato_generado,
    obtener_contrato,
    obtener_ultimo_contrato,
    obtener_ultimo_contrato_en_transaccion,
    registrar_fallo_paso_generacion,
    registrar_paso_generacion,
    ruta_archivo_contrato,
)
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.db.dialecto import bloquear_legajo
from docagent.dominio import (
    ErrorConflicto,
    ErrorDominio,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
    EstadoLegajo,
)
from docagent.ingreso import obtener_legajo
from docagent.pipeline.entradas import VERSION_GENERACION, hash_entradas_generacion
from docagent.pipeline.modelos import ErrorPaso
from docagent.reloj import Reloj, asegurar_utc, formatear_utc
from docagent.revision import obtener_snapshot_aprobado
from docagent.revision.repositorio import obtener_estado_legajo

logger = logging.getLogger("docagent.contrato")

VERSION_CONTRATO_INICIAL = 1


def _crear_temporal(destino: Path, datos: bytes) -> Path:
    """Escribe ``datos`` en un temporal del directorio destino y devuelve su ruta."""
    destino.parent.mkdir(parents=True, exist_ok=True)
    descriptor, nombre = tempfile.mkstemp(
        prefix=f".{destino.name}.", suffix=".tmp", dir=destino.parent
    )
    ruta = Path(nombre)
    try:
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(datos)
            archivo.flush()
            os.fsync(archivo.fileno())
    except BaseException:
        with suppress(OSError):
            ruta.unlink()
        raise
    return ruta


def _limpiar_archivos(rutas: Sequence[Path], data_dir: Path) -> None:
    """Borra archivos compensados y directorios vacíos sin salir de ``data_dir``."""
    raiz = Path(data_dir).resolve()
    for ruta in rutas:
        with suppress(OSError):
            ruta.unlink()
    for ruta in rutas:
        actual = ruta.parent
        while actual != raiz and actual.parent != actual:
            with suppress(OSError):
                actual.rmdir()
            actual = actual.parent


class GeneradorContrato:
    """Genera el Contrato generado (DOCX/PDF) y sus descargas desde el Snapshot."""

    def __init__(
        self,
        *,
        db: BaseDatos,
        auditoria: Auditoria,
        reloj: Reloj,
        operador: str,
        data_dir: Path,
        convertidor_pdf: ConvertidorPdf,
    ) -> None:
        operador_limpio = operador.strip() if isinstance(operador, str) else ""
        if not operador_limpio:
            raise ValueError("El operador activo es obligatorio para generar el contrato.")
        self._db = db
        self._auditoria = auditoria
        self._reloj = reloj
        self._operador = operador_limpio
        self._data_dir = Path(data_dir)
        self._convertidor = convertidor_pdf

    # ------------------------------------------------------------------ API

    def generar(
        self,
        legajo_id: str,
        *,
        al_confirmar: Callable[[Conexion, ContratoGenerado], None] | None = None,
    ) -> ContratoGenerado:
        """Genera el contrato en ``aprobado`` o devuelve el existente si ya se generó.

        ``al_confirmar`` (opcional) se invoca dentro de la transacción que
        registra el Contrato, para que el worker durable avance su tarea con
        fencing de forma atómica. En el camino idempotente puro (estado ya
        ``contrato_generado``) no se abre transacción y no se invoca.
        """
        legajo = obtener_legajo(self._db, legajo_id)
        if legajo.estado is EstadoLegajo.CONTRATO_GENERADO:
            existente = obtener_ultimo_contrato(self._db, legajo_id)
            if existente is None:
                raise ErrorConflicto(
                    "El legajo está en contrato_generado pero no tiene Contrato generado "
                    "registrado.",
                    codigo="contrato_no_encontrado",
                )
            self._log_idempotente(legajo_id, existente)
            return existente
        if legajo.estado is not EstadoLegajo.APROBADO:
            raise ErrorConflicto(
                f"El legajo no puede generar contrato en estado '{legajo.estado.value}'.",
                codigo="transicion_invalida",
            )

        snapshot = obtener_snapshot_aprobado(self._db, legajo_id)
        if snapshot is None:
            raise ErrorConflicto(
                "El legajo no tiene Snapshot aprobado: no se puede generar el contrato.",
                codigo="snapshot_no_encontrado",
            )

        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        fecha_emision = momento.date()
        contexto = construir_contexto(snapshot.contenido, fecha_emision)
        docx_bytes = renderizar_docx(contexto)
        pdf_crudo = self._convertidor.convertir(docx_bytes)
        if not isinstance(pdf_crudo, (bytes, bytearray)) or not bytes(pdf_crudo).startswith(
            b"%PDF-"
        ):
            raise ErrorConversionPdf(
                "El conversor PDF no devolvió un PDF válido.",
                codigo="pdf_conversion_fallida",
            )
        pdf_bytes = bytes(pdf_crudo)
        docx_sha256 = sha256_hex(docx_bytes)
        pdf_sha256 = sha256_hex(pdf_bytes)

        version = VERSION_CONTRATO_INICIAL
        plantilla = VERSION_PLANTILLA
        hash_entradas = hash_entradas_generacion(
            snapshot_hash=snapshot.hash_contenido,
            plantilla=plantilla,
            fecha_emision=fecha_emision,
        )
        ruta_docx = ruta_archivo_contrato(self._data_dir, legajo_id, version, "docx")
        ruta_pdf = ruta_archivo_contrato(self._data_dir, legajo_id, version, "pdf")

        temporales: list[Path] = []
        try:
            temporales.append(_crear_temporal(ruta_docx, docx_bytes))
            temporales.append(_crear_temporal(ruta_pdf, pdf_bytes))
        except BaseException:
            _limpiar_archivos(temporales, self._data_dir)
            raise
        tmp_docx, tmp_pdf = temporales

        escritos: list[Path] = []
        creado = False
        contrato: ContratoGenerado
        try:
            with self._db.transaccion() as con:
                bloquear_legajo(con, legajo_id)
                estado_actual = obtener_estado_legajo(con, legajo_id)
                if estado_actual is None:
                    raise ErrorNoEncontrado(
                        "El legajo no existe.", codigo="legajo_no_encontrado"
                    )
                if estado_actual is EstadoLegajo.CONTRATO_GENERADO:
                    # Otra generación ganó la carrera: no se sobrescriben sus archivos.
                    existente = obtener_ultimo_contrato_en_transaccion(con, legajo_id)
                    if existente is None:
                        raise ErrorConflicto(
                            "El legajo está en contrato_generado pero no tiene Contrato "
                            "generado registrado.",
                            codigo="contrato_no_encontrado",
                        )
                    contrato = existente
                    if al_confirmar is not None:
                        al_confirmar(con, contrato)
                elif estado_actual is not EstadoLegajo.APROBADO:
                    raise ErrorConflicto(
                        "El legajo no puede generar contrato en estado "
                        f"'{estado_actual.value}'.",
                        codigo="transicion_invalida",
                    )
                else:
                    if existe_contrato_en_transaccion(
                        con, legajo_id=legajo_id, version=version
                    ):
                        raise ErrorConflicto(
                            "El legajo ya tiene un Contrato generado en esa versión.",
                            codigo="contrato_ya_existente",
                        )
                    os.replace(tmp_docx, ruta_docx)
                    escritos.append(ruta_docx)
                    os.replace(tmp_pdf, ruta_pdf)
                    escritos.append(ruta_pdf)

                    resultado_paso: dict[str, object] = {
                        "version": version,
                        "plantilla": plantilla,
                        "snapshot_version": snapshot.version,
                        "snapshot_hash": snapshot.hash_contenido,
                        "docx_sha256": docx_sha256,
                        "pdf_sha256": pdf_sha256,
                        "generado_en": momento_txt,
                    }
                    registrar_paso_generacion(
                        con,
                        legajo_id=legajo_id,
                        version_paso=VERSION_GENERACION,
                        hash_entradas=hash_entradas,
                        resultado=resultado_paso,
                        momento_txt=momento_txt,
                    )
                    contrato = guardar_contrato(
                        con,
                        legajo_id=legajo_id,
                        version=version,
                        plantilla=plantilla,
                        snapshot_version=snapshot.version,
                        snapshot_hash=snapshot.hash_contenido,
                        docx_sha256=docx_sha256,
                        pdf_sha256=pdf_sha256,
                        generado_por=self._operador,
                        momento_txt=momento_txt,
                    )
                    marcar_legajo_contrato_generado(
                        con, legajo_id=legajo_id, momento_txt=momento_txt
                    )
                    self._auditoria.registrar(
                        legajo_id,
                        "contrato_generado",
                        self._operador,
                        {
                            "version": version,
                            "plantilla": plantilla,
                            "snapshot_hash": snapshot.hash_contenido,
                            "docx_sha256": docx_sha256,
                            "pdf_sha256": pdf_sha256,
                            "trace_id": None,
                        },
                    )
                    if al_confirmar is not None:
                        al_confirmar(con, contrato)
                    creado = True
        except BaseException:
            _limpiar_archivos(escritos, self._data_dir)
            raise
        finally:
            for temporal in (tmp_docx, tmp_pdf):
                with suppress(OSError):
                    temporal.unlink()

        if creado:
            logger.info(
                "contrato_generado",
                extra={
                    "datos": {
                        "legajo_id": legajo_id,
                        "version": contrato.version,
                        "plantilla": contrato.plantilla,
                        "snapshot_hash": contrato.snapshot_hash,
                        "docx_sha256": contrato.docx_sha256,
                        "pdf_sha256": contrato.pdf_sha256,
                        "estado_legajo": EstadoLegajo.CONTRATO_GENERADO.value,
                    }
                },
            )
        else:
            self._log_idempotente(legajo_id, contrato)
        return contrato

    def registrar_fallo_generacion(
        self,
        legajo_id: str,
        error: ErrorPaso,
        *,
        al_confirmar: Callable[[Conexion], None] | None = None,
    ) -> None:
        """Registra el Paso ``generacion`` fallido y audita ``paso_fallido``.

        Lo usa el worker durable dentro de la transacción con fencing: el
        Legajo conserva su estado (``aprobado``) y no se crea ningún Contrato.
        ``al_confirmar`` se invoca dentro de la misma transacción para marcar la
        tarea durable como fallida.
        """
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        snapshot = obtener_snapshot_aprobado(self._db, legajo_id)
        hash_entradas = hash_entradas_generacion(
            snapshot_hash="" if snapshot is None else snapshot.hash_contenido,
            plantilla=VERSION_PLANTILLA,
            fecha_emision=momento.date(),
        )
        error_json = error.model_dump(mode="json")
        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            intento = registrar_fallo_paso_generacion(
                con,
                legajo_id=legajo_id,
                version_paso=VERSION_GENERACION,
                hash_entradas=hash_entradas,
                error_json=error_json,
                momento_txt=momento_txt,
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_fallido",
                "sistema",
                {
                    "paso": "generacion",
                    "version_paso": VERSION_GENERACION,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "error": error_json,
                    "trace_id": None,
                },
            )
            if al_confirmar is not None:
                al_confirmar(con)
        logger.warning(
            "paso_fallido",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": "generacion",
                    "intento": intento,
                    "codigo_error": error.codigo,
                }
            },
        )

    def descargar(self, legajo_id: str, version: int, formato: FormatoContrato) -> bytes:
        """Devuelve los bytes del DOCX o PDF registrado, verificando su SHA-256."""
        if formato not in ("docx", "pdf"):
            raise ErrorValidacionDominio(
                "El formato del contrato debe ser 'docx' o 'pdf'.",
                codigo="formato_invalido",
            )
        obtener_legajo(self._db, legajo_id)
        contrato = obtener_contrato(self._db, legajo_id, version)
        if contrato is None:
            raise ErrorNoEncontrado(
                "El contrato solicitado no existe para el legajo.",
                codigo="contrato_no_encontrado",
            )
        ruta = ruta_archivo_contrato(self._data_dir, legajo_id, version, formato)
        try:
            datos = ruta.read_bytes()
        except FileNotFoundError as exc:
            raise ErrorNoEncontrado(
                "El archivo del contrato no existe en el almacén.",
                codigo="archivo_contrato_no_encontrado",
            ) from exc
        esperado = contrato.docx_sha256 if formato == "docx" else contrato.pdf_sha256
        if sha256_hex(datos) != esperado:
            logger.error(
                "archivo_contrato_corrupto",
                extra={
                    "datos": {
                        "legajo_id": legajo_id,
                        "version": version,
                        "formato": formato,
                    }
                },
            )
            raise ErrorDominio(
                "El archivo del contrato no coincide con su hash registrado.",
                codigo="archivo_contrato_corrupto",
                estado_http=500,
            )
        return datos

    # ------------------------------------------------------------- internos

    @staticmethod
    def _log_idempotente(legajo_id: str, contrato: ContratoGenerado) -> None:
        logger.info(
            "contrato_ya_generado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "version": contrato.version,
                    "plantilla": contrato.plantilla,
                    "snapshot_hash": contrato.snapshot_hash,
                    "docx_sha256": contrato.docx_sha256,
                    "pdf_sha256": contrato.pdf_sha256,
                }
            },
        )


__all__ = ["VERSION_CONTRATO_INICIAL", "GeneradorContrato"]
