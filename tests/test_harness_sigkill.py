"""Prueba real SIGKILL: corre en Linux/POSIX; en Windows se marca omitida."""

from __future__ import annotations

from pathlib import Path

import pytest

from docagent.harness.config import ConfigHarness
from docagent.harness.sigkill import disponible_sigkill, ejecutar_sigkill

RAIZ_DATASET = Path(__file__).resolve().parents[1] / "data" / "sintetico" / "v1"


def test_sigkill_se_marca_omitido_fuera_de_posix() -> None:
    disponible, motivo = disponible_sigkill()
    if disponible:
        pytest.skip("Entorno POSIX: la prueba real corre en el test siguiente.")
    resultado = ejecutar_sigkill(
        ConfigHarness(n_sigkill=1),
        pg_url="postgresql://no-se-usa-en-este-test",
        directorio_dataset=RAIZ_DATASET,
    )
    assert resultado["disponible"] is False
    assert motivo is not None
    assert "SIGKILL" in motivo
    assert resultado["escenarios"] == []
    assert "comando_sugerido" in resultado


@pytest.mark.postgres
@pytest.mark.skipif(not disponible_sigkill()[0], reason="SIGKILL real sólo en Linux/POSIX")
def test_sigkill_real_extraccion_y_generacion_linux(pg_url: str) -> None:
    resultado = ejecutar_sigkill(
        ConfigHarness(n_sigkill=1),
        pg_url=pg_url,
        directorio_dataset=RAIZ_DATASET,
        n=1,
    )
    assert resultado["disponible"] is True
    por_nombre = {item["nombre"]: item for item in resultado["escenarios"]}
    assert set(por_nombre) == {"sigkill_extraccion", "sigkill_generacion"}
    for nombre, item in por_nombre.items():
        agg = item["agregado"]
        assert agg["n"] == 1, nombre
        assert agg["completadas"] == 1, nombre
        assert agg["verificaciones_fallidas"] == [], nombre
        rep = item["repeticiones"][0]
        assert rep["ok"] is True, nombre
        assert rep["extra"]["senal"] == "SIGKILL"
        assert rep["extra"]["returncode"] == -9
        assert rep["tiempo_reclamo_ms"] > 0
        assert rep["tiempo_reanudacion_ms"] >= rep["tiempo_reclamo_ms"]
        assert rep["auditoria_valida"] is True
        assert rep["invariante_presupuesto"] is True
        assert rep["reservas_abiertas"] == 0
    extraccion = por_nombre["sigkill_extraccion"]["repeticiones"][0]
    assert extraccion["estado_legajo"] == "listo_para_aprobacion"
    assert extraccion["pasos_total"] == 4
    assert extraccion["contratos_generados"] == 0
    assert extraccion["costo_liquidado_usd"] == "0.080000"
    assert extraccion["costo_no_liquidado_usd"] == "0.010000"
    generacion = por_nombre["sigkill_generacion"]["repeticiones"][0]
    assert generacion["estado_legajo"] == "contrato_generado"
    assert generacion["contratos_generados"] == 1
    assert generacion["pasos_total"] == 5
    assert generacion["costo_liquidado_usd"] == "0.080000"
    assert generacion["costo_no_liquidado_usd"] == "0.000000"
