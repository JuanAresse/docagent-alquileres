"""Fixtures compartidos: entorno aislado, settings y base SQLite temporal."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from docagent.config import Settings

RAIZ_REPO = Path(__file__).resolve().parents[1]

VARIABLES_ENTORNO: tuple[str, ...] = (
    "DOCAGENT_DB_URL",
    "DOCAGENT_DATA_DIR",
    "DOCAGENT_PROVEEDOR",
    "DOCAGENT_OCR",
    "DOCAGENT_OCR_IDIOMA",
    "DOCAGENT_FIXTURES_FALSO",
    "DOCAGENT_FIXTURES_OCR",
    "OPENCODE_GO_BASE_URL",
    "OPENCODE_API_KEY",
    "OPENCODE_SESSION_ID",
    "DOCAGENT_MODELO_CLASIFICACION",
    "DOCAGENT_MODELO_EXTRACCION",
    "DOCAGENT_OPERADOR",
    "DOCAGENT_PRESUPUESTO_USD_CORRIDA",
    "DOCAGENT_PRESUPUESTO_USD_LEGAJO",
    "DOCAGENT_MAX_TAMANO_ARCHIVO_MB",
    "DOCAGENT_FACTOR_INGRESO_MINIMO",
    "DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS",
    "DOCAGENT_TOLERANCIA_INGRESO_DECLARADO",
    "DOCAGENT_MAX_PAGINAS_ENVIO",
    "DOCAGENT_MAX_TOKENS",
    "DOCAGENT_PRECIOS_USD_POR_MILLON",
    "DOCAGENT_RUN_REAL",
)


def url_sqlite(ruta: Path) -> str:
    """Arma una URL SQLite portable (Windows y POSIX) para un archivo."""
    return f"sqlite:///{ruta.as_posix()}"


@pytest.fixture(autouse=True)
def _aislar_entorno(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Ningún test lee variables DOCAGENT_*/OPENCODE_* ni .env del repo.

    Los tests marcados ``real`` (prueba de humo de OpenCode Go) conservan el
    entorno y el directorio de trabajo para poder leer ``OPENCODE_API_KEY``.
    """
    if request.node.get_closest_marker("real") is not None:
        return
    for variable in VARIABLES_ENTORNO:
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def entorno_limpio(_aislar_entorno: None, tmp_path: Path) -> Path:
    """Directorio temporal del test (ya aislado por el fixture autouse)."""
    return tmp_path


@pytest.fixture
def crear_settings(entorno_limpio: Path) -> Callable[..., Settings]:
    """Construye Settings sin leer archivos .env (solo overrides explícitos)."""

    def _crear(**overrides: Any) -> Settings:
        return Settings(_env_file=None, **overrides)

    return _crear


@pytest.fixture
def settings_tmp(entorno_limpio: Path) -> Settings:
    """Settings con base SQLite y directorio de datos dentro de tmp_path."""
    return Settings(
        _env_file=None,
        db_url=url_sqlite(entorno_limpio / "var" / "docagent.db"),
        data_dir=entorno_limpio / "var" / "datos",
    )
