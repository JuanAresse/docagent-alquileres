"""API de Auditoría por Legajo: línea de tiempo e integridad de la cadena."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ayudas_recepcion import reloj_fijo, url_sqlite
from conftest import RAIZ_REPO
from docagent.api import create_app
from docagent.config import Settings
from docagent.db import BaseDatos
from docagent.seed import sembrar_demo

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        db_url=url_sqlite(tmp_path / "var" / "docagent.db"),
        data_dir=tmp_path / "var" / "datos",
        proveedor="falso",
        ocr="falso",
    )


def _sembrar_y_app(tmp_path: Path) -> Any:
    settings = _settings(tmp_path)
    sembrar_demo(settings, dataset_dir=RAIZ_DATASET, reloj=reloj_fijo())
    return create_app(settings, reloj=reloj_fijo())


def test_auditoria_devuelve_eventos_encadenados_e_integridad_valida(tmp_path: Path) -> None:
    app = _sembrar_y_app(tmp_path)
    with TestClient(app) as client:
        respuesta = client.get("/api/legajos/demo-limpio/auditoria")
        assert respuesta.status_code == 200, respuesta.text
        eventos = respuesta.json()
        assert isinstance(eventos, list) and len(eventos) >= 10
        assert [evento["secuencia"] for evento in eventos] == list(
            range(1, len(eventos) + 1)
        )
        assert eventos[0]["hash_anterior"] is None
        for anterior, actual in itertools.pairwise(eventos):
            assert actual["hash_anterior"] == anterior["hash_evento"]
        for evento in eventos:
            assert evento["legajo_id"] == "demo-limpio"
            assert len(evento["hash_evento"]) == 64
            assert isinstance(evento["payload"], dict)
            assert evento["ocurrido_en"]
        tipos = {evento["tipo_evento"] for evento in eventos}
        assert {
            "legajo_recibido",
            "documento_registrado",
            "procesamiento_iniciado",
            "paso_iniciado",
            "documento_clasificado",
            "documento_extraido",
            "paso_completado",
        } <= tipos

        integridad_resp = client.get("/api/legajos/demo-limpio/auditoria/integridad")
        assert integridad_resp.status_code == 200, integridad_resp.text
        integridad = integridad_resp.json()
        assert integridad == {
            "legajo_id": "demo-limpio",
            "valido": True,
            "cantidad_eventos": len(eventos),
            "motivo": None,
            "detalle": integridad["detalle"],
        }
        assert isinstance(integridad["detalle"], str)


def test_auditoria_de_legajo_inexistente_responde_404(tmp_path: Path) -> None:
    app = _sembrar_y_app(tmp_path)
    with TestClient(app) as client:
        for ruta in (
            "/api/legajos/no-existe/auditoria",
            "/api/legajos/no-existe/auditoria/integridad",
        ):
            respuesta = client.get(ruta)
            assert respuesta.status_code == 404, respuesta.text
            assert respuesta.json()["codigo"] == "legajo_no_encontrado"


def test_integridad_via_api_detecta_un_evento_alterado(tmp_path: Path) -> None:
    app = _sembrar_y_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/legajos/demo-limpio/auditoria/integridad").json()[
            "valido"
        ] is True
        db: BaseDatos = app.state.servicios.db
        with db.transaccion() as con:
            con.execute("DROP TRIGGER eventos_auditoria_sin_update")
            con.execute(
                "UPDATE eventos_auditoria SET payload_json = ? "
                "WHERE legajo_id = ? AND secuencia = 2",
                ('{"alterado":true}', "demo-limpio"),
            )

        respuesta = client.get("/api/legajos/demo-limpio/auditoria/integridad")
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["valido"] is False
        assert cuerpo["motivo"] == "hash_no_coincide"
        assert cuerpo["legajo_id"] == "demo-limpio"
