"""Costura HTTP: health/ready, errores de dominio estables y redacción en logs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from conftest import url_sqlite
from docagent.api import create_app
from docagent.config import Settings
from docagent.dominio import ErrorConflicto, ErrorValidacionDominio


class _EntradaEco(BaseModel):
    fecha: date


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "db_url": url_sqlite(tmp_path / "var" / "docagent.db"),
        "data_dir": tmp_path / "var" / "datos",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_health_responde_200_sin_depender_de_la_base(tmp_path: Path) -> None:
    corrupta = tmp_path / "var" / "docagent.db"
    corrupta.parent.mkdir(parents=True)
    corrupta.write_bytes(b"esto no es sqlite" * 20)
    app = create_app(_settings(tmp_path))

    with TestClient(app) as client:
        respuesta = client.get("/api/health")

    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok", "servicio": "docagent"}


def test_ready_200_con_base_disponible_y_servicios_inyectados(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))

    with TestClient(app) as client:
        respuesta = client.get("/api/ready")
        servicios = app.state.servicios

    assert respuesta.status_code == 200
    assert respuesta.json() == {"estado": "ok", "base": "ok"}
    assert servicios.settings.operador == "operador-demo"
    assert servicios.db.ping() is True
    assert (tmp_path / "var" / "docagent.db").is_file()
    assert (tmp_path / "var" / "datos").is_dir()
    assert servicios.auditoria.eventos("legajo-sin-eventos") == []


def test_arrancar_dos_veces_la_app_es_idempotente(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/ready").status_code == 200

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/ready").status_code == 200


def test_ready_503_con_archivo_de_base_corrupto(tmp_path: Path) -> None:
    corrupta = tmp_path / "var" / "docagent.db"
    corrupta.parent.mkdir(parents=True)
    corrupta.write_bytes(b"esto no es sqlite" * 20)
    app = create_app(_settings(tmp_path))

    with TestClient(app) as client:
        salud = client.get("/api/health")
        lista = client.get("/api/ready")

    assert salud.status_code == 200
    assert lista.status_code == 503
    cuerpo = lista.json()
    assert cuerpo["codigo"] == "base_no_disponible"
    assert cuerpo["mensaje"]
    assert "traceback" not in lista.text.lower()


def test_ready_503_con_ruta_de_base_invalida(tmp_path: Path) -> None:
    archivo = tmp_path / "archivo"
    archivo.write_text("no soy un directorio", encoding="utf-8")
    settings = Settings(
        _env_file=None,
        db_url=url_sqlite(archivo / "docagent.db"),
        data_dir=tmp_path / "datos",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        salud = client.get("/api/health")
        lista = client.get("/api/ready")

    assert salud.status_code == 200
    assert lista.status_code == 503
    assert lista.json()["codigo"] == "base_no_disponible"


def test_ready_detecta_caida_de_la_base_con_la_app_viva(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    ruta = tmp_path / "var" / "docagent.db"

    with TestClient(app) as client:
        assert client.get("/api/ready").status_code == 200

        for sufijo in ("", "-wal", "-shm"):
            archivo = ruta.with_name(ruta.name + sufijo)
            if archivo.exists():
                archivo.unlink()
        ruta.write_bytes(b"base corrompida en caliente" * 20)

        lista = client.get("/api/ready")

    assert lista.status_code == 503
    assert lista.json()["codigo"] == "base_no_disponible"


def test_error_de_dominio_se_traduce_a_codigo_estable(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))

    @app.get("/prueba/conflicto")
    def _conflicto() -> None:
        raise ErrorConflicto(
            "El legajo no admite aprobación en su estado actual.",
            codigo="transicion_invalida",
        )

    @app.get("/prueba/validacion")
    def _validacion() -> None:
        raise ErrorValidacionDominio("El motivo es obligatorio.", codigo="motivo_obligatorio")

    with TestClient(app, raise_server_exceptions=False) as client:
        conflicto = client.get("/prueba/conflicto")
        validacion = client.get("/prueba/validacion")

    assert conflicto.status_code == 409
    assert conflicto.json() == {
        "codigo": "transicion_invalida",
        "mensaje": "El legajo no admite aprobación en su estado actual.",
    }
    assert validacion.status_code == 422
    assert validacion.json() == {
        "codigo": "motivo_obligatorio",
        "mensaje": "El motivo es obligatorio.",
    }


def test_validacion_de_solicitud_responde_422_sin_ecos_de_valores(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    valor_enviado = "valor-sintetico-sensible-123"

    @app.post("/prueba/eco")
    def _eco(datos: _EntradaEco) -> dict[str, str]:
        return {"fecha": datos.fecha.isoformat()}

    with TestClient(app) as client:
        respuesta = client.post("/prueba/eco", json={"fecha": valor_enviado})

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "solicitud_invalida"
    assert cuerpo["mensaje"]
    assert cuerpo["detalles"][0]["campo"] == "fecha"
    assert valor_enviado not in respuesta.text


def test_ruta_inexistente_responde_404_con_codigo_estable(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    with TestClient(app) as client:
        respuesta = client.get("/api/no-existe")
    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "no_encontrado"
    assert respuesta.json()["mensaje"]


def test_logs_de_arranque_no_filtran_la_clave(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "clave-sintetica-de-prueba-solo-tests"
    app = create_app(_settings(tmp_path, opencode_api_key=secreto))

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

    salida = capsys.readouterr()
    assert secreto not in salida.out
    assert secreto not in salida.err
    lineas = [linea for linea in salida.out.splitlines() if linea.strip()]
    assert lineas, "el arranque debe emitir logs estructurados"
    for linea in lineas:
        assert isinstance(json.loads(linea), dict)


def test_error_interno_redacta_la_clave_en_logs_y_respuesta(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secreto = "clave-sintetica-de-prueba-solo-tests"
    app = create_app(_settings(tmp_path, opencode_api_key=secreto))

    @app.get("/prueba/falla")
    def _falla() -> None:
        raise RuntimeError(f"falla simulada con {secreto}")

    with TestClient(app, raise_server_exceptions=False) as client:
        respuesta = client.get("/prueba/falla")

    assert respuesta.status_code == 500
    assert respuesta.json()["codigo"] == "error_interno"
    assert secreto not in respuesta.text

    salida = capsys.readouterr()
    assert secreto not in salida.out
    assert secreto not in salida.err
    lineas = [json.loads(linea) for linea in salida.out.splitlines() if linea.strip()]
    assert any(entrada.get("mensaje") == "error_interno" for entrada in lineas)
