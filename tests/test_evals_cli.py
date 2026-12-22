"""CLI ``docagent eval`` y target ``make eval`` sobre un subconjunto temporal."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ayudas_evals import RAIZ_DATASET_VERSIONADO, copiar_subconjunto
from conftest import RAIZ_REPO
from docagent.cli import main


def test_cli_eval_falso_sobre_subconjunto_genera_json_y_reporte(
    entorno_limpio: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_cli")
    ruta_json = tmp_path / "salida" / "eval.json"
    ruta_reporte = tmp_path / "salida" / "reporte.md"
    codigo = main(
        [
            "eval",
            "--proveedor",
            "falso",
            "--split",
            "eval",
            "--dataset",
            str(dataset),
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_reporte),
        ]
    )
    assert codigo == 0
    assert ruta_json.is_file()
    assert ruta_reporte.is_file()
    datos = json.loads(ruta_json.read_text(encoding="utf-8"))
    assert datos["schema_version"] == "evaluacion@1"
    assert datos["condiciones"]["proveedor"] == "falso"
    assert datos["condiciones"]["commit"]  # SHA de git o "desconocido"
    assert datos["condiciones"]["reloj_evaluacion"] == "2026-12-22T12:00:00Z"
    assert datos["condiciones"]["operador_evaluacion"] == "eval-operador"
    assert datos["condiciones"]["dataset"]["hash_manifiesto"] == json.loads(
        (RAIZ_DATASET_VERSIONADO / "manifiesto.json").read_text(encoding="utf-8")
    )["hash_manifiesto"]
    assert len(datos["legajos"]) == 3
    assert "metricas" in datos and "extraccion" in datos["metricas"]
    reporte = ruta_reporte.read_text(encoding="utf-8")
    assert reporte.startswith("# Evaluación de DocAgent — corrida determinista")
    assert "## Corrida real — pendiente de clave OpenCode Go (ticket 12)" in reporte
    assert datos["condiciones"]["dataset"]["hash_manifiesto"] in reporte
    assert "make eval-real" in reporte

    salida = capsys.readouterr().out.strip().splitlines()[-1]
    resumen = json.loads(salida)
    assert resumen["legajos"] == 3
    assert resumen["salida_json"] == str(ruta_json)
    assert resumen["reporte"] == str(ruta_reporte)
    # No se crea ni toca la base de demo por defecto.
    assert not (entorno_limpio / "var").exists()


def test_cli_eval_opencode_go_queda_para_el_ticket_12(
    entorno_limpio: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ruta_json = tmp_path / "no_debe_crearse.json"
    ruta_reporte = tmp_path / "no_debe_crearse.md"
    codigo = main(
        [
            "eval",
            "--proveedor",
            "opencode-go",
            "--split",
            "eval",
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_reporte),
        ]
    )
    assert codigo == 2
    salida = capsys.readouterr()
    assert "ticket 12" in salida.err
    assert "opencode-go" in salida.err
    assert "Traceback" not in salida.err
    assert not ruta_json.exists()
    assert not ruta_reporte.exists()
    assert not (entorno_limpio / "var").exists()


def test_cli_eval_dataset_inexistente_devuelve_error_claro(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ruta_json = tmp_path / "no_debe_crearse.json"
    codigo = main(
        [
            "eval",
            "--proveedor",
            "falso",
            "--dataset",
            str(tmp_path / "dataset_inexistente"),
            "--salida-json",
            str(ruta_json),
        ]
    )
    assert codigo == 1
    salida = capsys.readouterr()
    assert "No se pudo ejecutar la evaluación" in salida.err
    assert "Traceback" not in salida.err
    assert not ruta_json.exists()


def test_makefile_declara_target_eval() -> None:
    makefile = (RAIZ_REPO / "Makefile").read_text(encoding="utf-8")
    assert "eval:" in makefile
    assert "docagent eval --proveedor falso --split eval" in makefile
    assert "eval" in makefile.split(".PHONY:", 1)[1].splitlines()[0]
