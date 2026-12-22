"""CLI ``docagent eval`` y target ``make eval`` sobre un subconjunto temporal."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ayudas_evals import LEGAJOS_SUBCONJUNTO, RAIZ_DATASET_VERSIONADO, copiar_subconjunto
from ayudas_evals_real import crear_pdftoppm_falso, encolar_legajo
from conftest import RAIZ_REPO
from docagent.cli import main
from docagent.dataset import cargar_ground_truth
from servidor_http_falso import ServidorFalso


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


def test_cli_eval_opencode_go_sin_clave_falla_claro_sin_fallback(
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
    assert codigo != 0
    assert codigo == 2
    salida = capsys.readouterr()
    assert "OPENCODE_API_KEY" in salida.err
    assert "proveedor_sin_clave" in salida.err
    assert "opencode-go" in salida.err
    assert "Traceback" not in salida.err
    assert not ruta_json.exists()
    assert not ruta_reporte.exists()
    assert not (entorno_limpio / "var").exists()


def test_cli_eval_opencode_go_con_servidor_falso_genera_json_real_y_reporte_combinado(
    entorno_limpio: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = copiar_subconjunto(tmp_path / "dataset_cli_real")
    legajos = {
        legajo_id: cargar_ground_truth(dataset / "eval" / legajo_id)
        for legajo_id in LEGAJOS_SUBCONJUNTO
    }
    ruta_json_det = tmp_path / "salida" / "determinista.json"
    ruta_json_real = tmp_path / "salida" / "real-opencode.json"
    ruta_reporte = tmp_path / "salida" / "reporte.md"
    codigo_det = main(
        [
            "eval",
            "--proveedor",
            "falso",
            "--split",
            "eval",
            "--dataset",
            str(dataset),
            "--salida-json",
            str(ruta_json_det),
            "--reporte",
            str(ruta_reporte),
            "--commit",
            "commit-det-cli",
        ]
    )
    assert codigo_det == 0
    capsys.readouterr()

    pdftoppm = crear_pdftoppm_falso(tmp_path / "bin")
    monkeypatch.setenv("PATH", f"{pdftoppm.parent}{os.pathsep}{os.environ.get('PATH', '')}")
    clave = "clave-sintetica-cli-eval-real"
    monkeypatch.setenv("OPENCODE_API_KEY", clave)
    monkeypatch.setenv("OPENCODE_SESSION_ID", "eval-cli-test")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_CORRIDA", "2.00")
    monkeypatch.setenv("DOCAGENT_PRESUPUESTO_USD_LEGAJO", "0.25")
    with ServidorFalso() as servidor:
        monkeypatch.setenv("OPENCODE_GO_BASE_URL", servidor.base_url)
        for legajo_id in LEGAJOS_SUBCONJUNTO:
            encolar_legajo(servidor, legajos[legajo_id])
        codigo = main(
            [
                "eval",
                "--proveedor",
                "opencode-go",
                "--split",
                "eval",
                "--dataset",
                str(dataset),
                "--salida-json",
                str(ruta_json_real),
                "--reporte",
                str(ruta_reporte),
                "--commit",
                "commit-real-cli",
                "--modelo",
                "deepseek-v4.1-flash",
                "--presupuesto-usd",
                "1.50",
            ]
        )
        peticiones = list(servidor.peticiones)

    assert codigo == 0
    assert ruta_json_real.is_file()
    assert ruta_reporte.is_file()
    capturado = capsys.readouterr()
    assert clave not in capturado.out
    assert clave not in capturado.err
    datos = json.loads(ruta_json_real.read_text(encoding="utf-8"))
    assert datos["condiciones"]["tipo_corrida"] == "real"
    assert datos["condiciones"]["proveedor"] == "opencode-go"
    assert datos["condiciones"]["commit"] == "commit-real-cli"
    assert datos["condiciones"]["sesion_opencode"] == "eval-cli-test"
    assert datos["condiciones"]["modelo_clasificacion"] == "deepseek-v4.1-flash"
    assert datos["condiciones"]["modelo_extraccion"] == "deepseek-v4.1-flash"
    assert datos["condiciones"]["presupuesto_usd_corrida"] == "1.5"
    assert datos["condiciones"]["presupuesto_usd_legajo"] == "0.25"
    assert len(datos["legajos"]) == 3
    assert datos["uso_opencode"]["por_modelo"]["deepseek-v4.1-flash"]["llamadas_http"] == 23
    assert datos["uso_opencode"]["cotejo"]["costo_coincide"] is True
    assert datos["corrida_parcial"]["parcial"] is False
    assert datos["corrida_parcial"]["legajos_completados"] == 3
    assert len(peticiones) == 23
    assert all(p.headers["x-opencode-session"] == "eval-cli-test" for p in peticiones)

    reporte = ruta_reporte.read_text(encoding="utf-8")
    assert reporte.startswith("# Evaluación de DocAgent\n")
    assert "## Corrida determinista — ProveedorFalso" in reporte
    assert "## Corrida real — OpenCode Go" in reporte
    assert "commit-real-cli" in reporte
    assert "eval-cli-test" in reporte
    assert "list_cost USD" in reporte
    assert "Cotejo `usage.opencode` vs `uso_proveedor`" in reporte
    assert clave not in reporte
    assert clave not in ruta_json_real.read_text(encoding="utf-8")
    assert clave not in ruta_json_det.read_text(encoding="utf-8")

    salida = capturado.out.strip().splitlines()[-1]
    resumen = json.loads(salida)
    assert resumen["proveedor"] == "opencode-go"
    assert resumen["legajos"] == 3
    assert resumen["parcial"] is False
    assert resumen["legajos_completados"] == 3
    assert resumen["commit"] == "commit-real-cli"
    assert resumen["salida_json"] == str(ruta_json_real)
    assert resumen["reporte"] == str(ruta_reporte)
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


def test_makefile_declara_target_eval_real_con_presupuesto_acotado() -> None:
    makefile = (RAIZ_REPO / "Makefile").read_text(encoding="utf-8")
    assert "eval-real:" in makefile
    assert "DOCAGENT_PRESUPUESTO_USD_CORRIDA ?= 2.00" in makefile
    assert "DOCAGENT_PRESUPUESTO_USD_LEGAJO ?= 0.25" in makefile
    assert "DOCAGENT_MODELO_CLASIFICACION ?= deepseek-v4.1-flash" in makefile
    assert "OPENCODE_SESSION_ID ?= eval-real-20261222" in makefile
    assert "EVAL_REAL_SALIDA_JSON ?= docs/eval/real-opencode.json" in makefile
    assert "--proveedor opencode-go --split eval" in makefile
    assert "--salida-json $(EVAL_REAL_SALIDA_JSON)" in makefile
    phony = makefile.split(".PHONY:", 1)[1].splitlines()[0]
    assert "eval-real" in phony


def test_readme_documenta_eval_real_y_docker_sin_clave_en_comando() -> None:
    readme = (RAIZ_REPO / "README.md").read_text(encoding="utf-8")
    assert "make eval-real" in readme
    assert "docker run --rm" in readme
    assert "--env-file" in readme
    assert "DOCAGENT_PRESUPUESTO_USD_CORRIDA=2.00" in readme
    assert "OPENCODE_SESSION_ID=eval-real-20261222" in readme
    assert "docs/eval/real-opencode.json" in readme
    assert "OcrFalso" in readme and "sin perturbaciones" in readme
