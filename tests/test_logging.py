"""Logging estructurado JSON y redacción de secretos."""

from __future__ import annotations

import json
import logging
import sys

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
