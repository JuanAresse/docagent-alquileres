"""Carga de fixtures JSON por SHA-256 para los adaptadores falsos (demo y tests).

Los archivos de fixtures de demo viven fuera del repositorio (por ejemplo en
``DOCAGENT_DATA_DIR/demo/fixtures_falso.json``) y se generan con
``docagent seed``. :class:`FixturesPorHash` acepta un ``Mapping`` en memoria
(comportamiento histórico de tests) o una ruta a JSON: en ese caso lee el
archivo al construir y lo recarga de forma transparente cuando cambia en disco
(mtime/tamaño), de modo que una app ya levantada vea los fixtures que escribe
el seed en otro proceso. Un archivo ausente equivale a un conjunto vacío de
fixtures; un archivo presente con JSON inválido o con otra forma es un error
explícito.

Formato de los archivos (clave = SHA-256 hexadecimal del Documento):

- ``fixtures_falso.json`` (``ProveedorFalso``): el formato documentado en
  :mod:`docagent.proveedores.falso`.
- ``fixtures_ocr.json`` (``OcrFalso``): el formato documentado en
  :mod:`docagent.ocr.falso`.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any


class ErrorFixtures(ValueError):
    """Archivo de fixtures ilegible, JSON inválido o con forma incorrecta."""


def leer_json_fixtures(ruta: Path) -> dict[str, Any]:
    """Lee un objeto JSON ``{sha256: fixture}`` sin interpretar los valores."""
    try:
        texto = ruta.read_text(encoding="utf-8")
    except OSError as exc:
        raise ErrorFixtures(
            f"No se pudo leer el archivo de fixtures '{ruta.name}' ({type(exc).__name__})."
        ) from exc
    try:
        datos: object = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ErrorFixtures(
            f"El archivo de fixtures '{ruta.name}' no contiene JSON válido "
            f"(línea {exc.lineno}, columna {exc.colno})."
        ) from exc
    if not isinstance(datos, dict):
        raise ErrorFixtures(
            f"El archivo de fixtures '{ruta.name}' debe ser un objeto JSON con claves SHA-256."
        )
    for clave in datos:
        if not isinstance(clave, str) or not clave.strip():
            raise ErrorFixtures(
                f"El archivo de fixtures '{ruta.name}' tiene una clave vacía o no textual."
            )
    return datos


class FixturesPorHash[T]:
    """Fixtures por SHA-256 en memoria o respaldados por un JSON recargable."""

    def __init__(
        self,
        fixtures: Mapping[str, Any] | str | Path | None,
        *,
        normalizar: Callable[[Any], T],
    ) -> None:
        self._normalizar = normalizar
        self._ruta: Path | None = None
        self._firma: tuple[int, int] | None = None
        self._datos: dict[str, T] = {}
        if isinstance(fixtures, (str, Path)):
            self._ruta = Path(fixtures)
            self._actualizar()
            return
        for sha256, valor in (fixtures or {}).items():
            self._datos[str(sha256)] = normalizar(valor)

    @property
    def ruta(self) -> Path | None:
        """Ruta del archivo de fixtures, o ``None`` si se construyó en memoria."""
        return self._ruta

    def _actualizar(self) -> None:
        ruta = self._ruta
        if ruta is None:
            return
        try:
            info = ruta.stat()
        except FileNotFoundError:
            self._firma = None
            self._datos = {}
            return
        except OSError as exc:
            raise ErrorFixtures(
                f"No se pudo leer el archivo de fixtures '{ruta.name}' ({type(exc).__name__})."
            ) from exc
        firma = (info.st_mtime_ns, info.st_size)
        if firma == self._firma:
            return
        datos = leer_json_fixtures(ruta)
        normalizados = {sha256: self._normalizar(valor) for sha256, valor in datos.items()}
        self._datos = normalizados
        self._firma = firma

    def obtener(self, sha256: str) -> T | None:
        """Fixture del Documento; recarga el archivo si cambió en disco."""
        if self._ruta is not None:
            self._actualizar()
        return self._datos.get(sha256)

    def __contains__(self, sha256: object) -> bool:
        if not isinstance(sha256, str):
            return False
        return self.obtener(sha256) is not None


__all__ = ["ErrorFixtures", "FixturesPorHash", "leer_json_fixtures"]
