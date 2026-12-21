"""Almacén de originales direccionado por contenido (SHA-256) en disco.

Cada original se guarda una sola vez en ``<DOCAGENT_DATA_DIR>/objetos/<sha256>``.
La escritura es atómica (archivo temporal en el mismo directorio + ``os.replace``)
y el hash se recalcula siempre desde los bytes recibidos: la base solo persiste
la Procedencia y la referencia al hash (ADR 0007). Los tickets siguientes leen
los bytes del Documento con ``AlmacenContenido.leer(sha256)``.
"""

from __future__ import annotations

import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

from docagent.canonico import sha256_hex
from docagent.dominio import ErrorNoEncontrado, ErrorValidacionDominio

_PATRON_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class AlmacenContenido:
    """Originales inmutables en disco nombrados por su hash SHA-256."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = Path(data_dir)

    @property
    def data_dir(self) -> Path:
        return self._data_dir

    @property
    def directorio_objetos(self) -> Path:
        return self._data_dir / "objetos"

    def ruta(self, sha256: str) -> Path:
        """Ruta del objeto con ese hash; valida el formato para evitar traversal."""
        if not isinstance(sha256, str) or not _PATRON_SHA256.fullmatch(sha256):
            raise ErrorValidacionDominio(
                "El hash SHA-256 no es válido.",
                codigo="hash_invalido",
            )
        return self.directorio_objetos / sha256

    def existe(self, sha256: str) -> bool:
        return self.ruta(sha256).is_file()

    def guardar(self, datos: bytes) -> str:
        """Guarda los bytes una sola vez por hash y devuelve su SHA-256."""
        digest = sha256_hex(datos)
        destino = self.ruta(digest)
        if destino.is_file():
            return digest

        self.directorio_objetos.mkdir(parents=True, exist_ok=True)
        descriptor, ruta_temporal = tempfile.mkstemp(
            prefix=f".{digest}.", suffix=".tmp", dir=self.directorio_objetos
        )
        try:
            with os.fdopen(descriptor, "wb") as archivo:
                archivo.write(datos)
                archivo.flush()
                os.fsync(archivo.fileno())
            os.replace(ruta_temporal, destino)
        except BaseException:
            with suppress(OSError):
                os.unlink(ruta_temporal)
            raise
        return digest

    def leer(self, sha256: str) -> bytes:
        """Devuelve los bytes del original; 404 de dominio si no existe."""
        ruta = self.ruta(sha256)
        try:
            return ruta.read_bytes()
        except FileNotFoundError as exc:
            raise ErrorNoEncontrado(
                "El original no existe en el almacén.",
                codigo="objeto_no_encontrado",
            ) from exc
