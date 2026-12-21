"""Utilidades compartidas por los tests de Recepción (solo datos sintéticos)."""

from __future__ import annotations

import base64
import io
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from pypdf import PdfWriter

from conftest import url_sqlite
from docagent.api import create_app
from docagent.config import Settings

MOMENTO_FIJO = datetime(2026, 3, 10, 9, 30, 0, tzinfo=UTC)

# Imágenes sintéticas mínimas (1x1): solo se usan para probar la Recepción.
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
JPG_1X1 = base64.b64decode(
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0"
    "Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AVN//2Q=="
)


def pdf_sintetico(paginas: int = 1) -> bytes:
    """PDF válido de páginas en blanco (contenido sintético)."""
    writer = PdfWriter()
    for _ in range(paginas):
        writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def zip_sintetico(entradas: list[tuple[str, bytes]]) -> bytes:
    """ZIP en memoria con las entradas indicadas (nombre, contenido)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archivo_zip:
        for nombre, contenido in entradas:
            archivo_zip.writestr(nombre, contenido)
    return buffer.getvalue()


def reloj_fijo(momento: datetime = MOMENTO_FIJO) -> Callable[[], datetime]:
    return lambda: momento


def settings_de(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "db_url": url_sqlite(tmp_path / "var" / "docagent.db"),
        "data_dir": tmp_path / "var" / "datos",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def crear_app_de_prueba(
    tmp_path: Path, *, momento: datetime = MOMENTO_FIJO, **overrides: Any
) -> FastAPI:
    return create_app(settings_de(tmp_path, **overrides), reloj=reloj_fijo(momento))


def objetos_guardados(tmp_path: Path) -> dict[str, bytes]:
    """Contenido de los objetos del almacén content-addressed del test."""
    directorio = tmp_path / "var" / "datos" / "objetos"
    if not directorio.exists():
        return {}
    return {ruta.name: ruta.read_bytes() for ruta in directorio.iterdir() if ruta.is_file()}
