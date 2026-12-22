"""CLI ``docagent``.

Subcomandos: ``serve`` (levanta FastAPI con uvicorn), ``migrate`` (aplica las
migraciones pendientes), ``dataset generar`` (regenera el Dataset sintético),
``seed`` (crea fixtures JSON y Legajos sintéticos de demo, idempotente) y
``eval`` (corre la Evaluación: determinista con ProveedorFalso/OcrFalso o real
con ``--proveedor opencode-go`` y presupuesto acotado; regenera el JSON crudo y
el reporte markdown desde los JSON crudos).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import uvicorn
from pydantic import ValidationError

from docagent import __version__
from docagent.api import create_app
from docagent.api.dependencias import Servicios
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
from docagent.dominio import ErrorNoDisponible
from docagent.evals.arnes import (
    OPERADOR_EVALUACION,
    ErrorEvaluacion,
    ResultadoEvaluacion,
    cargar_resultado_json,
    ejecutar_evaluacion,
    escribir_json,
    serializar_json,
)
from docagent.evals.reporte import escribir_reporte
from docagent.evals.simulador import ConfigSimulador
from docagent.proveedores import crear_proveedor
from docagent.seed import DATASET_POR_DEFECTO, sembrar_demo
from docagent.seguridad import describir_error_seguro

if TYPE_CHECKING:
    from docagent.durable import Worker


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

    worker = subcomandos.add_parser(
        "worker",
        help=(
            "Corre el worker durable (PostgreSQL) que reclama tareas de "
            "procesamiento y generación y ejecuta sus Pasos."
        ),
    )
    worker.add_argument(
        "--once",
        action="store_true",
        help="Procesa las tareas disponibles y sale (sin bucle de sondeo).",
    )
    worker.add_argument(
        "--dueno",
        default=None,
        help="Identificador del worker (por defecto worker-<hex>).",
    )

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

    eval_parser = subcomandos.add_parser(
        "eval",
        help="Corre la Evaluación sobre el dataset y genera JSON + reporte.",
    )
    eval_parser.add_argument(
        "--proveedor",
        choices=["falso", "opencode-go"],
        default="falso",
        help="Proveedor de la corrida: falso (determinista, por defecto) u opencode-go "
        "(real; requiere OPENCODE_API_KEY y presupuesto acotado).",
    )
    eval_parser.add_argument(
        "--split",
        choices=["eval", "dev"],
        default="eval",
        help="Split del dataset a evaluar (por defecto eval).",
    )
    eval_parser.add_argument(
        "--dataset",
        default="data/sintetico/v1",
        help="Directorio del Dataset sintético versionado (por defecto data/sintetico/v1).",
    )
    eval_parser.add_argument(
        "--salida-json",
        default=None,
        help="Ruta del JSON crudo de resultados (por defecto docs/eval/determinista.json "
        "para falso y docs/eval/real-opencode.json para opencode-go).",
    )
    eval_parser.add_argument(
        "--reporte",
        default="docs/evaluacion-docagent.md",
        help="Ruta del reporte markdown generado (por defecto docs/evaluacion-docagent.md).",
    )
    eval_parser.add_argument(
        "--commit",
        default=None,
        help="Commit evaluado a registrar en condiciones (por defecto DOCAGENT_EVAL_COMMIT "
        "o git rev-parse HEAD; útil dentro de Docker sin .git).",
    )
    eval_parser.add_argument(
        "--modelo",
        default=None,
        help="Modelo del Proveedor real para clasificación y extracción (por defecto "
        "DOCAGENT_MODELO_CLASIFICACION/EXTRACCION o deepseek-v4.1-flash).",
    )
    eval_parser.add_argument(
        "--modelo-clasificacion",
        default=None,
        help="Modelo de Clasificación (pisa --modelo y DOCAGENT_MODELO_CLASIFICACION).",
    )
    eval_parser.add_argument(
        "--modelo-extraccion",
        default=None,
        help="Modelo de Extracción (pisa --modelo y DOCAGENT_MODELO_EXTRACCION).",
    )
    eval_parser.add_argument(
        "--presupuesto-usd",
        default=None,
        help="Tope de presupuesto de corrida en USD para opencode-go (pisa "
        "DOCAGENT_PRESUPUESTO_USD_CORRIDA).",
    )
    eval_parser.add_argument(
        "--presupuesto-legajo-usd",
        default=None,
        help="Tope de presupuesto por legajo en USD para opencode-go (pisa "
        "DOCAGENT_PRESUPUESTO_USD_LEGAJO).",
    )
    eval_parser.add_argument(
        "--sesion-id",
        default=None,
        help="Id de sesión para x-opencode-session (pisa OPENCODE_SESSION_ID).",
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


def _datos_json_vecino(ruta_json: Path, nombre: str) -> dict[str, Any] | None:
    """Lee un JSON crudo vecino (p. ej. el de la otra corrida) si existe."""
    ruta = ruta_json.parent / nombre
    if not ruta.is_file():
        return None
    try:
        return cargar_resultado_json(ruta)
    except (OSError, ValueError):
        return None


def _escribir_resultados(
    resultado: ResultadoEvaluacion,
    ruta_json: Path,
    ruta_reporte: Path,
    *,
    es_real: bool,
) -> tuple[Path, Path]:
    ruta_json_escrita = escribir_json(resultado, ruta_json)
    datos = json.loads(serializar_json(resultado))
    if es_real:
        datos_det = _datos_json_vecino(ruta_json_escrita, "determinista.json")
        ruta_reporte_escrito = escribir_reporte(
            datos_det, ruta_reporte, datos_real=datos
        )
    else:
        datos_real = _datos_json_vecino(ruta_json_escrita, "real-opencode.json")
        ruta_reporte_escrito = escribir_reporte(
            datos, ruta_reporte, datos_real=datos_real
        )
    return ruta_json_escrita, ruta_reporte_escrito


def _ejecutar_eval_real(args: argparse.Namespace) -> int:
    secretos: tuple[str, ...] = ()
    try:
        overrides: dict[str, Any] = {"proveedor": "opencode-go"}
        if args.modelo:
            overrides["modelo_clasificacion"] = args.modelo
            overrides["modelo_extraccion"] = args.modelo
        if args.modelo_clasificacion:
            overrides["modelo_clasificacion"] = args.modelo_clasificacion
        if args.modelo_extraccion:
            overrides["modelo_extraccion"] = args.modelo_extraccion
        if args.presupuesto_usd is not None:
            overrides["presupuesto_usd_corrida"] = args.presupuesto_usd
        if args.presupuesto_legajo_usd is not None:
            overrides["presupuesto_usd_legajo"] = args.presupuesto_legajo_usd
        if args.sesion_id:
            overrides["opencode_session_id"] = args.sesion_id
        settings = Settings(**overrides)
        secretos = settings.secretos_conocidos()
        proveedor = crear_proveedor(settings)
        try:
            resultado_evaluacion = ejecutar_evaluacion(
                Path(args.dataset),
                split=args.split,
                proveedor=proveedor,
                commit=args.commit,
                operador=OPERADOR_EVALUACION,
                presupuesto_usd_corrida=settings.presupuesto_usd_corrida,
                presupuesto_usd_legajo=settings.presupuesto_usd_legajo,
                sesion_opencode=settings.opencode_session_id,
            )
        finally:
            cerrar = getattr(proveedor, "cerrar", None)
            if callable(cerrar):
                cerrar()
    except ValidationError as exc:
        print(
            f"Configuración inválida: {_formatear_error_validacion(exc)}",
            file=sys.stderr,
        )
        return 2
    except ErrorNoDisponible as exc:
        print(
            f"No se pudo ejecutar la evaluación real: {exc.mensaje} "
            f"(código: {exc.codigo})",
            file=sys.stderr,
        )
        return 2
    except ErrorEvaluacion as exc:
        print(f"No se pudo ejecutar la evaluación: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(
            f"No se pudo ejecutar la evaluación: "
            f"{describir_error_seguro(exc, secretos=secretos)}",
            file=sys.stderr,
        )
        return 1
    ruta_json = Path(args.salida_json or "docs/eval/real-opencode.json")
    try:
        ruta_json_escrita, ruta_reporte = _escribir_resultados(
            resultado_evaluacion,
            ruta_json,
            Path(args.reporte),
            es_real=True,
        )
    except Exception as exc:
        print(
            "No se pudo escribir el resultado de la evaluación: "
            f"{describir_error_seguro(exc, secretos=secretos)}",
            file=sys.stderr,
        )
        return 1
    parcial = resultado_evaluacion.corrida_parcial
    resumen: dict[str, Any] = {
        "proveedor": "opencode-go",
        "split": args.split,
        "legajos": len(resultado_evaluacion.legajos),
        "salida_json": str(ruta_json_escrita),
        "reporte": str(ruta_reporte),
        "commit": resultado_evaluacion.condiciones.commit,
        "modelo_clasificacion": resultado_evaluacion.condiciones.modelo_clasificacion,
        "modelo_extraccion": resultado_evaluacion.condiciones.modelo_extraccion,
        "parcial": bool(parcial.parcial) if parcial is not None else False,
        "legajos_completados": parcial.legajos_completados if parcial is not None else 0,
        "costo_total_usd": parcial.costo_total_usd if parcial is not None else None,
        "list_cost_usd": parcial.list_cost_total_usd if parcial is not None else None,
    }
    print(json.dumps(resumen, ensure_ascii=False))
    return 0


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
                "No se pudo generar el dataset: "
                f"{describir_error_seguro(exc)}",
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

    if args.comando == "eval":
        if args.proveedor == "opencode-go":
            return _ejecutar_eval_real(args)
        try:
            resultado_evaluacion = ejecutar_evaluacion(
                Path(args.dataset),
                split=args.split,
                config_simulador=ConfigSimulador(),
                operador=OPERADOR_EVALUACION,
                commit=args.commit,
            )
            ruta_json = Path(args.salida_json or "docs/eval/determinista.json")
            ruta_json, ruta_reporte = _escribir_resultados(
                resultado_evaluacion,
                ruta_json,
                Path(args.reporte),
                es_real=False,
            )
        except ErrorEvaluacion as exc:
            print(f"No se pudo ejecutar la evaluación: {exc}", file=sys.stderr)
            return 1
        except Exception as exc:
            print(
                "No se pudo ejecutar la evaluación: "
                f"{describir_error_seguro(exc)}",
                file=sys.stderr,
            )
            return 1
        resumen = {
            "proveedor": "falso",
            "split": args.split,
            "legajos": len(resultado_evaluacion.legajos),
            "salida_json": str(ruta_json),
            "reporte": str(ruta_reporte),
            "commit": resultado_evaluacion.condiciones.commit,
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
                "No se pudieron aplicar las migraciones: "
                f"{describir_error_seguro(exc, secretos=settings.secretos_conocidos())}",
                file=sys.stderr,
            )
            return 1
        print(json.dumps({"migraciones_aplicadas": aplicadas, "base": "ok"}, ensure_ascii=False))
        return 0

    if args.comando == "seed":
        try:
            resultado_seed = sembrar_demo(settings, dataset_dir=Path(args.dataset))
        except Exception as exc:
            print(
                "No se pudo sembrar la demo: "
                f"{describir_error_seguro(exc, secretos=settings.secretos_conocidos())}",
                file=sys.stderr,
            )
            return 1
        print(json.dumps(resultado_seed.como_dict(), ensure_ascii=False))
        return 0

    if args.comando == "worker":
        return _ejecutar_worker(args)

    if args.comando == "serve":
        try:
            app = create_app(settings)
            uvicorn.run(app, host=args.host, port=args.port)
        except Exception as exc:
            print(
                "No se pudo iniciar el servidor: "
                f"{describir_error_seguro(exc, secretos=settings.secretos_conocidos())}",
                file=sys.stderr,
            )
            return 1
        return 0

    parser.print_help()
    return 2


def _crear_worker_durable(settings: Settings, *, dueno: str) -> Worker:
    """Construye un Worker durable que atiende procesamiento y generación."""
    from docagent.api.dependencias import crear_generador, crear_procesador
    from docagent.auditoria import Auditoria
    from docagent.contrato import LibreOfficeConvertidor
    from docagent.db import crear_base_datos
    from docagent.durable import Worker
    from docagent.durable.reintentos import PoliticaReintentos
    from docagent.logging_json import configurar_logging
    from docagent.observabilidad import crear_trazador
    from docagent.ocr import crear_ocr
    from docagent.proveedores.instrumentacion import envolver_con_spans
    from docagent.reloj import reloj_utc

    configurar_logging(secretos=settings.secretos_conocidos())
    db = crear_base_datos(settings.db_url)
    db.aplicar_migraciones()
    if not db.ping():
        raise RuntimeError("La base PostgreSQL no está disponible o no está migrada.")
    auditoria = Auditoria(db, reloj=reloj_utc)
    trazador = crear_trazador(settings, componente="worker")
    # En modo durable la autoridad de presupuesto es el ledger P6 por Legajo;
    # el tope de corrida en memoria del adaptador no aplica (cada legajo tiene
    # su límite persistido y el proceso no debe cortar el segundo legajo).
    proveedor = envolver_con_spans(
        crear_proveedor(settings, aplicar_presupuesto_corrida=False), trazador
    )
    ocr = crear_ocr(settings)
    servicios = Servicios(
        settings=settings,
        db=db,
        reloj=reloj_utc,
        auditoria=auditoria,
        proveedor=proveedor,
        ocr=ocr,
        config_reglas=settings.config_reglas(),
        convertidor_pdf=LibreOfficeConvertidor(),
        trazador=trazador,
    )
    return Worker(
        db=db,
        procesador=crear_procesador(servicios),
        generador=crear_generador(servicios),
        reloj=reloj_utc,
        dueno=dueno,
        arriendo_segundos=settings.durable_arriendo_segundos,
        heartbeat_segundos=settings.durable_heartbeat_segundos,
        politica_reintentos=PoliticaReintentos(
            max_intentos=settings.durable_max_intentos_paso,
            base_segundos=settings.durable_backoff_base_segundos,
            tope_segundos=settings.durable_backoff_tope_segundos,
        ),
        trazador=trazador,
    )


def _ejecutar_worker(args: argparse.Namespace) -> int:
    import time
    from uuid import uuid4

    settings = _cargar_settings()
    if settings is None:
        return 2
    if settings.ejecucion != "durable":
        print(
            "El worker requiere DOCAGENT_EJECUCION=durable y una base PostgreSQL.",
            file=sys.stderr,
        )
        return 2
    try:
        dueno = args.dueno or f"worker-{uuid4().hex[:8]}"
        worker = _crear_worker_durable(settings, dueno=dueno)
        tareas = 0
        while True:
            resultado = worker.trabajar_una_vez()
            if resultado is None:
                if args.once:
                    break
                time.sleep(settings.durable_sondeo_segundos)
                continue
            tareas += 1
            print(
                json.dumps(
                    {
                        "tarea_id": resultado.tarea_id,
                        "legajo_id": resultado.legajo_id,
                        "trace_id": resultado.trace_id,
                        "estado": (
                            None if resultado.estado is None else resultado.estado.value
                        ),
                        "fencing_rechazado": resultado.fencing_rechazado,
                    },
                    ensure_ascii=False,
                )
            )
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        print(
            f"No se pudo ejecutar el worker: "
            f"{describir_error_seguro(exc, secretos=settings.secretos_conocidos())}",
            file=sys.stderr,
        )
        return 1
    print(json.dumps({"worker": "ok", "tareas": tareas}, ensure_ascii=False))
    return 0
