"""Validación de completitud del dataset eval en el harness P6 (ticket 21)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest

from docagent.harness import cli as harness_cli
from docagent.harness.observacion import cargar_split, ejecutar_no_regresion

RAIZ_DATASET = Path(__file__).resolve().parents[1] / "data" / "sintetico" / "v1"


def test_dataset_eval_real_completo_tiene_30_legajos() -> None:
    _manifiesto, legajos, archivos = cargar_split(RAIZ_DATASET, "eval")
    assert len(legajos) == 30
    assert [gt.legajo_id for gt in legajos] == [f"eval-{i:03d}" for i in range(1, 31)]
    assert set(archivos) == {gt.legajo_id for gt in legajos}
    assert sum(len(gt.documentos) for gt in legajos) == 122


def test_dataset_con_legajo_faltante_falla_antes_de_comparar(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    shutil.copytree(RAIZ_DATASET, dataset)
    shutil.rmtree(dataset / "eval" / "eval-017")
    with pytest.raises(ValueError) as excinfo:
        cargar_split(dataset, "eval")
    mensaje = str(excinfo.value)
    assert "eval-017" in mensaje
    assert "Faltan" in mensaje or "faltan" in mensaje
    with pytest.raises(ValueError):
        ejecutar_no_regresion(dataset, pg_url="postgresql://no-se-usa")


def test_dataset_con_ground_truth_faltante_falla(tmp_path: Path) -> None:
    dataset = tmp_path / "dataset"
    shutil.copytree(RAIZ_DATASET, dataset)
    (dataset / "eval" / "eval-005" / "ground_truth.json").unlink()
    with pytest.raises(ValueError) as excinfo:
        cargar_split(dataset, "eval")
    assert "eval-005" in str(excinfo.value)


def test_cli_falla_con_dataset_incompleto_sin_generar_salidas(tmp_path: Path, capsys: Any) -> None:
    dataset = tmp_path / "dataset"
    shutil.copytree(RAIZ_DATASET, dataset)
    shutil.rmtree(dataset / "eval" / "eval-030")
    ruta_json = tmp_path / "salida.json"
    ruta_md = tmp_path / "reporte.md"
    codigo = harness_cli.main(
        [
            "--solo",
            "no_regresion",
            "--pg-url",
            "postgresql://no-se-usa",
            "--dataset",
            str(dataset),
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_md),
        ]
    )
    assert codigo != 0
    assert not ruta_json.exists()
    assert not ruta_md.exists()
    err = capsys.readouterr().err
    assert "eval-030" in err
    assert "Dataset inválido" in err
