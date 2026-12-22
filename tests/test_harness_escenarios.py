"""Tests del harness determinista P6: escenarios versionados y ejecución real."""

from __future__ import annotations

from pathlib import Path

import pytest

from docagent.harness.config import ConfigHarness
from docagent.harness.escenarios import DEFINICIONES, ejecutar_escenarios

pytestmark = pytest.mark.postgres

RAIZ_DATASET = Path(__file__).resolve().parents[1] / "data" / "sintetico" / "v1"

NOMBRES_ESPERADOS = {
    "caida_entre_pasos",
    "caida_extraccion_antes_reservar",
    "caida_extraccion_despues_reservar",
    "caida_extraccion_despues_llamar",
    "caida_extraccion_despues_confirmar_documento",
    "arriendo_vencido_fencing",
    "dos_workers_compitiendo",
    "timeout_reintento",
    "rate_limit_retry_after",
    "5xx_agotado",
    "error_permanente",
    "backoff_persiste_reinicio",
    "procesar_duplicado_secuencial",
    "procesar_duplicado_concurrente",
    "contrato_duplicado_secuencial",
    "contrato_duplicado_concurrente",
    "flujo_excepcion_resolucion_contrato",
    "aprobacion_duplicada_409",
    "rechazo_terminal",
    "crash_entre_aprobacion_y_generacion",
    "caida_generacion",
    "presupuesto_exacto",
    "presupuesto_insuficiente",
    "presupuesto_no_liquidada_reintento_explicito",
    "otel_trazabilidad_completa",
}


def test_escenarios_versionados_unicos_y_completos() -> None:
    nombres = [definicion.nombre for definicion in DEFINICIONES]
    assert len(nombres) == len(set(nombres))
    assert set(nombres) == NOMBRES_ESPERADOS
    for definicion in DEFINICIONES:
        assert definicion.descripcion.strip()
        assert definicion.categoria in {
            "recuperacion",
            "fencing",
            "concurrencia",
            "reintentos",
            "duplicados",
            "flujo",
            "presupuesto",
            "otel",
        }


def test_escenarios_deterministas_clave_contra_postgres(pg_url: str) -> None:
    cfg = ConfigHarness(n_escenarios=1, espera_segundos=60.0)
    seleccion = (
        "caida_extraccion_despues_reservar",
        "rate_limit_retry_after",
        "presupuesto_insuficiente",
        "aprobacion_duplicada_409",
        "otel_trazabilidad_completa",
    )
    resultado = ejecutar_escenarios(
        cfg,
        pg_url=pg_url,
        directorio_dataset=RAIZ_DATASET,
        solo=seleccion,
    )
    assert resultado["resumen"]["escenarios"] == len(seleccion)
    assert resultado["resumen"]["completadas"] == resultado["resumen"]["repeticiones_totales"]
    por_nombre = {item["nombre"]: item for item in resultado["escenarios"]}
    for nombre in seleccion:
        item = por_nombre[nombre]
        assert item["agregado"]["n"] == 1
        assert item["agregado"]["completadas"] == 1
        assert item["agregado"]["verificaciones_fallidas"] == []
        assert item["agregado"]["errores_ejecucion"] == []
        assert item["repeticiones"][0]["ok"] is True

    reserva = por_nombre["caida_extraccion_despues_reservar"]["repeticiones"][0]
    assert reserva["costo_no_liquidado_usd"] == "0.010000"
    assert reserva["costo_liquidado_usd"] == "0.080000"
    assert reserva["reservas_abiertas"] == 0
    assert reserva["llamadas_proveedor"] == 8
    assert reserva["pasos_completados_una_vez"] is True

    retry_after = por_nombre["rate_limit_retry_after"]["repeticiones"][0]
    assert retry_after["costo_liberado_usd"] == "0.010000"
    assert retry_after["llamadas_proveedor"] == 9
    assert retry_after["estado_legajo"] == "listo_para_aprobacion"

    presupuesto = por_nombre["presupuesto_insuficiente"]["repeticiones"][0]
    assert presupuesto["estado_tarea"] == "presupuesto_agotado"
    assert presupuesto["estado_legajo"] == "error_procesamiento"
    assert presupuesto["llamadas_proveedor"] == 7
    assert presupuesto["costo_liquidado_usd"] == "0.070000"
    assert presupuesto["invariante_presupuesto"] is True

    aprobacion = por_nombre["aprobacion_duplicada_409"]["repeticiones"][0]
    assert aprobacion["snapshots"] == 1
    assert aprobacion["contratos_generados"] == 0
    assert aprobacion["extra"]["status_http"] == [200, 409]

    otel = por_nombre["otel_trazabilidad_completa"]["repeticiones"][0]
    datos_otel = otel["extra"]["otel"]
    assert datos_otel["trace_ids_distintos"] == 1
    assert datos_otel["span_ids_intentos_distintos"] == 3
    assert datos_otel["links_intento_anterior"] is True
    assert datos_otel["links_aprobacion"] is True
    assert datos_otel["genai_no_content"] is True
    assert datos_otel["pii_fugas"] == 0
    assert datos_otel["spans_abiertos"] == 0
    assert datos_otel["trazas_legajo_origenes"] == ["procesar", "aprobar", "contrato"]
