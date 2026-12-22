"""No regresión funcional P3 (en proceso SQLite) vs P6 durable PostgreSQL + worker."""

from __future__ import annotations

from pathlib import Path

import pytest

from docagent.harness.observacion import ResultadoModo, comparar_modos, ejecutar_no_regresion

pytestmark = pytest.mark.postgres

RAIZ_DATASET = Path(__file__).resolve().parents[1] / "data" / "sintetico" / "v1"
LEGAJOS = ("eval-001", "eval-012", "eval-030")


def test_no_regresion_subconjunto_eval_sin_diferencias(pg_url: str) -> None:
    resultado = ejecutar_no_regresion(
        RAIZ_DATASET,
        pg_url=pg_url,
        legajos_limite=LEGAJOS,
    )
    assert set(resultado) == {"tasas_0"}
    bloque = resultado["tasas_0"]
    assert bloque["diferencias_total"] == 0
    assert bloque["diferencias"] == []
    assert bloque["comparados"]["legajos"] == 3
    assert bloque["comparados"]["documentos"] == 12
    assert bloque["comparados"]["contratos"] == 1
    assert bloque["comparados"]["snapshots"] == 1
    assert bloque["comparados"]["campos"] > 0
    assert (
        bloque["comparados"]["pasos"] == 13
    )  # 4 del limpio + 4 y 4 de los dos en revisión + generación
    assert bloque["resumen_funcional"]["estados"] == {
        "contrato_generado": 1,
        "requiere_revision": 2,
    }
    modos = {modo["modo"]: modo for modo in bloque["modos"]}
    assert set(modos) == {"en_proceso_sqlite", "durable_postgres_worker"}
    assert (
        modos["en_proceso_sqlite"]["llamadas_proveedor"]
        == modos["durable_postgres_worker"]["llamadas_proveedor"]
        == 23
    )
    for detalle in bloque["detalle_legajos"]:
        assert detalle["estado_final"] in {"contrato_generado", "requiere_revision"}
    limpio = next(d for d in bloque["detalle_legajos"] if d["legajo_id"] == "eval-001")
    assert limpio["estado_final"] == "contrato_generado"
    assert len(limpio["contratos"]) == 1
    assert limpio["snapshot_hash"]
    assert limpio["contratos"][0]["docx_sha256"]
    assert limpio["contratos"][0]["pdf_sha256"]


def _observacion_minima(legajo_id: str, *, valor: str = "x") -> dict[str, object]:
    return {
        "legajo_id": legajo_id,
        "estado_procesamiento": "listo_para_aprobacion",
        "estado_final": "contrato_generado",
        "error_aprobacion": None,
        "error_contrato": None,
        "documentos": [{"sha256": "abc"}],
        "campos": [{"sha256": "abc", "campo": "numero_dni", "valor": valor}],
        "pasos": [{"paso": "recepcion", "estado": "completado"}],
        "hallazgos": [],
        "excepciones": [],
        "snapshot": {"hash_contenido": "h", "contenido": {}},
        "contratos": [],
        "uso_proveedor": {"llamadas": 1, "por_paso": []},
    }


def test_comparar_modos_detecta_diferencias() -> None:
    izquierda = ResultadoModo(
        modo="a",
        observaciones=[_observacion_minima("eval-001")],
        tiempo_total_s=0.1,
        llamadas_proveedor=1,
        latencias_por_legajo_ms={},
    )
    derecha = ResultadoModo(
        modo="b",
        observaciones=[_observacion_minima("eval-001", valor="y")],
        tiempo_total_s=0.1,
        llamadas_proveedor=1,
        latencias_por_legajo_ms={},
    )
    diferencias, conteos = comparar_modos(izquierda, derecha)
    assert len(diferencias) == 1
    assert diferencias[0]["ruta"].endswith("campos[0].valor")
    assert conteos["comparados"]["legajos"] == 1
    iguales, _ = comparar_modos(izquierda, izquierda)
    assert iguales == []
