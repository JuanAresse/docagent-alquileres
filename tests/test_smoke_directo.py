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
    texto_progreso = "\n".join(lineas)
    assert "R10 sobre ingreso_neto" in texto_progreso
    assert "con candidatos proveedor/ocr" in texto_progreso
    # El progreso no imprime valores candidatos del documento.
    assert "3801193.20" not in texto_progreso
    assert "3726660.00" not in texto_progreso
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


def test_smoke_no_expone_el_cuerpo_crudo_en_errores_http_y_usa_codigo_y_mensaje(
    tmp_path: Path,
) -> None:
    import httpx

    from docagent.smoke import _exigir

    marcador_sensible = "VALOR-SENSIBLE-EN-CUERPO-123"
    respuesta = httpx.Response(
        500,
        json={"codigo": "error_interno", "mensaje": "Ocurrió un error interno."},
        text='{"codigo": "error_interno", "mensaje": "Ocurrió un error interno.", '
        '"eco": "' + marcador_sensible + '"}',
    )
    try:
        _exigir(respuesta, 200, "paso de prueba")
    except ErrorSmoke as exc:
        mensaje = str(exc)
    else:  # pragma: no cover
        raise AssertionError("_exigir debía fallar ante HTTP 500")
    assert "HTTP 500" in mensaje
    assert "error_interno" in mensaje
    assert "Ocurrió un error interno." in mensaje
    assert marcador_sensible not in mensaje

    no_json = httpx.Response(502, text=f"<html>{marcador_sensible}</html>")
    try:
        _exigir(no_json, 200, "paso de prueba")
    except ErrorSmoke as exc:
        mensaje_no_json = str(exc)
    assert "HTTP 502" in mensaje_no_json
    assert marcador_sensible not in mensaje_no_json
