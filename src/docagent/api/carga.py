"""Lectura acotada de archivos multipart para la API y la UI."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import UploadFile
from starlette.datastructures import UploadFile as StarletteUploadFile

from docagent.ingreso import (
    ArchivoEntrante,
    es_zip,
    limite_contenedor_zip_bytes,
    max_bytes_desde_mb,
)

_TROZO = 64 * 1024
_CABEZA = 64


async def _leer_upload_acotado(
    upload: StarletteUploadFile, limite: int, *, cabeza: bytes = b""
) -> bytes:
    """Lee hasta ``limite`` bytes del upload (nunca más, aunque el archivo sea enorme)."""
    partes: list[bytes] = [cabeza] if cabeza else []
    restante = limite - len(cabeza)
    while restante > 0:
        trozo = await upload.read(min(_TROZO, restante))
        if not trozo:
            break
        partes.append(trozo)
        restante -= len(trozo)
    return b"".join(partes)


async def leer_archivos_subidos(
    archivos: Sequence[StarletteUploadFile | str] | None,
    *,
    max_tamano_archivo_mb: int,
) -> list[ArchivoEntrante]:
    """Convierte los ``UploadFile`` del formulario en ``ArchivoEntrante`` acotados.

    Lee como máximo el tope permitido + 1 byte: si el contenido recibido supera
    el tope, la validación de Recepción lo detecta sin cargar el archivo entero
    en memoria. Un ZIP se acota por el tope del contenedor, no por el tamaño
    máximo de un archivo suelto. Los campos de archivo vacíos del formulario
    HTML (sin nombre ni contenido, que llegan como texto) se ignoran.
    """
    max_bytes = max_bytes_desde_mb(max_tamano_archivo_mb)
    resultado: list[ArchivoEntrante] = []
    for upload in archivos or []:
        if not isinstance(upload, (UploadFile, StarletteUploadFile)):
            continue
        nombre = (upload.filename or "").strip()
        cabeza = await upload.read(_CABEZA)
        if not cabeza and not nombre:
            continue
        tope = limite_contenedor_zip_bytes(max_bytes) if es_zip(cabeza) else max_bytes
        contenido = await _leer_upload_acotado(upload, tope + 1, cabeza=cabeza)
        resultado.append(ArchivoEntrante(nombre=nombre or "archivo", contenido=contenido))
    return resultado
