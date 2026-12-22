"""Benchmark de overhead del harness P6 (3 brazos sobre un legajo eval)."""

from __future__ import annotations

from pathlib import Path

import pytest

from docagent.harness.benchmark import ejecutar_benchmark
from docagent.harness.config import ConfigHarness

pytestmark = pytest.mark.postgres

RAIZ_DATASET = Path(__file__).resolve().parents[1] / "data" / "sintetico" / "v1"


def test_benchmark_tres_brazos_con_un_legajo(pg_url: str) -> None:
    resultado = ejecutar_benchmark(
        ConfigHarness(),
        pg_url=pg_url,
        directorio_dataset=RAIZ_DATASET,
        legajos_limite=("eval-001",),
        repeticiones=1,
        pases_warmup=0,
    )
    brazos = {brazo["nombre"]: brazo for brazo in resultado["brazos"]}
    assert set(brazos) == {
        "A_en_proceso_sqlite",
        "B_en_proceso_postgresql",
        "C_durable_postgresql_worker",
    }
    assert resultado["config"]["pases_warmup_descartados"] == 0
    assert resultado["config"]["repeticiones"] == 1
    assert resultado["entorno"]["postgresql"].get("version", "").startswith("PostgreSQL")
    for nombre, brazo in brazos.items():
        agg = brazo["agregado"]
        rep = brazo["repeticiones"][0]
        assert len(brazo["repeticiones"]) == 1
        assert rep["legajos"] == 1
        assert rep["estados"] == {"contrato_generado": 1}
        assert rep["llamadas_proveedor"] == 8
        assert agg["por_fase"]["total"]["n"] == 1
        assert agg["por_fase"]["total"]["mediana_ms"] is not None
        assert agg["por_fase"]["generacion"]["n"] == 1
        assert agg["por_paso"]["clasificacion"]["n"] == 1
        assert agg["por_paso"]["generacion"]["n"] == 1
        if nombre == "C_durable_postgresql_worker":
            assert rep["tareas"] == 2
            assert rep["intentos"] == 2
            assert rep["reservas"] == 8
        else:
            assert rep["tareas"] == 0
            assert rep["reservas"] == 0
    assert brazos["A_en_proceso_sqlite"]["repeticiones"][0]["db"]["motor"] == "sqlite"
    assert brazos["A_en_proceso_sqlite"]["repeticiones"][0]["db"]["sentencias"] > 0
    assert brazos["B_en_proceso_postgresql"]["repeticiones"][0]["db"]["xact_commit"] > 0
    assert (
        brazos["C_durable_postgresql_worker"]["repeticiones"][0]["db"]["xact_commit"]
        > brazos["B_en_proceso_postgresql"]["repeticiones"][0]["db"]["xact_commit"]
    )
