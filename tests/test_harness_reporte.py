"""Smoke real sin clave, reporte reproducible y pruebas sin red de P6-21."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from docagent.harness import cli as harness_cli
from docagent.harness.reporte import generar_reporte_durabilidad
from docagent.harness.smoke_real import ESTADO_PENDIENTE
from docagent.harness.smoke_real import main as smoke_main

RAIZ_REPO = Path(__file__).resolve().parents[1]


def test_smoke_real_sin_clave_queda_pendiente_sin_red(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    codigo = smoke_main([])
    assert codigo == 0
    salida = capsys.readouterr().out
    assert ESTADO_PENDIENTE in salida
    assert "OPENCODE_API_KEY" in salida


def _json_minimo() -> dict[str, Any]:
    prop = {"k": 2, "n": 2, "valor": 1.0, "ic95": [0.3424, 1.0]}
    stats = {"n": 2, "mediana": 1.5, "max": 3.0, "min": 1.0}
    return {
        "schema_version": "durabilidad-p6@1",
        "condiciones": {
            "fecha_corrida": "2026-12-22T12:00:00Z",
            "commit": "abc123",
            "entorno": {"sistema": "Linux", "os": "Linux-test", "python": "3.12"},
            "config": {"n_escenarios": 2, "arriendo_segundos": 30.0},
            "dataset": {"version": "sintetico-v1", "legajos": 1},
        },
        "escenarios": {
            "resumen": {
                "escenarios": 1,
                "repeticiones_totales": 2,
                "completadas": 2,
                "tasa_completadas": prop,
            },
            "escenarios": [
                {
                    "nombre": "escenario_demo",
                    "categoria": "recuperacion",
                    "agregado": {
                        "n": 2,
                        "completadas": 2,
                        "tasa_completadas": prop,
                        "tiempo_reclamo_simulado_s": stats,
                        "tiempo_reanudacion_simulado_s": stats,
                        "duplicados": {
                            "total": {"llamadas_proveedor": 1},
                            "max": {"llamadas_proveedor": 1},
                        },
                        "costos": {
                            "liquidado_usd": "0.080000",
                            "no_liquidado_usd": "0.010000",
                            "liberado_usd": "0.000000",
                        },
                        "llamadas_proveedor_max": 9,
                        "invariante_ok": 2,
                        "reservas_abiertas_max": 0,
                        "verificaciones_fallidas": [],
                        "errores_ejecucion": [],
                    },
                    "repeticiones": [],
                }
            ],
        },
        "sigkill": {
            "disponible": False,
            "motivo": "omitido en test",
            "escenarios": [],
            "resumen": {},
            "comando_sugerido": "python scripts/harness_durabilidad.py",
        },
        "benchmark": {
            "brazos": [
                {
                    "nombre": "A_demo",
                    "agregado": {
                        "repeticiones": 2,
                        "por_fase": {
                            "recepcion": {"n": 2, "mediana_ms": 10.0, "max_ms": 12.0},
                            "procesamiento": {"n": 2, "mediana_ms": 20.0, "max_ms": 22.0},
                            "aprobacion": {"n": 2, "mediana_ms": 5.0, "max_ms": 6.0},
                            "generacion": {"n": 2, "mediana_ms": 7.0, "max_ms": 8.0},
                            "total": {"n": 2, "mediana_ms": 42.0, "max_ms": 48.0},
                        },
                        "por_paso": {},
                        "por_repeticion": {
                            "llamadas_proveedor": {"n": 2, "mediana": 8.0, "max": 8.0},
                            "db_sqlite_sentencias": {"n": 2, "mediana": 100.0, "max": 120.0},
                        },
                    },
                    "repeticiones": [{"db": {"motor": "sqlite"}}],
                }
            ],
            "entorno": {
                "sistema": "Linux",
                "os": "Linux-test",
                "cpu": "CPU-test",
                "cpu_count": 2,
                "python": "3.12",
                "tempdir": "/tmp",
                "docker": True,
                "ci": False,
                "postgresql": {
                    "version": "PostgreSQL 17",
                    "fsync": "on",
                    "synchronous_commit": "on",
                },
                "perf_counter": {"implementacion": "clock_gettime(CLOCK_MONOTONIC)"},
            },
            "config": {"pases_warmup_descartados": 1, "repeticiones": 2},
            "metodo": {"transacciones_pg": "delta", "sqlite": "trace"},
        },
        "no_regresion": {
            "tasas_0": {
                "dataset": {
                    "split": "eval",
                    "version": "sintetico-v1",
                    "hash_manifiesto": "hash-demo",
                    "legajos": 30,
                    "documentos": 122,
                    "campos_esperados": 582,
                },
                "modos": [
                    {"modo": "en_proceso_sqlite", "llamadas_proveedor": 23, "tiempo_total_s": 1.2},
                    {
                        "modo": "durable_postgres_worker",
                        "llamadas_proveedor": 23,
                        "tiempo_total_s": 2.3,
                    },
                ],
                "comparados": {"legajos": 30, "documentos": 122, "contratos": 10},
                "resumen_funcional": {
                    "estados": {"contrato_generado": 10, "requiere_revision": 20},
                    "snapshots": 10,
                    "contratos": 10,
                },
                "diferencias_total": 0,
                "diferencias": [],
                "detalle_legajos": [
                    {
                        "legajo_id": f"eval-{indice:03d}",
                        "estado_final": (
                            "contrato_generado" if indice <= 10 else "requiere_revision"
                        ),
                        "documentos": 4,
                        "campos": 27,
                        "hallazgos": 14,
                        "excepciones_abiertas": 0 if indice <= 10 else 1,
                        "snapshot_hash": ("h" * 64) if indice <= 10 else None,
                        "contratos": (
                            [
                                {
                                    "version": 1,
                                    "docx_sha256": "d" * 64,
                                    "pdf_sha256": "p" * 64,
                                }
                            ]
                            if indice <= 10
                            else []
                        ),
                    }
                    for indice in range(1, 31)
                ],
                "politica_aprobacion": "demo",
            }
        },
        "smoke_real": {"estado": ESTADO_PENDIENTE, "comando": "python scripts/smoke_real_p6.py"},
    }


def test_reporte_deriva_todas_las_cifras_del_json() -> None:
    datos = _json_minimo()
    reporte = generar_reporte_durabilidad(datos)
    for encabezado in (
        "## Definiciones de métricas",
        "## Condiciones",
        "## Escenarios deterministas",
        "## Presupuesto por legajo",
        "## Duplicados y semántica at-least-once",
        "## Trazabilidad OTel",
        "## Prueba real SIGKILL (Linux/POSIX)",
        "## Benchmark de overhead",
        "## No regresión funcional (split eval)",
        "## Smoke real opcional",
        "## Límites honestos",
    ):
        assert encabezado in reporte, encabezado
    assert "abc123" in reporte
    assert "2/2 = 100.0 %" in reporte
    assert "34.2\u2013100.0 %" in reporte
    assert "escenario_demo" in reporte
    assert "0.08 / 0.01 / 0" in reporte
    assert "30/30 legajos comparados sin diferencias" in reporte
    assert "Llamadas Proveedor" in reporte

    mutado = copy.deepcopy(datos)
    mutado["escenarios"]["escenarios"][0]["agregado"]["tasa_completadas"] = {
        "k": 1,
        "n": 2,
        "valor": 0.5,
        "ic95": [0.0945, 0.9055],
    }
    mutado["no_regresion"]["tasas_0"]["diferencias_total"] = 3
    mutado["condiciones"]["commit"] = "otro-commit"
    reporte_mutado = generar_reporte_durabilidad(mutado)
    assert reporte_mutado != reporte
    assert "1/2 = 50.0 %" in reporte_mutado
    assert "diferencias_total=3" in reporte_mutado
    assert "otro-commit" in reporte_mutado


def test_cli_solo_reporte_regenera_desde_json(tmp_path: Path) -> None:
    ruta_json = tmp_path / "durabilidad.json"
    ruta_md = tmp_path / "reporte.md"
    datos = _json_minimo()
    ruta_json.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    codigo = harness_cli.main(
        [
            "--solo",
            "reporte",
            "--salida-json",
            str(ruta_json),
            "--reporte",
            str(ruta_md),
        ]
    )
    assert codigo == 0
    assert ruta_md.read_text(encoding="utf-8") == generar_reporte_durabilidad(datos)


def test_json_y_reporte_versionados_son_consistentes() -> None:
    ruta_json = RAIZ_REPO / "docs" / "eval" / "durabilidad-p6.json"
    ruta_md = RAIZ_REPO / "docs" / "evaluacion-durabilidad-p6.md"
    if not ruta_json.is_file() or not ruta_md.is_file():
        return
    datos = json.loads(ruta_json.read_text(encoding="utf-8"))
    reporte = generar_reporte_durabilidad(datos)
    assert reporte == ruta_md.read_text(encoding="utf-8")
    # Cada escenario del JSON debe aparecer con su tasa derivada en el reporte.
    for item in datos.get("escenarios", {}).get("escenarios", []):
        assert item["nombre"] in reporte
        prop = item["agregado"]["tasa_completadas"]
        assert f"{prop['k']}/{prop['n']} = {prop['valor'] * 100:.1f} %" in reporte
    for detalle in datos.get("no_regresion", {}).get("tasas_0", {}).get("detalle_legajos", []):
        assert detalle["legajo_id"] in reporte


def _seccion_no_regresion(reporte: str) -> str:
    return reporte.split("## No regresión funcional")[1].split("## Smoke real opcional")[0]


def test_reporte_no_regresion_con_diferencias_no_afirma_exito() -> None:
    datos = _json_minimo()
    bloque = datos["no_regresion"]["tasas_0"]
    bloque["diferencias_total"] = 2
    bloque["diferencias"] = [
        {
            "legajo_id": "eval-003",
            "ruta": "documentos.contrato.campos.monto",
            "izquierda": "a",
            "derecha": "b",
        },
        {
            "legajo_id": "eval-012",
            "ruta": "snapshot.hash_contenido",
            "izquierda": "x",
            "derecha": "y",
        },
    ]
    reporte = generar_reporte_durabilidad(datos)
    seccion = _seccion_no_regresion(reporte)
    assert "FALLÓ la comparación de no regresión" in seccion
    assert "diferencias_total=2" in seccion
    assert "legajos afectados" in seccion.lower()
    assert "eval-003" in seccion and "eval-012" in seccion
    assert "sin diferencias" not in seccion.lower()
    assert "idéntico" not in seccion.lower()
    assert "iguales en ambos modos" not in seccion.lower()


def test_reporte_no_regresion_con_legajo_faltante_no_afirma_exito() -> None:
    for variante in ("comparados", "detalle"):
        datos = _json_minimo()
        bloque = datos["no_regresion"]["tasas_0"]
        if variante == "comparados":
            bloque["comparados"]["legajos"] = 29
        bloque["detalle_legajos"] = bloque["detalle_legajos"][:-1]
        reporte = generar_reporte_durabilidad(datos)
        seccion = _seccion_no_regresion(reporte)
        assert "FALLÓ la comparación de no regresión" in seccion
        assert "faltante" in seccion.lower()
        assert "30" in seccion and "29" in seccion
        assert "sin diferencias" not in seccion.lower()
        assert "idéntico" not in seccion.lower()
        assert "iguales en ambos modos" not in seccion.lower()


def test_reporte_real_exitoso_conserva_texto_de_exito() -> None:
    ruta_json = RAIZ_REPO / "docs" / "eval" / "durabilidad-p6.json"
    if not ruta_json.is_file():
        return
    datos = json.loads(ruta_json.read_text(encoding="utf-8"))
    bloque = datos["no_regresion"]["tasas_0"]
    if bloque.get("diferencias_total") != 0:
        return
    seccion = _seccion_no_regresion(generar_reporte_durabilidad(datos))
    assert "30/30 legajos comparados sin diferencias" in seccion
    assert "diferencias_total=0" in seccion
    assert "Detalle por legajo (idéntico en ambos modos):" in seccion
