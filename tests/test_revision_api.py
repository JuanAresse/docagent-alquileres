"""Costura API de revisión humana (ticket 06): resolver, rechazar, listar, auditoría y logs."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_recepcion import MOMENTO_FIJO
from ayudas_revision import (
    OPERADOR,
    abiertas,
    campo_de,
    crear_app_revision,
    documento_id_de,
    excepcion_de,
    fijar_fixtures_proveedor,
    poner_ocr_etiquetado,
    preparar_legajo,
    procesador_del_caso,
    sembrar_legajo,
    subir_legajo,
    subir_y_procesar,
)
from ayudas_verificacion import (
    cambiar_documento,
    fixtures_para_gt,
    gt_limpio,
    mutar_campo,
    quitar_campo,
    quitar_tipo_documento,
)
from docagent.dominio import AccionResolucion
from docagent.proveedores import ProveedorFalso
from docagent.revision import obtener_resoluciones
from docagent.verificacion import obtener_waivers
from docagent.verificacion.config import ConfigReglas
from docagent.verificacion.modelos import Referencia


def _detalle(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _reglas_abiertas(detalle: dict[str, Any]) -> set[str]:
    return {excepcion["regla_id"] for excepcion in abiertas(detalle)}


def _resolver(
    client: TestClient, legajo_id: str, excepcion_id: int, cuerpo: dict[str, Any]
) -> Any:
    return client.post(
        f"/api/legajos/{legajo_id}/excepciones/{excepcion_id}/resolver", json=cuerpo
    )


def _rechazar(client: TestClient, legajo_id: str, cuerpo: dict[str, Any]) -> Any:
    return client.post(f"/api/legajos/{legajo_id}/rechazar", json=cuerpo)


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


def _preparar_discrepancia_doble(tmp_path: Path) -> Any:
    gt = gt_limpio()
    return preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(
            gt, fixtures, ["recibo", "contrato"]
        ),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt,
            fixtures,
            valores={
                ("recibo", "fecha_emision"): "05/07/2026",
                ("contrato", "fecha_inicio"): "10/07/2026",
            },
        ),
    )


# ------------------------------------------------- aceptar justificada (waiver)


def test_aceptar_justificada_r06_persiste_resolucion_y_waiver_y_deja_listo_sin_aprobar(
    tmp_path: Path,
) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        assert _reglas_abiertas(antes) == {"R06_ingreso_minimo"}
        excepcion = excepcion_de(antes, "R06_ingreso_minimo")
        assert excepcion["estado"] == "abierta"
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))

        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "  Aceptado con garante  "},
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "listo_para_aprobacion"
        assert despues["estado"] != "aprobado"
        assert _reglas_abiertas(despues) == set()

        por_id = {item["id"]: item for item in despues["excepciones"]}
        assert len(por_id) == 1
        assert por_id[excepcion["id"]]["estado"] == "resuelta"
        pasos = {paso["paso"]: paso for paso in despues["pasos"]}
        assert pasos["verificacion"]["estado"] == "completado"
        assert pasos["verificacion"]["intento"] == 2
        assert pasos["verificacion"]["resultado"]["waivers_aplicados"] == [
            "R06_ingreso_minimo"
        ]
        r06 = next(h for h in despues["hallazgos"] if h["regla_id"] == "R06_ingreso_minimo")
        assert r06["resultado"] == "conforme"
        assert r06["waiver_aplicado"] is True

        waivers = obtener_waivers(caso.servicios.db, caso.legajo_id)
        assert len(waivers) == 1
        assert waivers[0].regla_id == "R06_ingreso_minimo"
        assert waivers[0].motivo == "Aceptado con garante"
        assert waivers[0].operador == OPERADOR
        assert waivers[0].referencias == [
            Referencia.model_validate(referencia) for referencia in excepcion["referencias"]
        ]

        resoluciones = obtener_resoluciones(caso.servicios.db, caso.legajo_id)
        assert len(resoluciones) == 1
        resolucion = resoluciones[0]
        assert resolucion.accion is AccionResolucion.ACEPTAR_JUSTIFICADA
        assert resolucion.excepcion_id == excepcion["id"]
        assert resolucion.regla_id == "R06_ingreso_minimo"
        assert resolucion.motivo == "Aceptado con garante"
        assert resolucion.operador == OPERADOR
        assert resolucion.documento_id is None
        assert resolucion.campo is None
        assert resolucion.valor_anterior is None
        assert resolucion.valor_nuevo is None
        assert resolucion.creado_en == MOMENTO_FIJO

        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        nuevos = eventos[eventos_antes:]
        resueltos = [evento for evento in nuevos if evento.tipo_evento == "excepcion_resuelta"]
        assert len(resueltos) == 1
        assert resueltos[0].actor == OPERADOR
        payload = resueltos[0].payload
        assert set(payload) == {
            "resolucion_id",
            "excepcion_id",
            "regla_id",
            "accion",
            "documento_id",
            "campo",
            "waiver_id",
            "trace_id",
        }
        assert payload["resolucion_id"] == resolucion.id
        assert payload["excepcion_id"] == excepcion["id"]
        assert payload["regla_id"] == "R06_ingreso_minimo"
        assert payload["accion"] == "aceptar_justificada"
        assert payload["waiver_id"] == waivers[0].id
        assert payload["trace_id"] is None
        assert "Aceptado con garante" not in json.dumps(payload, ensure_ascii=False)
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True

        # El waiver se respeta también en otra pasada posterior (nueva config de reglas).
        procesador = procesador_del_caso(
            caso, config_reglas=ConfigReglas(factor_ingreso_minimo=Decimal("5"))
        )
        assert procesador.reverificar(caso.legajo_id).value == "listo_para_aprobacion"
        tras_factor = _detalle(client, caso.legajo_id)
        assert tras_factor["estado"] == "listo_para_aprobacion"
        assert _reglas_abiertas(tras_factor) == set()
        pasos_factor = {paso["paso"]: paso for paso in tras_factor["pasos"]}
        assert pasos_factor["verificacion"]["intento"] == 3
        r06_factor = next(
            h for h in tras_factor["hallazgos"] if h["regla_id"] == "R06_ingreso_minimo"
        )
        assert r06_factor["resultado"] == "conforme"
        assert r06_factor["waiver_aplicado"] is True
        assert r06_factor["valores_comparados"]["factor"] == "5"

        # Legajo en listo_para_aprobacion: procesar y resolver de nuevo responden 409.
        assert client.post(f"/api/legajos/{caso.legajo_id}/procesar").status_code == 409
        reintento = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Otra vez"},
        )
        assert reintento.status_code == 409
        assert reintento.json()["codigo"] == "transicion_invalida"
        assert len(obtener_resoluciones(caso.servicios.db, caso.legajo_id)) == 1


def test_waiver_sobre_c02_con_todos_los_campos_presentes_deja_listo(tmp_path: Path) -> None:
    gt = cambiar_documento(gt_limpio(), "dni_frente", calidad="borroso")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        assert _reglas_abiertas(antes) == {"C02_calidad_no_legible"}
        hallazgos = {h["regla_id"]: h for h in antes["hallazgos"]}
        assert hallazgos["R11_campo_requerido_faltante"]["resultado"] == "conforme"
        excepcion = excepcion_de(antes, "C02_calidad_no_legible")

        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Hay dni_dorso legible"},
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "listo_para_aprobacion"
        assert _reglas_abiertas(despues) == set()
        c02 = next(h for h in despues["hallazgos"] if h["regla_id"] == "C02_calidad_no_legible")
        assert c02["resultado"] == "conforme"
        assert c02["waiver_aplicado"] is True
        assert all(
            campo["valor"] is not None
            for campo in despues["campos"]
            if campo["causa_baja"] != "campo_ausente"
        )
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion is AccionResolucion.ACEPTAR_JUSTIFICADA
        assert resolucion.regla_id == "C02_calidad_no_legible"
        assert resolucion.documento_id is None
        assert resolucion.campo is None
        waivers = obtener_waivers(caso.servicios.db, caso.legajo_id)
        assert [waiver.regla_id for waiver in waivers] == ["C02_calidad_no_legible"]


# ------------------------------------------------------- asignar valor (R10/R11)


def test_asignar_valor_en_discrepancia_de_fuentes_elige_candidato_ocr_y_deja_listo(
    tmp_path: Path,
) -> None:
    caso = _preparar_discrepancia_fecha_emision(tmp_path)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        assert _reglas_abiertas(antes) == {"R10_confianza_minima"}
        recibo_id = documento_id_de(antes, "recibo_sueldo")
        campo_antes = campo_de(antes, recibo_id, "fecha_emision")
        assert campo_antes["valor"] == "2026-07-05"
        assert campo_antes["confianza"] == "baja"
        assert campo_antes["causa_baja"] == "discrepancia_fuentes"
        assert campo_antes["candidatos"] == {"proveedor": "2026-07-05", "ocr": "2026-07-10"}
        assert campo_antes["evidencia"] is not None
        excepcion = excepcion_de(antes, "R10_confianza_minima")
        assert excepcion["referencias"] == [
            {"documento_id": recibo_id, "campo": "fecha_emision"}
        ]
        llamadas_antes = caso.proveedor.total_llamadas

        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Prevalece el OCR",
                "valor": campo_antes["candidatos"]["ocr"],
            },
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "listo_para_aprobacion"
        assert despues["estado"] != "aprobado"
        assert _reglas_abiertas(despues) == set()
        assert caso.proveedor.total_llamadas == llamadas_antes

        campo_despues = campo_de(despues, recibo_id, "fecha_emision")
        assert campo_despues["valor"] == "2026-07-10"
        assert campo_despues["confianza"] == "alta"
        assert campo_despues["origen"] == "correccion_humana"
        assert campo_despues["causa_baja"] is None
        assert campo_despues["candidatos"] is None
        assert campo_despues["evidencia"] == campo_antes["evidencia"]
        por_id = {item["id"]: item for item in despues["excepciones"]}
        assert por_id[excepcion["id"]]["estado"] == "resuelta"

        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion is AccionResolucion.ASIGNAR_VALOR
        assert resolucion.regla_id == "R10_confianza_minima"
        assert resolucion.documento_id == recibo_id
        assert resolucion.campo == "fecha_emision"
        assert resolucion.valor_anterior == "2026-07-05"
        assert resolucion.valor_nuevo == "2026-07-10"
        assert resolucion.motivo == "Prevalece el OCR"
        assert resolucion.operador == OPERADOR

        eventos = [
            evento
            for evento in caso.servicios.auditoria.eventos(caso.legajo_id)
            if evento.tipo_evento == "excepcion_resuelta"
        ]
        assert len(eventos) == 1
        assert eventos[0].actor == OPERADOR
        assert eventos[0].payload["documento_id"] == recibo_id
        assert eventos[0].payload["campo"] == "fecha_emision"
        assert eventos[0].payload["waiver_id"] is None
        payload_json = json.dumps(eventos[0].payload, ensure_ascii=False)
        assert "2026-07-05" not in payload_json
        assert "2026-07-10" not in payload_json
        assert "Prevalece el OCR" not in payload_json
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True


def test_modo_en_proceso_conserva_reverificacion_inline_con_proveedor_cambiado(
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
    fixtures_prov, _fx_ocr = fixtures_para_gt(gt)
    fijar_fixtures_proveedor(
        gt, fixtures_prov, valores={("recibo", "fecha_emision"): "05/07/2026"}
    )
    proveedor_nuevo = ProveedorFalso(
        fixtures=fixtures_prov,
        modelo_clasificacion="modelo-nuevo",
        modelo_extraccion="modelo-nuevo",
    )
    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        excepcion = excepcion_de(antes, "R10_confianza_minima")
        llamadas_antes = caso.proveedor.total_llamadas
        caso.app.state.servicios = replace(caso.servicios, proveedor=proveedor_nuevo)

        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Prevalece el OCR",
                "valor": "2026-07-10",
            },
        )
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["estado"] != "aprobado"
        # Modelo distinto invalida Clasificación/Extracción: en en_proceso se
        # re-ejecutan inline con el Proveedor nuevo (comportamiento P3 intacto).
        assert proveedor_nuevo.total_llamadas > 0
        assert caso.proveedor.total_llamadas == llamadas_antes
        assert client.get(f"/api/legajos/{caso.legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_correccion_que_rompe_otras_reglas_sigue_requiere_revision_con_nuevas_excepciones(
    tmp_path: Path,
) -> None:
    gt = gt_limpio()
    caso = preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(
            gt,
            fixtures,
            ["recibo"],
            reemplazos={("recibo", "ingreso_neto"): "$ 100.000,00"},
        ),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt,
            fixtures,
            fragmentos={("recibo", "ingreso_neto"): "$ 100.000,00"},
        ),
    )

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        assert _reglas_abiertas(antes) == {"R10_confianza_minima"}
        recibo_id = documento_id_de(antes, "recibo_sueldo")
        campo_antes = campo_de(antes, recibo_id, "ingreso_neto")
        assert campo_antes["valor"] == "2476800.00"
        assert campo_antes["confianza"] == "baja"
        assert campo_antes["candidatos"] == {
            "proveedor": "2476800.00",
            "ocr": "100000.00",
        }
        excepcion = excepcion_de(antes, "R10_confianza_minima")
        assert excepcion["referencias"] == [
            {"documento_id": recibo_id, "campo": "ingreso_neto"}
        ]

        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo al valor del OCR",
                "valor": "100000.00",
            },
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "requiere_revision"
        assert despues["estado"] != "aprobado"
        assert _reglas_abiertas(despues) == {
            "R05_ingreso_declarado_vs_recibo",
            "R06_ingreso_minimo",
        }
        por_id = {item["id"]: item for item in despues["excepciones"]}
        assert por_id[excepcion["id"]]["estado"] == "resuelta"
        nuevas = abiertas(despues)
        assert all(item["intento"] == 2 for item in nuevas)
        hallazgos = {h["regla_id"]: h for h in despues["hallazgos"]}
        assert hallazgos["R10_confianza_minima"]["resultado"] == "conforme"
        assert hallazgos["R05_ingreso_declarado_vs_recibo"]["resultado"] == "discrepancia"
        assert hallazgos["R06_ingreso_minimo"]["resultado"] == "discrepancia"

        campo_despues = campo_de(despues, recibo_id, "ingreso_neto")
        assert campo_despues["valor"] == "100000.00"
        assert campo_despues["confianza"] == "alta"
        assert campo_despues["origen"] == "correccion_humana"
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.valor_anterior == "2476800.00"
        assert resolucion.valor_nuevo == "100000.00"


def test_asignar_valor_con_multiples_referencias_r10_resuelve_una_y_abre_la_restante(
    tmp_path: Path,
) -> None:
    caso = _preparar_discrepancia_doble(tmp_path)
    regla = "R10_confianza_minima"

    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        assert inicial["estado"] == "requiere_revision"
        assert _reglas_abiertas(inicial) == {regla}
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        contrato_id = documento_id_de(inicial, "contrato_alquiler")
        excepcion = excepcion_de(inicial, regla)
        coincidencias = {
            (referencia["documento_id"], referencia["campo"])
            for referencia in excepcion["referencias"]
        }
        assert coincidencias == {
            (recibo_id, "fecha_emision"),
            (contrato_id, "fecha_inicio"),
        }

        # Con varias referencias hay que indicar documento_id + campo.
        sin_referencia = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "asignar_valor", "motivo": "Corrijo", "valor": "2026-07-10"},
        )
        assert sin_referencia.status_code == 422
        assert sin_referencia.json()["codigo"] == "referencia_requerida"
        solo_campo = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo",
                "valor": "2026-07-10",
                "campo": "fecha_emision",
            },
        )
        assert solo_campo.status_code == 422
        assert solo_campo.json()["codigo"] == "referencia_requerida"
        par_ajeno = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo",
                "valor": "2026-07-10",
                "documento_id": contrato_id,
                "campo": "fecha_emision",
            },
        )
        assert par_ajeno.status_code == 422
        assert par_ajeno.json()["codigo"] == "referencia_invalida"
        assert _detalle(client, caso.legajo_id) == inicial
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []

        primera = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo emisión",
                "valor": "2026-07-10",
                "documento_id": recibo_id,
                "campo": "fecha_emision",
            },
        )
        assert primera.status_code == 200, primera.text
        tras_primera = primera.json()
        assert tras_primera["estado"] == "requiere_revision"
        assert _reglas_abiertas(tras_primera) == {regla}
        por_id = {item["id"]: item for item in tras_primera["excepciones"]}
        assert por_id[excepcion["id"]]["estado"] == "resuelta"
        nueva = excepcion_de(tras_primera, regla)
        assert nueva["id"] != excepcion["id"]
        assert nueva["intento"] == 2
        assert nueva["referencias"] == [{"documento_id": contrato_id, "campo": "fecha_inicio"}]

        # La excepción ya resuelta no se vuelve a resolver (aunque el legajo siga en revisión).
        cerrada = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "asignar_valor", "motivo": "Repito", "valor": "2026-07-10"},
        )
        assert cerrada.status_code == 409
        assert cerrada.json()["codigo"] == "excepcion_no_abierta"
        assert _detalle(client, caso.legajo_id) == tras_primera

        segunda = _resolver(
            client,
            caso.legajo_id,
            nueva["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo inicio",
                "valor": "2026-07-22",
                "documento_id": contrato_id,
                "campo": "fecha_inicio",
            },
        )
        assert segunda.status_code == 200, segunda.text
        final = segunda.json()
        assert final["estado"] == "listo_para_aprobacion"
        assert final["estado"] != "aprobado"
        assert _reglas_abiertas(final) == set()
        pasos = {paso["paso"]: paso for paso in final["pasos"]}
        assert pasos["verificacion"]["intento"] == 3
        estados = {item["id"]: item["estado"] for item in final["excepciones"]}
        assert estados[excepcion["id"]] == "resuelta"
        assert estados[nueva["id"]] == "resuelta"

        resoluciones = obtener_resoluciones(caso.servicios.db, caso.legajo_id)
        assert [(r.documento_id, r.campo) for r in resoluciones] == [
            (recibo_id, "fecha_emision"),
            (contrato_id, "fecha_inicio"),
        ]
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True


def test_asignar_valor_con_multiples_referencias_r11_resuelve_una_y_abre_la_restante(
    tmp_path: Path,
) -> None:
    base = gt_limpio()
    gt = quitar_campo(gt_limpio(), "recibo", "empleador")
    gt = quitar_campo(gt, "contrato", "inmueble_domicilio")
    caso = preparar_legajo(tmp_path, gt)
    regla = "R11_campo_requerido_faltante"
    valor_empleador = base["campos"]["recibo"]["empleador"]
    valor_inmueble = base["campos"]["contrato"]["inmueble_domicilio"]

    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        assert inicial["estado"] == "requiere_revision"
        assert _reglas_abiertas(inicial) == {regla}
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        contrato_id = documento_id_de(inicial, "contrato_alquiler")
        excepcion = excepcion_de(inicial, regla)
        assert {
            (referencia["documento_id"], referencia["campo"])
            for referencia in excepcion["referencias"]
        } == {(recibo_id, "empleador"), (contrato_id, "inmueble_domicilio")}

        primera = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Completo empleador",
                "valor": valor_empleador,
                "documento_id": recibo_id,
                "campo": "empleador",
            },
        )
        assert primera.status_code == 200, primera.text
        tras_primera = primera.json()
        assert tras_primera["estado"] == "requiere_revision"
        assert _reglas_abiertas(tras_primera) == {regla}
        por_id = {item["id"]: item for item in tras_primera["excepciones"]}
        assert por_id[excepcion["id"]]["estado"] == "resuelta"
        nueva = excepcion_de(tras_primera, regla)
        assert nueva["intento"] == 2
        assert nueva["referencias"] == [
            {"documento_id": contrato_id, "campo": "inmueble_domicilio"}
        ]
        campo_empleador = campo_de(tras_primera, recibo_id, "empleador")
        assert campo_empleador["valor"] == valor_empleador
        assert campo_empleador["confianza"] == "alta"
        assert campo_empleador["origen"] == "correccion_humana"
        assert campo_empleador["causa_baja"] is None
        assert campo_empleador["evidencia"] is None

        segunda = _resolver(
            client,
            caso.legajo_id,
            nueva["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Completo inmueble",
                "valor": valor_inmueble,
                "documento_id": contrato_id,
                "campo": "inmueble_domicilio",
            },
        )
        assert segunda.status_code == 200, segunda.text
        final = segunda.json()
        assert final["estado"] == "listo_para_aprobacion"
        assert final["estado"] != "aprobado"
        assert _reglas_abiertas(final) == set()
        assert len(final["excepciones"]) == 2
        assert all(item["estado"] == "resuelta" for item in final["excepciones"])
        campo_inmueble = campo_de(final, contrato_id, "inmueble_domicilio")
        assert campo_inmueble["valor"] == valor_inmueble
        assert campo_inmueble["origen"] == "correccion_humana"


# ------------------------------------------------------- acciones no admitidas


@pytest.mark.parametrize(
    ("clave", "regla", "valor"),
    [
        pytest.param("R04", "R04_nombre_coherente", "Zamora Esteban", id="R04"),
        pytest.param("R06", "R06_ingreso_minimo", "640000.00", id="R06"),
    ],
)
def test_asignar_valor_no_admitido_en_r04_y_r06_es_422_sin_efectos(
    tmp_path: Path, clave: str, regla: str, valor: str
) -> None:
    if clave == "R04":
        gt = mutar_campo(gt_limpio(), "recibo", "trabajador_nombre", "Zamora Estefan")
    else:
        gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(antes, regla)
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Intento no admitido",
                "valor": valor,
            },
        )
        assert respuesta.status_code == 422, respuesta.text
        assert respuesta.json()["codigo"] == "accion_no_admitida"
        assert _detalle(client, caso.legajo_id) == antes
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes


@pytest.mark.parametrize(
    ("clave", "regla"),
    [
        pytest.param("R01", "R01_paquete_completo", id="R01"),
        pytest.param("R10", "R10_confianza_minima", id="R10"),
        pytest.param("R11", "R11_campo_requerido_faltante", id="R11"),
    ],
)
def test_aceptar_justificada_no_admitida_en_reglas_sin_waiver_es_422_sin_efectos(
    tmp_path: Path, clave: str, regla: str
) -> None:
    ocultar = frozenset()
    acciones: list[dict[str, Any]] = [
        {"accion": "aceptar_justificada", "motivo": "Intento no admitido"}
    ]
    if clave == "R01":
        gt = quitar_tipo_documento(gt_limpio(), "recibo_sueldo")
        acciones.append(
            {
                "accion": "asignar_valor",
                "motivo": "Intento no admitido",
                "valor": "640000.00",
            }
        )
    elif clave == "R10":
        gt = gt_limpio()
        ocultar = frozenset({("recibo", "trabajador_cuil")})
    else:
        gt = quitar_campo(gt_limpio(), "recibo", "ingreso_neto")
    caso = preparar_legajo(tmp_path, gt, ocultar_en_ocr=ocultar)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert regla in _reglas_abiertas(antes)
        excepcion = excepcion_de(antes, regla)
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        for cuerpo in acciones:
            respuesta = _resolver(client, caso.legajo_id, excepcion["id"], cuerpo)
            assert respuesta.status_code == 422, respuesta.text
            assert respuesta.json()["codigo"] == "accion_no_admitida"
        assert _detalle(client, caso.legajo_id) == antes
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes

        if clave == "R01":
            # R01 solo se cierra rechazando el Legajo.
            rechazo = _rechazar(client, caso.legajo_id, {"motivo": "Falta recibo de sueldo"})
            assert rechazo.status_code == 200, rechazo.text
            assert rechazo.json()["estado"] == "rechazado"


# ------------------------------------------------------------------- errores


def test_resolver_excepcion_inexistente_o_de_otro_legajo_es_404(tmp_path: Path) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert excepcion_de(antes, "R06_ingreso_minimo")["estado"] == "abierta"
        cuerpo = {"accion": "aceptar_justificada", "motivo": "Motivo válido"}

        sin_legajo = client.post("/api/legajos/no-existe/excepciones/1/resolver", json=cuerpo)
        assert sin_legajo.status_code == 404
        assert sin_legajo.json()["codigo"] == "legajo_no_encontrado"
        sin_excepcion = _resolver(client, caso.legajo_id, 999999, cuerpo)
        assert sin_excepcion.status_code == 404
        assert sin_excepcion.json()["codigo"] == "excepcion_no_encontrada"

        otro_id = subir_y_procesar(client, gt)
        otro = _detalle(client, otro_id)
        excepcion_otro = excepcion_de(otro, "R06_ingreso_minimo")
        cruzado = _resolver(client, caso.legajo_id, excepcion_otro["id"], cuerpo)
        assert cruzado.status_code == 404
        assert cruzado.json()["codigo"] == "excepcion_no_encontrada"

        assert _detalle(client, caso.legajo_id) == antes
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []
        assert _detalle(client, otro_id)["estado"] == "requiere_revision"


def test_motivo_vacio_y_valor_invalido_responden_422_sin_efectos(tmp_path: Path) -> None:
    caso = _preparar_discrepancia_fecha_emision(tmp_path)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(antes, "R10_confianza_minima")
        recibo_id = documento_id_de(antes, "recibo_sueldo")
        url = f"/api/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver"
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        intentos = [
            (
                {
                    "accion": "asignar_valor",
                    "motivo": "   ",
                    "valor": "2026-07-10",
                },
                422,
                "motivo_obligatorio",
            ),
            ({"accion": "aceptar_justificada"}, 422, "solicitud_invalida"),
            ({"accion": "aprobar", "motivo": "x"}, 422, "solicitud_invalida"),
            ({"accion": "asignar_valor", "motivo": "ok"}, 422, "valor_obligatorio"),
            (
                {"accion": "asignar_valor", "motivo": "ok", "valor": "no-es-fecha"},
                422,
                "valor_invalido",
            ),
            (
                {
                    "accion": "asignar_valor",
                    "motivo": "ok",
                    "valor": "2026-07-10",
                    "campo": "fecha_nacimiento",
                },
                422,
                "referencia_invalida",
            ),
            (
                {
                    "accion": "asignar_valor",
                    "motivo": "ok",
                    "valor": "valor-extra-no-usado-999",
                    "documento_id": recibo_id,
                    "campo": "fecha_emision",
                    "extra": 1,
                },
                422,
                "solicitud_invalida",
            ),
        ]
        for cuerpo, estado_http, codigo in intentos:
            respuesta = client.post(url, json=cuerpo)
            assert respuesta.status_code == estado_http, (cuerpo, respuesta.text)
            assert respuesta.json()["codigo"] == codigo, (cuerpo, respuesta.text)
            if isinstance(cuerpo.get("valor"), str):
                assert cuerpo["valor"] not in respuesta.text

        assert _detalle(client, caso.legajo_id) == antes
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) == []
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes


def test_excepcion_cerrada_y_legajo_en_estado_incorrecto_es_409_sin_efectos(
    tmp_path: Path,
) -> None:
    caso = _preparar_discrepancia_doble(tmp_path)
    regla = "R10_confianza_minima"

    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(inicial, regla)
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        contrato_id = documento_id_de(inicial, "contrato_alquiler")
        primera = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Corrijo emisión",
                "valor": "2026-07-10",
                "documento_id": recibo_id,
                "campo": "fecha_emision",
            },
        )
        assert primera.status_code == 200, primera.text
        tras_primera = primera.json()
        assert tras_primera["estado"] == "requiere_revision"
        nueva = excepcion_de(tras_primera, regla)
        assert nueva["id"] != excepcion["id"]
        assert obtener_resoluciones(caso.servicios.db, caso.legajo_id) != []

        cerrada = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Repito"},
        )
        assert cerrada.status_code == 409
        assert cerrada.json()["codigo"] == "excepcion_no_abierta"
        assert _detalle(client, caso.legajo_id) == tras_primera
        assert len(obtener_resoluciones(caso.servicios.db, caso.legajo_id)) == 1

        rechazo = _rechazar(client, caso.legajo_id, {"motivo": "No corresponde"})
        assert rechazo.status_code == 200, rechazo.text
        tras_rechazo = rechazo.json()
        assert tras_rechazo["estado"] == "rechazado"
        tardia = _resolver(
            client,
            caso.legajo_id,
            nueva["id"],
            {
                "accion": "asignar_valor",
                "motivo": "Llego tarde",
                "valor": "2026-07-22",
                "documento_id": contrato_id,
                "campo": "fecha_inicio",
            },
        )
        assert tardia.status_code == 409
        assert tardia.json()["codigo"] == "transicion_invalida"
        assert _detalle(client, caso.legajo_id) == tras_rechazo
        assert len(obtener_resoluciones(caso.servicios.db, caso.legajo_id)) == 2


# -------------------------------------------------------------------- rechazo


def test_rechazar_legajo_desde_requiere_revision_es_terminal(tmp_path: Path) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "requiere_revision"
        excepcion = excepcion_de(antes, "R06_ingreso_minimo")
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        llamadas_antes = caso.proveedor.total_llamadas

        respuesta = _rechazar(
            client, caso.legajo_id, {"motivo": "  Documentación inviable  "}
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "rechazado"
        assert despues["estado"] != "aprobado"
        pasos = {paso["paso"]: paso for paso in despues["pasos"]}
        assert pasos["verificacion"]["intento"] == 1
        assert caso.proveedor.total_llamadas == llamadas_antes

        resoluciones = obtener_resoluciones(caso.servicios.db, caso.legajo_id)
        assert len(resoluciones) == 1
        resolucion = resoluciones[0]
        assert resolucion.accion is AccionResolucion.RECHAZO
        assert resolucion.excepcion_id is None
        assert resolucion.regla_id is None
        assert resolucion.documento_id is None
        assert resolucion.campo is None
        assert resolucion.valor_anterior is None
        assert resolucion.valor_nuevo is None
        assert resolucion.motivo == "Documentación inviable"
        assert resolucion.operador == OPERADOR
        assert resolucion.creado_en == MOMENTO_FIJO

        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        nuevos = eventos[eventos_antes:]
        rechazos = [evento for evento in nuevos if evento.tipo_evento == "legajo_rechazado"]
        assert len(rechazos) == 1
        assert rechazos[0].actor == OPERADOR
        assert set(rechazos[0].payload) == {"resolucion_id", "accion", "trace_id"}
        assert rechazos[0].payload["resolucion_id"] == resolucion.id
        assert rechazos[0].payload["accion"] == "rechazo"
        assert rechazos[0].payload["trace_id"] is None
        assert "Documentación inviable" not in json.dumps(rechazos[0].payload, ensure_ascii=False)
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True

        # En rechazado (terminal): procesar, resolver y rechazar responden 409.
        eventos_tras_rechazo = len(eventos)
        procesar = client.post(f"/api/legajos/{caso.legajo_id}/procesar")
        assert procesar.status_code == 409
        assert procesar.json()["codigo"] == "transicion_invalida"
        resolver = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Tarde"},
        )
        assert resolver.status_code == 409
        assert resolver.json()["codigo"] == "transicion_invalida"
        otra_vez = _rechazar(client, caso.legajo_id, {"motivo": "De nuevo"})
        assert otra_vez.status_code == 409
        assert otra_vez.json()["codigo"] == "transicion_invalida"
        assert len(obtener_resoluciones(caso.servicios.db, caso.legajo_id)) == 1
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_tras_rechazo
        assert client.get(f"/api/legajos/{caso.legajo_id}").json() == despues


def test_rechazar_legajo_desde_listo_para_aprobacion_es_terminal(tmp_path: Path) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())

    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "listo_para_aprobacion"
        respuesta = _rechazar(client, caso.legajo_id, {"motivo": "El postulante desistió"})
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] == "rechazado"
        assert despues["estado"] != "aprobado"
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion is AccionResolucion.RECHAZO
        assert resolucion.motivo == "El postulante desistió"
        assert client.post(f"/api/legajos/{caso.legajo_id}/procesar").status_code == 409
        repetido = _rechazar(client, caso.legajo_id, {"motivo": "Otra vez"})
        assert repetido.status_code == 409
        assert client.get(f"/api/legajos/{caso.legajo_id}").json() == despues


def test_rechazar_errores_404_409_422(tmp_path: Path) -> None:
    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        inexistente = _rechazar(client, "no-existe", {"motivo": "Motivo"})
        assert inexistente.status_code == 404
        assert inexistente.json()["codigo"] == "legajo_no_encontrado"

        ingresado_id = subir_legajo(client, gt_limpio())
        en_ingresado = _rechazar(client, ingresado_id, {"motivo": "Motivo"})
        assert en_ingresado.status_code == 409
        assert en_ingresado.json()["codigo"] == "transicion_invalida"

        listo_id = subir_y_procesar(client, gt_limpio())
        sin_motivo = _rechazar(client, listo_id, {"motivo": "   "})
        assert sin_motivo.status_code == 422
        assert sin_motivo.json()["codigo"] == "motivo_obligatorio"
        sin_cuerpo = client.post(f"/api/legajos/{listo_id}/rechazar")
        assert sin_cuerpo.status_code == 422
        assert sin_cuerpo.json()["codigo"] == "solicitud_invalida"
        assert _detalle(client, listo_id)["estado"] == "listo_para_aprobacion"
        assert obtener_resoluciones(app.state.servicios.db, listo_id) == []


def test_ninguna_accion_de_revision_produce_aprobado(tmp_path: Path) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)

    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(inicial, "R06_ingreso_minimo")
        aceptado = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Acepto"},
        )
        assert aceptado.status_code == 200
        assert aceptado.json()["estado"] == "listo_para_aprobacion"
        assert aceptado.json()["estado"] != "aprobado"
        rechazado = _rechazar(client, caso.legajo_id, {"motivo": "Cierro el legajo"})
        assert rechazado.status_code == 200
        assert rechazado.json()["estado"] == "rechazado"
        assert rechazado.json()["estado"] != "aprobado"
        assert _detalle(client, caso.legajo_id)["estado"] == "rechazado"


def test_resolucion_confirmada_aunque_falle_la_reverificacion_y_el_reintento_completa(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.pipeline.procesador as modulo_procesador

    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)
    verificar_real = modulo_procesador.verificar

    def verificar_que_falla(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("falla simulada de re-verificación con dato sintético")

    monkeypatch.setattr(modulo_procesador, "verificar", verificar_que_falla)
    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(antes, "R06_ingreso_minimo")
        respuesta = _resolver(
            client,
            caso.legajo_id,
            excepcion["id"],
            {"accion": "aceptar_justificada", "motivo": "Acepto con garante"},
        )
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "error_procesamiento"
        pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
        assert pasos["verificacion"]["estado"] == "fallido"
        assert pasos["verificacion"]["intento"] == 2
        assert pasos["verificacion"]["error"]["codigo"] == "error_interno_paso"
        # La resolución y el waiver quedaron confirmados antes de la re-verificación.
        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.accion is AccionResolucion.ACEPTAR_JUSTIFICADA
        assert [w.regla_id for w in obtener_waivers(caso.servicios.db, caso.legajo_id)] == [
            "R06_ingreso_minimo"
        ]
        excepciones = {item["id"]: item for item in cuerpo["excepciones"]}
        assert excepciones[excepcion["id"]]["estado"] == "resuelta"
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True

        monkeypatch.setattr(modulo_procesador, "verificar", verificar_real)
        reintento = client.post(f"/api/legajos/{caso.legajo_id}/procesar")
        assert reintento.status_code == 200, reintento.text
        assert reintento.json()["estado"] == "listo_para_aprobacion"
        assert _reglas_abiertas(reintento.json()) == set()


# ------------------------------------------------------------------ listado


def test_listar_legajos_resume_filtra_y_ordena_de_forma_estable(tmp_path: Path) -> None:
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
        sembrar_legajo(
            db,
            "legajo-rechazado",
            "rechazado",
            documentos=0,
            abiertas=0,
            fecha_recepcion="2026-03-10T09:33:00.000000Z",
        )

        respuesta = client.get("/api/legajos")
        assert respuesta.status_code == 200, respuesta.text
        lista = respuesta.json()
        assert [item["id"] for item in lista] == [
            "legajo-revision",
            "legajo-listo",
            "legajo-ingresado",
            "legajo-rechazado",
        ]
        for item in lista:
            assert set(item) == {
                "id",
                "estado",
                "fecha_recepcion",
                "fecha_referencia",
                "cantidad_documentos",
                "excepciones_abiertas",
            }
        revision = lista[0]
        assert revision["estado"] == "requiere_revision"
        assert revision["cantidad_documentos"] == 3
        assert revision["excepciones_abiertas"] == 2
        assert revision["fecha_referencia"] == "2026-07-18"
        assert datetime.fromisoformat(str(revision["fecha_recepcion"]).replace("Z", "+00:00")) == (
            datetime(2026, 3, 10, 9, 30, tzinfo=UTC)
        )
        assert client.get("/api/legajos").json() == lista

        filtrado = client.get("/api/legajos", params={"estado": "requiere_revision"})
        assert filtrado.status_code == 200
        assert [item["id"] for item in filtrado.json()] == ["legajo-revision"]
        listo = client.get("/api/legajos", params={"estado": "listo_para_aprobacion"})
        assert [item["id"] for item in listo.json()] == ["legajo-listo"]
        vacio = client.get("/api/legajos", params={"estado": "aprobado"})
        assert vacio.status_code == 200
        assert vacio.json() == []

        invalido = client.get("/api/legajos", params={"estado": "no_es_estado"})
        assert invalido.status_code == 422
        assert invalido.json()["codigo"] == "solicitud_invalida"
        assert "no_es_estado" not in invalido.text


# ------------------------------------------------------------------ redacción


def test_resolucion_redacta_valores_y_motivo_en_logs_y_auditoria(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gt = gt_limpio()
    proveedor_crudo = "05/07/2026"
    ocr_visible = "10 de julio de 2026"
    motivo = "Motivo confidencial sintetico 98765"
    valor_invalido = "valor-invalido-confidencial-555"
    caso = preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(gt, fixtures, ["recibo"]),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt, fixtures, valores={("recibo", "fecha_emision"): proveedor_crudo}
        ),
    )

    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        excepcion = excepcion_de(inicial, "R10_confianza_minima")
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        campo = campo_de(inicial, recibo_id, "fecha_emision")
        assert campo["valor"] == "2026-07-05"
        assert campo["candidatos"] == {"proveedor": "2026-07-05", "ocr": "2026-07-10"}
        assert campo["evidencia"]["fragmento"] == ocr_visible
        url = f"/api/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver"
        secretos = (
            proveedor_crudo,
            ocr_visible,
            "2026-07-05",
            "2026-07-10",
            motivo,
            valor_invalido,
        )

        capsys.readouterr()
        invalido = client.post(
            url,
            json={
                "accion": "asignar_valor",
                "motivo": motivo,
                "valor": valor_invalido,
                "documento_id": recibo_id,
                "campo": "fecha_emision",
            },
        )
        assert invalido.status_code == 422
        assert invalido.json()["codigo"] == "valor_invalido"
        for secreto in secretos:
            assert secreto not in invalido.text
        salida_invalida = capsys.readouterr()
        for secreto in secretos:
            assert secreto not in salida_invalida.out + salida_invalida.err

        bueno = client.post(
            url,
            json={
                "accion": "asignar_valor",
                "motivo": motivo,
                "valor": ocr_visible,
            },
        )
        assert bueno.status_code == 200, bueno.text
        assert bueno.json()["estado"] == "listo_para_aprobacion"
        salida = capsys.readouterr()
        logs = salida.out + salida.err
        assert "excepcion_resuelta" in logs
        assert "docagent.revision" in logs
        for secreto in secretos:
            assert secreto not in logs

        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        auditoria_json = json.dumps(
            [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
        )
        for secreto in secretos:
            assert secreto not in auditoria_json
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True

        resolucion = obtener_resoluciones(caso.servicios.db, caso.legajo_id)[0]
        assert resolucion.motivo == motivo
        assert resolucion.valor_anterior == "2026-07-05"
        assert resolucion.valor_nuevo == "2026-07-10"
        assert resolucion.operador == OPERADOR


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
