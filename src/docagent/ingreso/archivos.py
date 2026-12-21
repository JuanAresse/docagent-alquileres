"""Validación de archivos de la Recepción: extensión, magic bytes, tamaño y PDF."""

from __future__ import annotations

import io
import logging
import re
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import PurePosixPath

from pypdf import PdfReader

from docagent.canonico import sha256_hex
from docagent.dominio import ErrorValidacionDominio, TipoArchivo
from docagent.ingreso import motivos
from docagent.ingreso.modelos import ArchivoIgnorado

BYTES_POR_MB = 1024 * 1024
MAX_ENTRADAS_ZIP = 100
FACTOR_TOTAL_ZIP = 10
MARGEN_ZIP_BYTES = 1024 * 1024

_FIRMAS_ZIP = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_PATRON_FECHA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PATRON_UNIDAD_WINDOWS = re.compile(r"^[A-Za-z]:")
_EXTENSIONES: dict[str, TipoArchivo] = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpg",
    ".jpeg": "jpg",
}
_FIRMA_PDF = b"%PDF-"
_FIRMA_PNG = b"\x89PNG\r\n\x1a\n"
_FIRMA_JPG = b"\xff\xd8\xff"


@dataclass(frozen=True)
class DocumentoValidado:
    """Archivo admitido y validado, listo para deduplicar y persistir."""

    nombre_original: str
    contenido: bytes
    sha256: str
    tamano: int
    tipo_archivo: TipoArchivo
    paginas: int


class ArchivoInvalido(Exception):
    """Error interno de validación de un archivo; lleva un motivo estable."""

    def __init__(self, motivo: str) -> None:
        self.motivo = motivo
        super().__init__(motivo)


class ZipIlegible(Exception):
    """El contenedor ZIP no se pudo abrir como archivo ZIP."""


@dataclass(frozen=True)
class ResultadoZip:
    """Resultado de expandir un ZIP: archivos admitidos e ignorados con motivo."""

    documentos: list[DocumentoValidado]
    ignorados: list[ArchivoIgnorado]


def max_bytes_desde_mb(max_tamano_archivo_mb: int) -> int:
    return int(max_tamano_archivo_mb) * BYTES_POR_MB


def limite_total_zip_bytes(max_bytes: int) -> int:
    """Tope de bytes descomprimidos leídos de un ZIP (anti zip-bomb)."""
    return max_bytes * FACTOR_TOTAL_ZIP


def limite_contenedor_zip_bytes(max_bytes: int) -> int:
    """Tope del tamaño del propio archivo ZIP recibido."""
    return limite_total_zip_bytes(max_bytes) + MARGEN_ZIP_BYTES


def es_zip(datos: bytes) -> bool:
    """Detecta un contenedor ZIP por sus magic bytes (no por la extensión)."""
    return datos.startswith(_FIRMAS_ZIP)


def tipo_por_extension(nombre: str) -> TipoArchivo | None:
    sufijo = PurePosixPath(nombre.replace("\\", "/")).suffix.lower()
    return _EXTENSIONES.get(sufijo)


def extension_de(nombre: str) -> str:
    return PurePosixPath(nombre.replace("\\", "/")).suffix.lower()


def tipo_por_magic(datos: bytes) -> TipoArchivo | None:
    if datos.startswith(_FIRMA_PDF):
        return "pdf"
    if datos.startswith(_FIRMA_PNG):
        return "png"
    if datos.startswith(_FIRMA_JPG):
        return "jpg"
    return None


@contextmanager
def _sin_logs_de_pypdf() -> Iterator[None]:
    """Los warnings de pypdf sobre PDFs corruptos no van a logs (pueden citar bytes)."""
    logger_pypdf = logging.getLogger("pypdf")
    nivel_anterior = logger_pypdf.level
    logger_pypdf.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger_pypdf.setLevel(nivel_anterior)


def contar_paginas_pdf(datos: bytes) -> int:
    """Cuenta páginas de un PDF con pypdf; lanza ValueError si es ilegible."""
    with _sin_logs_de_pypdf():
        try:
            lector = PdfReader(io.BytesIO(datos), strict=False)
            if lector.is_encrypted:
                raise ValueError("PDF cifrado")
            paginas = len(lector.pages)
        except Exception as exc:  # pypdf lanza varios tipos ante PDF corruptos
            raise ValueError("PDF ilegible") from exc
    if paginas < 1:
        raise ValueError("PDF sin páginas")
    return paginas


def validar_archivo(nombre: str, datos: bytes, max_bytes: int) -> DocumentoValidado:
    """Valida un archivo suelto o una entrada de ZIP ya acotada en tamaño.

    Orden: vacío, tamaño, extensión admitida, magic bytes coincidentes con la
    extensión y, para PDF, lectura real con pypdf (páginas >= 1).
    """
    if len(datos) == 0:
        raise ArchivoInvalido(motivos.VACIO)
    if len(datos) > max_bytes:
        raise ArchivoInvalido(motivos.TAMANO_EXCEDIDO)
    tipo_ext = tipo_por_extension(nombre)
    if tipo_ext is None:
        raise ArchivoInvalido(motivos.FORMATO_NO_ADMITIDO)
    tipo_real = tipo_por_magic(datos)
    if tipo_real is None or tipo_real != tipo_ext:
        raise ArchivoInvalido(motivos.CONTENIDO_INVALIDO)
    paginas = 1
    if tipo_real == "pdf":
        try:
            paginas = contar_paginas_pdf(datos)
        except ValueError as exc:
            raise ArchivoInvalido(motivos.CONTENIDO_INVALIDO) from exc
    return DocumentoValidado(
        nombre_original=nombre,
        contenido=datos,
        sha256=sha256_hex(datos),
        tamano=len(datos),
        tipo_archivo=tipo_real,
        paginas=paginas,
    )


def nombre_zip_seguro(nombre: str) -> bool:
    """Rechaza rutas absolutas, unidades Windows, ``..`` y bytes nulos (zip-slip)."""
    if not nombre or "\x00" in nombre:
        return False
    normalizado = nombre.replace("\\", "/")
    if normalizado.startswith("/") or _PATRON_UNIDAD_WINDOWS.match(normalizado):
        return False
    return all(parte != ".." for parte in normalizado.split("/"))


def expandir_zip(datos: bytes, *, max_bytes: int) -> ResultadoZip:
    """Expande un ZIP en memoria con límites sanos y sin extraer a disco.

    - Máximo ``MAX_ENTRADAS_ZIP`` entradas de archivo; las excedentes se ignoran.
    - Rutas inseguras (absolutas, ``..``, unidad Windows) se ignoran con
      ``ruta_insegura`` antes de leer su contenido.
    - Cada entrada se lee como máximo ``max_bytes + 1`` bytes y el total leído
      se acota a ``max_bytes * FACTOR_TOTAL_ZIP`` (anti zip-bomb), sin confiar
      ciegamente en el tamaño declarado en el encabezado.
    - Entradas no admitidas, vacías, corruptas o con contenido inválido se
      agregan a ``ignorados`` con su motivo estable.
    """
    try:
        archivo_zip = zipfile.ZipFile(io.BytesIO(datos))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError) as exc:
        raise ZipIlegible("ZIP ilegible") from exc

    documentos: list[DocumentoValidado] = []
    ignorados: list[ArchivoIgnorado] = []
    tope_total = limite_total_zip_bytes(max_bytes)
    total_leido = 0
    entradas_vistas = 0
    try:
        for info in archivo_zip.infolist():
            # ``orig_filename`` conserva el nombre tal como quedó en el ZIP;
            # normalizamos la barra para informar igual en Windows y Linux.
            nombre = info.orig_filename.replace("\\", "/")
            if info.is_dir() or nombre.endswith(("/", "\\")):
                continue
            if not nombre_zip_seguro(nombre):
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivos.RUTA_INSEGURA))
                continue
            entradas_vistas += 1
            if entradas_vistas > MAX_ENTRADAS_ZIP:
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivos.LIMITE_ENTRADAS))
                continue
            if tipo_por_extension(nombre) is None:
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivos.FORMATO_NO_ADMITIDO))
                continue
            restante_total = max(tope_total - total_leido, 0)
            if info.file_size > max_bytes:
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivos.TAMANO_EXCEDIDO))
                continue
            if info.file_size > restante_total:
                ignorados.append(
                    ArchivoIgnorado(nombre=nombre, motivo=motivos.LIMITE_TAMANO_TOTAL)
                )
                continue
            limite_lectura = min(max_bytes, restante_total)
            try:
                with archivo_zip.open(info, "r") as entrada:
                    datos_entrada = entrada.read(limite_lectura + 1)
            except (
                zipfile.BadZipFile,
                zipfile.LargeZipFile,
                RuntimeError,
                NotImplementedError,
                OSError,
                EOFError,
                ValueError,
                zlib.error,
            ):
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivos.ENTRADA_CORRUPTA))
                continue
            total_leido += len(datos_entrada)
            if len(datos_entrada) > limite_lectura:
                motivo = (
                    motivos.TAMANO_EXCEDIDO
                    if max_bytes <= restante_total
                    else motivos.LIMITE_TAMANO_TOTAL
                )
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=motivo))
                continue
            try:
                documentos.append(validar_archivo(nombre, datos_entrada, max_bytes))
            except ArchivoInvalido as exc:
                ignorados.append(ArchivoIgnorado(nombre=nombre, motivo=exc.motivo))
    finally:
        archivo_zip.close()
    return ResultadoZip(documentos=documentos, ignorados=ignorados)


def parsear_fecha_referencia(texto: str | None) -> date | None:
    """Fecha ISO ``YYYY-MM-DD`` o ``None``; inválida lanza 422 con detalle."""
    if texto is None:
        return None
    limpio = texto.strip()
    if not limpio:
        return None
    if not _PATRON_FECHA_ISO.fullmatch(limpio):
        raise _error_fecha_referencia()
    try:
        return date.fromisoformat(limpio)
    except ValueError as exc:
        raise _error_fecha_referencia() from exc


def _error_fecha_referencia() -> ErrorValidacionDominio:
    return ErrorValidacionDominio(
        motivos.MOTIVOS_TEXTO[motivos.FECHA_REFERENCIA_INVALIDA],
        codigo=motivos.FECHA_REFERENCIA_INVALIDA,
        detalles=[
            {
                "campo": "fecha_referencia",
                "motivo": motivos.FORMATO_ISO_INVALIDO,
                "mensaje": motivos.mensaje_motivo(motivos.FORMATO_ISO_INVALIDO),
            }
        ],
    )
