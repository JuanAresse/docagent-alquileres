"""CLI ``docagent``.

Subcomandos: ``serve`` (levanta FastAPI con uvicorn), ``migrate`` (aplica las
migraciones pendientes), ``dataset generar`` (regenera el Dataset sintético) y
``seed`` (crea fixtures JSON y Legajos sintéticos de demo, idempotente).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from pydantic import ValidationError

from docagent import __version__
from docagent.api import create_app
from docagent.config import Settings
from docagent.dataset import (
    SALIDA_POR_DEFECTO,
    SEMILLA_BASE_POR_DEFECTO,
    VERSION_POR_DEFECTO,
    Composicion,
    Semillas,
    generar,
)
from docagent.dataset.datos import LEGAJOS_DEV, LEGAJOS_EVAL
from docagent.db import crear_base_datos
from docagent.seed import DATASET_POR_DEFECTO, sembrar_demo


def _construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docagent",
        description="DocAgent: ingreso documental con estado para legajos de alquiler.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"docagent {__version__}",
    )
    subcomandos = parser.add_subparsers(dest="comando")

    serve = subcomandos.add_parser("serve", help="Levanta la app FastAPI con uvicorn.")
    serve.add_argument(
        "--host", default="0.0.0.0", help="Interfaz de escucha (por defecto 0.0.0.0)."
    )
    serve.add_argument("--port", type=int, default=8000, help="Puerto HTTP (por defecto 8000).")

    subcomandos.add_parser("migrate", help="Aplica las migraciones pendientes de la base.")

    seed = subcomandos.add_parser(
        "seed",
        help="Crea fixtures JSON y Legajos sintéticos de demo (idempotente, sin clave).",
    )
    seed.add_argument(
        "--dataset",
        default=str(DATASET_POR_DEFECTO),
        help=f"Directorio del Dataset sintético versionado (por defecto {DATASET_POR_DEFECTO}).",
    )

    dataset = subcomandos.add_parser(
        "dataset", help="Genera o inspecciona el Dataset sintético versionado."
    )
    dataset.set_defaults(_parser_dataset=dataset)
    dataset_subcomandos = dataset.add_subparsers(dest="dataset_comando")
    generar_parser = dataset_subcomandos.add_parser(
        "generar", help="Regenera el Dataset sintético desde sus semillas."
    )
    generar_parser.add_argument(
        "--salida",
        default=SALIDA_POR_DEFECTO,
        help=f"Directorio de salida (por defecto {SALIDA_POR_DEFECTO}).",
    )
    generar_parser.add_argument(
        "--version",
        dest="version_dataset",
        default=VERSION_POR_DEFECTO,
        help=f"Versión del dataset (por defecto {VERSION_POR_DEFECTO}).",
    )
    generar_parser.add_argument(
        "--semilla",
        type=int,
        default=SEMILLA_BASE_POR_DEFECTO,
        help=f"Semilla base entera; deriva semillas disjuntas dev/eval "
        f"(por defecto {SEMILLA_BASE_POR_DEFECTO}).",
    )
    generar_parser.add_argument(
        "--legajos-dev",
        type=int,
        default=LEGAJOS_DEV,
        help="Cantidad de legajos dev (0-20; por defecto la composición completa).",
    )
    generar_parser.add_argument(
        "--legajos-eval",
        type=int,
        default=LEGAJOS_EVAL,
        help="Cantidad de legajos eval (0-30; por defecto la composición completa).",
    )
    return parser


def _formatear_error_validacion(exc: ValidationError) -> str:
    """Resumen legible sin incluir los valores recibidos (pueden ser secretos)."""
    partes: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(parte) for parte in error.get("loc", ())) or "configuracion"
        partes.append(f"{loc}: {error.get('msg', 'valor inválido')}")
    return "; ".join(partes)


def _cargar_settings() -> Settings | None:
    try:
        return Settings()
    except ValidationError as exc:
        print(
            f"Configuración inválida: {_formatear_error_validacion(exc)}",
            file=sys.stderr,
        )
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = _construir_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.comando is None:
        parser.print_help()
        return 2

    if args.comando == "dataset":
        if args.dataset_comando != "generar":
            parser_dataset: argparse.ArgumentParser = args._parser_dataset
            parser_dataset.print_help()
            return 2
        try:
            composicion = Composicion(
                legajos_dev=args.legajos_dev, legajos_eval=args.legajos_eval
            )
            manifiesto = generar(
                version=args.version_dataset,
                semillas=Semillas.desde_base(args.semilla),
                directorio=Path(args.salida),
                composicion=composicion,
            )
        except ValueError as exc:
            print(f"Argumentos inválidos: {exc}", file=sys.stderr)
            return 2
        except Exception as exc:
            print(
                f"No se pudo generar el dataset: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        resumen = {
            "dataset": manifiesto.version,
            "salida": str(Path(args.salida)),
            "hash_manifiesto": manifiesto.hash_manifiesto,
            "legajos": manifiesto.conteos["legajos_por_split"],
            "archivos": len(manifiesto.archivos),
        }
        print(json.dumps(resumen, ensure_ascii=False))
        return 0

    settings = _cargar_settings()
    if settings is None:
        return 2

    if args.comando == "migrate":
        try:
            db = crear_base_datos(settings.db_url)
            aplicadas = db.aplicar_migraciones()
        except Exception as exc:
            print(
                f"No se pudieron aplicar las migraciones: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        print(json.dumps({"migraciones_aplicadas": aplicadas, "base": "ok"}, ensure_ascii=False))
        return 0

    if args.comando == "seed":
        try:
            resultado = sembrar_demo(settings, dataset_dir=Path(args.dataset))
        except Exception as exc:
            print(
                f"No se pudo sembrar la demo: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return 1
        print(json.dumps(resultado.como_dict(), ensure_ascii=False))
        return 0

    if args.comando == "serve":
        app = create_app(settings)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    parser.print_help()
    return 2
