"""Smoke real opcional P6 (ticket 21): un legajo sintético acotado con presupuesto.

No corre en CI ni por defecto. Sin ``OPENCODE_API_KEY`` (entorno o ``.env.local``)
termina con estado «pendiente de clave OpenCode Go», código 0 y sin tocar la red.
Con clave corre el legajo sintético ``eval-001`` en modo determinista+Proveedor
real con presupuesto explícito y registra ``uso_opencode`` (sin imprimir la clave).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from docagent.evals.arnes import OPERADOR_EVALUACION, ejecutar_evaluacion, serializar_json
from docagent.proveedores import crear_proveedor

ESTADO_PENDIENTE = "pendiente de clave OpenCode Go"
COMANDO = "python scripts/smoke_real_p6.py"
PRESUPUESTO_LEGAJO_DEFECTO = "0.05"
PRESUPUESTO_CORRIDA_DEFECTO = "0.05"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="smoke_real_p6.py",
        description=(
            "Smoke real opcional: sin OPENCODE_API_KEY termina «pendiente de clave "
            "OpenCode Go» (exit 0, sin red); con clave corre un legajo sintético acotado."
        ),
    )
    parser.add_argument(
        "--dataset",
        default="data/sintetico/v1",
        help="Dataset sintético versionado (por defecto data/sintetico/v1).",
    )
    parser.add_argument(
        "--legajo",
        default="eval-001",
        help="Legajo sintético acotado a procesar (por defecto eval-001).",
    )
    parser.add_argument(
        "--salida-json",
        default="docs/eval/smoke-real-p6.json",
        help="Ruta del JSON de salida con conditions/legajos/metricas/uso_opencode.",
    )
    parser.add_argument(
        "--commit",
        default=None,
        help="Commit a registrar en condiciones (por defecto git rev-parse HEAD).",
    )
    parser.add_argument(
        "--presupuesto-legajo-usd",
        default=None,
        help="Presupuesto explícito por legajo (pisa DOCAGENT_PRESUPUESTO_USD_LEGAJO).",
    )
    parser.add_argument(
        "--presupuesto-corrida-usd",
        default=None,
        help="Presupuesto explícito de corrida (pisa DOCAGENT_PRESUPUESTO_USD_CORRIDA).",
    )
    return parser


def _resolver_presupuesto(valor: str | None, variable: str, defecto: str) -> Decimal:
    crudo = valor if valor is not None else os.environ.get(variable, defecto)
    try:
        numero = Decimal(str(crudo))
    except (InvalidOperation, ValueError) as exc:
        raise SystemExit(f"Presupuesto inválido en {variable}: {crudo!r}.") from exc
    if not numero.is_finite() or numero <= 0:
        raise SystemExit(f"El presupuesto en {variable} debe ser un decimal positivo.")
    return numero


def _copiar_legajo(dataset: Path, legajo: str, destino: Path) -> Path:
    origen_legajo = dataset / "eval" / legajo
    if not (origen_legajo / "ground_truth.json").is_file():
        raise SystemExit(f"No existe el legajo sintético {legajo!r} en {dataset}.")
    (destino / "eval").mkdir(parents=True, exist_ok=True)
    manifiesto = dataset / "manifiesto.json"
    if manifiesto.is_file():
        shutil.copy2(manifiesto, destino / "manifiesto.json")
    shutil.copytree(origen_legajo, destino / "eval" / legajo)
    return destino


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(list(argv) if argv is not None else None)
    from pydantic import ValidationError

    from docagent.config import Settings

    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"Configuración inválida: {type(exc).__name__}", file=sys.stderr)
        return 2
    if settings.opencode_api_key is None:
        estado = {
            "estado": ESTADO_PENDIENTE,
            "detalle": (
                "OPENCODE_API_KEY no está configurada; no se realizó ninguna llamada de red. "
                "Definir la clave en el entorno o en .env.local para correr el smoke acotado."
            ),
            "comando": COMANDO,
        }
        print(json.dumps(estado, ensure_ascii=False))
        return 0

    presupuesto_legajo = _resolver_presupuesto(
        args.presupuesto_legajo_usd,
        "DOCAGENT_PRESUPUESTO_USD_LEGAJO",
        PRESUPUESTO_LEGAJO_DEFECTO,
    )
    presupuesto_corrida = _resolver_presupuesto(
        args.presupuesto_corrida_usd,
        "DOCAGENT_PRESUPUESTO_USD_CORRIDA",
        PRESUPUESTO_CORRIDA_DEFECTO,
    )
    if presupuesto_legajo > presupuesto_corrida:
        print(
            "El presupuesto por legajo no puede superar el presupuesto de corrida.",
            file=sys.stderr,
        )
        return 2
    dataset = Path(args.dataset)
    with tempfile.TemporaryDirectory(prefix="docagent-smoke-real-") as temporal:
        subset = _copiar_legajo(dataset, args.legajo, Path(temporal) / "dataset")
        settings_reales = settings.model_copy(
            update={
                "proveedor": "opencode-go",
                "presupuesto_usd_legajo": presupuesto_legajo,
                "presupuesto_usd_corrida": presupuesto_corrida,
            }
        )
        proveedor = crear_proveedor(settings_reales)
        try:
            resultado = ejecutar_evaluacion(
                subset,
                split="eval",
                proveedor=proveedor,
                commit=args.commit,
                operador=OPERADOR_EVALUACION,
                presupuesto_usd_corrida=presupuesto_corrida,
                presupuesto_usd_legajo=presupuesto_legajo,
                sesion_opencode=settings_reales.opencode_session_id,
            )
        except Exception as exc:
            print(f"No se pudo ejecutar el smoke real: {type(exc).__name__}", file=sys.stderr)
            return 1
        finally:
            cerrar = getattr(proveedor, "cerrar", None)
            if callable(cerrar):
                cerrar()
    datos: dict[str, Any] = json.loads(serializar_json(resultado))
    destino = Path(args.salida_json)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    resumen = {
        "estado": "ejecutado",
        "salida_json": str(destino),
        "legajo": args.legajo,
        "legajos": len(resultado.legajos),
        "commit": resultado.condiciones.commit,
        "presupuesto_usd_legajo": str(presupuesto_legajo),
        "presupuesto_usd_corrida": str(presupuesto_corrida),
        "usage_opencode_presente": resultado.uso_opencode is not None,
    }
    print(json.dumps(resumen, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
