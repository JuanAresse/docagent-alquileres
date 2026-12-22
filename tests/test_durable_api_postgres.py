"""Modo durable end-to-end: API HTTP + worker real contra PostgreSQL 17."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from ayudas_durable import (
    ProveedorFalsoControlado,
    WorkerEnHilo,
    crear_app_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_recepcion import MOMENTO_FIJO, reloj_fijo, settings_de
from ayudas_verificacion import fixtures_para_gt, gt_limpio, mutar_campo
from docagent.api import create_app
from docagent.dominio import NombrePaso
from docagent.durable import ErrorArriendoVencido, EstadoTarea, Worker
from docagent.durable.orquestador import encolar_procesamiento
from docagent.durable.repositorio import latir_tarea, reclamar_tarea, verificar_arriendo
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.proveedores import ErrorFalloSimulado, ProveedorFalso
from docagent.verificacion import admiten_waiver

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
        ejecucion = client.get(f"/api/legajos/{legajo_id}/ejecucion")
        assert ejecucion.status_code == 200, ejecucion.text
        assert ejecucion.json() == {
            "legajo_id": legajo_id,
            "modo": "en_proceso",
            "tareas": [],
            "presupuesto": None,
        }
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert respuesta.status_code == 200, respuesta.text
        cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _post_en_hilo(client: TestClient, ruta: str, salida: list[Any]) -> threading.Thread:
    def _post() -> None:
        salida.append(client.post(ruta))

    hilo = threading.Thread(target=_post)
    hilo.start()
    return hilo


def _post_json_en_hilo(
    client: TestClient, ruta: str, payload: dict[str, Any], salida: list[Any]
) -> threading.Thread:
    def _post() -> None:
        salida.append(client.post(ruta, json=payload))

    hilo = threading.Thread(target=_post)
    hilo.start()
    return hilo


def _esperar_sesion_esperando_lock(pg_url: str, fragmento_sql: str) -> None:
    """Espera a que PostgreSQL muestre una sesión bloqueada en el lock esperado."""

    def _hay_espera() -> bool:
        with psycopg.connect(pg_url, autocommit=True) as con:
            fila = con.execute(
                "SELECT COUNT(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock' "
                "AND query ILIKE %s",
                (f"%{fragmento_sql}%",),
            ).fetchone()
        return fila is not None and int(fila[0]) > 0

    esperar_hasta(_hay_espera)


def _bloquear_fila_tarea(pg_url: str, tarea_id: int) -> Any:
    """Abre una transacción externa y bloquea la fila de la tarea hasta liberarla."""
    con = psycopg.connect(pg_url, autocommit=False)
    try:
        fila = con.execute(
            "SELECT id FROM tareas_durables WHERE id = %s FOR UPDATE",
            (tarea_id,),
        ).fetchone()
        assert fila is not None
    except BaseException:
        con.close()
        raise
    return con


def _worker_de_prueba(
    app: Any,
    reloj: Any,
    *,
    dueno: str,
    heartbeat_segundos: float = 0.05,
    heartbeat_automatico: bool = True,
) -> Worker:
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
    return Worker(
        db=servicios.db,
        procesador=procesador,
        reloj=reloj,
        dueno=dueno,
        arriendo_segundos=30,
        heartbeat_segundos=heartbeat_segundos,
        heartbeat_automatico=heartbeat_automatico,
    )


def _valores_personales_sinteticos(gt: dict[str, Any]) -> list[str]:
    valores: list[str] = []
    for campos in gt["campos"].values():
        for campo in (
            "apellidos",
            "nombres",
            "trabajador_nombre",
            "empleador",
            "inmueble_domicilio",
            "trabajador_cuil",
        ):
            if campos.get(campo):
                valores.append(str(campos[campo]))
    return sorted(set(valores))


def test_durable_procesa_legajo_completo_con_el_mismo_contrato_que_en_proceso(
    pg_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gt = gt_limpio()
    esperado = _detalle_en_proceso(tmp_path, gt)
    app, proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path)

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        worker = crear_worker(app, reloj)
        with WorkerEnHilo(worker) as hilo_worker:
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

        # P3 aprobación + Generación durable como tarea (ticket 18): el worker
        # ejecuta la Generación y el POST idempotente devuelve el existente.
        aprobado = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprobado.status_code == 200, aprobado.text
        assert aprobado.json()["estado"] == "aprobado"
        assert aprobado.json()["snapshot"]["version"] == 1
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")) as hilo_gen:
            contrato = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert contrato.status_code == 201, contrato.text
        assert contrato.json()["version"] == 1
        assert hilo_gen.resultados, "el worker debió ejecutar la tarea de generación"
        contrato_idempotente = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert contrato_idempotente.status_code == 200
        assert contrato_idempotente.json() == contrato.json()
        salida = capsys.readouterr()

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

    # Sin PII sintética en logs, en /ejecucion ni en Auditoría.
    texto_logs = salida.out + salida.err
    texto_ejecucion = ejecucion.text
    texto_auditoria = client_json_dump(eventos)
    for valor in _valores_personales_sinteticos(gt):
        assert valor not in texto_logs
        assert valor not in texto_ejecucion
        assert valor not in texto_auditoria


def client_json_dump(valor: Any) -> str:
    import json

    return json.dumps(valor, ensure_ascii=False)


def test_dos_post_concurrentes_crean_una_sola_tarea_y_no_bloquean_el_event_loop(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    entrada = threading.Event()
    liberar = threading.Event()
    bloqueo = threading.Lock()
    estado = {"pausado": False}

    def al_clasificar(_operacion: str, _sha: str) -> None:
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada.set()
            assert liberar.wait(timeout=15)

    proveedor = ProveedorFalsoControlado(fixtures=fx_prov, al_clasificar=al_clasificar)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj)) as hilo_worker:
            respuestas: list[Any] = []
            h1 = _post_en_hilo(client, f"/api/legajos/{legajo_id}/procesar", respuestas)
            assert entrada.wait(timeout=20)

            # Mientras el POST espera y el worker está detenido dentro del
            # Proveedor, el event loop sigue respondiendo.
            inicio = time.monotonic()
            salud = client.get("/api/health")
            assert salud.status_code == 200
            assert time.monotonic() - inicio < 2.0
            ejecucion_parcial = client.get(
                f"/api/legajos/{legajo_id}/ejecucion"
            ).json()
            assert len(ejecucion_parcial["tareas"]) == 1
            assert ejecucion_parcial["tareas"][0]["estado"] == "ejecutando"

            h2 = _post_en_hilo(client, f"/api/legajos/{legajo_id}/procesar", respuestas)
            esperar_hasta(lambda: h2.is_alive())
            time.sleep(0.3)  # da tiempo a que el 2do request entre en la espera
            liberar.set()
            h1.join(timeout=30)
            h2.join(timeout=30)
            assert len(respuestas) == 2
            assert all(r.status_code == 200 for r in respuestas), [
                r.text for r in respuestas
            ]
            assert respuestas[0].json() == respuestas[1].json()
            datos = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
            assert len(datos["tareas"]) == 1
            tarea = datos["tareas"][0]
            assert tarea["estado"] == "completada"
            assert len(tarea["intentos"]) == 1
            assert tarea["epoca"] == 1
            assert all(
                paso["estado"] == "completado" for paso in respuestas[0].json()["pasos"]
            )
            eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert len(hilo_worker.resultados) >= 1
    assert [e["tipo_evento"] for e in eventos].count("procesamiento_iniciado") == 1
    for documento in gt["documentos"]:
        sha = str(documento["sha256"])
        assert proveedor.llamadas_por_operacion.get(("clasificar", sha)) == 1
        assert proveedor.llamadas_por_operacion.get(("extraer", sha)) == 1


def test_dos_workers_compiten_y_solo_uno_toma_la_tarea(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    entrada = threading.Event()
    liberar = threading.Event()
    estado = {"pausado": False}
    bloqueo = threading.Lock()

    def al_clasificar(_operacion: str, _sha: str) -> None:
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada.set()
            assert liberar.wait(timeout=15)

    proveedor = ProveedorFalsoControlado(fixtures=fx_prov, al_clasificar=al_clasificar)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        h_post = _post_en_hilo(
            client, f"/api/legajos/{legajo_id}/procesar", respuestas
        )
        esperar_hasta(
            lambda: len(
                client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
            )
            == 1
        )
        worker1 = crear_worker(app, reloj, dueno="worker-1")
        resultados1: list[Any] = []

        def _trabajar1() -> None:
            resultados1.append(worker1.trabajar_una_vez())

        h1 = threading.Thread(target=_trabajar1)
        h1.start()
        assert entrada.wait(timeout=20)
        worker2 = crear_worker(app, reloj, dueno="worker-2")
        assert worker2.trabajar_una_vez() is None
        liberar.set()
        h1.join(timeout=30)
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 200
        assert resultados1 and resultados1[0].estado is EstadoTarea.COMPLETADA
        datos = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        assert len(datos["tareas"]) == 1
        tarea = datos["tareas"][0]
        assert tarea["estado"] == "completada"
        assert len(tarea["intentos"]) == 1
        assert tarea["intentos"][0]["estado"] == "completado"
        assert tarea["epoca"] == 1
    for documento in gt["documentos"]:
        sha = str(documento["sha256"])
        assert proveedor.llamadas_por_operacion.get(("clasificar", sha)) == 1
        assert proveedor.llamadas_por_operacion.get(("extraer", sha)) == 1


def test_arriendo_vencido_otro_worker_retoma_y_fencing_rechaza_al_vencido(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    entrada_extraer = threading.Event()
    liberar_extraer = threading.Event()
    estado = {"pausado": False}
    bloqueo = threading.Lock()

    def al_extraer_despues(_operacion: str, _sha: str) -> None:
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada_extraer.set()
            assert liberar_extraer.wait(timeout=30)

    proveedor = ProveedorFalsoControlado(
        fixtures=fx_prov, al_extraer_despues=al_extraer_despues
    )
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        h_post = _post_en_hilo(
            client, f"/api/legajos/{legajo_id}/procesar", respuestas
        )
        esperar_hasta(
            lambda: len(
                client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
            )
            == 1
        )
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert entrada_extraer.wait(timeout=30)

        # Clasificación ya quedó completada por worker1; Extracción está en curso.
        ejec_antes = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        tarea_antes = ejec_antes["tareas"][0]
        assert tarea_antes["estado"] == "ejecutando"
        assert tarea_antes["epoca"] == 1
        assert [i["estado"] for i in tarea_antes["intentos"]] == ["ejecutando"]

        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        assert resultado2.trace_id == "2" * 32

        ejec_despues = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        tarea = ejec_despues["tareas"][0]
        assert tarea["estado"] == "completada"
        assert tarea["epoca"] == 2
        assert tarea["arriendo_vencimiento"] is None
        assert [(i["numero"], i["estado"], i["trace_id"]) for i in tarea["intentos"]] == [
            (1, "abandonado", "1" * 32),
            (2, "completado", "2" * 32),
        ]

        # Snapshot completo de tablas de dominio/auditoría/uso antes de soltar worker1.
        db = app.state.servicios.db
        tablas = [
            "eventos_auditoria",
            "anclas_auditoria",
            "pasos",
            "clasificaciones_documento",
            "campos_extraidos",
            "hallazgos",
            "excepciones",
            "uso_proveedor",
            "cache_clasificacion",
            "cache_extraccion",
            "cache_ocr",
            "tareas_durables",
            "intentos_tarea",
        ]

        def _snapshot() -> dict[str, list[dict[str, Any]]]:
            with db.lectura() as con:
                return {
                    tabla: [dict(fila) for fila in con.execute(f"SELECT * FROM {tabla}").fetchall()]
                    for tabla in tablas
                }

        antes = _snapshot()
        liberar_extraer.set()
        h1.join(timeout=30)
        h_post.join(timeout=30)
        despues = _snapshot()
        assert antes == despues
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        assert len(respuestas) == 1 and respuestas[0].status_code == 200
        cuerpo = respuestas[0].json()
        assert cuerpo["estado"] == "listo_para_aprobacion"
        assert all(paso["estado"] == "completado" for paso in cuerpo["pasos"])
        pasos_reanudados = {paso["paso"]: paso for paso in cuerpo["pasos"]}
        assert pasos_reanudados["clasificacion"]["intento"] == 1
        assert pasos_reanudados["extraccion"]["intento"] == 2

        # Auditoría íntegra y con trazas de ambos intentos; uso con trace_id del intento 2.
        integridad = client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()
        assert integridad["valido"] is True
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        trace_uso = {
            str(fila["trace_id"])
            for fila in despues["uso_proveedor"]
            if fila["trace_id"] is not None
        }
        assert "2" * 32 in {evento["payload"].get("trace_id") for evento in eventos}
        assert trace_uso == {"1" * 32, "2" * 32}
        por_paso = {
            (str(fila["paso"]), str(fila["trace_id"]))
            for fila in despues["uso_proveedor"]
        }
        assert ("clasificacion", "1" * 32) in por_paso
        assert ("extraccion", "2" * 32) in por_paso
        assert all(
            trace == "2" * 32
            for paso, trace in por_paso
            if paso == "extraccion"
        )

    # Reanudación: Clasificación (Paso completado) no se repite; Extracción sí
    # se rehace desde el inicio (at-least-once en el Paso en curso).
    for documento in gt["documentos"]:
        sha = str(documento["sha256"])
        assert proveedor.llamadas_por_operacion.get(("clasificar", sha)) == 1
        assert proveedor.llamadas_por_operacion.get(("extraer", sha)) in {1, 2}
    assert sum(
        proveedor.llamadas_por_operacion.get(("extraer", str(d["sha256"])), 0)
        for d in gt["documentos"]
    ) == len(gt["documentos"]) + 1


def test_durable_termina_requiere_revision_con_excepciones_abiertas(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    doc_recibo = next(d for d in gt["documentos"] if d["tipo"] == "recibo_sueldo")
    mutar_campo(gt, str(doc_recibo["doc_id"]), "ingreso_neto", "100000.00")
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj)) as hilo_worker:
            respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert respuesta.status_code == 200, respuesta.text
            cuerpo = respuesta.json()
            assert cuerpo["estado"] == "requiere_revision"
            assert any(e["estado"] == "abierta" for e in cuerpo["excepciones"])
            datos = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        assert hilo_worker.resultados
    tarea = datos["tareas"][0]
    assert tarea["estado"] == "completada"
    assert tarea["arriendo_vencimiento"] is None
    assert all(paso["estado"] == "completado" for paso in cuerpo["pasos"])
    # No hay aprobación automática aunque la tarea haya terminado.
    assert cuerpo["snapshot"] is None


def test_heartbeat_automatico_renueva_el_arriendo_sin_bloquear_el_paso(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    entrada = threading.Event()
    liberar = threading.Event()
    estado = {"pausado": False}
    bloqueo = threading.Lock()

    def al_clasificar(_operacion: str, _sha: str) -> None:
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada.set()
            assert liberar.wait(timeout=20)

    proveedor = ProveedorFalsoControlado(fixtures=fx_prov, al_clasificar=al_clasificar)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor, arriendo_segundos=30
    )
    from docagent.durable import Worker
    from docagent.pipeline import Procesador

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
    worker1 = Worker(
        db=servicios.db,
        procesador=procesador,
        reloj=reloj,
        dueno="worker-1",
        arriendo_segundos=30,
        heartbeat_segundos=0.05,
        heartbeat_automatico=True,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        h_post = _post_en_hilo(
            client, f"/api/legajos/{legajo_id}/procesar", respuestas
        )
        esperar_hasta(
            lambda: len(
                client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
            )
            == 1
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert entrada.wait(timeout=20)
        # Avanza el reloj 20 s sin vencer el arriendo original (30 s): el
        # heartbeat independiente debe renovarlo a MOMENTO+20+30.
        reloj.avanzar(20)
        esperar_hasta(
            lambda: (
                (v := client.get(f"/api/legajos/{legajo_id}/ejecucion").json()[
                    "tareas"
                ][0]["arriendo_vencimiento"])
                is not None
                and datetime.fromisoformat(v) > MOMENTO_FIJO + timedelta(seconds=45)
            )
        )
        # A los 45 s desde el inicio el arriendo original estaría vencido, pero
        # el renovado sigue vigente: otro worker no puede reclamar la tarea.
        reloj.avanzar(25)
        worker2 = crear_worker(
            app, reloj, dueno="worker-2", heartbeat_automatico=False
        )
        assert worker2.trabajar_una_vez() is None
        liberar.set()
        h1.join(timeout=30)
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 200
        assert resultados1 and resultados1[0].estado is EstadoTarea.COMPLETADA
        datos = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        tarea = datos["tareas"][0]
        assert tarea["estado"] == "completada"
        assert len(tarea["intentos"]) == 1
        assert tarea["intentos"][0]["estado"] == "completado"
        assert tarea["epoca"] == 1


def test_latir_tarea_no_renueva_arriendo_vencido_y_si_vigente(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        encolar_procesamiento(servicios, legajo_id)
        reclamada = reclamar_tarea(
            servicios.db,
            dueno="worker-latir",
            ahora=reloj(),
            arriendo_segundos=30,
        )
        assert reclamada is not None
        vencimiento_inicial = MOMENTO_FIJO + timedelta(seconds=30)
        assert reclamada.tarea.arriendo_vencimiento == vencimiento_inicial

        # En el instante de vencimiento (o después) no renueva aunque dueño/época coincidan.
        for segundos in (30, 31):
            momento = reloj() + timedelta(seconds=segundos)
            assert (
                latir_tarea(
                    servicios.db,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    dueno="worker-latir",
                    epoca=reclamada.tarea.epoca,
                    ahora=momento,
                    nuevo_vencimiento=momento + timedelta(seconds=30),
                )
                is False
            )
        with servicios.db.lectura() as con:
            fila_tarea = con.execute(
                "SELECT arriendo_vencimiento FROM tareas_durables WHERE id = ?",
                (reclamada.tarea.id,),
            ).fetchone()
            assert fila_tarea is not None
            assert fila_tarea["arriendo_vencimiento"] == vencimiento_inicial
            fila_intento = con.execute(
                "SELECT ultimo_latido_en FROM intentos_tarea WHERE id = ?",
                (reclamada.intento_id,),
            ).fetchone()
            assert fila_intento is not None
            assert fila_intento["ultimo_latido_en"] == MOMENTO_FIJO

        # Vigente sí renueva y actualiza ultimo_latido_en.
        momento_vigente = MOMENTO_FIJO + timedelta(seconds=10)
        nuevo_vencimiento = momento_vigente + timedelta(seconds=30)
        assert (
            latir_tarea(
                servicios.db,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                dueno="worker-latir",
                epoca=reclamada.tarea.epoca,
                ahora=momento_vigente,
                nuevo_vencimiento=nuevo_vencimiento,
            )
            is True
        )
        with servicios.db.lectura() as con:
            fila_tarea = con.execute(
                "SELECT arriendo_vencimiento FROM tareas_durables WHERE id = ?",
                (reclamada.tarea.id,),
            ).fetchone()
            assert fila_tarea is not None
            assert fila_tarea["arriendo_vencimiento"] == nuevo_vencimiento
            fila_intento = con.execute(
                "SELECT ultimo_latido_en FROM intentos_tarea WHERE id = ?",
                (reclamada.intento_id,),
            ).fetchone()
            assert fila_intento is not None
            assert fila_intento["ultimo_latido_en"] == momento_vigente

        # Dueño o época distintos tampoco renuevan.
        assert (
            latir_tarea(
                servicios.db,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                dueno="worker-otro",
                epoca=reclamada.tarea.epoca,
                ahora=momento_vigente,
                nuevo_vencimiento=nuevo_vencimiento + timedelta(seconds=30),
            )
            is False
        )


class ProcesadorPausaAntesDeExtraccion(Procesador):
    """Pausa al devolver Extracción para simular pérdida de arriendo entre Pasos."""

    def __init__(
        self,
        *,
        entrada_extraccion: threading.Event,
        liberar_extraccion: threading.Event,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._entrada_extraccion = entrada_extraccion
        self._liberar_extraccion = liberar_extraccion
        self._pausado = False
        self._bloqueo = threading.Lock()

    def siguiente_paso(self, legajo_id: str) -> NombrePaso | None:
        paso = super().siguiente_paso(legajo_id)
        if paso is NombrePaso.EXTRACCION:
            with self._bloqueo:
                pausar = not self._pausado
                self._pausado = True
            if pausar:
                self._entrada_extraccion.set()
                assert self._liberar_extraccion.wait(timeout=30)
        return paso


def test_otro_worker_reclama_y_worker_1_no_ejecuta_siguiente_paso_ni_llama_al_proveedor(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    proveedor_app = ProveedorFalsoControlado(fixtures=fx_prov)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor_app
    )
    servicios = app.state.servicios
    proveedor_worker1 = ProveedorFalsoControlado(fixtures=fx_prov)
    entrada_extraccion = threading.Event()
    liberar_extraccion = threading.Event()
    procesador_worker1 = ProcesadorPausaAntesDeExtraccion(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=proveedor_worker1,
        reloj=reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
        entrada_extraccion=entrada_extraccion,
        liberar_extraccion=liberar_extraccion,
    )
    worker1 = Worker(
        db=servicios.db,
        procesador=procesador_worker1,
        reloj=reloj,
        dueno="worker-1",
        arriendo_segundos=30,
        heartbeat_segundos=10,
        heartbeat_automatico=False,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        h_post = _post_en_hilo(
            client, f"/api/legajos/{legajo_id}/procesar", respuestas
        )
        esperar_hasta(
            lambda: len(
                client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
            )
            == 1
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert entrada_extraccion.wait(timeout=30)
        llamadas_clasificar = proveedor_worker1.total_llamadas
        assert llamadas_clasificar == len(gt["documentos"])

        # Vence el arriendo y otro worker reclama y completa toda la tarea.
        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA

        liberar_extraccion.set()
        h1.join(timeout=30)
        h_post.join(timeout=30)
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        # Worker 1 no inició Extracción ni hizo nuevas llamadas pagas.
        assert proveedor_worker1.total_llamadas == llamadas_clasificar
        assert not any(
            operacion == "extraer"
            for operacion, _sha in proveedor_worker1.llamadas_por_operacion
        )
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] in {
            "requiere_revision",
            "listo_para_aprobacion",
        }
        ejecucion = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        tarea = ejecucion["tareas"][0]
        assert tarea["estado"] == "completada"
        assert tarea["epoca"] == 2
        assert [(i["numero"], i["estado"]) for i in tarea["intentos"]] == [
            (1, "abandonado"),
            (2, "completado"),
        ]


class _ManejadorArriendoPerdido(logging.Handler):
    """Señaliza cuando el heartbeat registra que perdió el arriendo."""

    def __init__(self) -> None:
        super().__init__()
        self.evento = threading.Event()

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "arriendo_perdido":
            self.evento.set()


def test_heartbeat_fallido_senializa_arriendo_perdido_y_corta_antes_del_siguiente_paso(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    proveedor_app = ProveedorFalsoControlado(fixtures=fx_prov)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor_app
    )
    servicios = app.state.servicios
    proveedor_worker1 = ProveedorFalsoControlado(fixtures=fx_prov)
    entrada_extraccion = threading.Event()
    liberar_extraccion = threading.Event()
    procesador_worker1 = ProcesadorPausaAntesDeExtraccion(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=proveedor_worker1,
        reloj=reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
        entrada_extraccion=entrada_extraccion,
        liberar_extraccion=liberar_extraccion,
    )
    worker1 = Worker(
        db=servicios.db,
        procesador=procesador_worker1,
        reloj=reloj,
        dueno="worker-1",
        arriendo_segundos=30,
        heartbeat_segundos=0.05,
        heartbeat_automatico=True,
    )
    latir_original = worker1.latir

    def latir_solo_falla_en_extraccion(reclamada: Any) -> bool:
        if entrada_extraccion.is_set():
            return False
        return latir_original(reclamada)

    monkeypatch.setattr(worker1, "latir", latir_solo_falla_en_extraccion)
    manejador = _ManejadorArriendoPerdido()
    logger_worker = logging.getLogger("docagent.durable.worker")
    logger_worker.addHandler(manejador)
    try:
        with TestClient(app) as client:
            legajo_id = subir_legajo_durable(client, gt)
            respuestas: list[Any] = []
            h_post = _post_en_hilo(
                client, f"/api/legajos/{legajo_id}/procesar", respuestas
            )
            esperar_hasta(
                lambda: len(
                    client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
                )
                == 1
            )
            resultados1: list[Any] = []
            h1 = threading.Thread(
                target=lambda: resultados1.append(worker1.trabajar_una_vez())
            )
            h1.start()
            assert entrada_extraccion.wait(timeout=30)
            llamadas_clasificar = proveedor_worker1.total_llamadas
            # El heartbeat no renueva y señaliza la pérdida aunque el arriendo en
            # la base todavía figure vigente (reloj sin avanzar).
            assert manejador.evento.wait(timeout=5)
            liberar_extraccion.set()
            h1.join(timeout=30)
            assert resultados1 and resultados1[0] is not None
            assert resultados1[0].fencing_rechazado is True
            assert resultados1[0].estado is None
            assert proveedor_worker1.total_llamadas == llamadas_clasificar
            assert not any(
                operacion == "extraer"
                for operacion, _sha in proveedor_worker1.llamadas_por_operacion
            )

            # Otro worker retoma tras vencer el arriendo y completa la tarea.
            reloj.avanzar(31)
            worker2 = crear_worker(
                app,
                reloj,
                dueno="worker-2",
                heartbeat_automatico=False,
                generador_trace_id=lambda: "2" * 32,
            )
            resultado2 = worker2.trabajar_una_vez()
            assert resultado2 is not None
            assert resultado2.estado is EstadoTarea.COMPLETADA
            h_post.join(timeout=30)
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
    finally:
        logger_worker.removeHandler(manejador)


def test_heartbeat_bajo_lock_no_renueva_arriendo_vencido_y_senaliza_perdida(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    servicios = app.state.servicios
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        encolar_procesamiento(servicios, legajo_id)
        reclamada = reclamar_tarea(
            servicios.db,
            dueno="worker-lock",
            ahora=reloj(),
            arriendo_segundos=30,
        )
        assert reclamada is not None
        vencimiento_inicial = MOMENTO_FIJO + timedelta(seconds=30)
        assert reclamada.tarea.arriendo_vencimiento == vencimiento_inicial
        worker = _worker_de_prueba(app, reloj, dueno="worker-lock")
        manejador = _ManejadorArriendoPerdido()
        logger_worker = logging.getLogger("docagent.durable.worker")
        logger_worker.addHandler(manejador)
        parar = threading.Event()
        perdido = threading.Event()
        bloqueo: Any = _bloquear_fila_tarea(pg_url, reclamada.tarea.id)
        hilo_hb: threading.Thread | None = None
        try:
            # El primer latido captura la hora con el reloj ya avanzado 25 s
            # (arriendo aún vigente) y luego queda esperando el lock de fila.
            reloj.avanzar(25)
            hilo_hb = worker._iniciar_heartbeat(reclamada, parar, perdido)
            assert hilo_hb is not None
            _esperar_sesion_esperando_lock(pg_url, "arriendo_vencimiento")
            # Antes de liberar el lock, el reloj cruza el vencimiento (31 s).
            reloj.avanzar(6)
            bloqueo.rollback()
            bloqueo.close()
            bloqueo = None
            assert perdido.wait(timeout=5)
            hilo_hb.join(timeout=5)
            assert not hilo_hb.is_alive()
            assert manejador.evento.wait(timeout=5)
        finally:
            parar.set()
            if bloqueo is not None:
                bloqueo.rollback()
                bloqueo.close()
            if hilo_hb is not None:
                hilo_hb.join(timeout=5)
            logger_worker.removeHandler(manejador)
        with servicios.db.lectura() as con:
            fila_tarea = con.execute(
                "SELECT estado, epoca, dueno, arriendo_vencimiento "
                "FROM tareas_durables WHERE id = ?",
                (reclamada.tarea.id,),
            ).fetchone()
            fila_intento = con.execute(
                "SELECT ultimo_latido_en FROM intentos_tarea WHERE id = ?",
                (reclamada.intento_id,),
            ).fetchone()
        assert fila_tarea is not None
        assert str(fila_tarea["estado"]) == "ejecutando"
        assert str(fila_tarea["dueno"]) == "worker-lock"
        assert int(fila_tarea["epoca"]) == reclamada.tarea.epoca
        assert fila_tarea["arriendo_vencimiento"] == vencimiento_inicial
        assert fila_intento is not None
        assert fila_intento["ultimo_latido_en"] == MOMENTO_FIJO


def test_latir_bajo_lock_renueva_arriendo_vigente_con_hora_post_lock(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    servicios = app.state.servicios
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        encolar_procesamiento(servicios, legajo_id)
        reclamada = reclamar_tarea(
            servicios.db,
            dueno="worker-lock",
            ahora=reloj(),
            arriendo_segundos=30,
        )
        assert reclamada is not None
        worker = _worker_de_prueba(
            app, reloj, dueno="worker-lock", heartbeat_automatico=False
        )
        bloqueo: Any = _bloquear_fila_tarea(pg_url, reclamada.tarea.id)
        resultados: list[bool] = []
        hilo = threading.Thread(target=lambda: resultados.append(worker.latir(reclamada)))
        hilo.start()
        try:
            _esperar_sesion_esperando_lock(pg_url, "arriendo_vencimiento")
            reloj.avanzar(5)
            bloqueo.rollback()
            bloqueo.close()
            bloqueo = None
            hilo.join(timeout=10)
        finally:
            if bloqueo is not None:
                bloqueo.rollback()
                bloqueo.close()
            if hilo.is_alive():
                hilo.join(timeout=5)
        assert not hilo.is_alive()
        assert resultados == [True]
        momento_post_lock = MOMENTO_FIJO + timedelta(seconds=5)
        nuevo_vencimiento = momento_post_lock + timedelta(seconds=30)
        with servicios.db.lectura() as con:
            fila_tarea = con.execute(
                "SELECT arriendo_vencimiento FROM tareas_durables WHERE id = ?",
                (reclamada.tarea.id,),
            ).fetchone()
            fila_intento = con.execute(
                "SELECT ultimo_latido_en FROM intentos_tarea WHERE id = ?",
                (reclamada.intento_id,),
            ).fetchone()
        assert fila_tarea is not None
        assert fila_tarea["arriendo_vencimiento"] == nuevo_vencimiento
        assert fila_intento is not None
        assert fila_intento["ultimo_latido_en"] == momento_post_lock


def test_verificar_arriendo_bajo_lock_evalua_vencimiento_con_hora_post_lock(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    servicios = app.state.servicios
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        encolar_procesamiento(servicios, legajo_id)
        reclamada = reclamar_tarea(
            servicios.db,
            dueno="worker-lock",
            ahora=reloj(),
            arriendo_segundos=30,
        )
        assert reclamada is not None
        bloqueo: Any = _bloquear_fila_tarea(pg_url, reclamada.tarea.id)
        resultado: list[BaseException | None] = []

        def _verificar() -> None:
            try:
                with servicios.db.transaccion() as con:
                    verificar_arriendo(
                        con,
                        tarea_id=reclamada.tarea.id,
                        dueno="worker-lock",
                        epoca=reclamada.tarea.epoca,
                        reloj=reloj,
                    )
            except BaseException as exc:
                resultado.append(exc)
            else:
                resultado.append(None)

        hilo = threading.Thread(target=_verificar)
        hilo.start()
        try:
            _esperar_sesion_esperando_lock(pg_url, "arriendo_vencimiento")
            reloj.avanzar(31)
            bloqueo.rollback()
            bloqueo.close()
            bloqueo = None
            hilo.join(timeout=10)
        finally:
            if bloqueo is not None:
                bloqueo.rollback()
                bloqueo.close()
            if hilo.is_alive():
                hilo.join(timeout=5)
        assert not hilo.is_alive()
        assert len(resultado) == 1
        assert isinstance(resultado[0], ErrorArriendoVencido)


def _gt_con_ingreso_bajo() -> dict[str, Any]:
    gt = gt_limpio()
    doc_recibo = next(d for d in gt["documentos"] if d["tipo"] == "recibo_sueldo")
    mutar_campo(gt, str(doc_recibo["doc_id"]), "ingreso_neto", "100000.00")
    return gt


def _procesar_hasta_revision_durable(
    client: TestClient, app: Any, reloj: Any, gt: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    legajo_id = subir_legajo_durable(client, gt)
    with WorkerEnHilo(crear_worker(app, reloj)) as hilo_worker:
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert respuesta.status_code == 200, respuesta.text
        cuerpo: dict[str, Any] = respuesta.json()
        assert hilo_worker.resultados
    assert cuerpo["estado"] == "requiere_revision"
    return legajo_id, cuerpo


def _excepcion_resoluble(detalle: dict[str, Any]) -> dict[str, Any]:
    abiertas = [e for e in detalle["excepciones"] if e["estado"] == "abierta"]
    resolubles = [e for e in abiertas if admiten_waiver(e["regla_id"])]
    assert resolubles, detalle["excepciones"]
    return resolubles[0]


def _conteos_legajo(app: Any, legajo_id: str) -> dict[str, int]:
    db = app.state.servicios.db
    with db.lectura() as con:
        return {
            tabla: int(
                con.execute(
                    f"SELECT COUNT(*) FROM {tabla} WHERE legajo_id = ?", (legajo_id,)
                ).fetchone()[0]
            )
            for tabla in (
                "resoluciones_humanas",
                "reservas_presupuesto",
                "uso_proveedor",
                "eventos_auditoria",
            )
        }


def test_durable_resolver_excepcion_sin_cambio_proveedor_reverifica_sin_llamadas_pagas(
    pg_url: str, tmp_path: Path
) -> None:
    gt = _gt_con_ingreso_bajo()
    app, proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    with TestClient(app) as client:
        legajo_id, detalle = _procesar_hasta_revision_durable(client, app, reloj, gt)
        excepcion = _excepcion_resoluble(detalle)
        llamadas_antes = proveedor.total_llamadas
        conteos_antes = _conteos_legajo(app, legajo_id)
        pasos_antes = {p["paso"]: p for p in detalle["pasos"]}
        eventos_antes = len(client.get(f"/api/legajos/{legajo_id}/auditoria").json())

        respuesta = client.post(
            f"/api/legajos/{legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={"accion": "aceptar_justificada", "motivo": "Motivo sintético de prueba."},
        )
        assert respuesta.status_code == 200, respuesta.text
        despues = respuesta.json()
        assert despues["estado"] != "aprobado"
        por_id = {item["id"]: item for item in despues["excepciones"]}
        assert por_id[excepcion["id"]]["estado"] == "resuelta"
        pasos_despues = {p["paso"]: p for p in despues["pasos"]}
        assert pasos_despues["verificacion"]["intento"] == (
            pasos_antes["verificacion"]["intento"] + 1
        )
        # Re-verificación determinista inline: cero llamadas pagas y sin reservas nuevas.
        assert proveedor.total_llamadas == llamadas_antes
        conteos_despues = _conteos_legajo(app, legajo_id)
        assert conteos_despues["resoluciones_humanas"] == 1
        assert conteos_despues["reservas_presupuesto"] == conteos_antes["reservas_presupuesto"]
        assert conteos_despues["uso_proveedor"] == conteos_antes["uso_proveedor"]
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert len(eventos) > eventos_antes
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_durable_resolver_excepcion_con_proveedor_cambiado_falla_cerrado_sin_llamadas_ni_escrituras(
    pg_url: str, tmp_path: Path
) -> None:
    gt = _gt_con_ingreso_bajo()
    app, proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    with TestClient(app) as client:
        legajo_id, detalle = _procesar_hasta_revision_durable(client, app, reloj, gt)
        excepcion = _excepcion_resoluble(detalle)
        llamadas_antes = proveedor.total_llamadas
        conteos_antes = _conteos_legajo(app, legajo_id)
        eventos_antes = client.get(f"/api/legajos/{legajo_id}/auditoria").json()

        # Cambia el Proveedor configurado (modelo distinto): invalida las claves de
        # Clasificación y Extracción persistidas sin tocar el legajo.
        servicios = app.state.servicios
        fixtures_prov, _fx_ocr = fixtures_para_gt(gt)
        proveedor_nuevo = ProveedorFalsoControlado(
            fixtures=fixtures_prov,
            modelo_clasificacion="modelo-cambiado",
            modelo_extraccion="modelo-cambiado",
        )
        app.state.servicios = replace(servicios, proveedor=proveedor_nuevo)

        respuesta = client.post(
            f"/api/legajos/{legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={"accion": "aceptar_justificada", "motivo": "Motivo sintético de prueba."},
        )
        assert respuesta.status_code == 409, respuesta.text
        assert respuesta.json()["codigo"] == "reverificacion_requiere_ledger"
        # Fail-closed antes de escribir y sin llamadas pagas fuera del ledger.
        assert proveedor_nuevo.total_llamadas == 0
        assert proveedor.total_llamadas == llamadas_antes
        assert _conteos_legajo(app, legajo_id) == conteos_antes
        assert client.get(f"/api/legajos/{legajo_id}/auditoria").json() == eventos_antes
        tras = client.get(f"/api/legajos/{legajo_id}").json()
        assert tras["estado"] == "requiere_revision"
        assert tras["excepciones"] == detalle["excepciones"]
        assert tras["pasos"] == detalle["pasos"]
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


class ProcesadorPausaEnVerificacion(Procesador):
    """Pausa la primera Verificación para probar la re-verificación inline durable."""

    def __init__(
        self,
        *,
        entrada_verificacion: threading.Event,
        liberar_verificacion: threading.Event,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._entrada_verificacion = entrada_verificacion
        self._liberar_verificacion = liberar_verificacion
        self._pausado = False
        self._bloqueo = threading.Lock()

    def ejecutar_paso(
        self,
        legajo_id: str,
        paso: Any,
        *,
        al_confirmar: Any = None,
        al_iniciar: Any = None,
    ) -> None:
        pausar = False
        if paso is NombrePaso.VERIFICACION:
            with self._bloqueo:
                pausar = not self._pausado
                self._pausado = True
        if pausar:
            self._entrada_verificacion.set()
            assert self._liberar_verificacion.wait(timeout=30)
        super().ejecutar_paso(
            legajo_id,
            paso,
            al_confirmar=al_confirmar,
            al_iniciar=al_iniciar,
        )


def test_resolver_excepcion_durable_serializa_reverificacion_inline_contra_post_procesar(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gt = _gt_con_ingreso_bajo()
    app, proveedor, _ocr, reloj = crear_app_durable(pg_url, tmp_path, gt=gt)
    with TestClient(app) as client:
        legajo_id, detalle = _procesar_hasta_revision_durable(client, app, reloj, gt)
        excepcion = _excepcion_resoluble(detalle)
        llamadas_antes = proveedor.total_llamadas
        conteos_antes = _conteos_legajo(app, legajo_id)
        pasos_antes = {p["paso"]: p for p in detalle["pasos"]}
        ejecucion_antes = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        assert len(ejecucion_antes["tareas"]) == 1
        tarea_inicial = ejecucion_antes["tareas"][0]
        assert tarea_inicial["tipo"] == "procesar_legajo"
        assert tarea_inicial["estado"] == "completada"
        eventos_antes = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        verificaciones_antes = sum(
            1
            for evento in eventos_antes
            if evento["tipo_evento"] == "paso_completado"
            and evento["payload"].get("paso") == "verificacion"
        )
        db = app.state.servicios.db
        with db.lectura() as con:
            hallazgos_antes = int(
                con.execute(
                    "SELECT COUNT(*) FROM hallazgos WHERE legajo_id = ?", (legajo_id,)
                ).fetchone()[0]
            )
            excepciones_antes = int(
                con.execute(
                    "SELECT COUNT(*) FROM excepciones WHERE legajo_id = ?", (legajo_id,)
                ).fetchone()[0]
            )

        entrada_verificacion = threading.Event()
        liberar_verificacion = threading.Event()
        from docagent.api import dependencias

        def crear_procesador_pausado(servicios: Any) -> Procesador:
            return ProcesadorPausaEnVerificacion(
                entrada_verificacion=entrada_verificacion,
                liberar_verificacion=liberar_verificacion,
                db=servicios.db,
                auditoria=servicios.auditoria,
                proveedor=servicios.proveedor,
                reloj=servicios.reloj,
                data_dir=servicios.settings.data_dir,
                operador=servicios.settings.operador,
                ocr=servicios.ocr,
                config_reglas=servicios.config_reglas,
                presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
            )

        monkeypatch.setattr(dependencias, "crear_procesador", crear_procesador_pausado)
        respuestas_resolucion: list[Any] = []
        hilo_resolucion = _post_json_en_hilo(
            client,
            f"/api/legajos/{legajo_id}/excepciones/{excepcion['id']}/resolver",
            {"accion": "aceptar_justificada", "motivo": "Motivo sintético de prueba."},
            respuestas_resolucion,
        )
        respuestas_procesar: list[Any] = []
        hilo_procesar: threading.Thread | None = None
        try:
            assert entrada_verificacion.wait(timeout=20)
            hilo_procesar = _post_en_hilo(
                client, f"/api/legajos/{legajo_id}/procesar", respuestas_procesar
            )
            # Mientras la re-verificación inline está pausada con el lock del
            # Legajo, POST /procesar espera ese lock y todavía no crea tarea.
            _esperar_sesion_esperando_lock(pg_url, "FROM legajos")
            with db.lectura() as con:
                filas_tareas = con.execute(
                    "SELECT id, estado FROM tareas_durables WHERE legajo_id = ? ORDER BY id",
                    (legajo_id,),
                ).fetchall()
            assert [(int(fila["id"]), str(fila["estado"])) for fila in filas_tareas] == [
                (int(tarea_inicial["id"]), "completada")
            ]
        finally:
            liberar_verificacion.set()
            hilo_resolucion.join(timeout=30)
            if hilo_procesar is not None:
                hilo_procesar.join(timeout=30)
        assert not hilo_resolucion.is_alive()
        assert hilo_procesar is not None and not hilo_procesar.is_alive()
        assert len(respuestas_resolucion) == 1
        assert respuestas_resolucion[0].status_code == 200, respuestas_resolucion[0].text
        assert len(respuestas_procesar) == 1
        assert respuestas_procesar[0].status_code == 409, respuestas_procesar[0].text
        assert respuestas_procesar[0].json()["codigo"] == "transicion_invalida"
        despues = respuestas_resolucion[0].json()
        abiertas = [e for e in despues["excepciones"] if e["estado"] == "abierta"]
        estado_esperado = "requiere_revision" if abiertas else "listo_para_aprobacion"
        assert despues["estado"] == estado_esperado
        assert despues["estado"] != "aprobado"
        assert despues["snapshot"] is None

        pasos_despues = {p["paso"]: p for p in despues["pasos"]}
        assert len(pasos_despues) == 4
        intento_verificacion = int(pasos_despues["verificacion"]["intento"])
        assert pasos_despues["verificacion"]["estado"] == "completado"
        assert intento_verificacion == int(pasos_antes["verificacion"]["intento"]) + 1
        for paso in ("recepcion", "clasificacion", "extraccion"):
            assert pasos_despues[paso]["intento"] == pasos_antes[paso]["intento"]
            assert pasos_despues[paso]["estado"] == "completado"

        ejecucion_despues = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        assert len(ejecucion_despues["tareas"]) == 1
        tarea_despues = ejecucion_despues["tareas"][0]
        assert tarea_despues["id"] == tarea_inicial["id"]
        assert tarea_despues["tipo"] == "procesar_legajo"
        assert tarea_despues["estado"] == "completada"
        assert tarea_despues["intentos"] == tarea_inicial["intentos"]

        with db.lectura() as con:
            hallazgos_nuevos = int(
                con.execute(
                    "SELECT COUNT(*) FROM hallazgos WHERE legajo_id = ? AND intento = ?",
                    (legajo_id, intento_verificacion),
                ).fetchone()[0]
            )
            hallazgos_despues = int(
                con.execute(
                    "SELECT COUNT(*) FROM hallazgos WHERE legajo_id = ?", (legajo_id,)
                ).fetchone()[0]
            )
            hallazgos_posteriores = int(
                con.execute(
                    "SELECT COUNT(*) FROM hallazgos WHERE legajo_id = ? AND intento > ?",
                    (legajo_id, intento_verificacion),
                ).fetchone()[0]
            )
            excepciones_nuevas = int(
                con.execute(
                    "SELECT COUNT(*) FROM excepciones WHERE legajo_id = ? AND intento = ?",
                    (legajo_id, intento_verificacion),
                ).fetchone()[0]
            )
            excepciones_despues = int(
                con.execute(
                    "SELECT COUNT(*) FROM excepciones WHERE legajo_id = ?", (legajo_id,)
                ).fetchone()[0]
            )
            excepciones_posteriores = int(
                con.execute(
                    "SELECT COUNT(*) FROM excepciones WHERE legajo_id = ? AND intento > ?",
                    (legajo_id, intento_verificacion),
                ).fetchone()[0]
            )
            resoluciones = int(
                con.execute(
                    "SELECT COUNT(*) FROM resoluciones_humanas WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()[0]
            )
        assert hallazgos_nuevos > 0
        assert hallazgos_despues - hallazgos_antes == hallazgos_nuevos
        assert hallazgos_posteriores == 0
        assert excepciones_despues - excepciones_antes == excepciones_nuevas
        assert excepciones_posteriores == 0
        assert excepciones_nuevas == sum(
            1 for e in despues["excepciones"] if int(e["intento"]) == intento_verificacion
        )
        assert resoluciones == 1

        eventos_despues = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        verificaciones_despues = sum(
            1
            for evento in eventos_despues
            if evento["tipo_evento"] == "paso_completado"
            and evento["payload"].get("paso") == "verificacion"
        )
        assert verificaciones_despues == verificaciones_antes + 1
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        assert proveedor.total_llamadas == llamadas_antes
        conteos_despues = _conteos_legajo(app, legajo_id)
        assert conteos_despues["reservas_presupuesto"] == conteos_antes["reservas_presupuesto"]
        assert conteos_despues["uso_proveedor"] == conteos_antes["uso_proveedor"]


def test_fallo_sin_reintento_automatico_y_reintento_explicito_con_tarea_nueva(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    sha_extraccion = next(
        str(documento["sha256"])
        for documento in gt["documentos"]
        if fx_prov[str(documento["sha256"])].get("extraccion") is not None
    )
    proveedor = ProveedorFalsoControlado(
        fixtures=fx_prov,
        errores={
            ("extraer", sha_extraccion): [
                ErrorFalloSimulado(
                    "Fallo simulado del Proveedor para pruebas.", transitorio=False
                )
            ]
        },
    )
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, proveedor=proveedor
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj)) as hilo_worker:
            fallida = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert fallida.status_code == 200, fallida.text
            cuerpo_fallido = fallida.json()
            assert cuerpo_fallido["estado"] == "error_procesamiento"
            pasos = {paso["paso"]: paso for paso in cuerpo_fallido["pasos"]}
            assert pasos["clasificacion"]["estado"] == "completado"
            assert pasos["clasificacion"]["intento"] == 1
            assert pasos["extraccion"]["estado"] == "fallido"
            assert pasos["extraccion"]["error"]["codigo"] == "fallo_simulado"
            assert pasos["verificacion"]["estado"] == "pendiente"

            ejec1 = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
            assert len(ejec1["tareas"]) == 1
            tarea1 = ejec1["tareas"][0]
            assert tarea1["estado"] == "fallida"
            assert tarea1["causa"] == "fallo_simulado"
            assert tarea1["arriendo_vencimiento"] is None
            assert len(tarea1["intentos"]) == 1
            assert tarea1["intentos"][0]["estado"] == "fallido"
            assert tarea1["intentos"][0]["resultado"] == "error_permanente"
            assert tarea1["intentos"][0]["error_codigo"] == "fallo_simulado"

            reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert reintento.status_code == 200, reintento.text
            cuerpo = reintento.json()
            assert cuerpo["estado"] == "listo_para_aprobacion"
            pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
            assert pasos["clasificacion"]["estado"] == "completado"
            assert pasos["clasificacion"]["intento"] == 1
            assert pasos["extraccion"]["estado"] == "completado"
            assert pasos["extraccion"]["intento"] == 2
            assert pasos["verificacion"]["estado"] == "completado"

            ejec2 = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
            assert [t["estado"] for t in ejec2["tareas"]] == [
                "fallida",
                "completada",
            ]
            assert ejec2["tareas"][0]["id"] != ejec2["tareas"][1]["id"]
            assert len(ejec2["tareas"][1]["intentos"]) == 1
            assert ejec2["tareas"][1]["intentos"][0]["estado"] == "completado"
            integridad = client.get(
                f"/api/legajos/{legajo_id}/auditoria/integridad"
            ).json()
            assert integridad["valido"] is True

            # Rechazado: 409 de P3 y no se crea tarea.
            rechazo = client.post(
                f"/api/legajos/{legajo_id}/rechazar",
                json={"motivo": "Motivo sintético de rechazo de prueba."},
            )
            assert rechazo.status_code == 200, rechazo.text
            assert rechazo.json()["estado"] == "rechazado"
            rechazado = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert rechazado.status_code == 409
            assert rechazado.json()["codigo"] == "transicion_invalida"
            ejec3 = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
            assert len(ejec3["tareas"]) == 2
        assert hilo_worker.resultados

    # Clasificación completada no se repite en el reintento; Extracción re-ejecuta.
    for documento in gt["documentos"]:
        sha = str(documento["sha256"])
        if fx_prov[sha].get("extraccion") is not None:
            assert proveedor.llamadas_por_operacion.get(("clasificar", sha)) == 1
    assert (
        proveedor.llamadas_por_operacion[("extraer", sha_extraccion)] == 2
    )
    assert sum(
        proveedor.llamadas_por_operacion.get(("extraer", str(d["sha256"])), 0)
        for d in gt["documentos"]
    ) == len(gt["documentos"]) + 1
