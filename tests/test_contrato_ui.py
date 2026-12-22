"""Costura UI (Jinja2) de la Generación del Contrato generado (ticket 08)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_contrato import (
    OPERADOR,
    contenido_snapshot_fijo,
    preparar_aprobado,
)
from ayudas_revision import preparar_legajo
from ayudas_verificacion import gt_limpio
from docagent.contrato import VERSION_PLANTILLA, ConvertidorPdfFalso, obtener_contratos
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


def test_ui_boton_generar_contrato_visible_solo_en_aprobado_con_confirmacion(
    tmp_path: Path,
) -> None:
    listo = preparar_legajo(tmp_path / "listo", gt_limpio())
    with TestClient(listo.app) as client:
        html_listo = _html(client, listo.legajo_id)
        assert "listo_para_aprobacion" in html_listo
        assert f'action="/ui/legajos/{listo.legajo_id}/contrato"' not in html_listo
        assert "Generar contrato" not in html_listo

    caso = preparar_aprobado(tmp_path / "aprobado")
    with TestClient(caso.app) as client:
        html = _html(client, caso.legajo_id)
        assert "aprobado" in html
        assert f'action="/ui/legajos/{caso.legajo_id}/contrato"' in html
        assert 'method="post"' in html
        assert 'onsubmit="return confirm(' in html
        assert "Generar contrato" in html
        assert "Contrato generado" not in html
        assert "Snapshot aprobado" in html
        assert OPERADOR in html
        assert "solo datos sintéticos" in html.lower()
        assert f'action="/ui/legajos/{caso.legajo_id}/aprobar"' not in html
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' not in html
        assert "Rechazar legajo" not in html
        assert "Aprobar Legajo" not in html


def test_ui_generar_contrato_redirige_y_muestra_tarjeta_con_metadatos_y_descargas(
    tmp_path: Path,
) -> None:
    caso = preparar_aprobado(tmp_path)
    with TestClient(caso.app) as client:
        respuesta = client.post(
            f"/ui/legajos/{caso.legajo_id}/contrato", follow_redirects=False
        )
        assert respuesta.status_code == 303, respuesta.text
        assert respuesta.headers["location"] == f"/legajos/{caso.legajo_id}"

        detalle = _detalle_api(client, caso.legajo_id)
        assert detalle["estado"] == "contrato_generado"
        contrato = detalle["contratos"][0]
        snapshot = detalle["snapshot"]
        assert snapshot is not None
        assert caso.convertidor.total_llamadas == 1

        html = _html(client, caso.legajo_id)
        assert "Contrato generado" in html
        assert "Versión" in html
        assert VERSION_PLANTILLA in html
        assert contrato["snapshot_hash"] in html
        assert snapshot["hash_contenido"] == contrato["snapshot_hash"]
        assert contrato["docx_sha256"] in html
        assert contrato["pdf_sha256"] in html
        assert OPERADOR in html
        assert "2026-03-10 09:30:00 UTC" in html
        assert f'href="/api/legajos/{caso.legajo_id}/contrato/1/docx"' in html
        assert f'href="/api/legajos/{caso.legajo_id}/contrato/1/pdf"' in html
        assert "Descargar DOCX" in html
        assert "Descargar PDF" in html
        assert "Snapshot aprobado" in html
        assert "solo datos sintéticos" in html.lower()
        # Tras generar, el botón/formulario de generación desaparece.
        assert f'action="/ui/legajos/{caso.legajo_id}/contrato"' not in html
        assert "Generar contrato" not in html

        # Un segundo POST UI en contrato_generado es idempotente: 303 sin regenerar.
        repetido = client.post(
            f"/ui/legajos/{caso.legajo_id}/contrato", follow_redirects=False
        )
        assert repetido.status_code == 303
        assert caso.convertidor.total_llamadas == 1
        assert len(obtener_contratos(caso.servicios.db, caso.legajo_id)) == 1


def test_ui_generar_contrato_errores_409_404_422_y_500_se_renderizan_en_html(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listo = preparar_legajo(tmp_path / "listo", gt_limpio())
    with TestClient(listo.app) as client:
        invalido = client.post(
            f"/ui/legajos/{listo.legajo_id}/contrato", follow_redirects=False
        )
        assert invalido.status_code == 409, invalido.text
        assert "text/html" in invalido.headers["content-type"]
        assert "No se pudo completar la acción" in invalido.text
        assert f"Legajo {listo.legajo_id}" in invalido.text
        assert _detalle_api(client, listo.legajo_id)["estado"] == "listo_para_aprobacion"
        assert obtener_contratos(listo.servicios.db, listo.legajo_id) == []

        inexistente = client.post(
            "/ui/legajos/no-existe/contrato", follow_redirects=False
        )
        assert inexistente.status_code == 404
        assert "text/html" in inexistente.headers["content-type"]
        assert "no existe" in inexistente.text.lower()

    fallo = preparar_aprobado(
        tmp_path / "fallo", convertidor=ConvertidorPdfFalso(fallar_siempre=True)
    )
    with TestClient(fallo.app) as client:
        error_500 = client.post(
            f"/ui/legajos/{fallo.legajo_id}/contrato", follow_redirects=False
        )
        assert error_500.status_code == 500, error_500.text
        assert "text/html" in error_500.headers["content-type"]
        assert "No se pudo completar la acción" in error_500.text
        assert "Falla simulada del conversor PDF" in error_500.text
        assert _detalle_api(client, fallo.legajo_id)["estado"] == "aprobado"
        assert obtener_contratos(fallo.servicios.db, fallo.legajo_id) == []

        fallo.convertidor.fallar_siempre = False
        recuperado = client.post(
            f"/ui/legajos/{fallo.legajo_id}/contrato", follow_redirects=False
        )
        assert recuperado.status_code == 303
        assert _detalle_api(client, fallo.legajo_id)["estado"] == "contrato_generado"

    import docagent.contrato.generador as modulo_generador

    faltante = preparar_aprobado(tmp_path / "faltante")
    snapshot = obtener_snapshot_aprobado(faltante.servicios.db, faltante.legajo_id)
    assert snapshot is not None
    base = contenido_snapshot_fijo()
    sin_dni = base.model_copy(
        update={
            "documentos": [
                documento
                for documento in base.documentos
                if documento.tipo != "dni"
            ]
        }
    )
    monkeypatch.setattr(
        modulo_generador,
        "obtener_snapshot_aprobado",
        lambda db, legajo_id: snapshot.model_copy(update={"contenido": sin_dni}),
    )
    with TestClient(faltante.app) as client:
        error_422 = client.post(
            f"/ui/legajos/{faltante.legajo_id}/contrato", follow_redirects=False
        )
        assert error_422.status_code == 422, error_422.text
        assert "text/html" in error_422.headers["content-type"]
        assert "No se pudo completar la acción" in error_422.text
        assert "numero_dni" in error_422.text
        assert _detalle_api(client, faltante.legajo_id)["estado"] == "aprobado"
        assert obtener_contratos(faltante.servicios.db, faltante.legajo_id) == []


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
