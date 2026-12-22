#!/usr/bin/env python
"""Smoke E2E de DocAgent contra el stack levantado (http://localhost:8000 por defecto).

Uso desde la raíz del repo (con el stack arriba y ``docagent seed`` ejecutado):

    .venv\\Scripts\\python scripts\\smoke_e2e.py
    .venv\\Scripts\\python scripts\\smoke_e2e.py --url http://localhost:8000
    make smoke

No requiere clave: recorre carga de ZIP → procesar → Excepción con Evidencia →
resolver → aprobar → generar contrato → descargar DOCX/PDF → auditoría e
integridad usando los fixtures sintéticos que escribe ``docagent seed``.
Solo usa datos sintéticos; no imprime secretos.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx

from docagent.smoke import ErrorSmoke, ejecutar_smoke_e2e

URL_POR_DEFECTO = "http://localhost:8000"
DATASET_POR_DEFECTO = "data/sintetico/v1"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smoke_e2e.py",
        description="Smoke E2E contra un stack DocAgent (sin clave, datos sintéticos).",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("DOCAGENT_URL", URL_POR_DEFECTO),
        help=f"URL base de la app (por defecto DOCAGENT_URL o {URL_POR_DEFECTO}).",
    )
    parser.add_argument(
        "--dataset",
        default=DATASET_POR_DEFECTO,
        help=f"Directorio del Dataset sintético versionado (por defecto {DATASET_POR_DEFECTO}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=120.0,
        help="Timeout HTTP en segundos por pedido (por defecto 120; LibreOffice puede demorar).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    url = str(args.url).rstrip("/")
    dataset = Path(args.dataset)
    try:
        with httpx.Client(base_url=url, timeout=float(args.timeout)) as cliente:
            resumen = ejecutar_smoke_e2e(
                cliente, dataset_dir=dataset, progreso=lambda linea: print(linea, flush=True)
            )
    except ErrorSmoke as exc:
        print(f"SMOKE FALLIDO: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(
            f"SMOKE FALLIDO: no se pudo hablar con {url} ({type(exc).__name__}: {exc}). "
            "¿Está levantado el stack?",
            file=sys.stderr,
        )
        return 1
    except OSError as exc:
        print(f"SMOKE FALLIDO: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(resumen, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
