"""Costura UI (Jinja2) de la aprobación humana y el Snapshot aprobado (ticket 07)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_revision import (
    OPERADOR,
    preparar_legajo,
)
from ayudas_verificacion import gt_limpio, mutar_campo
from docagent.revision import obtener_snapshot_aprobado


def _detalle_api(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _html(client: TestClient, legajo_id: str) -> str:
    respuesta = client.get(f"/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    assert "text/html" in respuesta.headers["content-type"]
    return respuesta.text


def test_ui_boton_aprobar_visible_solo_en_listo_para_aprobacion_con_confirmacion(
    tmp_path: Path,
) -> None:
    gt_malo = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    revision = preparar_legajo(tmp_path / "revision", gt_malo)
    with TestClient(revision.app) as client:
        html_revision = _html(client, revision.legajo_id)
        assert "requiere_revision" in html_revision
        assert f'action="/ui/legajos/{revision.legajo_id}/aprobar"' not in html_revision
        assert "Aprobar Legajo" not in html_revision
        assert f'action="/ui/legajos/{revision.legajo_id}/rechazar"' in html_revision
        assert "Rechazar legajo" in html_revision
        assert OPERADOR in html_revision
        assert "solo datos sintéticos" in html_revision.lower()

    listo = preparar_legajo(tmp_path / "listo", gt_limpio())
    with TestClient(listo.app) as client:
        html_listo = _html(client, listo.legajo_id)
        assert "listo_para_aprobacion" in html_listo
        assert f'action="/ui/legajos/{listo.legajo_id}/aprobar"' in html_listo
        assert 'method="post"' in html_listo
        assert "onsubmit=\"return confirm(" in html_listo
        assert "Aprobar Legajo" in html_listo
        assert f'action="/ui/legajos/{listo.legajo_id}/rechazar"' in html_listo
        assert "Rechazar legajo" in html_listo
        assert OPERADOR in html_listo
        assert "solo datos sintéticos" in html_listo.lower()


def test_ui_aprobar_redirige_y_muestra_resumen_de_snapshot_sin_acciones_de_revision(
    tmp_path: Path,
) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    with TestClient(caso.app) as client:
        respuesta = client.post(
            f"/ui/legajos/{caso.legajo_id}/aprobar", follow_redirects=False
        )
        assert respuesta.status_code == 303, respuesta.text
        assert respuesta.headers["location"] == f"/legajos/{caso.legajo_id}"

        detalle = _detalle_api(client, caso.legajo_id)
        assert detalle["estado"] == "aprobado"
        snapshot = detalle["snapshot"]
        assert snapshot is not None
        assert snapshot["version"] == 1
        assert snapshot["aprobado_por"] == OPERADOR
        persistido = obtener_snapshot_aprobado(caso.servicios.db, caso.legajo_id)
        assert persistido is not None
        assert persistido.hash_contenido == snapshot["hash_contenido"]

        html = _html(client, caso.legajo_id)
        assert "aprobado" in html
        assert "Snapshot aprobado" in html
        assert "Versión" in html
        assert snapshot["hash_contenido"] in html
        assert OPERADOR in html
        assert snapshot["aprobado_por"] in html
        assert "2026-03-10 09:30:00 UTC" in html
        assert "solo datos sintéticos" in html.lower()
        assert f'action="/ui/legajos/{caso.legajo_id}/aprobar"' not in html
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' not in html
        assert "/resolver" not in html
        assert "Rechazar legajo" not in html
        assert "Aprobar Legajo" not in html


def test_ui_aprobar_en_estado_invalido_existente_y_segunda_vez_es_409_o_404_html(
    tmp_path: Path,
) -> None:
    gt_malo = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    revision = preparar_legajo(tmp_path / "revision", gt_malo)
    with TestClient(revision.app) as client:
        en_revision = client.post(
            f"/ui/legajos/{revision.legajo_id}/aprobar", follow_redirects=False
        )
        assert en_revision.status_code == 409
        assert "text/html" in en_revision.headers["content-type"]
        assert "No se pudo completar la acción" in en_revision.text
        assert f"Legajo {revision.legajo_id}" in en_revision.text
        assert _detalle_api(client, revision.legajo_id)["estado"] == "requiere_revision"
        assert obtener_snapshot_aprobado(revision.servicios.db, revision.legajo_id) is None

    listo = preparar_legajo(tmp_path / "listo", gt_limpio())
    with TestClient(listo.app) as client:
        aprobado = client.post(
            f"/ui/legajos/{listo.legajo_id}/aprobar", follow_redirects=False
        )
        assert aprobado.status_code == 303
        repetido = client.post(
            f"/ui/legajos/{listo.legajo_id}/aprobar", follow_redirects=False
        )
        assert repetido.status_code == 409
        assert "text/html" in repetido.headers["content-type"]
        assert "No se pudo completar la acción" in repetido.text
        assert _detalle_api(client, listo.legajo_id)["estado"] == "aprobado"
        with listo.servicios.db.lectura() as con:
            total = con.execute(
                "SELECT COUNT(*) AS total FROM snapshots_aprobados WHERE legajo_id = ?",
                (listo.legajo_id,),
            ).fetchone()
        assert total is not None and int(total["total"]) == 1

        inexistente = client.post("/ui/legajos/no-existe/aprobar", follow_redirects=False)
        assert inexistente.status_code == 404
        assert "text/html" in inexistente.headers["content-type"]
        assert "no existe" in inexistente.text.lower()


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
