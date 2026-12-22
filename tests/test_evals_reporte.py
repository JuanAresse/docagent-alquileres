"""Reporte markdown generado exclusivamente desde el JSON crudo de la Evaluación."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ayudas_evals import RAIZ_DATASET_VERSIONADO, copiar_subconjunto
from ayudas_evals_real import ejecutar_real_subconjunto
from docagent.evals.arnes import ejecutar_evaluacion, serializar_json
from docagent.evals.reporte import escribir_reporte, generar_reporte
from docagent.evals.simulador import ConfigSimulador

SIN_PERTURBACIONES = ConfigSimulador(
    tasa_error_clasificacion=0.0,
    tasa_campo_omitido=0.0,
    tasa_valor_erroneo=0.0,
    tasa_error_ocr=0.0,
)


def _resultado_dict(tmp_path: Path) -> dict[str, Any]:
    dataset = copiar_subconjunto(tmp_path / "dataset_reporte")
    resultado = ejecutar_evaluacion(
        dataset,
        split="eval",
        config_simulador=SIN_PERTURBACIONES,
        fecha_corrida=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        commit="commit-de-prueba",
    )
    return json.loads(serializar_json(resultado))


def test_reporte_contiene_secciones_y_valores_del_json_crudo(tmp_path: Path) -> None:
    datos = _resultado_dict(tmp_path)
    reporte = generar_reporte(datos)

    for encabezado in (
        "## Resumen de resultados",
        "## Condiciones",
        "## Composición del dataset",
        "## Exactitud por campo",
        "## Clasificación y calidad",
        "## Detección de inconsistencias",
        "## Flujo humano",
        "## Documento generado",
        "## Costo y latencia",
        "## Análisis de fallas",
        "## Límites",
        "## Corrida real — pendiente de clave OpenCode Go (ticket 12)",
    ):
        assert encabezado in reporte, encabezado

    # Condiciones declaradas desde el JSON.
    assert "commit-de-prueba" in reporte
    assert "2026-12-22T12:00:00Z" in reporte
    assert datos["condiciones"]["dataset"]["hash_manifiesto"] in reporte
    assert "eval-operador" in reporte
    assert "reglas@1" in reporte
    assert "clasificacion@1" in reporte and "extraccion@1" in reporte
    assert str(datos["simulador"]["config"]["semilla"]) in reporte

    # Valores de las métricas tomados del JSON (no recalculados por el reporte).
    extraccion = datos["metricas"]["extraccion"]["global"]["exactitud"]
    assert f"{extraccion['k']}/{extraccion['n']} = 100.0 %" in reporte
    assert "IC 95 %" in reporte
    assert (
        "Exactitud global macro (por tipo de documento): "
        "**100.0 % (media macro de 3 tipos, sin IC)**"
    ) in reporte
    assert "1/3 = 33.3 % (IC 95 % 6.1\u201379.2 %)" in reporte
    assert "Tasa de fugas" in reporte
    assert "0/2 = 0.0 % (IC 95 % 0.0\u201365.8 %)" in reporte

    # Límites obligatorios y sección de corrida real sin números de métricas.
    assert (
        "esta corrida determinista con ProveedorFalso/OcrFalso mide pipeline, reglas y "
        "arnés; no mide la calidad de un LLM; el split eval no es holdout ciego: se usó "
        "dev para desarrollo"
    ) in reporte
    seccion_real = reporte.split("## Corrida real — pendiente de clave OpenCode Go (ticket 12)")[1]
    assert "make eval-real" in seccion_real
    assert "docagent eval --proveedor opencode-go --split eval" in seccion_real
    assert "%" not in seccion_real
    assert "IC 95" not in seccion_real


def test_reporte_cambia_si_cambia_el_json_crudo(tmp_path: Path) -> None:
    datos = _resultado_dict(tmp_path)
    original = generar_reporte(datos)
    modificado = copy.deepcopy(datos)
    exactitud = modificado["metricas"]["extraccion"]["global"]["exactitud"]
    exactitud["k"] = 1
    exactitud["n"] = 2
    exactitud["valor"] = 0.5
    exactitud["ic95"] = [0.1, 0.9]
    reporte_modificado = generar_reporte(modificado)
    assert reporte_modificado != original
    assert "1/2 = 50.0 % (IC 95 % 10.0\u201390.0 %)" in reporte_modificado

    # Mutar un resultado de flujo también se refleja (tablas derivadas del JSON).
    otro = copy.deepcopy(datos)
    otro["metricas"]["flujo"]["tasa_straight_through"]["k"] = 0
    otro["metricas"]["flujo"]["tasa_straight_through"]["valor"] = 0.0
    otro["metricas"]["flujo"]["tasa_straight_through"]["ic95"] = [0.0, 0.6]
    reporte_otro = generar_reporte(otro)
    assert "0/3 = 0.0 % (IC 95 % 0.0\u201360.0 %)" in reporte_otro


def test_escribir_reporte_crea_directorios_y_es_estable(tmp_path: Path) -> None:
    datos = _resultado_dict(tmp_path)
    ruta = tmp_path / "salida" / "sub" / "reporte.md"
    escrita = escribir_reporte(datos, ruta)
    assert escrita == ruta
    assert ruta.read_text(encoding="utf-8") == generar_reporte(datos)


def test_reporte_combinado_determinista_y_real_sale_de_los_dos_json(tmp_path: Path) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_reporte_real")
    resultado_det = ejecutar_evaluacion(
        dataset,
        split="eval",
        config_simulador=SIN_PERTURBACIONES,
        fecha_corrida=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        commit="commit-det-prueba",
    )
    datos_det = json.loads(serializar_json(resultado_det))
    datos_real = ejecutar_real_subconjunto(dataset, tmp_path, commit="commit-real-prueba")
    reporte = generar_reporte(datos_det, datos_real=datos_real)

    assert reporte.startswith("# Evaluación de DocAgent\n")
    for encabezado in (
        "## Qué mide cada corrida",
        "## Corrida determinista — ProveedorFalso",
        "## Corrida real — OpenCode Go",
        "### Resumen de resultados",
        "### Condiciones",
        "### Exactitud por campo",
        "### Clasificación y calidad",
        "### Detección de inconsistencias",
        "### Flujo humano",
        "### Documento generado",
        "### Costo y latencia",
        "### Uso OpenCode por modelo (usage.opencode)",
        "### Cotejo `usage.opencode` vs `uso_proveedor`",
        "### Análisis de fallas",
        "### Límites",
        "### Por legajo (costo, latencia, tokens y error)",
    ):
        assert encabezado in reporte, encabezado
    assert "mide el modelo real" in reporte
    assert "mide el pipeline, las reglas, el arnés" in reporte

    parte_det, parte_real = reporte.split("## Corrida real — OpenCode Go", 1)
    assert "commit-det-prueba" in parte_det
    assert "commit-real-prueba" not in parte_det
    assert "commit-real-prueba" in parte_real
    assert "commit-det-prueba" not in parte_real
    assert "eval-real-prueba" in parte_real
    assert datos_real["condiciones"]["dataset"]["hash_manifiesto"] in parte_real
    assert "OcrFalso" in parte_real and "sin perturbaciones" in parte_real
    assert "`deepseek-v4.1-flash`" in parte_real
    assert "list_cost USD" in parte_real
    assert "Cotejo exacto" in parte_real
    assert "No es holdout ciego" in parte_real
    assert "no es producción" in parte_real
    assert "OCR de referencia" in parte_real
    assert "> **Corrida parcial" not in parte_real
    assert "Latencia del Proveedor por llamada" in reporte
    assert "total por legajo (suma de llamadas)" in parte_real
    assert "por llamada p50/p95" in parte_real

    # Los valores reales salen del JSON real (no están hardcodeados).
    exactitud_real = datos_real["metricas"]["extraccion"]["global"]["exactitud"]
    assert (
        f"{exactitud_real['k']}/{exactitud_real['n']} = "
        f"{exactitud_real['valor'] * 100:.1f} %"
    ) in parte_real
    uso_real = datos_real["uso_opencode"]["por_modelo"]["deepseek-v4.1-flash"]
    assert uso_real["list_cost_usd"] in parte_real
    assert uso_real["allowance_usd"] in parte_real
    assert uso_real["billing_source"] in parte_real
    assert str(datos_real["uso_opencode"]["total"]["llamadas_http"]) in parte_real
    assert datos_real["corrida_parcial"]["costo_total_usd"] in parte_real

    # Mutar el JSON real cambia la sección real y no la determinista.
    mutado = copy.deepcopy(datos_real)
    exactitud = mutado["metricas"]["extraccion"]["global"]["exactitud"]
    exactitud["k"] = 1
    exactitud["n"] = 2
    exactitud["valor"] = 0.5
    exactitud["ic95"] = [0.1, 0.9]
    mutado["uso_opencode"]["por_modelo"]["deepseek-v4.1-flash"]["list_cost_usd"] = "9.99"
    mutado["condiciones"]["modelo_extraccion"] = "modelo-mutado"
    mutado["corrida_parcial"].update(
        {
            "parcial": True,
            "motivo": "presupuesto_excedido",
            "legajos_completados": 1,
            "legajos_totales": 3,
            "costo_total_usd": "0.09",
            "list_cost_total_usd": "0.09",
        }
    )
    reporte_mutado = generar_reporte(datos_det, datos_real=mutado)
    parte_det_mutada, parte_real_mutada = reporte_mutado.split(
        "## Corrida real — OpenCode Go", 1
    )
    assert parte_det_mutada == parte_det
    assert "1/2 = 50.0 % (IC 95 % 10.0\u201390.0 %)" in parte_real_mutada
    assert "9.99" in parte_real_mutada
    assert "`modelo-mutado`" in parte_real_mutada
    assert "Corrida parcial por presupuesto" in parte_real_mutada
    assert "legajos completados **1** de 3" in parte_real_mutada
    assert "motivo `presupuesto_excedido`" in parte_real_mutada
    assert "USD 0.09" in parte_real_mutada


def test_reporte_sin_contratos_evaluados_lo_declara_sin_frase_vacia(tmp_path: Path) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_sin_contratos")
    datos_real = ejecutar_real_subconjunto(dataset, tmp_path, commit="commit-real-sin")
    for legajo in datos_real["legajos"]:
        legajo["contrato"] = None
        legajo["fuera_de_metrica_contrato"] = "requiere_revision"
        legajo["estado_procesamiento"] = "requiere_revision"
        legajo["estado_final"] = "requiere_revision"
    documento = datos_real["metricas"]["documento_generado"]
    documento["evaluados"] = 0
    documento["fuera_de_metrica"]["total"] = len(datos_real["legajos"])
    reporte = generar_reporte(datos_real=datos_real)
    assert "Sin contratos generados en esta corrida (N=0)." in reporte
    assert "Todos los contratos generados coinciden exactamente" not in reporte


def test_reporte_solo_real_tambien_se_genera(tmp_path: Path) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_solo_real")
    datos_real = ejecutar_real_subconjunto(dataset, tmp_path, commit="commit-real-solo")
    reporte = generar_reporte(datos_real=datos_real)
    assert reporte.startswith("# Evaluación de DocAgent — corrida real OpenCode Go")
    assert "## Corrida real — OpenCode Go" in reporte
    assert "commit-real-solo" in reporte
    assert "## Corrida determinista" not in reporte


def test_reporte_versionado_coincide_con_los_json_versionados() -> None:
    """El reporte commiteado se regenera byte a byte desde los dos JSON crudos."""
    raiz = RAIZ_DATASET_VERSIONADO.parents[2]
    ruta_json_det = raiz / "docs" / "eval" / "determinista.json"
    ruta_json_real = raiz / "docs" / "eval" / "real-opencode.json"
    ruta_reporte = raiz / "docs" / "evaluacion-docagent.md"
    assert ruta_json_det.is_file(), "Falta docs/eval/determinista.json (correr docagent eval)"
    assert ruta_json_real.is_file(), (
        "Falta docs/eval/real-opencode.json (correr docagent eval --proveedor opencode-go)"
    )
    assert ruta_reporte.is_file(), "Falta docs/evaluacion-docagent.md"
    datos_det = json.loads(ruta_json_det.read_text(encoding="utf-8"))
    datos_real = json.loads(ruta_json_real.read_text(encoding="utf-8"))
    assert (
        generar_reporte(datos_det, datos_real=datos_real)
        == ruta_reporte.read_text(encoding="utf-8")
    )
