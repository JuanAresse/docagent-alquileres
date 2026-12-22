"""Utilidades de tests del modo durable (PostgreSQL real, reloj controlado)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider

from ayudas_recepcion import MOMENTO_FIJO
from ayudas_revision import OPERADOR
from ayudas_verificacion import fixtures_para_gt, gt_limpio
from docagent.api import create_app
from docagent.config import Settings
from docagent.contrato import ConvertidorPdf, ConvertidorPdfFalso
from docagent.durable import ResultadoTrabajo, Worker
from docagent.durable.reintentos import PoliticaReintentos, uniform_por_defecto
from docagent.observabilidad import TrazadorOTel
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.proveedores import ErrorFalloSimulado, ErrorProveedor, ProveedorFalso
from docagent.reloj import Reloj


class RelojControlable:
    """Reloj inyectable con avance explícito (sin sleeps para simular vencimientos)."""

    def __init__(self, momento: datetime = MOMENTO_FIJO) -> None:
        self._momento = momento.astimezone(UTC)
        self._lock = threading.Lock()

    def __call__(self) -> datetime:
        with self._lock:
            return self._momento

    def avanzar(self, segundos: float) -> datetime:
        with self._lock:
            self._momento = self._momento + timedelta(seconds=segundos)
            return self._momento


def crear_settings_durable(
    pg_url: str,
    tmp_path: Path,
    *,
    arriendo_segundos: float = 30.0,
    espera_segundos: float = 10.0,
    intervalo_espera: float = 0.02,
    presupuesto_usd_legajo: str | None = None,
) -> Settings:
    overrides: dict[str, Any] = {
        "ejecucion": "durable",
        "db_url": pg_url,
        "data_dir": tmp_path / "var" / "datos",
        "operador": OPERADOR,
        "durable_arriendo_segundos": arriendo_segundos,
        "durable_heartbeat_segundos": arriendo_segundos / 3,
        "durable_espera_segundos": espera_segundos,
        "durable_espera_intervalo_segundos": intervalo_espera,
    }
    if presupuesto_usd_legajo is not None:
        overrides["presupuesto_usd_legajo"] = presupuesto_usd_legajo
    return Settings(_env_file=None, **overrides)


class ProveedorFalsoControlado(ProveedorFalso):
    """ProveedorFalso con hooks de pausa/fallo para pruebas de concurrencia."""

    def __init__(
        self,
        *,
        fixtures: dict[str, dict[str, Any]],
        al_clasificar: Callable[[str, str], None] | None = None,
        al_extraer: Callable[[str, str], None] | None = None,
        al_extraer_despues: Callable[[str, str], None] | None = None,
        fallar_extraer_sha: str | None = None,
        errores: Mapping[
            str | tuple[str, str], ErrorProveedor | Sequence[ErrorProveedor]
        ]
        | None = None,
        **opciones_proveedor: Any,
    ) -> None:
        super().__init__(fixtures=fixtures, errores=errores, **opciones_proveedor)
        self._al_clasificar = al_clasificar
        self._al_extraer = al_extraer
        self._al_extraer_despues = al_extraer_despues
        self._fallar_extraer_sha = fallar_extraer_sha
        self._llamadas_por_operacion: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def _registrar_operacion(self, operacion: str, sha256: str) -> int:
        with self._lock:
            clave = (operacion, sha256)
            self._llamadas_por_operacion[clave] = self._llamadas_por_operacion.get(clave, 0) + 1
            return self._llamadas_por_operacion[clave]

    def clasificar(self, documento: Any) -> Any:
        self._registrar_operacion("clasificar", str(documento.sha256))
        if self._al_clasificar is not None:
            self._al_clasificar("clasificar", str(documento.sha256))
        return super().clasificar(documento)

    def extraer(self, documento: Any, tipo: Any) -> Any:
        numero = self._registrar_operacion("extraer", str(documento.sha256))
        if self._al_extraer is not None:
            self._al_extraer("extraer", str(documento.sha256))
        resultado = super().extraer(documento, tipo)
        if self._al_extraer_despues is not None:
            self._al_extraer_despues("extraer", str(documento.sha256))
        if (
            self._fallar_extraer_sha is not None
            and str(documento.sha256) == self._fallar_extraer_sha
            and numero == 1
        ):
            raise ErrorFalloSimulado()
        return resultado

    @property
    def llamadas_por_operacion(self) -> dict[tuple[str, str], int]:
        with self._lock:
            return dict(self._llamadas_por_operacion)


def crear_app_durable(
    pg_url: str,
    tmp_path: Path,
    *,
    gt: dict[str, Any] | None = None,
    reloj: Reloj | None = None,
    proveedor: ProveedorFalsoControlado | None = None,
    ocr: OcrFalso | None = None,
    arriendo_segundos: float = 30.0,
    espera_segundos: float = 10.0,
    intervalo_espera: float = 0.02,
    fixtures_proveedor: dict[str, dict[str, Any]] | None = None,
    fixtures_ocr: dict[str, dict[str, Any]] | None = None,
    ajustar_proveedor: Callable[[dict[str, dict[str, Any]]], None] | None = None,
    presupuesto_usd_legajo: str | None = None,
    convertidor_pdf: ConvertidorPdf | None = None,
    tracer_provider: TracerProvider | None = None,
) -> tuple[FastAPI, ProveedorFalsoControlado, OcrFalso, RelojControlable]:
    gt_efectivo = gt if gt is not None else gt_limpio()
    fx_prov, fx_ocr = fixtures_para_gt(gt_efectivo)
    if fixtures_proveedor is not None:
        fx_prov = fixtures_proveedor
    if fixtures_ocr is not None:
        fx_ocr = fixtures_ocr
    if ajustar_proveedor is not None:
        ajustar_proveedor(fx_prov)
    if proveedor is None:
        proveedor = ProveedorFalsoControlado(fixtures=fx_prov)
    ocr_efectivo = ocr if ocr is not None else OcrFalso(fixtures=fx_ocr)
    reloj_efectivo = reloj if reloj is not None else RelojControlable()
    settings = crear_settings_durable(
        pg_url,
        tmp_path,
        arriendo_segundos=arriendo_segundos,
        espera_segundos=espera_segundos,
        intervalo_espera=intervalo_espera,
        presupuesto_usd_legajo=presupuesto_usd_legajo,
    )
    app = create_app(
        settings,
        reloj=reloj_efectivo,
        proveedor=proveedor,
        ocr=ocr_efectivo,
        convertidor_pdf=convertidor_pdf if convertidor_pdf is not None else ConvertidorPdfFalso(),
        tracer_provider=tracer_provider,
    )
    return app, proveedor, ocr_efectivo, cast(RelojControlable, reloj_efectivo)


def crear_worker(
    app: FastAPI,
    reloj: Reloj,
    *,
    dueno: str = "worker-test",
    arriendo_segundos: float = 30.0,
    heartbeat_automatico: bool = False,
    generador_trace_id: Callable[[], str] | None = None,
    max_intentos_paso: int | None = None,
    backoff_base_segundos: float | None = None,
    backoff_tope_segundos: float | None = None,
    azar: Callable[[float, float], float] | None = None,
    trazador: TrazadorOTel | None = None,
    tracer_provider: TracerProvider | None = None,
) -> Worker:
    from docagent.contrato import GeneradorContrato

    servicios = app.state.servicios
    procesador = Procesador(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=servicios.proveedor,
        reloj=reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
    )
    generador = GeneradorContrato(
        db=servicios.db,
        auditoria=servicios.auditoria,
        reloj=reloj,
        operador=servicios.settings.operador,
        data_dir=servicios.settings.data_dir,
        convertidor_pdf=servicios.convertidor_pdf,
    )
    kwargs: dict[str, Any] = {}
    if generador_trace_id is not None:
        kwargs["generador_trace_id"] = generador_trace_id
    elif trazador is not None:
        kwargs["trazador"] = trazador
    elif tracer_provider is not None:
        kwargs["tracer_provider"] = tracer_provider
    elif servicios.trazador is not None:
        kwargs["trazador"] = servicios.trazador
    politica = PoliticaReintentos(
        max_intentos=(
            servicios.settings.durable_max_intentos_paso
            if max_intentos_paso is None
            else max_intentos_paso
        ),
        base_segundos=(
            servicios.settings.durable_backoff_base_segundos
            if backoff_base_segundos is None
            else backoff_base_segundos
        ),
        tope_segundos=(
            servicios.settings.durable_backoff_tope_segundos
            if backoff_tope_segundos is None
            else backoff_tope_segundos
        ),
        uniform=uniform_por_defecto if azar is None else azar,
    )
    return Worker(
        db=servicios.db,
        procesador=procesador,
        generador=generador,
        reloj=reloj,
        dueno=dueno,
        arriendo_segundos=arriendo_segundos,
        heartbeat_segundos=arriendo_segundos / 3,
        heartbeat_automatico=heartbeat_automatico,
        politica_reintentos=politica,
        **kwargs,
    )


class WorkerEnHilo:
    """Corre ``Worker.trabajar_una_vez`` en un hilo hasta ``detener``."""

    def __init__(self, worker: Worker) -> None:
        self.worker = worker
        self.resultados: list[ResultadoTrabajo] = []
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        def _bucle() -> None:
            while not self._parar.is_set():
                resultado = self.worker.trabajar_una_vez()
                if resultado is None:
                    self._parar.wait(0.01)
                    continue
                self.resultados.append(resultado)

        self._hilo = threading.Thread(target=_bucle, daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=10)

    def __enter__(self) -> WorkerEnHilo:
        self.iniciar()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.detener()


def esperar_hasta(condicion: Callable[[], bool], *, timeout: float = 10.0) -> None:
    """Espera de reloj real a una condición de test (sin simular vencimientos)."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if condicion():
            return
        time.sleep(0.01)
    raise AssertionError("La condición del test no se cumplió a tiempo.")


def subir_legajo_durable(client: TestClient, gt: dict[str, Any]) -> str:
    from ayudas_verificacion import documentos_para_subir

    documentos = documentos_para_subir(gt)
    subida = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in documentos],
        data={"fecha_referencia": gt["fecha_referencia"]},
    )
    assert subida.status_code == 201, subida.text
    return str(subida.json()["id"])
