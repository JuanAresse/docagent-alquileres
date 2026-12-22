"""Worker durable real con wrapper lento para la prueba SIGKILL (harness P6-21).

Vive fuera de ``src/``: compone las clases de producción con inyección de
dependencias (ProveedorFalso/OcrFalso con costos sintéticos y un wrapper lento
que escribe un archivo marca y bloquea antes de la llamada objetivo). El padre
del harness lo mata con ``SIGKILL`` y arranca un segundo worker normal.

Uso (Linux/POSIX):
  python scripts/p6_worker_lento.py --db-url ... --data-dir ... \
    --fixtures-proveedor fixtures_falso.json --fixtures-ocr fixtures_ocr.json \
    --fase extraccion|generacion --marca /tmp/marca ...
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from docagent.api.dependencias import crear_generador, crear_procesador
from docagent.auditoria import Auditoria
from docagent.config import Settings
from docagent.contrato import ConvertidorPdfFalso
from docagent.db import crear_base_datos
from docagent.durable import Worker
from docagent.durable.reintentos import PoliticaReintentos
from docagent.logging_json import configurar_logging
from docagent.observabilidad import crear_trazador
from docagent.ocr import OcrFalso
from docagent.proveedores import ProveedorFalso
from docagent.proveedores.instrumentacion import envolver_con_spans
from docagent.reloj import reloj_utc


def _escribir_marca(ruta: Path, datos: dict[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".{ruta.name}.{os.getpid()}.tmp")
    temporal.write_text(json.dumps(datos), encoding="utf-8")
    os.replace(temporal, ruta)


class ProveedorLento:
    """Delega en ProveedorFalso y bloquea al llegar a la operación objetivo."""

    def __init__(
        self,
        base: ProveedorFalso,
        *,
        marca: Path,
        operacion_objetivo: str,
        espera_maxima_segundos: float = 120.0,
    ) -> None:
        self._base = base
        self._marca = marca
        self._operacion = operacion_objetivo
        self._espera = espera_maxima_segundos

    def __getattr__(self, nombre: str) -> Any:
        return getattr(self._base, nombre)

    def estimar_costo_maximo(self, *args: Any, **kwargs: Any) -> Decimal:
        return self._base.estimar_costo_maximo(*args, **kwargs)

    def clasificar(self, documento: Any) -> Any:
        if self._operacion == "clasificar":
            self._bloquear("clasificar", str(documento.sha256))
        return self._base.clasificar(documento)

    def extraer(self, documento: Any, tipo: Any) -> Any:
        if self._operacion == "extraer":
            self._bloquear("extraer", str(documento.sha256))
        return self._base.extraer(documento, tipo)

    def _bloquear(self, operacion: str, sha256: str) -> None:
        _escribir_marca(
            self._marca,
            {"pid": os.getpid(), "fase": self._operacion, "operacion": operacion, "sha256": sha256},
        )
        # Bloqueo indefinido hasta que el padre mate el proceso con SIGKILL.
        if threading.Event().wait(self._espera):
            raise RuntimeError("La espera del worker lento terminó sin SIGKILL.")
        raise RuntimeError("Timeout de la espera del worker lento (no recibió SIGKILL).")


class ConvertidorPdfLento(ConvertidorPdfFalso):
    """Conversor falso que escribe la marca y bloquea antes de convertir."""

    def __init__(self, *, marca: Path, espera_maxima_segundos: float = 120.0) -> None:
        super().__init__()
        self._marca = marca
        self._espera = espera_maxima_segundos

    def convertir(self, docx: bytes) -> bytes:
        _escribir_marca(
            self._marca,
            {"pid": os.getpid(), "fase": "generacion", "operacion": "convertir_pdf"},
        )
        if threading.Event().wait(self._espera):
            raise RuntimeError("La espera del conversor lento terminó sin SIGKILL.")
        raise RuntimeError("Timeout de la espera del conversor lento (no recibió SIGKILL).")


def _parsear() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Worker durable lento para SIGKILL P6-21")
    parser.add_argument("--db-url", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--fixtures-proveedor", required=True)
    parser.add_argument("--fixtures-ocr", required=True)
    parser.add_argument("--fase", choices=["extraccion", "generacion"], required=True)
    parser.add_argument("--marca", required=True)
    parser.add_argument("--dueno", default="worker-sigkill-1")
    parser.add_argument("--arriendo", type=float, default=2.0)
    parser.add_argument("--heartbeat", type=float, default=0.5)
    parser.add_argument("--presupuesto", default="0.25")
    parser.add_argument("--costo", default="0.01")
    parser.add_argument("--estimacion", default="0.01")
    parser.add_argument("--max-intentos", type=int, default=3)
    parser.add_argument("--backoff-base", type=float, default=1.0)
    parser.add_argument("--backoff-tope", type=float, default=10.0)
    return parser.parse_args()


def main() -> int:
    args = _parsear()
    configurar_logging(nivel="WARNING")
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        ejecucion="durable",
        db_url=args.db_url,
        data_dir=Path(args.data_dir),
        operador="eval-operador",
        durable_arriendo_segundos=args.arriendo,
        durable_heartbeat_segundos=args.heartbeat,
        durable_sondeo_segundos=0.05,
        durable_espera_segundos=60.0,
        durable_espera_intervalo_segundos=0.01,
        durable_max_intentos_paso=args.max_intentos,
        durable_backoff_base_segundos=args.backoff_base,
        durable_backoff_tope_segundos=args.backoff_tope,
        presupuesto_usd_legajo=args.presupuesto,
        presupuesto_usd_corrida="3.00",
        proveedor="falso",
        ocr="falso",
        fixtures_falso=Path(args.fixtures_proveedor),
        fixtures_ocr=Path(args.fixtures_ocr),
    )
    db = crear_base_datos(settings.db_url)
    db.aplicar_migraciones()
    if not db.ping():
        print("PostgreSQL no disponible", file=sys.stderr)
        return 2
    reloj = reloj_utc
    auditoria = Auditoria(db, reloj=reloj)
    trazador = crear_trazador(settings, componente="worker")
    base = ProveedorFalso(
        fixtures=Path(args.fixtures_proveedor),
        costo_estimado_usd=Decimal(args.costo),
        estimacion_maxima_usd=Decimal(args.estimacion),
    )
    if args.fase == "extraccion":
        proveedor: Any = ProveedorLento(base, marca=Path(args.marca), operacion_objetivo="extraer")
        convertidor: ConvertidorPdfFalso = ConvertidorPdfFalso()
    else:
        proveedor = base
        convertidor = ConvertidorPdfLento(marca=Path(args.marca))
    proveedor = envolver_con_spans(proveedor, trazador)
    ocr = OcrFalso(fixtures=Path(args.fixtures_ocr))
    from docagent.api.dependencias import Servicios

    servicios = Servicios(
        settings=settings,
        db=db,
        reloj=reloj,
        auditoria=auditoria,
        proveedor=proveedor,
        ocr=ocr,
        config_reglas=settings.config_reglas(),
        convertidor_pdf=convertidor,
        trazador=trazador,
    )
    worker = Worker(
        db=db,
        procesador=crear_procesador(servicios),
        generador=crear_generador(servicios),
        reloj=reloj,
        dueno=args.dueno,
        arriendo_segundos=args.arriendo,
        heartbeat_segundos=args.heartbeat,
        heartbeat_automatico=True,
        politica_reintentos=PoliticaReintentos(
            max_intentos=args.max_intentos,
            base_segundos=args.backoff_base,
            tope_segundos=args.backoff_tope,
        ),
        trazador=trazador,
    )
    while True:
        resultado = worker.trabajar_una_vez()
        if resultado is None:
            time.sleep(0.02)
            continue
        print(
            json.dumps(
                {
                    "tarea_id": resultado.tarea_id,
                    "estado": None if resultado.estado is None else resultado.estado.value,
                    "fencing_rechazado": resultado.fencing_rechazado,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    raise SystemExit(main())
