"""Smoke E2E en modo directo contra ``TestClient`` con la app configurada por fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ayudas_recepcion import reloj_fijo, url_sqlite
from conftest import RAIZ_REPO
from docagent.api import create_app
from docagent.config import Settings
from docagent.contrato import ConvertidorPdfFalso
from docagent.seed import sembrar_demo
from docagent.smoke import ErrorSmoke, ejecutar_smoke_e2e

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "db_url": url_sqlite(tmp_path / "var" / "docagent.db"),
        "data_dir": tmp_path / "var" / "datos",
        "proveedor": "falso",
        "ocr": "falso",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def test_smoke_e2e_directo_contra_testclient_con_fixtures_del_seed(tmp_path: Path) -> None:
    settings_seed = _settings(tmp_path)
    resultado = sembrar_demo(
        settings_seed, dataset_dir=RAIZ_DATASET, reloj=reloj_fijo()
    )
    settings_app = _settings(
        tmp_path,
        fixtures_falso=resultado.fixtures_falso,
        fixtures_ocr=resultado.fixtures_ocr,
    )
    convertidor = ConvertidorPdfFalso()
    app = create_app(
        settings_app, reloj=reloj_fijo(), convertidor_pdf=convertidor
    )
    lineas: list[str] = []

    with TestClient(app) as client:
        resumen = ejecutar_smoke_e2e(
            client, dataset_dir=RAIZ_DATASET, progreso=lineas.append
        )

    assert resumen["salud"] is True
    assert resumen["ui"] is True
    assert resumen["integridad_auditoria"] is True
    legajos = resumen["legajos"]
    assert len(legajos) == 2
    discrepancia, limpio = legajos
    assert discrepancia["estado_antes_de_aprobar"] == "listo_para_aprobacion"
    assert discrepancia["paso_previo"].startswith("discrepancia (dev-003)")
    assert limpio["estado_antes_de_aprobar"] == "listo_para_aprobacion"
    assert limpio["paso_previo"].startswith("limpio (dev-004)")
    for legajo in legajos:
        assert legajo["estado_final"] == "contrato_generado"
        assert legajo["contrato_version"] == 1
        assert len(legajo["docx_sha256"]) == 64
        assert len(legajo["pdf_sha256"]) == 64
        assert legajo["docx_bytes"] > 1000
        assert legajo["pdf_bytes"] > 1000
        assert legajo["integridad_auditoria"] is True
        assert legajo["eventos_auditoria"] > 5
    assert any("ok discrepancia (dev-003)" in linea for linea in lineas)
    assert any("ok limpio (dev-004)" in linea for linea in lineas)
    assert convertidor.total_llamadas == 2
    # El resumen es JSON-serializable (lo imprime el script CLI).
    assert json.loads(json.dumps(resumen))["legajos"][0]["estado_final"] == "contrato_generado"


def test_smoke_e2e_falla_con_error_legible_si_la_app_no_tiene_fixtures(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    sembrar_demo(settings, dataset_dir=RAIZ_DATASET, reloj=reloj_fijo())
    # App sin DOCAGENT_FIXTURES_*: el ProveedorFalso no conoce los documentos del ZIP.
    app = create_app(settings, reloj=reloj_fijo(), convertidor_pdf=ConvertidorPdfFalso())
    with TestClient(app) as client:
        try:
            ejecutar_smoke_e2e(client, dataset_dir=RAIZ_DATASET)
        except ErrorSmoke as exc:
            mensaje = str(exc)
        else:  # pragma: no cover - el camino sin fixtures debe fallar
            raise AssertionError("El smoke debía fallar sin fixtures cargados en la app.")
    assert "discrepancia (dev-003)" in mensaje
    assert "requiere_revision" in mensaje or "R10_confianza_minima" in mensaje
