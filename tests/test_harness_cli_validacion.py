"""Validación de conteos de repetición del CLI y ConfigHarness P6."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from docagent.harness import cli as harness_cli
from docagent.harness.benchmark import ejecutar_benchmark
from docagent.harness.config import ConfigHarness
from docagent.harness.sigkill import ejecutar_sigkill


def test_config_harness_rechaza_conteos_no_positivos_y_permite_warmup_cero() -> None:
    for kwargs in (
        {"n_escenarios": 0},
        {"n_escenarios": -1},
        {"n_sigkill": 0},
        {"n_sigkill": -2},
        {"repeticiones_benchmark": 0},
        {"repeticiones_benchmark": -1},
        {"pases_warmup_benchmark": -1},
    ):
        with pytest.raises(ValueError):
            ConfigHarness(**kwargs)
    cfg = ConfigHarness(
        n_escenarios=1,
        n_sigkill=1,
        repeticiones_benchmark=1,
        pases_warmup_benchmark=0,
    )
    assert cfg.pases_warmup_benchmark == 0
    assert cfg.n_escenarios == 1


@pytest.mark.parametrize(
    "argumentos",
    [
        ["--solo", "escenarios", "--n-escenarios", "0"],
        ["--solo", "escenarios", "--n-escenarios", "-1"],
        ["--solo", "sigkill", "--n-sigkill", "0"],
        ["--solo", "sigkill", "--n-sigkill", "-3"],
        ["--solo", "benchmark", "--repeticiones-benchmark", "0"],
        ["--solo", "benchmark", "--repeticiones-benchmark", "-2"],
        ["--solo", "benchmark", "--warmup-benchmark", "-1"],
    ],
)
def test_cli_rechaza_conteos_invalidos_sin_generar_salidas(
    tmp_path: Path, argumentos: list[str], capsys: Any
) -> None:
    ruta_json = tmp_path / "salida.json"
    ruta_md = tmp_path / "reporte.md"
    codigo = harness_cli.main(
        [
            *argumentos,
            "--pg-url",
            "postgresql://no-se-usa",
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_md),
        ]
    )
    assert codigo != 0
    assert not ruta_json.exists()
    assert not ruta_md.exists()
    assert "Argumentos inválidos" in capsys.readouterr().err


def test_cli_acepta_warmup_cero_y_valores_validos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    llamadas: list[ConfigHarness] = []

    def _fake_dataset_info(dataset: Path) -> dict[str, Any]:
        return {
            "directorio": dataset.as_posix(),
            "version": "sintetico-v1",
            "split": "eval",
            "hash_manifiesto": "hash-demo",
            "legajos": 30,
            "documentos": 122,
            "campos_esperados": 582,
        }

    def _fake_entorno(_pg_url: str) -> dict[str, Any]:
        return {"sistema": "Linux"}

    def _fake_benchmark(
        cfg: ConfigHarness, *, pg_url: str, directorio_dataset: str | Path
    ) -> dict[str, Any]:
        del pg_url, directorio_dataset
        llamadas.append(cfg)
        return {
            "brazos": [],
            "entorno": {"sistema": "Linux"},
            "config": {
                "repeticiones": cfg.repeticiones_benchmark,
                "pases_warmup_descartados": cfg.pases_warmup_benchmark,
            },
        }

    monkeypatch.setattr(harness_cli, "_dataset_info", _fake_dataset_info)
    monkeypatch.setattr(harness_cli, "entorno_medicion", _fake_entorno)
    monkeypatch.setattr(harness_cli, "ejecutar_benchmark", _fake_benchmark)
    monkeypatch.setattr(harness_cli, "_commit_git", lambda: "commit-prueba")
    ruta_json = tmp_path / "bench.json"
    ruta_md = tmp_path / "bench.md"
    codigo = harness_cli.main(
        [
            "--solo",
            "benchmark",
            "--pg-url",
            "postgresql://no-se-usa",
            "--dataset",
            "data/sintetico/v1",
            "--n-escenarios",
            "1",
            "--n-sigkill",
            "1",
            "--repeticiones-benchmark",
            "2",
            "--warmup-benchmark",
            "0",
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_md),
        ]
    )
    assert codigo == 0
    assert ruta_json.is_file() and ruta_md.is_file()
    assert len(llamadas) == 1
    assert llamadas[0].pases_warmup_benchmark == 0
    assert llamadas[0].repeticiones_benchmark == 2
    datos = json.loads(ruta_json.read_text(encoding="utf-8"))
    assert datos["condiciones"]["config"]["pases_warmup_benchmark"] == 0
    assert datos["condiciones"]["config"]["repeticiones_benchmark"] == 2


def test_benchmark_y_sigkill_rechazan_repeticiones_cero_sin_tocar_pg(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError):
        ejecutar_benchmark(
            ConfigHarness(),
            pg_url="postgresql://no-se-usa",
            directorio_dataset=tmp_path,
            repeticiones=0,
        )
    with pytest.raises(ValueError):
        ejecutar_benchmark(
            ConfigHarness(),
            pg_url="postgresql://no-se-usa",
            directorio_dataset=tmp_path,
            repeticiones=1,
            pases_warmup=-1,
        )
    with pytest.raises(ValueError):
        ejecutar_sigkill(
            ConfigHarness(),
            pg_url="postgresql://no-se-usa",
            directorio_dataset=tmp_path,
            n=0,
        )
