"""CLI del harness de durabilidad P6 (ticket 21).

Comando único:
  python scripts/harness_durabilidad.py --pg-url ... --salida-json docs/eval/durabilidad-p6.json \
      --reporte docs/evaluacion-durabilidad-p6.md

Corre escenarios deterministas, no-regresión funcional (30 legajos eval),
benchmark de overhead y prueba real SIGKILL (Linux/POSIX), escribe el JSON crudo
y genera el reporte Markdown exclusivamente desde ese JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from docagent.harness.benchmark import ejecutar_benchmark, entorno_medicion
from docagent.harness.config import ConfigHarness
from docagent.harness.escenarios import ejecutar_escenarios
from docagent.harness.observacion import cargar_split, ejecutar_no_regresion
from docagent.harness.reporte import escribir_reporte_durabilidad
from docagent.harness.sigkill import ejecutar_sigkill
from docagent.harness.smoke_real import COMANDO as COMANDO_SMOKE
from docagent.harness.smoke_real import ESTADO_PENDIENTE

SCHEMA_VERSION = "durabilidad-p6@1"
SECCIONES = ("escenarios", "no_regresion", "benchmark", "sigkill", "reporte")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness_durabilidad.py",
        description=(
            "Harness reproducible P6: fallas deterministas, no regresión 30 legajos, "
            "benchmark de overhead y SIGKILL real en Linux/POSIX."
        ),
    )
    parser.add_argument(
        "--pg-url",
        default=os.environ.get("DOCAGENT_TEST_POSTGRES_URL"),
        help="URL PostgreSQL de pruebas (por defecto DOCAGENT_TEST_POSTGRES_URL).",
    )
    parser.add_argument(
        "--dataset",
        default="data/sintetico/v1",
        help="Directorio del dataset sintético versionado (por defecto data/sintetico/v1).",
    )
    parser.add_argument(
        "--salida-json",
        default="docs/eval/durabilidad-p6.json",
        help="Ruta del JSON crudo de resultados.",
    )
    parser.add_argument(
        "--reporte",
        default="docs/evaluacion-durabilidad-p6.md",
        help="Ruta del reporte Markdown generado desde el JSON.",
    )
    parser.add_argument("--n-escenarios", type=int, default=3)
    parser.add_argument("--n-sigkill", type=int, default=3)
    parser.add_argument("--repeticiones-benchmark", type=int, default=3)
    parser.add_argument("--warmup-benchmark", type=int, default=1)
    parser.add_argument(
        "--incluir-tasas-5",
        action="store_true",
        help="Corre también la paridad extra de no regresión con simulador default 5 %%.",
    )
    parser.add_argument(
        "--commit",
        default=None,
        help="Commit a registrar (por defecto DOCAGENT_HARNESS_COMMIT o git rev-parse HEAD).",
    )
    parser.add_argument(
        "--solo",
        nargs="+",
        choices=list(SECCIONES),
        default=None,
        help="Ejecuta solo las secciones indicadas (p. ej. --solo reporte).",
    )
    return parser


def _commit_git() -> str:
    for variable in ("DOCAGENT_HARNESS_COMMIT", "DOCAGENT_EVAL_COMMIT"):
        valor = os.environ.get(variable, "").strip()
        if valor:
            return valor
    from docagent.harness.base import raiz_repo

    try:
        completado = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=raiz_repo(),
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "desconocido"
    if completado.returncode != 0:
        return "desconocido"
    return completado.stdout.strip() or "desconocido"


def _fecha_corrida() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _json_estable(datos: Mapping[str, Any]) -> str:
    return json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def _escribir_json(datos: Mapping[str, Any], ruta: Path) -> Path:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(_json_estable(datos), encoding="utf-8")
    return ruta


def _leer_json(ruta: Path) -> dict[str, Any]:
    datos: Any = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict):
        raise ValueError(f"El JSON de {ruta} debe ser un objeto.")
    return datos


def _dataset_info(dataset: Path) -> dict[str, Any]:
    manifiesto, legajos, _archivos = cargar_split(dataset, "eval")
    return {
        "directorio": dataset.as_posix(),
        "version": manifiesto.version,
        "split": "eval",
        "hash_manifiesto": manifiesto.hash_manifiesto,
        "legajos": len(legajos),
        "documentos": sum(len(gt.documentos) for gt in legajos),
        "campos_esperados": sum(len(campos) for gt in legajos for campos in gt.campos.values()),
        "legajo_sintetico_escenarios": "dev-001",
    }


def _smoke_estado() -> dict[str, Any]:
    if os.environ.get("OPENCODE_API_KEY", "").strip():
        estado = "no ejecutado en esta corrida (clave presente; comando separado disponible)"
    else:
        estado = ESTADO_PENDIENTE
    return {"estado": estado, "comando": COMANDO_SMOKE}


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    ruta_json = Path(args.salida_json)
    ruta_reporte = Path(args.reporte)
    secciones = (
        set(args.solo)
        if args.solo is not None
        else {
            "escenarios",
            "no_regresion",
            "benchmark",
            "sigkill",
            "reporte",
        }
    )
    if secciones == {"reporte"}:
        if not ruta_json.is_file():
            print(f"No existe el JSON crudo {ruta_json}", file=sys.stderr)
            return 2
        datos_reporte = _leer_json(ruta_json)
        escribir_reporte_durabilidad(datos_reporte, ruta_reporte)
        print(
            json.dumps(
                {
                    "salida_json": str(ruta_json),
                    "reporte": str(ruta_reporte),
                    "modo": "regenerar_reporte_desde_json",
                },
                ensure_ascii=False,
            )
        )
        return 0

    dataset = Path(args.dataset)
    try:
        cfg = ConfigHarness(
            n_escenarios=args.n_escenarios,
            n_sigkill=args.n_sigkill,
            repeticiones_benchmark=args.repeticiones_benchmark,
            pases_warmup_benchmark=args.warmup_benchmark,
            dataset_dir=dataset.as_posix(),
        )
    except ValueError as exc:
        print(f"Argumentos inválidos: {exc}", file=sys.stderr)
        return 2
    if not args.pg_url:
        print(
            "Falta --pg-url o DOCAGENT_TEST_POSTGRES_URL para correr el harness.",
            file=sys.stderr,
        )
        return 2
    try:
        info_dataset = _dataset_info(dataset)
    except Exception as exc:
        print(f"Dataset inválido en {dataset}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    commit = args.commit or _commit_git()
    datos: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "condiciones": {
            "fecha_corrida": _fecha_corrida(),
            "commit": commit,
            "entorno": entorno_medicion(args.pg_url),
            "config": cfg.como_dict(),
            "dataset": info_dataset,
        },
    }
    fallos = 0
    if "escenarios" in secciones:
        print("Ejecutando escenarios deterministas...", file=sys.stderr, flush=True)
        datos["escenarios"] = ejecutar_escenarios(
            cfg,
            pg_url=args.pg_url,
            directorio_dataset=dataset,
        )
        resumen = datos["escenarios"]["resumen"]
        if int(resumen.get("completadas", 0)) != int(resumen.get("repeticiones_totales", 0)):
            fallos += 1
    if "no_regresion" in secciones:
        print("Ejecutando no regresión funcional (30 legajos eval)...", file=sys.stderr, flush=True)
        datos["no_regresion"] = ejecutar_no_regresion(
            dataset,
            pg_url=args.pg_url,
            incluir_tasas_5=bool(args.incluir_tasas_5),
        )
        for _clave, bloque in datos["no_regresion"].items():
            dataset_bloque = bloque.get("dataset", {})
            comparados = bloque.get("comparados", {})
            esperados = int(dataset_bloque.get("legajos", 0) or 0)
            comparados_legajos = int(comparados.get("legajos", 0) or 0)
            if int(bloque.get("diferencias_total", 0) or 0) != 0 or (
                esperados > 0 and comparados_legajos != esperados
            ):
                fallos += 1
    if "benchmark" in secciones:
        print("Ejecutando benchmark de overhead (3 brazos)...", file=sys.stderr, flush=True)
        datos["benchmark"] = ejecutar_benchmark(
            cfg,
            pg_url=args.pg_url,
            directorio_dataset=dataset,
        )
    if "sigkill" in secciones:
        print(
            "Ejecutando prueba real SIGKILL (skip fuera de POSIX)...", file=sys.stderr, flush=True
        )
        datos["sigkill"] = ejecutar_sigkill(
            cfg,
            pg_url=args.pg_url,
            directorio_dataset=dataset,
        )
        if datos["sigkill"].get("disponible") and int(
            datos["sigkill"]["resumen"].get("completadas", 0)
        ) != int(datos["sigkill"]["resumen"].get("repeticiones_totales", 0)):
            fallos += 1
    datos["smoke_real"] = _smoke_estado()

    _escribir_json(datos, ruta_json)
    escribir_reporte_durabilidad(datos, ruta_reporte)
    resumen_salida: dict[str, Any] = {
        "commit": commit,
        "fecha_corrida": datos["condiciones"]["fecha_corrida"],
        "salida_json": str(ruta_json),
        "reporte": str(ruta_reporte),
        "secciones": sorted(secciones),
        "fallos": fallos,
    }
    if "escenarios" in datos:
        resumen_salida["escenarios"] = {
            "repeticiones": datos["escenarios"]["resumen"].get("repeticiones_totales"),
            "completadas": datos["escenarios"]["resumen"].get("completadas"),
        }
    if "sigkill" in datos:
        resumen_salida["sigkill"] = {
            "disponible": datos["sigkill"].get("disponible"),
            "completadas": datos["sigkill"].get("resumen", {}).get("completadas"),
            "repeticiones": datos["sigkill"].get("resumen", {}).get("repeticiones_totales"),
        }
    if "no_regresion" in datos:
        resumen_salida["no_regresion"] = {
            clave: {
                "legajos": bloque.get("dataset", {}).get("legajos"),
                "diferencias_total": bloque.get("diferencias_total"),
            }
            for clave, bloque in datos["no_regresion"].items()
        }
    if "benchmark" in datos:
        resumen_salida["benchmark"] = {
            brazo["nombre"]: {
                "repeticiones": brazo["agregado"].get("repeticiones"),
                "total_mediana_ms": brazo["agregado"]["por_fase"]["total"].get("mediana_ms"),
                "total_max_ms": brazo["agregado"]["por_fase"]["total"].get("max_ms"),
            }
            for brazo in datos["benchmark"].get("brazos", [])
        }
    print(json.dumps(resumen_salida, ensure_ascii=False))
    return 1 if fallos else 0


if __name__ == "__main__":
    raise SystemExit(main())
