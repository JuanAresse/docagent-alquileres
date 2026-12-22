"""CLI ``docagent``: versión, migraciones y arranque del servidor."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import url_sqlite
from docagent import __version__
from docagent.cli import main
from docagent.db import crear_base_datos
from docagent.healthcheck import main as healthcheck_main


def test_version_muestra_el_paquete(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    assert f"docagent {__version__}" in capsys.readouterr().out


def test_migrate_aplica_migraciones_y_es_idempotente(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ruta = entorno_limpio / "var" / "docagent.db"
    monkeypatch.setenv("DOCAGENT_DB_URL", url_sqlite(ruta))
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(entorno_limpio / "var" / "datos"))

    assert main(["migrate"]) == 0
    primera = json.loads(capsys.readouterr().out)
    assert primera["migraciones_aplicadas"] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert ruta.is_file()

    assert main(["migrate"]) == 0
    segunda = json.loads(capsys.readouterr().out)
    assert segunda["migraciones_aplicadas"] == []

    db = crear_base_datos(url_sqlite(ruta))
    assert db.ping() is True
    assert db.aplicar_migraciones() == []


def test_migrate_con_base_corrupta_devuelve_error_sin_traceback(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ruta = entorno_limpio / "corrupta.db"
    ruta.write_bytes(b"no es sqlite" * 30)
    monkeypatch.setenv("DOCAGENT_DB_URL", url_sqlite(ruta))

    codigo = main(["migrate"])

    salida = capsys.readouterr()
    assert codigo == 1
    assert "No se pudieron aplicar las migraciones" in salida.err
    assert "Traceback" not in salida.err


def test_configuracion_invalida_devuelve_2_sin_eco_de_la_clave(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "clave-sintetica-que-no-debe-ecoarse"
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "inexistente")
    monkeypatch.setenv("OPENCODE_API_KEY", secreto)

    codigo = main(["migrate"])

    salida = capsys.readouterr()
    assert codigo == 2
    assert "Configuración inválida" in salida.err
    assert "PROVEEDOR" in salida.err
    assert secreto not in salida.err
    assert secreto not in salida.out
    assert "Traceback" not in salida.err


def test_serve_delega_en_uvicorn_con_la_app(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llamadas: list[dict[str, Any]] = []

    def _run_falso(app: Any, **kwargs: Any) -> None:
        llamadas.append({"app": app, **kwargs})

    monkeypatch.setattr("docagent.cli.uvicorn.run", _run_falso)

    codigo = main(["serve", "--host", "127.0.0.1", "--port", "9123"])

    assert codigo == 0
    assert len(llamadas) == 1
    assert llamadas[0]["host"] == "127.0.0.1"
    assert llamadas[0]["port"] == 9123
    assert type(llamadas[0]["app"]).__name__ == "FastAPI"


def test_sin_subcomando_muestra_ayuda_y_devuelve_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "serve" in capsys.readouterr().out


def test_worker_sin_modo_durable_devuelve_2(
    entorno_limpio: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["worker", "--once"]) == 2
    assert "durable" in capsys.readouterr().err


@pytest.mark.postgres
def test_worker_once_en_postgres_sin_tareas_termina_limpio(
    pg_url: str,
    entorno_limpio: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv("DOCAGENT_DB_URL", pg_url)
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(entorno_limpio / "var" / "datos"))
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "falso")
    monkeypatch.setenv("DOCAGENT_OCR", "falso")
    codigo = main(["worker", "--once"])
    assert codigo == 0, capsys.readouterr().err
    salida = capsys.readouterr().out.strip().splitlines()
    assert salida[-1] == '{"worker": "ok", "tareas": 0}'


def test_worker_con_url_postgres_invalida_sanea_credenciales_en_stderr(
    entorno_limpio: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marcador = "SECRETO_MARCADOR"
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv(
        "DOCAGENT_DB_URL",
        f"postgresql://docagent:{marcador}%ZZ@127.0.0.1:1/docagent",
    )
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(entorno_limpio / "var" / "datos"))
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "falso")
    monkeypatch.setenv("DOCAGENT_OCR", "falso")

    codigo = main(["worker", "--once"])

    salida = capsys.readouterr()
    texto = salida.out + salida.err
    assert codigo == 1
    assert "No se pudo ejecutar el worker" in salida.err
    assert "ProgrammingError" in salida.err
    assert marcador not in texto
    assert "postgresql://" not in texto
    assert "Traceback" not in texto


def test_migrate_con_url_postgres_invalida_sanea_credenciales_en_stderr(
    entorno_limpio: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marcador = "SECRETO_MARCADOR_MIGRATE"
    monkeypatch.setenv("DOCAGENT_EJECUCION", "durable")
    monkeypatch.setenv(
        "DOCAGENT_DB_URL",
        f"postgresql://docagent:{marcador}%ZZ@127.0.0.1:1/docagent",
    )

    codigo = main(["migrate"])

    salida = capsys.readouterr()
    texto = salida.out + salida.err
    assert codigo == 1
    assert "No se pudieron aplicar las migraciones" in salida.err
    assert marcador not in texto
    assert "postgresql://" not in texto
    assert "Traceback" not in texto


def test_healthcheck_devuelve_1_si_la_url_no_sirve() -> None:
    assert healthcheck_main("esquema-invalido://sin-servidor") == 1
