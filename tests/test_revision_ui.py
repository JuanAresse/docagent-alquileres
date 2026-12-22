"""Costura UI (Jinja2) de la Bandeja de excepciones y la revisión humana (ticket 06)."""

from __future__ import annotations

import html as html_lib
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ayudas_revision import (
    OPERADOR,
    campo_de,
    crear_app_revision,
    documento_id_de,
    excepcion_de,
    fijar_fixtures_proveedor,
    poner_ocr_etiquetado,
    preparar_legajo,
    sembrar_legajo,
)
from ayudas_verificacion import (
    gt_limpio,
    mutar_campo,
    quitar_tipo_documento,
)
from docagent.revision import obtener_resoluciones


def _detalle_api(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _preparar_discrepancia_fecha_emision(tmp_path: Path) -> Any:
    gt = gt_limpio()
    return preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(gt, fixtures, ["recibo"]),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt, fixtures, valores={("recibo", "fecha_emision"): "05/07/2026"}
        ),
    )


# ------------------------------------------------------------------ bandeja


def test_bandeja_lista_legajos_con_conteos_filtra_y_prioriza_requiere_revision(
    tmp_path: Path,
) -> None:
    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        db = app.state.servicios.db
        sembrar_legajo(
            db,
            "legajo-listo",
            "listo_para_aprobacion",
            documentos=2,
            abiertas=0,
            fecha_recepcion="2026-03-10T09:31:00.000000Z",
        )
        sembrar_legajo(
            db,
            "legajo-revision",
            "requiere_revision",
            documentos=3,
            abiertas=2,
            fecha_recepcion="2026-03-10T09:30:00.000000Z",
        )
        sembrar_legajo(
            db,
            "legajo-ingresado",
            "ingresado",
            documentos=1,
            abiertas=0,
            fecha_recepcion="2026-03-10T09:32:00.000000Z",
        )

        respuesta = client.get("/")
        assert respuesta.status_code == 200, respuesta.text
        assert "text/html" in respuesta.headers["content-type"]
        html = respuesta.text
        assert "Bandeja de excepciones" in html
        assert "solo datos sintéticos" in html.lower()
        assert "no cargar documentos reales" in html.lower()
        assert 'action="/ui/legajos"' in html
        assert 'enctype="multipart/form-data"' in html
        assert 'name="archivos"' in html
        # Enlaces al detalle de cada legajo.
        for legajo_id in ("legajo-revision", "legajo-listo", "legajo-ingresado"):
            assert f'href="/legajos/{legajo_id}"' in html
        # requiere_revision se muestra primero.
        assert html.index('href="/legajos/legajo-revision"') < html.index(
            'href="/legajos/legajo-listo"'
        )
        assert html.index('href="/legajos/legajo-listo"') < html.index(
            'href="/legajos/legajo-ingresado"'
        )
        # Conteo de Excepciones abiertas y fecha de recepción visibles por legajo.
        fila_revision = html[html.index('href="/legajos/legajo-revision"') :]
        fila_revision = fila_revision[: fila_revision.index("</tr>")]
        assert "requiere_revision" in fila_revision
        assert ">2<" in fila_revision
        assert "2026-03-10 09:30:00 UTC" in fila_revision
        assert "legajo-ingresado" not in fila_revision

        filtrada = client.get("/", params={"estado": "requiere_revision"})
        assert filtrada.status_code == 200
        html_filtrado = filtrada.text
        assert 'href="/legajos/legajo-revision"' in html_filtrado
        assert 'href="/legajos/legajo-listo"' not in html_filtrado
        assert 'href="/legajos/legajo-ingresado"' not in html_filtrado
        assert "requiere_revision" in html_filtrado

        filtrada_listo = client.get("/", params={"estado": "listo_para_aprobacion"})
        assert filtrada_listo.status_code == 200
        assert 'href="/legajos/legajo-listo"' in filtrada_listo.text
        assert 'href="/legajos/legajo-revision"' not in filtrada_listo.text

        invalida = client.get("/", params={"estado": "no-existe"})
        assert invalida.status_code == 422
        assert "text/html" in invalida.headers["content-type"]
        assert "estado" in invalida.text.lower()


# ------------------------------------------------------------------- detalle


def test_detalle_muestra_documentos_campos_evidencia_confianza_candidatos_y_operador(
    tmp_path: Path,
) -> None:
    gt = gt_limpio()
    caso = preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(gt, fixtures, ["recibo"]),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt, fixtures, valores={("recibo", "fecha_emision"): "05/07/2026"}
        ),
    )

    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        respuesta = client.get(f"/legajos/{caso.legajo_id}")
        assert respuesta.status_code == 200, respuesta.text
        assert "text/html" in respuesta.headers["content-type"]
        html = respuesta.text

        assert f"Legajo {caso.legajo_id}" in html
        assert caso.legajo_id in html
        assert "requiere_revision" in html
        assert OPERADOR in html
        assert "Fecha de referencia" in html
        assert "2026-07-18" in html
        assert "solo datos sintéticos" in html.lower()

        # Documentos con Procedencia (Operador), tipo y calidad.
        for documento in detalle["documentos"]:
            assert documento["nombre_original"] in html
            assert documento["operador"] == OPERADOR
        assert "<th>Operador</th>" in html
        assert "recibo_sueldo" in html
        assert "contrato_alquiler" in html
        assert "dni" in html
        assert "legible" in html

        # Campos extraídos: valor, Confianza, Evidencia (documento, página, fragmento, bbox)
        # y candidatos en conflicto.
        recibo_id = documento_id_de(detalle, "recibo_sueldo")
        campo = campo_de(detalle, recibo_id, "fecha_emision")
        assert campo["candidatos"] == {"proveedor": "2026-07-05", "ocr": "2026-07-10"}
        assert campo["evidencia"]["fragmento"] == "10 de julio de 2026"
        assert "fecha_emision" in html
        assert "10 de julio de 2026" in html
        assert campo["evidencia"]["fragmento"] in html
        assert "página 1" in html
        assert "recibo_sueldo.pdf" in html
        assert "confianza" in html.lower()
        assert "baja" in html
        assert "alta" in html  # campos con confianza alta u OCR coincidente
        assert "proveedor" in html and "ocr" in html
        assert "2026-07-05" in html and "2026-07-10" in html
        assert "discrepancia_fuentes" in html

        # Hallazgos y Excepciones con explicación, regla, estado y valores comparados.
        texto_visible = html_lib.unescape(html)
        excepcion = excepcion_de(detalle, "R10_confianza_minima")
        assert excepcion["explicacion"] in texto_visible
        assert "R10_confianza_minima" in html
        assert excepcion["estado"] in html
        assert excepcion["version_reglas"] == "reglas@1"
        assert all(h["version_reglas"] == "reglas@1" for h in detalle["hallazgos"])
        assert "Versión de reglas" in html
        assert "reglas@1" in html
        assert "valores comparados" in html.lower()

        # Formulario asignar_valor para R10: candidatos como opciones, texto para
        # corregir, motivo obligatorio y referencia oculta (una sola referencia).
        assert (
            f'action="/ui/legajos/{caso.legajo_id}/excepciones/{excepcion["id"]}/resolver"'
            in html
        )
        assert 'value="asignar_valor"' in html
        assert 'type="hidden"' in html
        assert f'name="documento_id" value="{recibo_id}"' in html
        assert 'name="campo" value="fecha_emision"' in html
        assert 'name="valor_candidato"' in html
        assert 'value="2026-07-10"' in html
        assert 'name="valor"' in html
        assert 'name="motivo"' in html
        assert "Aceptar con justificación" not in html  # R10 no admite waiver
        assert (
            f'action="/ui/legajos/{caso.legajo_id}/rechazar"' in html
        )
        assert "Rechazar legajo" in html


def test_detalle_muestra_evidencia_con_bbox_y_formulario_waiver_para_r06(
    tmp_path: Path,
) -> None:
    gt = gt_limpio()
    gt = mutar_campo(gt, "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)
    # Agregar bbox a la evidencia de un campo directo en la base para verificar su render.
    recibo_id = documento_id_de(
        _detalle_api_con_app(caso), "recibo_sueldo"
    )
    with caso.servicios.db.transaccion() as con:
        con.execute(
            "UPDATE campos_extraidos SET evidencia_json = ? "
            "WHERE legajo_id = ? AND documento_id = ? AND campo = 'fecha_emision'",
            (
                '{"pagina":1,"fragmento":"10 de julio de 2026","bbox":[10.0,20.0,30.0,40.0]}',
                caso.legajo_id,
                recibo_id,
            ),
        )

    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        excepcion = excepcion_de(detalle, "R06_ingreso_minimo")
        respuesta = client.get(f"/legajos/{caso.legajo_id}")
        assert respuesta.status_code == 200, respuesta.text
        html = respuesta.text
        assert "10 de julio de 2026" in html
        assert "bbox" in html.lower()
        assert "10.0, 20.0, 30.0, 40.0" in html or "10, 20, 30, 40" in html
        assert (
            f'action="/ui/legajos/{caso.legajo_id}/excepciones/{excepcion["id"]}/resolver"'
            in html
        )
        assert 'value="aceptar_justificada"' in html
        assert "Aceptar con justificación" in html
        assert 'value="asignar_valor"' not in html  # R06 no admite asignar valor
        assert 'name="motivo"' in html
        assert "Rechazar legajo" in html


def _detalle_api_con_app(caso: Any) -> dict[str, Any]:
    with TestClient(caso.app) as client:
        return _detalle_api(client, caso.legajo_id)


def test_detalle_r01_solo_muestra_rechazo_y_oculta_acciones_fuera_de_revision(
    tmp_path: Path,
) -> None:
    gt = quitar_tipo_documento(gt_limpio(), "recibo_sueldo")
    caso = preparar_legajo(tmp_path / "r01", gt)
    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        excepcion = excepcion_de(detalle, "R01_paquete_completo")
        html = client.get(f"/legajos/{caso.legajo_id}").text
        assert "R01_paquete_completo" in html
        inicio = html.index(f"Excepción {excepcion['id']} —")
        fin = html.index("</article>", inicio)
        articulo_r01 = html[inicio:fin]
        assert "solo se puede rechazar el Legajo" in articulo_r01
        assert f"/excepciones/{excepcion['id']}/resolver" not in html
        assert "Aceptar con justificación" not in articulo_r01
        assert 'value="asignar_valor"' not in articulo_r01
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' in html

    # En rechazado el detalle sigue consultable pero sin acciones.
    with TestClient(caso.app) as client:
        rechazo = client.post(
            f"/ui/legajos/{caso.legajo_id}/rechazar",
            data={"motivo": "Falta recibo de sueldo"},
            follow_redirects=False,
        )
        assert rechazo.status_code == 303
        assert rechazo.headers["location"] == f"/legajos/{caso.legajo_id}"
        detalle_rechazado = _detalle_api(client, caso.legajo_id)
        assert detalle_rechazado["estado"] == "rechazado"
        html_rechazado = client.get(f"/legajos/{caso.legajo_id}").text
        assert "rechazado" in html_rechazado
        assert "solo se puede rechazar el Legajo" not in html_rechazado
        assert "/resolver" not in html_rechazado
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' not in html_rechazado
        assert "rechazo es terminal" in html_rechazado

    # En listo_para_aprobacion no hay acciones de excepción pero sí se puede rechazar.
    listo = preparar_legajo(tmp_path / "listo", gt_limpio())
    with TestClient(listo.app) as client:
        html_listo = client.get(f"/legajos/{listo.legajo_id}").text
        assert "listo_para_aprobacion" in html_listo
        assert "/resolver" not in html_listo
        assert f'action="/ui/legajos/{listo.legajo_id}/rechazar"' in html_listo


# --------------------------------------------------------- POST UI y errores


def test_ui_resolver_asignar_candidato_redirige_y_actualiza_detalle(tmp_path: Path) -> None:
    caso = _preparar_discrepancia_fecha_emision(tmp_path)
    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        excepcion = excepcion_de(detalle, "R10_confianza_minima")
        recibo_id = documento_id_de(detalle, "recibo_sueldo")
        url = f"/ui/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver"

        respuesta = client.post(
            url,
            data={
                "accion": "asignar_valor",
                "documento_id": str(recibo_id),
                "campo": "fecha_emision",
                "valor_candidato": "2026-07-10",
                "valor": "",
                "motivo": "El OCR muestra 10/07/2026",
            },
            follow_redirects=False,
        )
        assert respuesta.status_code == 303, respuesta.text
        assert respuesta.headers["location"] == f"/legajos/{caso.legajo_id}"

        html = client.get(f"/legajos/{caso.legajo_id}").text
        assert "listo_para_aprobacion" in html
        assert "Aceptar con justificación" not in html
        assert "/resolver" not in html
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' in html
        detalle_final = _detalle_api(client, caso.legajo_id)
        assert detalle_final["estado"] == "listo_para_aprobacion"
        assert campo_de(detalle_final, recibo_id, "fecha_emision")["valor"] == "2026-07-10"
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion.value == "asignar_valor"
        assert resolucion.motivo == "El OCR muestra 10/07/2026"
        assert resolucion.operador == OPERADOR


def test_ui_resolver_aceptar_justificada_y_rechazar_redirigen(tmp_path: Path) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)
    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        excepcion = excepcion_de(detalle, "R06_ingreso_minimo")
        url = f"/ui/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver"

        rechazo_vacio = client.post(
            f"/ui/legajos/{caso.legajo_id}/rechazar",
            data={"motivo": "   "},
            follow_redirects=False,
        )
        assert rechazo_vacio.status_code == 422
        assert "text/html" in rechazo_vacio.headers["content-type"]
        assert "motivo" in rechazo_vacio.text.lower()
        assert "obligatorio" in rechazo_vacio.text.lower()
        assert "R06_ingreso_minimo" in rechazo_vacio.text
        assert _detalle_api(client, caso.legajo_id)["estado"] == "requiere_revision"
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []

        respuesta = client.post(
            url,
            data={
                "accion": "aceptar_justificada",
                "motivo": "Garante declarado",
            },
            follow_redirects=False,
        )
        assert respuesta.status_code == 303, respuesta.text
        assert respuesta.headers["location"] == f"/legajos/{caso.legajo_id}"
        detalle_final = _detalle_api(client, caso.legajo_id)
        assert detalle_final["estado"] == "listo_para_aprobacion"
        html = client.get(f"/legajos/{caso.legajo_id}").text
        assert "listo_para_aprobacion" in html
        assert "/resolver" not in html
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' in html
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion.value == "aceptar_justificada"
        assert resolucion.motivo == "Garante declarado"

        rechazo = client.post(
            f"/ui/legajos/{caso.legajo_id}/rechazar",
            data={"motivo": "Desistió el postulante"},
            follow_redirects=False,
        )
        assert rechazo.status_code == 303
        assert rechazo.headers["location"] == f"/legajos/{caso.legajo_id}"
        assert _detalle_api(client, caso.legajo_id)["estado"] == "rechazado"
        html_final = client.get(f"/legajos/{caso.legajo_id}").text
        assert "rechazado" in html_final
        assert "/resolver" not in html_final
        assert f'action="/ui/legajos/{caso.legajo_id}/rechazar"' not in html_final
        assert len(obtener_resoluciones(caso.servicios.db, caso.legajo_id)) == 2


def test_ui_errores_de_resolucion_rerenderizan_detalle_con_mensaje_legible(
    tmp_path: Path,
) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)
    with TestClient(caso.app) as client:
        detalle = _detalle_api(client, caso.legajo_id)
        excepcion = excepcion_de(detalle, "R06_ingreso_minimo")
        url = f"/ui/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver"

        accion_invalida = client.post(
            url,
            data={"accion": "asignar_valor", "motivo": "Intento", "valor": "640000.00"},
            follow_redirects=False,
        )
        assert accion_invalida.status_code == 422
        assert "text/html" in accion_invalida.headers["content-type"]
        assert "no se admite" in accion_invalida.text.lower()
        assert "R06_ingreso_minimo" in accion_invalida.text
        assert f"Legajo {caso.legajo_id}" in accion_invalida.text

        sin_motivo = client.post(
            url,
            data={"accion": "aceptar_justificada", "motivo": "   "},
            follow_redirects=False,
        )
        assert sin_motivo.status_code == 422
        assert "motivo" in sin_motivo.text.lower()
        assert "obligatorio" in sin_motivo.text.lower()
        assert f"Legajo {caso.legajo_id}" in sin_motivo.text

        inexistente = client.post(
            f"/ui/legajos/{caso.legajo_id}/excepciones/999999/resolver",
            data={"accion": "aceptar_justificada", "motivo": "Motivo"},
            follow_redirects=False,
        )
        assert inexistente.status_code == 404
        assert "text/html" in inexistente.headers["content-type"]
        assert "no existe" in inexistente.text.lower()

        assert _detalle_api(client, caso.legajo_id)["estado"] == "requiere_revision"
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []

        # Legajo rechazado: el POST de resolución directo responde 409 HTML.
        rechazo = client.post(
            f"/ui/legajos/{caso.legajo_id}/rechazar",
            data={"motivo": "Cierro"},
            follow_redirects=False,
        )
        assert rechazo.status_code == 303
        cerrada = client.post(
            url,
            data={"accion": "aceptar_justificada", "motivo": "Tarde"},
            follow_redirects=False,
        )
        assert cerrada.status_code == 409
        assert "text/html" in cerrada.headers["content-type"]
        assert "rechazado" in cerrada.text.lower()


def test_ui_detalle_inexistente_responde_404_html(tmp_path: Path) -> None:
    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        respuesta = client.get("/legajos/no-existe")
    assert respuesta.status_code == 404
    assert "text/html" in respuesta.headers["content-type"]
    assert "no existe" in respuesta.text.lower()
    assert 'href="/"' in respuesta.text


if __name__ == "__main__":  # pragma: no cover
    import pytest

    pytest.main([__file__])
