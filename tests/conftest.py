"""Fixtures compartidos: entorno aislado, settings y base SQLite temporal."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import pytest

from docagent.config import Settings

RAIZ_REPO = Path(__file__).resolve().parents[1]

VARIABLES_ENTORNO: tuple[str, ...] = (
    "DOCAGENT_DB_URL",
    "DOCAGENT_DB_HOST",
    "DOCAGENT_DB_PORT",
    "DOCAGENT_DB_NAME",
    "DOCAGENT_DB_USER",
    "DOCAGENT_DB_PASSWORD",
    "DOCAGENT_EJECUCION",
    "DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS",
    "DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS",
    "DOCAGENT_DURABLE_SONDEO_SEGUNDOS",
    "DOCAGENT_DURABLE_ESPERA_SEGUNDOS",
    "DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS",
    "DOCAGENT_DURABLE_MAX_INTENTOS_PASO",
    "DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS",
    "DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS",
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
    "DOCAGENT_OTEL_HABILITADO",
    "DOCAGENT_OTEL_ENDPOINT",
    "DOCAGENT_OTEL_SERVICE_NAME_API",
    "DOCAGENT_OTEL_SERVICE_NAME_WORKER",
    "DOCAGENT_OTEL_TIMEOUT_SEGUNDOS",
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


@pytest.fixture
def pg_url() -> Iterator[str]:
    """URL PostgreSQL con un schema único por test; skip si no hay PostgreSQL de pruebas.

    La variable de entorno es ``DOCAGENT_TEST_POSTGRES_URL`` y no se limpia en
    ``_aislar_entorno`` para que el servicio de CI/local esté disponible.
    """
    base = os.environ.get("DOCAGENT_TEST_POSTGRES_URL")
    if not base:
        pytest.skip("DOCAGENT_TEST_POSTGRES_URL no está configurada")
    import psycopg

    esquema = f"test_{uuid.uuid4().hex[:12]}"
    admin = psycopg.connect(base, autocommit=True)
    admin.execute(f'CREATE SCHEMA "{esquema}"')
    partes = urlsplit(base)
    opciones = f"-csearch_path={esquema}"
    query = partes.query + ("&" if partes.query else "") + "options=" + quote(opciones, safe="")
    url = urlunsplit((partes.scheme, partes.netloc, partes.path, query, partes.fragment))
    try:
        yield url
    finally:
        admin.execute(f'DROP SCHEMA IF EXISTS "{esquema}" CASCADE')
        admin.close()
