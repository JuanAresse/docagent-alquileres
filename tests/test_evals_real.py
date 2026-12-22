"""Arnés de Evaluación con ProveedorOpenCodeGo contra un servidor HTTP falso local."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ayudas_evals import LEGAJOS_SUBCONJUNTO, copiar_subconjunto
from ayudas_evals_real import crear_pdftoppm_falso, encolar_legajo
from docagent.dataset import cargar_ground_truth
from docagent.evals.arnes import (
    ejecutar_evaluacion,
    serializar_json,
)
from docagent.proveedores import ProveedorOpenCodeGo
from servidor_http_falso import ServidorFalso

CLAVE_FALSA = "clave-sintetica-eval-real-no-exponer"
FECHA_CORRIDA = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
MODELO = "deepseek-v4.1-flash"


def _proveedor(
    servidor: ServidorFalso,
    *,
    sesion: str = "eval-real-prueba",
    presupuesto: Decimal = Decimal("2.00"),
    binario_pdftoppm: str = "pdftoppm",
) -> ProveedorOpenCodeGo:
    return ProveedorOpenCodeGo(
        api_key=CLAVE_FALSA,
        base_url=servidor.base_url,
        sesion_id=sesion,
        modelo_clasificacion=MODELO,
        modelo_extraccion=MODELO,
        presupuesto_usd_corrida=presupuesto,
        binario_pdftoppm=binario_pdftoppm,
    )


def _legajos(dataset: Path) -> dict[str, Any]:
    return {
        legajo_id: cargar_ground_truth(dataset / "eval" / legajo_id)
        for legajo_id in LEGAJOS_SUBCONJUNTO
    }


def test_arnes_real_con_servidor_falso_produce_json_uso_opencode_y_metricas(
    tmp_path: Path,
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_real")
    legajos = _legajos(dataset)
    pdftoppm = crear_pdftoppm_falso(tmp_path / "bin")
    with ServidorFalso() as servidor:
        for legajo_id in LEGAJOS_SUBCONJUNTO:
            encolar_legajo(servidor, legajos[legajo_id])
        proveedor = _proveedor(servidor, binario_pdftoppm=str(pdftoppm))
        resultado = ejecutar_evaluacion(
            dataset,
            split="eval",
            proveedor=proveedor,
            presupuesto_usd_legajo=Decimal("0.25"),
            commit="commit-real-prueba",
            fecha_corrida=FECHA_CORRIDA,
        )
        peticiones = list(servidor.peticiones)
        proveedor.cerrar()

    condiciones = resultado.condiciones
    assert condiciones.tipo_corrida == "real"
    assert condiciones.proveedor == "opencode-go"
    assert condiciones.modelo_clasificacion == MODELO
    assert condiciones.modelo_extraccion == MODELO
    assert condiciones.ocr == "falso@1"
    assert condiciones.convertidor_pdf == "falso-pdf"
    assert condiciones.sesion_opencode == "eval-real-prueba"
    assert condiciones.presupuesto_usd_corrida == "2"
    assert condiciones.presupuesto_usd_legajo == "0.25"
    assert condiciones.ocr_condicion is not None
    assert "Ground truth" in condiciones.ocr_condicion
    assert "sin perturbaciones" in condiciones.ocr_condicion
    assert condiciones.versiones_prompt == {
        "clasificacion": "clasificacion@1",
        "extraccion": "extraccion@1",
    }
    assert condiciones.reloj_evaluacion == "2026-12-22T12:00:00Z"
    assert condiciones.operador_evaluacion == "eval-operador"
    assert condiciones.commit == "commit-real-prueba"
    assert condiciones.fecha_corrida == "2026-12-22T12:00:00Z"

    # OcrFalso = oráculo del texto visible: sin perturbaciones del simulador.
    assert resultado.simulador.perturbaciones == []
    assert set(resultado.simulador.conteos.values()) == {0}
    assert resultado.simulador.config.tasa_error_clasificacion == 0.0
    assert resultado.simulador.config.tasa_campo_omitido == 0.0
    assert resultado.simulador.config.tasa_valor_erroneo == 0.0
    assert resultado.simulador.config.tasa_error_ocr == 0.0

    por_legajo = {legajo.legajo_id: legajo for legajo in resultado.legajos}
    assert por_legajo["eval-001"].estado_procesamiento == "listo_para_aprobacion"
    assert por_legajo["eval-001"].contrato is not None
    assert por_legajo["eval-001"].contrato.docx_exacto is True
    assert por_legajo["eval-012"].estado_procesamiento == "requiere_revision"
    assert por_legajo["eval-030"].estado_procesamiento == "requiere_revision"

    metricas = resultado.metricas
    assert metricas["extraccion"]["global"]["exactitud"]["valor"] == 1.0
    assert metricas["clasificacion"]["tipo"]["accuracy"]["valor"] == 1.0
    assert metricas["clasificacion"]["calidad"]["accuracy"]["valor"] == 1.0
    assert metricas["clasificacion"]["n"] == 12
    assert metricas["deteccion"]["micro"]["tp"] == 14
    assert metricas["deteccion"]["micro"]["fp"] == 0
    assert metricas["deteccion"]["micro"]["fn"] == 0
    assert metricas["flujo"]["estados"]["listo_para_aprobacion"]["conteo"] == 1
    assert metricas["flujo"]["tasa_fugas"]["valor"] == 0.0
    assert metricas["documento_generado"]["evaluados"] == 1
    assert metricas["documento_generado"]["docx"]["texto_exacto"]["valor"] == 1.0
    assert metricas["costo_latencia"]["total"]["llamadas_uso_proveedor"] == 23
    assert metricas["costo_latencia"]["total"]["llamadas_adaptador_proveedor"] == 23
    assert metricas["costo_latencia"]["total"]["tokens_entrada"] == 2300
    assert metricas["costo_latencia"]["total"]["tokens_salida"] == 460
    assert metricas["costo_latencia"]["total"]["costo_estimado_usd"] == "0.0115"
    por_llamada = metricas["costo_latencia"]["por_llamada"]
    assert por_llamada["n"] == 23
    assert por_llamada["por_paso"]["clasificacion"]["n"] == 12
    assert por_llamada["por_paso"]["extraccion"]["n"] == 11
    assert por_llamada["latencia_proveedor_ms_p50"] is not None
    assert por_llamada["latencia_proveedor_ms_p95"] >= por_llamada["latencia_proveedor_ms_p50"]

    # El lado OCR es el texto del Ground truth sin ruido.
    assert len(peticiones) == 23
    assert all(p.headers["x-opencode-session"] == "eval-real-prueba" for p in peticiones)
    assert all(p.cuerpo["model"] == MODELO for p in peticiones)
    assert all(
        any(parte.get("type") == "image_url" for parte in p.cuerpo["messages"][1]["content"])
        for p in peticiones
    )

    uso = resultado.uso_opencode
    assert uso is not None
    assert uso["sesion_id"] == "eval-real-prueba"
    assert uso["proveedor"] == "opencode-go"
    modelo = uso["por_modelo"][MODELO]
    assert modelo["proveedor"] == "opencode-go"
    assert modelo["modelo"] == MODELO
    assert modelo["llamadas_http"] == 23
    assert modelo["llamadas_con_usage_opencode"] == 23
    assert modelo["tokens_entrada"] == 2300
    assert modelo["tokens_salida"] == 460
    assert modelo["tokens_opencode"] == {
        "cache_read": 0,
        "cache_write_1h": 0,
        "cache_write_5m": 0,
        "input": 2300,
        "output": 460,
        "reasoning": 115,
    }
    assert modelo["list_cost_usd"] == "0.0115"
    assert modelo["allowance_usd"] == "0.0138"
    assert modelo["billing_source"] == "go-plus"
    cotejo = uso["cotejo"]
    assert cotejo["llamadas_http"] == 23
    assert cotejo["llamadas_uso_proveedor"] == 23
    assert cotejo["tokens_entrada_uso_proveedor"] == 2300
    assert cotejo["tokens_salida_uso_proveedor"] == 460
    assert cotejo["costo_uso_proveedor_usd"] == "0.0115"
    assert cotejo["list_cost_usd"] == "0.0115"
    assert cotejo["diferencia_costo_usd"] == "0"
    assert cotejo["tokens_entrada_coinciden"] is True
    assert cotejo["tokens_salida_coinciden"] is True
    assert cotejo["costo_coincide"] is True
    assert cotejo["llamadas_http_coinciden"] is True
    assert "coinciden" in cotejo["nota"]

    parcial = resultado.corrida_parcial
    assert parcial is not None
    assert parcial.parcial is False
    assert parcial.motivo is None
    assert parcial.legajos_completados == 3
    assert parcial.legajos_totales == 3
    assert parcial.legajos_error_procesamiento == 0
    assert parcial.legajos_presupuesto_excedido == 0
    assert parcial.costo_total_usd == "0.0115"
    assert parcial.list_cost_total_usd == "0.0115"

    crudo_texto = serializar_json(resultado)
    assert CLAVE_FALSA not in crudo_texto
    crudo = json.loads(crudo_texto)
    assert crudo["uso_opencode"]["total"]["list_cost_usd"] == "0.0115"
    assert crudo["corrida_parcial"]["parcial"] is False
    assert crudo["condiciones"]["sesion_opencode"] == "eval-real-prueba"


def test_arnes_real_registra_error_de_proveedor_por_legajo_y_continua(
    tmp_path: Path,
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_error")
    legajos = _legajos(dataset)
    pdftoppm = crear_pdftoppm_falso(tmp_path / "bin")
    with ServidorFalso() as servidor:
        # eval-001: la primera Clasificación falla con 500 (sin reintento).
        servidor.encolar(status=500, cuerpo={"error": "fallo interno"})
        # Los legajos siguientes se procesan normalmente.
        encolar_legajo(servidor, legajos["eval-012"])
        encolar_legajo(servidor, legajos["eval-030"])
        proveedor = _proveedor(servidor, binario_pdftoppm=str(pdftoppm))
        resultado = ejecutar_evaluacion(
            dataset,
            split="eval",
            proveedor=proveedor,
            presupuesto_usd_legajo=Decimal("0.25"),
            commit="commit-error",
            fecha_corrida=FECHA_CORRIDA,
        )
        peticiones = list(servidor.peticiones)
        proveedor.cerrar()

    por_legajo = {legajo.legajo_id: legajo for legajo in resultado.legajos}
    fallido = por_legajo["eval-001"]
    assert fallido.estado_procesamiento == "error_procesamiento"
    assert fallido.estado_final == "error_procesamiento"
    assert fallido.paso_fallido == "clasificacion"
    assert fallido.error_codigo == "proveedor_error_servidor"
    assert fallido.contrato is None
    assert fallido.fuera_de_metrica_contrato == "error_procesamiento"
    assert por_legajo["eval-012"].estado_procesamiento == "requiere_revision"
    assert por_legajo["eval-030"].estado_procesamiento == "requiere_revision"

    # 1 llamada fallida + 6 de eval-012 + 9 de eval-030 = 16 intentos HTTP.
    assert len(peticiones) == 16
    uso = resultado.uso_opencode
    assert uso is not None
    modelo = uso["por_modelo"][MODELO]
    assert modelo["llamadas_http"] == 16
    assert modelo["llamadas_con_usage_opencode"] == 15
    assert modelo["tokens_entrada"] == 1500
    assert modelo["list_cost_usd"] == "0.0075"
    cotejo = uso["cotejo"]
    assert cotejo["llamadas_http"] == 16
    assert cotejo["llamadas_uso_proveedor"] == 15
    assert cotejo["llamadas_http_coinciden"] is False
    assert cotejo["costo_coincide"] is True
    assert cotejo["tokens_entrada_coinciden"] is True
    assert "llamadas HTTP" in cotejo["nota"]
    assert "no persistidos" in cotejo["nota"]

    metricas = resultado.metricas
    assert metricas["flujo"]["estados"]["error_procesamiento"]["conteo"] == 1
    assert metricas["flujo"]["estados"]["error_procesamiento"]["proporcion"]["valor"] == 1 / 3
    assert metricas["analisis_fallas"]["legajos_error_procesamiento"]
    assert (
        metricas["analisis_fallas"]["legajos_error_procesamiento"][0]["error_codigo"]
        == "proveedor_error_servidor"
    )
    parcial = resultado.corrida_parcial
    assert parcial is not None
    assert parcial.parcial is False
    assert parcial.legajos_completados == 2
    assert parcial.legajos_error_procesamiento == 1
    assert parcial.legajos_presupuesto_excedido == 0


def test_arnes_real_corta_por_presupuesto_de_corrida_y_marca_parcial(
    tmp_path: Path,
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_corte")
    legajos = _legajos(dataset)
    pdftoppm = crear_pdftoppm_falso(tmp_path / "bin")
    with ServidorFalso() as servidor:
        # eval-001 necesita 8 llamadas (4 clasificación + 4 extracción) x 0.01.
        # Tope 0.085: se permiten 9 llamadas (la 9ª es la 1ª de eval-012) y la 10ª corta.
        for legajo_id in ("eval-001", "eval-012"):
            encolar_legajo(
                servidor,
                legajos[legajo_id],
                prompt_tokens=100,
                completion_tokens=20,
                list_cost=0.01,
                allowance=0.012,
            )
        proveedor = _proveedor(
            servidor,
            presupuesto=Decimal("0.085"),
            binario_pdftoppm=str(pdftoppm),
        )
        resultado = ejecutar_evaluacion(
            dataset,
            split="eval",
            proveedor=proveedor,
            presupuesto_usd_legajo=Decimal("0.085"),
            presupuesto_usd_corrida=Decimal("0.085"),
            commit="commit-corte",
            fecha_corrida=FECHA_CORRIDA,
        )
        peticiones = list(servidor.peticiones)
        proveedor.cerrar()

    por_legajo = {legajo.legajo_id: legajo for legajo in resultado.legajos}
    assert por_legajo["eval-001"].estado_procesamiento == "listo_para_aprobacion"
    assert por_legajo["eval-012"].estado_procesamiento == "error_procesamiento"
    assert por_legajo["eval-012"].paso_fallido == "clasificacion"
    assert por_legajo["eval-012"].error_codigo == "presupuesto_excedido"
    # eval-030 ni siquiera llega a hacer HTTP: la guardia de corrida corta antes.
    assert por_legajo["eval-030"].estado_procesamiento == "error_procesamiento"
    assert por_legajo["eval-030"].paso_fallido == "clasificacion"
    assert por_legajo["eval-030"].error_codigo == "presupuesto_excedido"

    assert len(peticiones) == 9
    uso = resultado.uso_opencode
    assert uso is not None
    modelo = uso["por_modelo"][MODELO]
    assert modelo["llamadas_http"] == 9
    assert modelo["llamadas_con_usage_opencode"] == 9
    assert modelo["list_cost_usd"] == "0.09"
    assert modelo["allowance_usd"] == "0.108"
    assert modelo["tokens_entrada"] == 900
    cotejo = uso["cotejo"]
    # La Clasificación persiste uso por Documento: la llamada exitosa de eval-012
    # antes del corte por presupuesto queda contabilizada (9 llamadas, USD 0.09).
    assert cotejo["llamadas_uso_proveedor"] == 9
    assert cotejo["costo_uso_proveedor_usd"] == "0.09"
    assert cotejo["list_cost_usd"] == "0.09"
    assert cotejo["diferencia_costo_usd"] == "0"
    assert cotejo["costo_coincide"] is True
    assert cotejo["llamadas_http_coinciden"] is True
    assert "coinciden" in cotejo["nota"]

    parcial = resultado.corrida_parcial
    assert parcial is not None
    assert parcial.parcial is True
    assert parcial.motivo == "presupuesto_excedido"
    assert parcial.legajos_completados == 1
    assert parcial.legajos_totales == 3
    assert parcial.legajos_error_procesamiento == 2
    assert parcial.legajos_presupuesto_excedido == 2
    assert parcial.costo_total_usd == "0.09"
    assert parcial.costo_uso_proveedor_usd == "0.09"
    assert parcial.list_cost_total_usd == "0.09"
    assert parcial.presupuesto_usd_corrida == "0.085"

    metricas = resultado.metricas
    assert metricas["flujo"]["estados"]["error_procesamiento"]["conteo"] == 2
    assert metricas["analisis_fallas"]["legajos_error_procesamiento"]
    codigos = {
        item["legajo_id"]: item["error_codigo"]
        for item in metricas["analisis_fallas"]["legajos_error_procesamiento"]
    }
    assert codigos == {
        "eval-012": "presupuesto_excedido",
        "eval-030": "presupuesto_excedido",
    }
