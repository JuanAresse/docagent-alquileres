"""Modo durable end-to-end: API HTTP + worker real contra PostgreSQL 17."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ayudas_durable import (
    ProveedorFalsoControlado,
    RelojControlable,
    crear_app_durable,
    crear_settings_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_recepcion import MOMENTO_FIJO, reloj_fijo, settings_de
from ayudas_verificacion import fixtures_para_gt, gt_limpio
from docagent.api import create_app
from docagent.durable import Worker
from docagent.ocr import OcrFalso
from docagent.proveedores import ProveedorFalso

pytestmark = pytest.mark.postgres


def _detalle_en_proceso(tmp_path: Path, gt: dict[str, Any]) -> dict[str, Any]:
    fx_prov, fx_ocr = fixtures_para_gt(gt)
    app = create_app(
        settings_de(tmp_path / "en_proceso"),
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=ProveedorFalso(fixtures=fx_prov),
        ocr=OcrFalso(fixtures=fx_ocr),
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert respuesta.status_code == 200, respuesta.text
        cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def test_durable_procesa_legajo_completo_con_el_mismo_contrato_que_en_proceso(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    esperado = _detalle_en_proceso(tmp_path, gt)
    app, proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path)

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        worker = crear_worker(app, reloj)
        with _WorkerHilo(worker) as hilo_worker:
            respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert respuesta.status_code == 200, respuesta.text
            cuerpo = respuesta.json()
            ejecucion = client.get(f"/api/legajos/{legajo_id}/ejecucion")
            assert ejecucion.status_code == 200, ejecucion.text
            eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
            integridad = client.get(
                f"/api/legajos/{legajo_id}/auditoria/integridad"
            ).json()
        assert hilo_worker.resultados, "el worker debió ejecutar la tarea"

    sin_id_durable = {clave: valor for clave, valor in cuerpo.items() if clave != "id"}
    sin_id_esperado = {clave: valor for clave, valor in esperado.items() if clave != "id"}
    assert sin_id_durable == sin_id_esperado
    assert cuerpo["estado"] == "listo_para_aprobacion"
    assert [paso["paso"] for paso in cuerpo["pasos"]] == [
        "recepcion",
        "clasificacion",
        "extraccion",
        "verificacion",
    ]
    assert all(paso["estado"] == "completado" for paso in cuerpo["pasos"])
    assert cuerpo["uso_proveedor"]["llamadas"] > 0

    datos_ejecucion = ejecucion.json()
    assert datos_ejecucion["modo"] == "durable"
    assert len(datos_ejecucion["tareas"]) == 1
    tarea = datos_ejecucion["tareas"][0]
    assert tarea["tipo"] == "procesar_legajo"
    assert tarea["estado"] == "completada"
    assert tarea["arriendo_vencimiento"] is None
    assert len(tarea["intentos"]) == 1
    intento = tarea["intentos"][0]
    assert intento["estado"] == "completado"
    assert len(intento["trace_id"]) == 32
    assert tarea["epoca"] == 1
    assert hilo_worker.resultados[-1].trace_id == intento["trace_id"]

    assert integridad["valido"] is True
    trazas_auditoria = {
        evento["payload"].get("trace_id")
        for evento in eventos
        if evento["payload"].get("trace_id") is not None
    }
    assert intento["trace_id"] in trazas_auditoria
    # El ProveedorFalso se llamó una vez por Documento en Clasificación y una en Extracción.
    assert proveedor.total_llamadas == 2 * len(gt["documentos"])

    # tronco de auditoría de P3 sigue presente y con cadena íntegra
    tipos = [evento["tipo_evento"] for evento in eventos]
    assert tipos.index("procesamiento_iniciado") < tipos.index("paso_iniciado")
    assert tipos.count("procesamiento_iniciado") == 1


class _WorkerHilo:
    def __init__(self, worker: Worker) -> None:
        self._worker = worker
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None
        self.resultados: list[Any] = []

    def __enter__(self) -> _WorkerHilo:
        def _bucle() -> None:
            while not self._parar.is_set():
                resultado = self._worker.trabajar_una_vez()
                if resultado is None:
                    self._parar.wait(0.01)
                    continue
                self.resultados.append(resultado)

        self._hilo = threading.Thread(target=_bucle, daemon=True)
        self._hilo.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=10)
