"""Logging estructurado JSON y redacción de secretos."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

from docagent.logging_json import FormateadorJson, configurar_logging, redactar


def _entrada(linea: str) -> dict[str, object]:
    datos = json.loads(linea)
    assert isinstance(datos, dict)
    return datos


def test_formateador_json_emite_campos_estructurados() -> None:
    formateador = FormateadorJson()
    registro = logging.LogRecord(
        name="docagent.prueba",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="evento %s",
        args=("sintetico",),
        exc_info=None,
    )
    registro.datos = {"legajo_id": "legajo-1", "cantidad": 2}  # type: ignore[attr-defined]

    datos = _entrada(formateador.format(registro))

    assert datos["nivel"] == "INFO"
    assert datos["logger"] == "docagent.prueba"
    assert datos["mensaje"] == "evento sintetico"
    assert datos["datos"] == {"legajo_id": "legajo-1", "cantidad": 2}
    assert isinstance(datos["ts"], str) and datos["ts"].endswith("Z")


def test_formateador_json_redacta_secretos_en_mensaje_extra_y_excepcion() -> None:
    secreto = "clave-sintetica-para-redactar"
    formateador = FormateadorJson(secretos=(secreto, ""))
    try:
        raise RuntimeError(f"boom con {secreto}")
    except RuntimeError:
        exc_info = sys.exc_info()
    registro = logging.LogRecord(
        name="docagent.prueba",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg=f"fallo con {secreto}",
        args=(),
        exc_info=exc_info,
    )
    registro.datos = {"clave": secreto}  # type: ignore[attr-defined]

    linea = formateador.format(registro)

    assert secreto not in linea
    datos = _entrada(linea)
    assert datos["datos"] == {"clave": "***"}
    assert "***" in str(datos["mensaje"])
    assert "***" in str(datos.get("excepcion", ""))


def test_redactar_reemplaza_todas_las_apariciones() -> None:
    assert redactar("a secreto b SECRETO", ("secreto",)) == "a *** b SECRETO"


def test_configurar_logging_es_idempotente_y_no_propaga_al_root() -> None:
    logger = logging.getLogger("docagent")
    try:
        configurar_logging(secretos=("x",))
        configurar_logging(secretos=("y",))
        assert len(logger.handlers) == 1
        assert logger.propagate is False
        assert isinstance(logger.handlers[0].formatter, FormateadorJson)
    finally:
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(logging.NOTSET)


@pytest.mark.parametrize("secreto", ["", None])
def test_formateador_ignora_secretos_vacios(secreto: str | None) -> None:
    formateador = FormateadorJson(secretos=(secreto,) if secreto is not None else ())
    registro = logging.LogRecord(
        name="docagent.prueba",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hola",
        args=(),
        exc_info=None,
    )
    assert _entrada(formateador.format(registro))["mensaje"] == "hola"


def test_error_interno_de_api_no_loguea_ni_responde_el_mensaje_crudo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from fastapi.testclient import TestClient

    from docagent.api import create_app
    from docagent.config import Settings

    marcador = "PII-SINTETICA-EN-EXCEPCION-999"
    app = create_app(
        Settings(
            _env_file=None,
            db_url=f"sqlite:///{(tmp_path / 'var' / 'api.db').as_posix()}",
            data_dir=tmp_path / "var" / "datos",
            proveedor="falso",
            ocr="falso",
        )
    )

    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError(f"fallo interno con {marcador}")

    with TestClient(app, raise_server_exceptions=False) as client:
        respuesta = client.get("/boom")
    salida = capsys.readouterr()
    logs = salida.out + salida.err
    assert respuesta.status_code == 500
    assert respuesta.json() == {
        "codigo": "error_interno",
        "mensaje": "Ocurrió un error interno.",
    }
    assert marcador not in respuesta.text
    assert marcador not in logs
    assert "error_interno" in logs
    assert "RuntimeError" in logs


def test_migraciones_fallidas_no_loguean_el_detalle_crudo_de_la_excepcion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from fastapi.testclient import TestClient

    from docagent.api import create_app
    from docagent.config import Settings

    marcador = "PII-SINTETICA-EN-MIGRACION-123"

    class _BaseRota:
        def aplicar_migraciones(self, *, reloj: object = None) -> list[int]:
            raise RuntimeError(f"migración falló con {marcador}")

    app = create_app(
        Settings(
            _env_file=None,
            db_url=f"sqlite:///{(tmp_path / 'var' / 'rota.db').as_posix()}",
            data_dir=tmp_path / "var" / "datos",
            proveedor="falso",
            ocr="falso",
        ),
        db=_BaseRota(),  # type: ignore[arg-type]
    )
    with TestClient(app):
        pass
    salida = capsys.readouterr()
    logs = salida.out + salida.err
    assert "migraciones_fallidas" in logs
    assert "RuntimeError" in logs
    assert marcador not in logs


def test_arranque_de_api_con_url_postgres_invalida_no_filtra_credenciales(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from fastapi.testclient import TestClient

    from docagent.api import create_app
    from docagent.config import Settings

    marcador = "SECRETO_MARCADOR_API"
    app = create_app(
        Settings(
            _env_file=None,
            ejecucion="durable",
            db_url=f"postgresql://docagent:{marcador}%ZZ@127.0.0.1:1/docagent",
            data_dir=tmp_path / "var" / "datos",
            proveedor="falso",
            ocr="falso",
        )
    )

    with TestClient(app):
        pass
    salida = capsys.readouterr()
    logs = salida.out + salida.err
    assert "migraciones_fallidas" in logs
    assert "ProgrammingError" in logs
    assert marcador not in logs
    assert "postgresql://" not in logs
