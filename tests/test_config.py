"""Configuración validada por entorno (pydantic-settings) y ejemplo versionado."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from conftest import RAIZ_REPO, VARIABLES_ENTORNO
from docagent.config import Settings


def test_defaults_coinciden_con_la_spec(entorno_limpio: Path) -> None:
    settings = Settings()

    assert settings.db_url == "sqlite:///./var/docagent.db"
    assert settings.data_dir == Path("var/datos")
    assert settings.proveedor == "falso"
    assert settings.ocr == "tesseract"
    assert settings.ocr_idioma == "spa"
    assert settings.opencode_go_base_url == "https://opencode.ai/inference/go/openai/v1"
    assert settings.opencode_api_key is None
    assert settings.modelo_clasificacion == "deepseek-v4.1-flash"
    assert settings.modelo_extraccion == "deepseek-v4.1-flash"
    assert settings.operador == "operador-demo"
    assert settings.presupuesto_usd_corrida == Decimal("3.00")
    assert settings.presupuesto_usd_legajo == Decimal("0.25")
    assert settings.max_tamano_archivo_mb == 20


def test_clave_no_aparece_en_repr_str_ni_serializacion(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secreto = "clave-sintetica-de-prueba-123"
    monkeypatch.setenv("OPENCODE_API_KEY", secreto)

    settings = Settings()

    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == secreto
    assert secreto not in repr(settings)
    assert secreto not in str(settings)
    assert secreto not in settings.model_dump_json()
    assert "**********" in repr(settings)


def test_clave_vacia_se_trata_como_ausente(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCODE_API_KEY", "")
    assert Settings().opencode_api_key is None

    monkeypatch.setenv("OPENCODE_API_KEY", "   ")
    assert Settings().opencode_api_key is None


def test_entorno_gana_a_env_local_y_env_local_gana_a_env(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (entorno_limpio / ".env").write_text(
        "DOCAGENT_OPERADOR=operador-env\nDOCAGENT_MODELO_CLASIFICACION=modelo-env\n",
        encoding="utf-8",
    )
    (entorno_limpio / ".env.local").write_text(
        "DOCAGENT_OPERADOR=operador-local\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DOCAGENT_MODELO_CLASIFICACION", "modelo-entorno")

    settings = Settings()

    assert settings.operador == "operador-local"
    assert settings.modelo_clasificacion == "modelo-entorno"


def test_variables_de_entorno_sobrescriben_defaults(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_DB_URL", "sqlite:///./otra/base.db")
    monkeypatch.setenv("DOCAGENT_DATA_DIR", "./otra/datos")
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "opencode-go")
    monkeypatch.setenv("DOCAGENT_OCR", "falso")
    monkeypatch.setenv("DOCAGENT_OCR_IDIOMA", "spa+eng")
    monkeypatch.setenv("OPENCODE_GO_BASE_URL", "https://ejemplo.invalid/v1")
    monkeypatch.setenv("OPENCODE_API_KEY", "clave-sintetica")
    monkeypatch.setenv("DOCAGENT_MODELO_CLASIFICACION", "modelo-clasificacion")
    monkeypatch.setenv("DOCAGENT_MODELO_EXTRACCION", "modelo-extraccion")
    monkeypatch.setenv("DOCAGENT_OPERADOR", "operador-sintetico")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "10.50")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "1.25")
    monkeypatch.setenv("DOCAGENT_MAX_TAMANO_ARCHIVO_MB", "5")

    settings = Settings()

    assert settings.db_url == "sqlite:///./otra/base.db"
    assert settings.data_dir == Path("otra/datos")
    assert settings.proveedor == "opencode-go"
    assert settings.ocr == "falso"
    assert settings.ocr_idioma == "spa+eng"
    assert settings.opencode_go_base_url == "https://ejemplo.invalid/v1"
    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == "clave-sintetica"
    assert settings.modelo_clasificacion == "modelo-clasificacion"
    assert settings.modelo_extraccion == "modelo-extraccion"
    assert settings.operador == "operador-sintetico"
    assert settings.presupuesto_usd_corrida == Decimal("10.50")
    assert settings.presupuesto_usd_legajo == Decimal("1.25")
    assert settings.max_tamano_archivo_mb == 5


def test_settings_es_inmutable(crear_settings: Callable[..., Settings]) -> None:
    settings = crear_settings()
    with pytest.raises(ValidationError):
        settings.operador = "otro"  # type: ignore[misc]


@pytest.mark.parametrize(
    ("variable", "valor"),
    [
        ("DOCAGENT_PROVEEDOR", "openai"),
        ("DOCAGENT_PROVEEDOR", ""),
        ("DOCAGENT_OCR", "easyocr"),
        ("DOCAGENT_OCR", ""),
        ("DOCAGENT_OCR_IDIOMA", "   "),
        ("DOCAGENT_OCR_IDIOMA", "spa;rm"),
        ("DOCAGENT_OCR_IDIOMA", "spa eng"),
        ("DOCAGENT_DB_URL", "postgresql://localhost/docagent"),
        ("DOCAGENT_DB_URL", "sqlite://"),
        ("DOCAGENT_DB_URL", "sqlite:///"),
        ("DOCAGENT_DB_URL", "sqlite:///:memory:"),
        ("DOCAGENT_DB_URL", "archivo.db"),
        ("OPENCODE_GO_BASE_URL", "ftp://ejemplo.invalid/v1"),
        ("OPENCODE_GO_BASE_URL", "no-es-una-url"),
        ("DOCAGENT_MODELO_CLASIFICACION", "   "),
        ("DOCAGENT_MODELO_EXTRACCION", ""),
        ("DOCAGENT_OPERADOR", "   "),
        ("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "0"),
        ("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "-1"),
        ("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "abc"),
        ("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "0"),
        ("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "-0.10"),
        ("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "5.00"),
        ("DOCAGENT_MAX_TAMANO_ARCHIVO_MB", "0"),
        ("DOCAGENT_MAX_TAMANO_ARCHIVO_MB", "-3"),
        ("DOCAGENT_MAX_TAMANO_ARCHIVO_MB", "1.5"),
    ],
)
def test_configuracion_invalida_falla_al_arrancar(
    entorno_limpio: Path,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    valor: str,
) -> None:
    monkeypatch.setenv(variable, valor)
    with pytest.raises(ValidationError):
        Settings()


def test_error_de_db_url_no_sqlite_explica_el_limite_actual(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_DB_URL", "postgresql://localhost/docagent")
    with pytest.raises(ValidationError) as exc_info:
        Settings()
    assert "sqlite" in str(exc_info.value).lower()


def test_acepta_valores_programaticos_por_nombre_de_campo(
    crear_settings: Callable[..., Settings],
) -> None:
    settings = crear_settings(
        db_url="sqlite:///./x.db",
        proveedor="opencode-go",
        opencode_api_key="clave-sintetica",
        operador="operador-x",
    )
    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == "clave-sintetica"
    assert settings.operador == "operador-x"


def test_env_example_documenta_todas_las_variables() -> None:
    contenido = (RAIZ_REPO / ".env.example").read_text(encoding="utf-8")
    for variable in VARIABLES_ENTORNO:
        assert f"{variable}=" in contenido, f"falta {variable} en .env.example"


def test_env_example_no_contiene_ninguna_clave_con_valor() -> None:
    contenido = (RAIZ_REPO / ".env.example").read_text(encoding="utf-8")
    for linea in contenido.splitlines():
        if linea.strip().startswith("OPENCODE_API_KEY="):
            assert linea.split("=", 1)[1].strip() == ""
            break
    else:  # pragma: no cover - lo cubre el test anterior
        pytest.fail("OPENCODE_API_KEY no está en .env.example")
