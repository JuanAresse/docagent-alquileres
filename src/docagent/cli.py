"""CLI ``docagent``.

Subcomandos de este ticket: ``serve`` (levanta FastAPI con uvicorn) y
``migrate`` (aplica las migraciones pendientes). Los tickets siguientes suman
``dataset``, ``eval``, ``seed``, etc. sobre este mismo parser.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

import uvicorn
from pydantic import ValidationError

from docagent import __version__
from docagent.api import create_app
from docagent.config import Settings
from docagent.db import crear_base_datos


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

    if args.comando == "serve":
        app = create_app(settings)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    parser.print_help()
    return 2
