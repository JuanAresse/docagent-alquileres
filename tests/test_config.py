"""Configuración validada por entorno (pydantic-settings) y ejemplo versionado."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg.conninfo
import pytest
from pydantic import ValidationError

from conftest import RAIZ_REPO, VARIABLES_ENTORNO
from docagent.config import PrecioModelo, Settings
from docagent.db.url import construir_url_postgresql, parsear_url_postgresql


def test_defaults_coinciden_con_la_spec(entorno_limpio: Path) -> None:
    settings = Settings()

    assert settings.db_url == "sqlite:///./var/docagent.db"
    assert settings.db_host == "localhost"
    assert settings.db_port == 5432
    assert settings.db_name == "docagent"
    assert settings.db_user == "docagent"
    assert settings.db_password.get_secret_value() == "docagent"
    assert settings.ejecucion == "en_proceso"
    assert settings.durable_arriendo_segundos == 30.0
    assert settings.durable_heartbeat_segundos == 10.0
    assert settings.durable_heartbeat_segundos < settings.durable_arriendo_segundos
    assert settings.durable_sondeo_segundos == 1.0
    assert settings.durable_espera_segundos == 60.0
    assert settings.durable_espera_intervalo_segundos == 0.05
    assert settings.durable_max_intentos_paso == 5
    assert settings.durable_backoff_base_segundos == 1.0
    assert settings.durable_backoff_tope_segundos == 60.0
    assert settings.data_dir == Path("var/datos")
    assert settings.proveedor == "falso"
    assert settings.ocr == "tesseract"
    assert settings.ocr_idioma == "spa"
    assert settings.fixtures_falso is None
    assert settings.fixtures_ocr is None
    assert settings.opencode_go_base_url == "https://opencode.ai/inference/go/openai/v1"
    assert settings.opencode_api_key is None
    assert settings.modelo_clasificacion == "deepseek-v4.1-flash"
    assert settings.modelo_extraccion == "deepseek-v4.1-flash"
    assert settings.operador == "operador-demo"
    assert settings.presupuesto_usd_corrida == Decimal("3.00")
    assert settings.presupuesto_usd_legajo == Decimal("0.25")
    assert settings.max_tamano_archivo_mb == 20
    assert settings.opencode_session_id is None
    assert settings.max_paginas_envio == 5
    assert settings.max_tokens_respuesta == 2048
    assert settings.precios_usd_por_millon == {
        "deepseek-v4.1-flash": PrecioModelo(
            entrada=Decimal("0.15"), salida=Decimal("0.60")
        )
    }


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
    monkeypatch.setenv("DOCAGENT_FIXTURES_FALSO", "fixtures/falso.json")
    monkeypatch.setenv("DOCAGENT_FIXTURES_OCR", "fixtures/ocr.json")
    monkeypatch.setenv("OPENCODE_GO_BASE_URL", "https://ejemplo.invalid/v1")
    monkeypatch.setenv("OPENCODE_API_KEY", "clave-sintetica")
    monkeypatch.setenv("DOCAGENT_MODELO_CLASIFICACION", "modelo-clasificacion")
    monkeypatch.setenv("DOCAGENT_MODELO_EXTRACCION", "modelo-extraccion")
    monkeypatch.setenv("DOCAGENT_OPERADOR", "operador-sintetico")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "10.50")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "1.25")
    monkeypatch.setenv("DOCAGENT_MAX_TAMANO_ARCHIVO_MB", "5")
    monkeypatch.setenv("OPENCODE_SESSION_ID", "docagent-corrida-1")
    monkeypatch.setenv("DOCAGENT_MAX_PAGINAS_ENVIO", "3")
    monkeypatch.setenv("DOCAGENT_MAX_TOKENS", "512")
    monkeypatch.setenv("DOCAGENT_DURABLE_MAX_INTENTOS_PASO", "7")
    monkeypatch.setenv("DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS", "0.5")
    monkeypatch.setenv("DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS", "12.5")
    monkeypatch.setenv(
        "DOCAGENT_PRECIOS_USD_POR_MILLON",
        '{"modelo-x": {"entrada": "1.50", "salida": "2.25"}}',
    )

    settings = Settings()

    assert settings.db_url == "sqlite:///./otra/base.db"
    assert settings.data_dir == Path("otra/datos")
    assert settings.proveedor == "opencode-go"
    assert settings.ocr == "falso"
    assert settings.ocr_idioma == "spa+eng"
    assert settings.fixtures_falso == Path("fixtures/falso.json")
    assert settings.fixtures_ocr == Path("fixtures/ocr.json")
    assert settings.opencode_go_base_url == "https://ejemplo.invalid/v1"
    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == "clave-sintetica"
    assert settings.modelo_clasificacion == "modelo-clasificacion"
    assert settings.modelo_extraccion == "modelo-extraccion"
    assert settings.operador == "operador-sintetico"
    assert settings.presupuesto_usd_corrida == Decimal("10.50")
    assert settings.presupuesto_usd_legajo == Decimal("1.25")
    assert settings.max_tamano_archivo_mb == 5
    assert settings.opencode_session_id == "docagent-corrida-1"
    assert settings.max_paginas_envio == 3
    assert settings.max_tokens_respuesta == 512
    assert settings.durable_max_intentos_paso == 7
    assert settings.durable_backoff_base_segundos == 0.5
    assert settings.durable_backoff_tope_segundos == 12.5
    assert settings.precios_usd_por_millon == {
        "modelo-x": PrecioModelo(entrada=Decimal("1.50"), salida=Decimal("2.25"))
    }


def test_session_id_vacio_se_trata_como_ausente(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCODE_SESSION_ID", "   ")
    assert Settings().opencode_session_id is None


def test_rutas_de_fixtures_vacias_o_en_blanco_se_tratan_como_ausentes(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for valor in ("", "   "):
        monkeypatch.setenv("DOCAGENT_FIXTURES_FALSO", valor)
        monkeypatch.setenv("DOCAGENT_FIXTURES_OCR", valor)
        settings = Settings()
        assert settings.fixtures_falso is None
        assert settings.fixtures_ocr is None


def test_env_local_del_padre_se_usa_como_fallback_de_la_clave(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (entorno_limpio / ".env.local").write_text(
        "OPENCODE_API_KEY=clave-del-padre\nDOCAGENT_OPERADOR=operador-padre\n",
        encoding="utf-8",
    )
    repo = entorno_limpio / "docagent-alquileres"
    repo.mkdir()
    monkeypatch.chdir(repo)

    settings = Settings()

    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == "clave-del-padre"
    assert settings.operador == "operador-padre"
    assert "clave-del-padre" not in repr(settings)


def test_env_del_cwd_gana_al_env_local_del_padre(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (entorno_limpio / ".env.local").write_text(
        "OPENCODE_API_KEY=clave-padre\nDOCAGENT_OPERADOR=operador-padre\n",
        encoding="utf-8",
    )
    repo = entorno_limpio / "docagent-alquileres"
    repo.mkdir()
    (repo / ".env").write_text("DOCAGENT_OPERADOR=operador-env\n", encoding="utf-8")
    (repo / ".env.local").write_text(
        "OPENCODE_API_KEY=clave-repo\n", encoding="utf-8"
    )
    monkeypatch.chdir(repo)

    settings = Settings()

    assert settings.opencode_api_key is not None
    assert settings.opencode_api_key.get_secret_value() == "clave-repo"
    assert settings.operador == "operador-env"


def test_settings_es_inmutable(crear_settings: Callable[..., Settings]) -> None:
    settings = crear_settings()
    with pytest.raises(ValidationError):
        settings.operador = "otro"  # type: ignore[misc]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/inference/go/openai/v1",
        "http://127.0.0.1:8000/inference/go/openai/v1",
        "http://[::1]:8000/inference/go/openai/v1",
    ],
)
def test_url_http_solo_se_permite_en_hosts_loopback(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("OPENCODE_GO_BASE_URL", url)
    assert Settings().opencode_go_base_url == url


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
        ("OPENCODE_GO_BASE_URL", "http://ejemplo.invalid/v1"),
        ("OPENCODE_GO_BASE_URL", "http://opencode.ai/inference/go/openai/v1"),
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
        ("OPENCODE_GO_BASE_URL", "https://opencode.ai/inference/openai/v1"),
        ("OPENCODE_GO_BASE_URL", "https://opencode.ai/inference/openai/v1/"),
        ("OPENCODE_SESSION_ID", "id con espacios"),
        ("OPENCODE_SESSION_ID", "id\ninyectado"),
        ("DOCAGENT_MAX_PAGINAS_ENVIO", "0"),
        ("DOCAGENT_MAX_PAGINAS_ENVIO", "-1"),
        ("DOCAGENT_MAX_PAGINAS_ENVIO", "2.5"),
        ("DOCAGENT_MAX_TOKENS", "0"),
        ("DOCAGENT_MAX_TOKENS", "-10"),
        ("DOCAGENT_DURABLE_MAX_INTENTOS_PASO", "0"),
        ("DOCAGENT_DURABLE_MAX_INTENTOS_PASO", "-2"),
        ("DOCAGENT_DURABLE_MAX_INTENTOS_PASO", "2.5"),
        ("DOCAGENT_DURABLE_MAX_INTENTOS_PASO", "abc"),
        ("DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS", "0"),
        ("DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS", "-1"),
        ("DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS", "abc"),
        ("DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS", "0"),
        ("DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS", "-5"),
        ("DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS", "abc"),
        ("DOCAGENT_PRECIOS_USD_POR_MILLON", "no-es-json"),
        ("DOCAGENT_PRECIOS_USD_POR_MILLON", '{"modelo-x": {"entrada": -1, "salida": 1}}'),
        ("DOCAGENT_PRECIOS_USD_POR_MILLON", '{"": {"entrada": 1, "salida": 1}}'),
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


def test_modo_durable_exige_postgresql_y_en_proceso_conserva_sqlite(
    crear_settings: Callable[..., Settings],
) -> None:
    settings = crear_settings(
        ejecucion="durable",
        db_url="postgresql://docagent:docagent@localhost:5432/docagent",
    )
    assert settings.ejecucion == "durable"
    assert settings.db_url.startswith("postgresql://")

    with pytest.raises(ValidationError) as exc_pg_sqlite:
        crear_settings(ejecucion="durable", db_url="sqlite:///./x.db")
    assert "postgresql" in str(exc_pg_sqlite.value).lower()

    with pytest.raises(ValidationError) as exc_proceso_pg:
        crear_settings(ejecucion="en_proceso", db_url="postgresql://localhost/docagent")
    assert "sqlite" in str(exc_proceso_pg.value).lower()


def test_modo_durable_rechaza_urls_invalidas(
    crear_settings: Callable[..., Settings],
) -> None:
    for url in ("postgresql:///sin-host", "archivo.db", ""):
        with pytest.raises(ValidationError):
            crear_settings(ejecucion="durable", db_url=url)
    with pytest.raises(ValidationError):
        crear_settings(
            ejecucion="durable",
            db_url="postgresql://localhost/docagent",
            durable_arriendo_segundos=0,
        )


def test_heartbeat_debe_ser_estrictamente_menor_que_el_arriendo(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    default = Settings(_env_file=None)
    assert default.durable_heartbeat_segundos < default.durable_arriendo_segundos

    for heartbeat in (2.0, 2.5, 30.0):
        with pytest.raises(ValidationError) as exc_info:
            Settings(
                _env_file=None,
                durable_arriendo_segundos=2.0,
                durable_heartbeat_segundos=heartbeat,
            )
        assert "estrictamente menor" in str(exc_info.value)
        assert "HEARTBEAT" in str(exc_info.value).upper()
        assert "ARRIENDO" in str(exc_info.value).upper()

    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv(
        "DOCAGENT_DB_URL", "postgresql://docagent:docagent@localhost:5432/docagent"
    )
    monkeypatch.setenv("DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS", "2")
    monkeypatch.setenv("DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS", "10")
    with pytest.raises(ValidationError) as exc_env:
        Settings()
    assert "estrictamente menor" in str(exc_env.value)

    monkeypatch.setenv("DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS", "0.5")
    valido = Settings()
    assert valido.durable_arriendo_segundos == 2.0
    assert valido.durable_heartbeat_segundos == 0.5


def test_worker_directo_rechaza_heartbeat_igual_o_mayor_que_arriendo() -> None:
    from typing import Any, cast

    from docagent.durable import Worker
    from docagent.reloj import reloj_utc

    dummy = cast(Any, object())
    for arriendo, heartbeat in ((2.0, 2.0), (2.0, 10.0), (30.0, 31.0)):
        with pytest.raises(ValueError, match="heartbeat_segundos"):
            Worker(
                db=dummy,
                reloj=reloj_utc,
                dueno="worker-test",
                procesador=dummy,
                arriendo_segundos=arriendo,
                heartbeat_segundos=heartbeat,
            )
    worker = Worker(
        db=dummy,
        reloj=reloj_utc,
        dueno="worker-test",
        procesador=dummy,
        arriendo_segundos=2.0,
        heartbeat_segundos=0.5,
        heartbeat_automatico=False,
    )
    assert worker.dueno == "worker-test"


def test_modo_durable_construye_url_desde_componentes_si_falta_db_url(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")

    settings = Settings()

    assert settings.db_url == "postgresql://docagent:docagent@localhost:5432/docagent"
    assert parsear_url_postgresql(settings.db_url) == settings.db_url


def test_modo_durable_percent_encodea_password_con_caracteres_reservados(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    password = "p@ss/w%rd:x"
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv("DOCAGENT_DB_HOST", "db")
    monkeypatch.setenv("DOCAGENT_DB_PORT", "5433")
    monkeypatch.setenv("DOCAGENT_DB_NAME", "docagent")
    monkeypatch.setenv("DOCAGENT_DB_USER", "docagent")
    monkeypatch.setenv("DOCAGENT_DB_PASSWORD", password)

    settings = Settings()

    assert settings.db_url == (
        "postgresql://docagent:p%40ss%2Fw%25rd%3Ax@db:5433/docagent"
    )
    assert password not in settings.db_url
    partes = urlsplit(settings.db_url)
    assert partes.hostname == "db"
    assert partes.port == 5433
    assert unquote(partes.username or "") == "docagent"
    assert unquote(partes.password or "") == password
    assert partes.path == "/docagent"
    # psycopg (libpq) decodifica la contraseña original sin alterar credenciales.
    info = psycopg.conninfo.conninfo_to_dict(settings.db_url)
    assert info["user"] == "docagent"
    assert info["password"] == password
    assert info["host"] == "db"
    assert info["port"] == "5433"
    assert info["dbname"] == "docagent"
    assert password not in repr(settings.db_password)
    assert password in settings.secretos_conocidos()


def test_db_url_explicita_tiene_prioridad_sobre_componentes(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    explicita = "postgresql://otro:secreto@pg.interno:5432/otra_base"
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv("DOCAGENT_DB_URL", explicita)
    monkeypatch.setenv("DOCAGENT_DB_HOST", "db")
    monkeypatch.setenv("DOCAGENT_DB_PASSWORD", "ignorada")

    settings = Settings()

    assert settings.db_url == explicita


def test_en_proceso_ignora_componentes_pg_y_conserva_sqlite_por_defecto(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_DB_HOST", "db")
    monkeypatch.setenv("DOCAGENT_DB_PASSWORD", "p@ss/w%rd:x")

    settings = Settings()

    assert settings.ejecucion == "en_proceso"
    assert settings.db_url == "sqlite:///./var/docagent.db"


def test_componentes_pg_invalidos_fallan_al_construir_la_url(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    for variable, valor in (
        ("DOCAGENT_DB_HOST", "   "),
        ("DOCAGENT_DB_NAME", ""),
        ("DOCAGENT_DB_USER", " "),
        ("DOCAGENT_DB_PASSWORD", ""),
        ("DOCAGENT_DB_PORT", "0"),
        ("DOCAGENT_DB_PORT", "70000"),
        ("DOCAGENT_DB_PORT", "abc"),
    ):
        monkeypatch.setenv(variable, valor)
        with pytest.raises(ValidationError):
            Settings()
        monkeypatch.delenv(variable)


def test_construir_url_postgresql_codifica_usuario_base_e_ipv6() -> None:
    url = construir_url_postgresql(
        host="::1",
        puerto=5432,
        nombre="base con espacio",
        usuario="us@r",
        password="p@ss/w%rd:x",
    )
    partes = urlsplit(url)
    assert partes.hostname == "::1"
    assert unquote(partes.username or "") == "us@r"
    assert unquote(partes.password or "") == "p@ss/w%rd:x"
    assert unquote(partes.path.lstrip("/")) == "base con espacio"
    assert parsear_url_postgresql(url) == url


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
