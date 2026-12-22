"""Reporte markdown generado exclusivamente desde el JSON crudo de la Evaluación."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ayudas_evals import RAIZ_DATASET_VERSIONADO, copiar_subconjunto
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


def test_reporte_versionado_coincide_con_el_json_versionado() -> None:
    """El reporte commiteado se regenera byte a byte desde docs/eval/determinista.json."""
    ruta_json = RAIZ_DATASET_VERSIONADO.parents[2] / "docs" / "eval" / "determinista.json"
    ruta_reporte = RAIZ_DATASET_VERSIONADO.parents[2] / "docs" / "evaluacion-docagent.md"
    assert ruta_json.is_file(), "Falta docs/eval/determinista.json (correr docagent eval)"
    assert ruta_reporte.is_file(), "Falta docs/evaluacion-docagent.md"
    datos = json.loads(ruta_json.read_text(encoding="utf-8"))
    assert generar_reporte(datos) == ruta_reporte.read_text(encoding="utf-8")
