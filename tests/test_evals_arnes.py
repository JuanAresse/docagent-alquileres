"""Arnés de Evaluación: pipeline completo real sobre dataset temporal y determinismo."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ayudas_evals import LEGAJOS_SUBCONJUNTO, RAIZ_DATASET_VERSIONADO, copiar_subconjunto
from docagent.dataset import cargar_ground_truth, cargar_manifiesto
from docagent.evals.arnes import (
    OPERADOR_EVALUACION,
    RELOJ_EVALUACION,
    ResultadoEvaluacion,
    ejecutar_evaluacion,
    serializar_json,
)
from docagent.evals.metricas import pares_inyectados
from docagent.evals.simulador import ConfigSimulador

SIN_PERTURBACIONES = ConfigSimulador(
    tasa_error_clasificacion=0.0,
    tasa_campo_omitido=0.0,
    tasa_valor_erroneo=0.0,
    tasa_error_ocr=0.0,
)
FECHA_CORRIDA = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)


def _correr(
    dataset: Path,
    *,
    config: ConfigSimulador = SIN_PERTURBACIONES,
    commit: str = "commit-de-prueba",
) -> ResultadoEvaluacion:
    return ejecutar_evaluacion(
        dataset,
        split="eval",
        config_simulador=config,
        fecha_corrida=FECHA_CORRIDA,
        commit=commit,
    )


def test_corrida_completa_subconjunto_sin_perturbaciones(
    entorno_limpio: Path, tmp_path: Path
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_subconjunto")
    legajos_gt = {
        legajo_id: cargar_ground_truth(dataset / "eval" / legajo_id)
        for legajo_id in LEGAJOS_SUBCONJUNTO
    }
    resultado = _correr(dataset)
    assert not (entorno_limpio / "var" / "docagent.db").exists()

    condiciones = resultado.condiciones
    assert condiciones.fecha_corrida == "2026-12-22T12:00:00Z"
    assert condiciones.commit == "commit-de-prueba"
    assert condiciones.proveedor == "falso"
    assert condiciones.modelo_clasificacion == "falso"
    assert condiciones.modelo_extraccion == "falso"
    assert condiciones.ocr == "falso@1"
    assert condiciones.convertidor_pdf == "falso-pdf"
    assert condiciones.versiones_prompt == {
        "clasificacion": "clasificacion@1",
        "extraccion": "extraccion@1",
    }
    assert condiciones.reglas["version"] == "reglas@1"
    assert condiciones.reglas["parametros"] == {
        "factor_ingreso_minimo": "3",
        "max_antiguedad_recibo_dias": 60,
        "tolerancia_ingreso_declarado": "0.05",
    }
    assert condiciones.reloj_evaluacion == RELOJ_EVALUACION == "2026-12-22T12:00:00Z"
    assert condiciones.operador_evaluacion == OPERADOR_EVALUACION == "eval-operador"
    manifiesto = cargar_manifiesto(dataset)
    assert condiciones.dataset["hash_manifiesto"] == manifiesto.hash_manifiesto
    assert condiciones.dataset["version"] == manifiesto.version
    assert condiciones.dataset["split"] == "eval"

    assert [legajo.legajo_id for legajo in resultado.legajos] == list(LEGAJOS_SUBCONJUNTO)
    por_legajo = {legajo.legajo_id: legajo for legajo in resultado.legajos}
    assert por_legajo["eval-001"].estado_procesamiento == "listo_para_aprobacion"
    assert por_legajo["eval-001"].estado_final == "contrato_generado"
    assert por_legajo["eval-001"].contrato is not None
    assert por_legajo["eval-001"].contrato.docx_exacto is True
    assert por_legajo["eval-001"].contrato.pdf_exacto is True
    assert por_legajo["eval-001"].contrato.docx_campos_correctos == 13
    assert por_legajo["eval-001"].contrato.pdf_campos_correctos == 13
    assert por_legajo["eval-001"].excepciones_abiertas == []

    for legajo_id, reglas_esperadas in (
        (
            "eval-012",
            {
                "R01_paquete_completo",
                "R02_cuil_valido",
                "R03_cuil_dni_coherente",
                "R04_nombre_coherente",
                "R05_ingreso_declarado_vs_recibo",
                "R06_ingreso_minimo",
                "R07_fechas_contrato",
                "R09_recibo_vigente",
                "C02_calidad_no_legible",
            },
        ),
        (
            "eval-030",
            {
                "R03_cuil_dni_coherente",
                "R06_ingreso_minimo",
                "R07_fechas_contrato",
                "R09_recibo_vigente",
                "C03_documento_fuera_de_paquete",
            },
        ),
    ):
        legajo = por_legajo[legajo_id]
        assert legajo.estado_procesamiento == "requiere_revision"
        assert legajo.estado_final == "requiere_revision"
        assert legajo.contrato is None
        assert legajo.fuera_de_metrica_contrato == "requiere_revision"
        assert set(legajo.excepciones_abiertas) == reglas_esperadas
        assert legajo.uso_proveedor.llamadas > 0
        assert legajo.uso_proveedor.tokens_entrada == 0
        assert legajo.uso_proveedor.tokens_salida == 0
        assert legajo.uso_proveedor.costo_estimado_usd == "0"
        assert legajo.uso_proveedor.latencia_ms == 0
        assert legajo.latencias_ms["total"] is not None

    # Métricas de la corrida sin perturbaciones: pipeline perfecto y fuga 0.
    metricas = resultado.metricas
    total_campos = sum(
        len(gt.campos[doc.doc_id])
        for gt in legajos_gt.values()
        for doc in gt.documentos
    )
    extraccion = metricas["extraccion"]
    assert extraccion["global"]["n"] == total_campos
    assert extraccion["global"]["exactitud"]["valor"] == 1.0
    assert extraccion["global"]["texto"]["f1"] == 1.0
    assert extraccion["global"]["macro_exactitud"]["valor"] == 1.0
    assert metricas["clasificacion"]["n"] == 12
    assert metricas["clasificacion"]["tipo"]["accuracy"]["valor"] == 1.0
    assert metricas["clasificacion"]["calidad"]["accuracy"]["valor"] == 1.0

    oracle_pares = sum(
        len(metricas["oraculo"]["por_legajo"][legajo_id]["no_conformes"])
        for legajo_id in LEGAJOS_SUBCONJUNTO
    )
    inyectadas = pares_inyectados(list(legajos_gt.values()))
    assert len(inyectadas) == 8
    assert oracle_pares == 14
    deteccion = metricas["deteccion"]
    assert (deteccion["micro"]["tp"], deteccion["micro"]["fp"], deteccion["micro"]["fn"]) == (
        14,
        0,
        0,
    )
    assert deteccion["micro"]["precision"]["valor"] == 1.0
    assert deteccion["micro"]["recall"]["valor"] == 1.0
    assert deteccion["macro_precision"]["valor"] == 1.0
    assert deteccion["macro_recall"]["valor"] == 1.0
    assert deteccion["instancias_inyectadas"]["total"] == 8
    assert deteccion["instancias_inyectadas"]["detectadas"] == 8

    flujo = metricas["flujo"]
    assert flujo["estados"]["listo_para_aprobacion"]["conteo"] == 1
    assert flujo["tasa_straight_through"]["valor"] == 1 / 3
    assert flujo["estados"]["requiere_revision"]["conteo"] == 2
    assert flujo["estados"]["error_procesamiento"]["conteo"] == 0
    assert flujo["excepciones_abiertas_por_legajo"]["total"] == 14
    assert flujo["excepciones_abiertas_por_legajo"]["media"] == 14 / 3
    assert flujo["excepciones_abiertas_por_legajo"]["max"] == 9
    assert flujo["tasa_fugas"]["k"] == 0
    assert flujo["tasa_fugas"]["n"] == 2
    assert flujo["tasa_fugas"]["valor"] == 0.0
    assert flujo["tasa_fugas"]["legajos"] == []
    assert flujo["tasa_fugas"]["objetivo"] == 0
    assert flujo["inconsistencias_inyectadas_que_llegan_a_excepcion"]["valor"] == 1.0

    documento = metricas["documento_generado"]
    assert documento["evaluados"] == 1
    assert documento["fuera_de_metrica"]["total"] == 2
    assert documento["fuera_de_metrica"]["requiere_revision"] == 2
    assert documento["docx"]["texto_exacto"]["valor"] == 1.0
    assert documento["pdf"]["texto_exacto"]["valor"] == 1.0
    assert documento["docx"]["campos_correctos"]["k"] == 13
    assert documento["docx"]["campos_correctos"]["n"] == 13
    assert documento["golden"]["fecha_emision"] == "22/12/2026"

    costo = metricas["costo_latencia"]
    assert costo["total"]["tokens_entrada"] == 0
    assert costo["total"]["tokens_salida"] == 0
    assert costo["total"]["costo_estimado_usd"] == "0"
    assert costo["total"]["latencia_proveedor_ms"] == 0
    assert costo["total"]["llamadas_adaptador_proveedor"] == 23
    assert costo["total"]["llamadas_adaptador_ocr"] == 11
    assert costo["total"]["llamadas_uso_proveedor"] == 23
    assert costo["latencia_pared_por_fase"]["total"]["n"] == 3
    assert costo["latencia_pared_por_fase"]["aprobacion"]["n"] == 1
    assert costo["latencia_pared_por_fase"]["generacion"]["n"] == 1
    assert costo["por_llamada"]["n"] == 23
    assert costo["por_llamada"]["latencia_proveedor_ms_p50"] == 0.0
    assert costo["por_llamada"]["latencia_proveedor_ms_p95"] == 0.0
    assert costo["por_llamada"]["por_paso"]["clasificacion"]["n"] == 12
    assert costo["por_llamada"]["por_paso"]["extraccion"]["n"] == 11

    assert metricas["analisis_fallas"]["peores_campos"] == []
    assert metricas["analisis_fallas"]["peores_reglas"] == []

    # El JSON crudo es serializable y trae condiciones, legajos y métricas.
    crudo = json.loads(serializar_json(resultado))
    assert set(crudo) == {
        "schema_version",
        "condiciones",
        "dataset",
        "simulador",
        "legajos",
        "metricas",
    }
    assert crudo["schema_version"] == "evaluacion@1"
    assert len(crudo["legajos"]) == 3
    assert crudo["simulador"]["conteos"]["error_ocr"] == 0


def test_arnes_no_toca_la_base_de_demo(entorno_limpio: Path, tmp_path: Path) -> None:
    dataset = copiar_subconjunto(tmp_path / "solo_limpio", legajos=("eval-001",))
    resultado = _correr(dataset)
    assert resultado.legajos[0].estado_final == "contrato_generado"
    # La base y el almacén de demo por defecto (var/) no se crean ni se tocan.
    assert not (entorno_limpio / "var").exists()


def _sin_volatiles(datos: dict[str, Any]) -> dict[str, Any]:
    """Copia del JSON crudo sin fecha de corrida, commit ni latencias medidas."""
    copia: dict[str, Any] = json.loads(json.dumps(datos))

    def _limpiar_legajos(legajos: list[dict[str, Any]]) -> None:
        for legajo in legajos:
            legajo.pop("latencias_ms", None)

    copia["condiciones"].pop("fecha_corrida", None)
    copia["condiciones"].pop("commit", None)
    _limpiar_legajos(copia["legajos"])
    costo = copia["metricas"]["costo_latencia"]
    costo.pop("latencia_pared_por_fase", None)
    for clave in ("latencia_total_ms_p50", "latencia_total_ms_p95"):
        costo["por_legajo"].pop(clave, None)
    return copia


def test_corrida_determinista_con_misma_semilla_da_los_mismos_resultados(
    tmp_path: Path,
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_repro")
    config = ConfigSimulador(
        semilla=20261222,
        tasa_error_clasificacion=0.35,
        tasa_campo_omitido=0.2,
        tasa_valor_erroneo=0.25,
        tasa_error_ocr=0.2,
    )
    primero = _correr(dataset, config=config, commit="c1")
    segundo = _correr(dataset, config=config, commit="c1")
    assert len(primero.simulador.perturbaciones) > 0
    datos_primero = json.loads(serializar_json(primero))
    datos_segundo = json.loads(serializar_json(segundo))
    assert _sin_volatiles(datos_primero) == _sin_volatiles(datos_segundo)
    # Con commit distinto solo cambia el bloque de condiciones (no los resultados).
    tercero = _correr(dataset, config=config, commit="c2")
    datos_tercero = json.loads(serializar_json(tercero))
    assert _sin_volatiles(datos_tercero) == _sin_volatiles(datos_primero)
    assert datos_tercero["condiciones"]["commit"] == "c2"

    # Otra semilla produce otras perturbaciones y, por lo tanto, otros resultados.
    otra = _correr(dataset, config=config.model_copy(update={"semilla": 7}), commit="c1")
    datos_otra = json.loads(serializar_json(otra))
    assert datos_otra["simulador"]["perturbaciones"] != datos_primero["simulador"]["perturbaciones"]


def test_corrida_eval_completa_sin_perturbaciones(tmp_path: Path) -> None:
    """Los 30 legajos eval sin perturbaciones: pipeline = oráculo, 10 contratos exactos."""
    resultado = ejecutar_evaluacion(
        RAIZ_DATASET_VERSIONADO,
        split="eval",
        config_simulador=SIN_PERTURBACIONES,
        fecha_corrida=FECHA_CORRIDA,
        commit="commit-de-prueba",
    )
    assert len(resultado.legajos) == 30
    metricas = resultado.metricas
    assert metricas["extraccion"]["global"]["exactitud"]["valor"] == 1.0
    assert metricas["clasificacion"]["tipo"]["accuracy"]["valor"] == 1.0
    assert metricas["clasificacion"]["calidad"]["accuracy"]["valor"] == 1.0
    assert metricas["clasificacion"]["n"] == 122
    deteccion = metricas["deteccion"]
    assert deteccion["micro"]["fp"] == 0
    assert deteccion["micro"]["fn"] == 0
    assert deteccion["micro"]["tp"] == 113
    assert deteccion["instancias_inyectadas"]["total"] == 87
    assert deteccion["instancias_inyectadas"]["detectadas"] == 87
    flujo = metricas["flujo"]
    assert flujo["estados"]["listo_para_aprobacion"]["conteo"] == 10
    assert flujo["estados"]["requiere_revision"]["conteo"] == 20
    assert flujo["estados"]["error_procesamiento"]["conteo"] == 0
    assert flujo["tasa_straight_through"]["valor"] == 10 / 30
    assert flujo["tasa_fugas"]["k"] == 0
    assert flujo["tasa_fugas"]["n"] == 20
    documento = metricas["documento_generado"]
    assert documento["evaluados"] == 10
    assert documento["fuera_de_metrica"]["total"] == 20
    assert documento["fuera_de_metrica"]["requiere_revision"] == 20
    assert documento["docx"]["texto_exacto"]["k"] == 10
    assert documento["pdf"]["texto_exacto"]["k"] == 10
    assert documento["docx"]["campos_correctos"]["k"] == 130
    assert documento["docx"]["campos_correctos"]["n"] == 130
    assert metricas["oraculo"]["legajos_limpios_sin_no_conformes"] == 10
    assert metricas["oraculo"]["pares_inyectados"] == 87
    assert metricas["oraculo"]["pares_oraculo"] == 113
    assert metricas["oraculo"]["pares_no_verificable_derivados"] == 26
