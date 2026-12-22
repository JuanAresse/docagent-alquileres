"""Servicio ``GeneradorContrato``: DOCX/PDF desde el Snapshot aprobado (ADR 0010).

Interfaz pública:
- ``GeneradorContrato.generar(legajo_id) -> ContratoGenerado``
- ``GeneradorContrato.preparar_generacion(...) -> int | None`` (worker durable)
- ``GeneradorContrato.registrar_fallo_generacion(...) -> bool`` (worker durable)
- ``GeneradorContrato.descargar(legajo_id, version, formato) -> bytes``

Reglas:
- Solo se genera en estado ``aprobado``; en ``contrato_generado`` la llamada es
  idempotente y devuelve el Contrato existente sin regenerar archivos, sin
  llamar al conversor PDF y sin crear Pasos ni eventos.
- Los datos salen exclusivamente de ``obtener_snapshot_aprobado`` (nunca de
  ``campos_extraidos``).
- En modo en proceso/P3 el render y la conversión ocurren antes de tocar la
  base. En el worker durable, ``preparar_generacion`` registra primero el Paso
  ``generacion`` ``en_curso`` (versión, hash de entradas, intento e intento de
  tarea asociados) en una transacción fenced con lock del Legajo; después
  renderiza/convierte y ``generar`` confirma el mismo Paso sin incrementar de
  nuevo el intento.
- Los archivos se escriben con temporales en el directorio destino +
  ``os.replace`` y recién entonces se registra, en una sola transacción, el
  Paso ``generacion``, la fila de ``contratos_generados``, el cambio de estado
  y la Auditoría.
- Si la transacción/commit falla se limpian los archivos publicados y
  temporales en una transacción fenced posterior que verifica que no exista un
  Contrato confirmado; si el fencing rechaza no se borra nada. ``registrar_fallo_generacion``
  es no-op de dominio si el Contrato ya está confirmado. Límites documentados
  en ``generar``.
- Los logs solo llevan ids, versión, plantilla y hashes (ADR 0005).
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import date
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
    iniciar_paso_generacion,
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
    NombrePaso,
)
from docagent.errores_persistidos import ErrorTareaDurable
from docagent.ingreso import obtener_legajo
from docagent.pipeline.entradas import VERSION_GENERACION, hash_entradas_generacion
from docagent.pipeline.modelos import ErrorPaso
from docagent.reloj import Reloj, asegurar_utc, formatear_utc
from docagent.revision import obtener_snapshot_aprobado
from docagent.revision.repositorio import obtener_estado_legajo

logger = logging.getLogger("docagent.contrato")

VERSION_CONTRATO_INICIAL = 1

_XMP_FECHA_RE = re.compile(
    rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})"
)
_PDF_FECHA_RE = re.compile(
    rb"(/(?:CreationDate|ModDate)\s*\()(D:\d{14}[^)>\r\n]*)"
)
_ID_PDF_RE = re.compile(
    rb"(/ID\s*\[\s*)<([0-9A-Fa-f]+)>(?:(\s*)<([0-9A-Fa-f]+)>)?(\s*\])"
)
_DOC_CHECKSUM_RE = re.compile(rb"(/DocChecksum\s*/)([0-9A-Fa-f]+)")


def _normalizar_sufijo_iso(sufijo: bytes) -> bytes:
    if sufijo.startswith(b"Z"):
        return b"Z" + b"0" * (len(sufijo) - 1)
    if sufijo.startswith((b"+", b"-")):
        canon = b"+00:00"
        return canon[: len(sufijo)].ljust(len(sufijo), b"0")
    if sufijo.startswith(b"."):
        indice = 1
        while indice < len(sufijo) and sufijo[indice : indice + 1].isdigit():
            indice += 1
        fraccion = b"." + b"0" * (indice - 1)
        return fraccion + _normalizar_sufijo_iso(sufijo[indice:])
    return sufijo


def _fijar_fecha_iso(match: re.Match[bytes]) -> bytes:
    original = match.group(0)
    resultado = b"2000-01-01T00:00:00" + _normalizar_sufijo_iso(original[19:])
    if len(resultado) != len(original):
        resultado = (resultado + b"0" * len(original))[: len(original)]
    return resultado


def _fijar_fecha_pdf(match: re.Match[bytes]) -> bytes:
    original = match.group(2)
    sufijo = original[16:]
    if sufijo.startswith((b"Z", b"z")):
        fijo = b"Z" + b"'" * max(0, len(sufijo) - 1)
    elif sufijo.startswith((b"+", b"-")):
        canon = b"+00'00'"
        fijo = canon[: len(sufijo)].ljust(len(sufijo), b"'")
    else:
        fijo = b"'" * len(sufijo)
    resultado = b"D:20000101000000" + fijo
    if len(resultado) != len(original):
        resultado = (resultado + b"'" * len(original))[: len(original)]
    return match.group(1) + resultado


def _enmascarar_metadatos_variables(pdf: bytes) -> bytes:
    def _mascara_id(match: re.Match[bytes]) -> bytes:
        resultado = match.group(1) + b"<" + b"0" * len(match.group(2)) + b">"
        if match.group(4) is not None:
            resultado += (
                match.group(3) + b"<" + b"0" * len(match.group(4)) + b">"
            )
        return resultado + match.group(5)

    enmascarado = _ID_PDF_RE.sub(_mascara_id, pdf)
    return _DOC_CHECKSUM_RE.sub(
        lambda match: match.group(1) + b"0" * len(match.group(2)), enmascarado
    )


def _hex_de_longitud(digest: bytes, longitud: int) -> bytes:
    if longitud <= 0:
        return b""
    return (digest * (longitud // len(digest) + 1))[:longitud]


def _normalizar_pdf(pdf: bytes) -> bytes:
    """Normaliza metadatos PDF variables para hashes reproducibles.

    Reemplazos de igual longitud para no alterar offsets/xref: fija fechas
    ISO-8601 de XMP y fechas ``D:...`` de diccionarios PDF a 2000-01-01 UTC,
    fija ``/ID`` con SHA-256 del contenido enmascarado (sin ID ni DocChecksum)
    y fija ``/DocChecksum`` con el mismo digest. Verificado contra el diff de
    dos conversiones reales de LibreOffice 26.8.3.1 (fechas XMP, CreationDate,
    /ID y /DocChecksum). Límite: si un conversor futuro agrega otros campos
    variables (p. ej. otra versión de productor o formatos de fecha no
    reconocidos), el hash podría variar; no reescribe streams ni recompresa.
    """
    if not isinstance(pdf, (bytes, bytearray)) or not bytes(pdf).startswith(b"%PDF-"):
        return bytes(pdf)
    normalizado = _XMP_FECHA_RE.sub(_fijar_fecha_iso, bytes(pdf))
    normalizado = _PDF_FECHA_RE.sub(_fijar_fecha_pdf, normalizado)
    digest = sha256_hex(_enmascarar_metadatos_variables(normalizado)).upper().encode(
        "ascii"
    )

    def _reemplazar_id(match: re.Match[bytes]) -> bytes:
        primero = _hex_de_longitud(digest, len(match.group(2)))
        resultado = match.group(1) + b"<" + primero + b">"
        if match.group(4) is not None:
            segundo = _hex_de_longitud(digest, len(match.group(4)))
            resultado += match.group(3) + b"<" + segundo + b">"
        return resultado + match.group(5)

    normalizado = _ID_PDF_RE.sub(_reemplazar_id, normalizado)
    return _DOC_CHECKSUM_RE.sub(
        lambda match: match.group(1)
        + _hex_de_longitud(digest, len(match.group(2))),
        normalizado,
    )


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


def _hay_contrato_confirmado(
    con: Conexion, *, legajo_id: str, version: int
) -> bool:
    """True si el Legajo tiene estado ``contrato_generado`` o fila de Contrato."""
    if obtener_estado_legajo(con, legajo_id) is EstadoLegajo.CONTRATO_GENERADO:
        return True
    return existe_contrato_en_transaccion(con, legajo_id=legajo_id, version=version)


def _limpiar_publicados_sin_confirmar(
    *, data_dir: Path, rutas_destino: Sequence[Path]
) -> int:
    """Borra ``contrato.docx``/``contrato.pdf`` no confirmados dentro de ``data_dir``."""
    raiz = Path(data_dir).resolve()
    existentes: list[Path] = []
    for ruta in rutas_destino:
        if ruta.name not in {"contrato.docx", "contrato.pdf"}:
            continue
        try:
            if not ruta.resolve().is_relative_to(raiz):
                continue
        except OSError:
            continue
        if ruta.is_file() or ruta.is_symlink():
            existentes.append(ruta)
    if not existentes:
        return 0
    _limpiar_archivos(existentes, data_dir)
    return len(existentes)


def _limpiar_temporales_previos(
    data_dir: Path,
    *,
    rutas_destino: Sequence[Path],
    conservar: frozenset[str],
) -> int:
    """Borra ``.tmp`` huérfanos de intentos anteriores en el directorio del Legajo.

    Solo actúa sobre hijos directos del directorio de la versión, dentro de
    ``data_dir``, con el patrón exacto que crea ``_crear_temporal`` para esas
    rutas destino (``.<archivo>.<sufijo>.tmp``). Nunca borra los archivos
    publicados (``contrato.docx``/``contrato.pdf``) ni sale de ``data_dir``.
    Devuelve la cantidad de temporales eliminados.
    """
    raiz = Path(data_dir).resolve()
    directorios = {ruta.parent.resolve() for ruta in rutas_destino}
    if len(directorios) != 1:
        return 0
    directorio = next(iter(directorios))
    if not directorio.is_relative_to(raiz):
        return 0
    prefijos = tuple(f".{ruta.name}." for ruta in rutas_destino)
    try:
        entradas = list(directorio.iterdir())
    except OSError:
        return 0
    limpiados = 0
    for entrada in entradas:
        nombre = entrada.name
        if nombre in conservar or not nombre.endswith(".tmp"):
            continue
        if not nombre.startswith(prefijos):
            continue
        try:
            if entrada.is_dir() and not entrada.is_symlink():
                continue
            entrada.unlink()
            limpiados += 1
        except OSError:
            continue
    return limpiados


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

    def preparar_generacion(
        self,
        legajo_id: str,
        *,
        fecha_emision: date | None = None,
        al_iniciar: Callable[[Conexion], None] | None = None,
    ) -> int | None:
        """Registra el Paso ``generacion`` ``en_curso`` antes de renderizar.

        Corre en una transacción fenced (``con_guardia`` del worker) con lock
        del Legajo: incrementa el intento del Paso (1 si no existía fila), fija
        versión/hash de entradas calculados desde el Snapshot aprobado y la
        ``fecha_emision`` estable de la tarea, audita ``paso_iniciado`` y llama
        ``al_iniciar`` en la misma transacción para asociar el intento activo.
        Si ya hay Contrato confirmado (estado ``contrato_generado`` o fila en
        ``contratos_generados``), no escribe nada y devuelve ``None``.
        """
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        fecha_emision_efectiva = fecha_emision if fecha_emision is not None else momento.date()
        snapshot = obtener_snapshot_aprobado(self._db, legajo_id)
        hash_entradas = hash_entradas_generacion(
            snapshot_hash="" if snapshot is None else snapshot.hash_contenido,
            plantilla=VERSION_PLANTILLA,
            fecha_emision=fecha_emision_efectiva,
        )
        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            if _hay_contrato_confirmado(
                con, legajo_id=legajo_id, version=VERSION_CONTRATO_INICIAL
            ):
                return None
            intento = iniciar_paso_generacion(
                con,
                legajo_id=legajo_id,
                version_paso=VERSION_GENERACION,
                hash_entradas=hash_entradas,
                momento_txt=momento_txt,
            )
            self._auditoria.registrar(
                legajo_id,
                "paso_iniciado",
                "sistema",
                {
                    "paso": NombrePaso.GENERACION.value,
                    "version_paso": VERSION_GENERACION,
                    "hash_entradas": hash_entradas,
                    "intento": intento,
                    "trace_id": None,
                },
            )
            if al_iniciar is not None:
                al_iniciar(con)
        return intento

    def generar(
        self,
        legajo_id: str,
        *,
        fecha_emision: date | None = None,
        al_confirmar: Callable[[Conexion, ContratoGenerado], None] | None = None,
    ) -> ContratoGenerado:
        """Genera el contrato en ``aprobado`` o devuelve el existente si ya se generó.

        ``fecha_emision`` permite al worker durable reutilizar la fecha estable
        persistida en la tarea; si se omite (modo en proceso/P3) se usa la fecha
        UTC del reloj inyectado. ``al_confirmar`` (opcional) se invoca dentro de
        la transacción que registra el Contrato, para que el worker durable
        avance su tarea con fencing de forma atómica. En el camino idempotente
        puro (estado ya ``contrato_generado``) no se abre transacción y no se
        invoca.

        Limpieza y límites: dentro de la transacción fenced/lock del Legajo se
        borran los ``.tmp`` huérfanos de intentos previos antes de publicar.
        Si la transacción o el commit fallan, los archivos publicados se limpian
        en una nueva transacción con el mismo fencing/lock que verifica que no
        exista un Contrato confirmado (estado ``contrato_generado`` o fila en
        ``contratos_generados``) antes de borrar; si el fencing rechaza (p.ej.
        arriendo vencido) no se borra nada y el reemplazo se encarga. Los
        errores de esa limpieza se registran y suprimen para no enmascarar el
        error original. El temporal propio se limpia en todos los caminos de
        salida del proceso vivo. Límites: si la transacción de limpieza no
        puede ejecutarse (p. ej. base caída) los archivos pueden quedar hasta
        el siguiente intento/fallo; y si un worker zombie crea un temporal
        nuevo antes de que su guardia falle y muere antes de su ``finally``
        con el Contrato ya publicado por el ganador, podría quedar un ``.tmp``
        suelto (nunca se borran ni pisan los archivos publicados del ganador).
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

        momento_inicio = asegurar_utc(self._reloj())
        fecha_emision_efectiva = (
            fecha_emision if fecha_emision is not None else momento_inicio.date()
        )
        contexto = construir_contexto(snapshot.contenido, fecha_emision_efectiva)
        docx_bytes = renderizar_docx(contexto)
        pdf_crudo = self._convertidor.convertir(docx_bytes)
        if not isinstance(pdf_crudo, (bytes, bytearray)) or not bytes(pdf_crudo).startswith(
            b"%PDF-"
        ):
            raise ErrorConversionPdf(
                "El conversor PDF no devolvió un PDF válido.",
                codigo="pdf_conversion_fallida",
            )
        pdf_bytes = _normalizar_pdf(bytes(pdf_crudo))
        docx_sha256 = sha256_hex(docx_bytes)
        pdf_sha256 = sha256_hex(pdf_bytes)

        version = VERSION_CONTRATO_INICIAL
        plantilla = VERSION_PLANTILLA
        hash_entradas = hash_entradas_generacion(
            snapshot_hash=snapshot.hash_contenido,
            plantilla=plantilla,
            fecha_emision=fecha_emision_efectiva,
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
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)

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
                    limpiados = _limpiar_temporales_previos(
                        self._data_dir,
                        rutas_destino=(ruta_docx, ruta_pdf),
                        conservar=frozenset({tmp_docx.name, tmp_pdf.name}),
                    )
                    if limpiados:
                        logger.info(
                            "temporales_generacion_limpiados",
                            extra={
                                "datos": {
                                    "legajo_id": legajo_id,
                                    "cantidad": limpiados,
                                }
                            },
                        )
                    os.replace(tmp_docx, ruta_docx)
                    os.replace(tmp_pdf, ruta_pdf)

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
            try:
                limpiados_publicados = self._limpiar_publicados_si_no_confirmados(
                    legajo_id, version, (ruta_docx, ruta_pdf)
                )
            except Exception:
                logger.warning(
                    "limpieza_publicados_omitida",
                    extra={"datos": {"legajo_id": legajo_id, "version": version}},
                )
                limpiados_publicados = 0
            if limpiados_publicados:
                logger.info(
                    "archivos_generacion_limpiados",
                    extra={
                        "datos": {
                            "legajo_id": legajo_id,
                            "cantidad": limpiados_publicados,
                        }
                    },
                )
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

    def _limpiar_publicados_si_no_confirmados(
        self, legajo_id: str, version: int, rutas_destino: Sequence[Path]
    ) -> int:
        """Limpia publicados de un intento fallido en tx fenced con lock del Legajo.

        Si el fencing rechaza (arriendo vencido) o ya existe un Contrato
        confirmado para el Legajo/versión, no borra nada. Suprime y registra
        errores de limpieza para no enmascarar el error original del intento.
        """
        try:
            with self._db.transaccion() as con:
                bloquear_legajo(con, legajo_id)
                if _hay_contrato_confirmado(con, legajo_id=legajo_id, version=version):
                    return 0
                return _limpiar_publicados_sin_confirmar(
                    data_dir=self._data_dir, rutas_destino=rutas_destino
                )
        except Exception:
            logger.warning(
                "limpieza_publicados_omitida",
                extra={"datos": {"legajo_id": legajo_id, "version": version}},
            )
            return 0

    def registrar_fallo_generacion(
        self,
        legajo_id: str,
        error: ErrorPaso,
        *,
        fecha_emision: date | None = None,
        al_confirmar: Callable[[Conexion], None] | None = None,
    ) -> bool:
        """Registra el Paso ``generacion`` fallido y audita ``paso_fallido``.

        Lo usa el worker durable dentro de la transacción con fencing: el
        Legajo conserva su estado (``aprobado``) y no se crea ningún Contrato.
        ``fecha_emision`` (si se da) mantiene el hash de entradas de la tarea
        estable entre intentos. Dentro de la misma transacción fenced se limpian
        los temporales huérfanos y los archivos publicados no confirmados del
        Legajo/versión, salvo que exista un Contrato confirmado que los
        referencie (estado ``contrato_generado`` o fila en
        ``contratos_generados``). Si hay Contrato confirmado es no-op de
        dominio: no toca Paso/Auditoría/archivos ni invoca ``al_confirmar`` y
        devuelve ``False``. ``al_confirmar`` (cuando corresponde registrar el
        fallo) se invoca dentro de la misma transacción para marcar la tarea
        durable como fallida; devuelve ``True``.
        """
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        fecha_emision_efectiva = fecha_emision if fecha_emision is not None else momento.date()
        snapshot = obtener_snapshot_aprobado(self._db, legajo_id)
        hash_entradas = hash_entradas_generacion(
            snapshot_hash="" if snapshot is None else snapshot.hash_contenido,
            plantilla=VERSION_PLANTILLA,
            fecha_emision=fecha_emision_efectiva,
        )
        error_persistido = ErrorTareaDurable.desde_error_paso(error)
        error_dict = error_persistido.a_dict()
        ruta_docx = ruta_archivo_contrato(
            self._data_dir, legajo_id, VERSION_CONTRATO_INICIAL, "docx"
        )
        ruta_pdf = ruta_archivo_contrato(
            self._data_dir, legajo_id, VERSION_CONTRATO_INICIAL, "pdf"
        )
        limpiados_temporales = 0
        limpiados_publicados = 0
        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            if _hay_contrato_confirmado(
                con, legajo_id=legajo_id, version=VERSION_CONTRATO_INICIAL
            ):
                logger.info(
                    "paso_fallido_omitido_contrato_confirmado",
                    extra={
                        "datos": {
                            "legajo_id": legajo_id,
                            "paso": NombrePaso.GENERACION.value,
                        }
                    },
                )
                return False
            limpiados_temporales = _limpiar_temporales_previos(
                self._data_dir,
                rutas_destino=(ruta_docx, ruta_pdf),
                conservar=frozenset(),
            )
            limpiados_publicados = _limpiar_publicados_sin_confirmar(
                data_dir=self._data_dir,
                rutas_destino=(ruta_docx, ruta_pdf),
            )
            intento = registrar_fallo_paso_generacion(
                con,
                legajo_id=legajo_id,
                version_paso=VERSION_GENERACION,
                hash_entradas=hash_entradas,
                error=error_persistido,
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
                    "error": error_dict,
                    "trace_id": None,
                },
            )
            if al_confirmar is not None:
                al_confirmar(con)
        if limpiados_temporales:
            logger.info(
                "temporales_generacion_limpiados",
                extra={
                    "datos": {
                        "legajo_id": legajo_id,
                        "cantidad": limpiados_temporales,
                    }
                },
            )
        if limpiados_publicados:
            logger.info(
                "archivos_generacion_limpiados",
                extra={
                    "datos": {
                        "legajo_id": legajo_id,
                        "cantidad": limpiados_publicados,
                    }
                },
            )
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
        return True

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
