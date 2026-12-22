"""Presupuesto durable por Legajo: reservas, liquidación y denegación (ticket 19).

Tests contra PostgreSQL real con reloj inyectado y sin sleeps para simular
plazos. Cada transición verifica el invariante
``liquidado + abierto + no_liquidado <= límite`` contra SQL y contra
``GET /api/legajos/{id}/ejecucion``.
"""

from __future__ import annotations

import io
import json
import threading
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from ayudas_durable import (
    ProveedorFalsoControlado,
    RelojControlable,
    crear_app_durable,
    crear_settings_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_recepcion import MOMENTO_FIJO, PNG_1X1
from ayudas_verificacion import fixtures_para_gt, gt_limpio
from docagent.api import create_app
from docagent.contrato import ConvertidorPdfFalso
from docagent.dominio import NombrePaso
from docagent.durable import EstadoTarea
from docagent.durable.orquestador import encolar_procesamiento
from docagent.durable.presupuesto import (
    insertar_uso_proveedor,
    liberar_reserva,
    liquidar_reserva,
    marcar_no_liquidada,
    reservar_presupuesto,
)
from docagent.durable.repositorio import reclamar_tarea
from docagent.ocr import OcrFalso
from docagent.proveedores import (
    ErrorProveedor,
    ProveedorOpenCodeGo,
    UsoProveedor,
)
from docagent.reloj import formatear_utc
from servidor_http_falso import RespuestaGuionada, ServidorFalso, cuerpo_chat

pytestmark = pytest.mark.postgres


def _uniform_mitad(a: float, b: float) -> float:
    return (a + b) / 2.0


def _dec(valor: Any) -> Decimal | None:
    return None if valor is None else Decimal(str(valor))


def _tareas(client: TestClient, legajo_id: str) -> list[dict[str, Any]]:
    respuesta = client.get(f"/api/legajos/{legajo_id}/ejecucion")
    assert respuesta.status_code == 200, respuesta.text
    datos: list[dict[str, Any]] = respuesta.json()["tareas"]
    return datos


def _pasos(client: TestClient, legajo_id: str) -> dict[str, dict[str, Any]]:
    detalle = client.get(f"/api/legajos/{legajo_id}")
    assert detalle.status_code == 200, detalle.text
    return {paso["paso"]: paso for paso in detalle.json()["pasos"]}


def _eventos(client: TestClient, legajo_id: str) -> list[dict[str, Any]]:
    respuesta = client.get(f"/api/legajos/{legajo_id}/auditoria")
    assert respuesta.status_code == 200, respuesta.text
    eventos: list[dict[str, Any]] = respuesta.json()
    return eventos


def _iniciar_procesar(
    client: TestClient, legajo_id: str, *, tareas_esperadas: int = 1
) -> tuple[threading.Thread, list[Any]]:
    salida: list[Any] = []

    def _post() -> None:
        salida.append(client.post(f"/api/legajos/{legajo_id}/procesar"))

    hilo = threading.Thread(target=_post)
    hilo.start()
    esperar_hasta(lambda: len(_tareas(client, legajo_id)) >= tareas_esperadas)
    return hilo, salida


def _ledger_sql(app: Any, legajo_id: str) -> dict[str, Any]:
    db = app.state.servicios.db
    with db.lectura() as con:
        filas = con.execute(
            "SELECT estado, estimado_usd, costo_real_usd, liberado_usd, anomalia_contrato "
            "FROM reservas_presupuesto WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
        filas_historicas = con.execute(
            "SELECT costo_estimado_usd FROM uso_proveedor "
            "WHERE legajo_id = ? AND reserva_id IS NULL",
            (legajo_id,),
        ).fetchall()
    liquidado_reservas = Decimal("0")
    abierto = Decimal("0")
    no_liquidado = Decimal("0")
    liberado = Decimal("0")
    anomalias = 0
    estados: list[str] = []
    for fila in filas:
        estado = str(fila["estado"])
        estados.append(estado)
        estimado = Decimal(str(fila["estimado_usd"]))
        costo = (
            Decimal("0")
            if fila["costo_real_usd"] is None
            else Decimal(str(fila["costo_real_usd"]))
        )
        liberado += Decimal(str(fila["liberado_usd"]))
        if bool(fila["anomalia_contrato"]):
            anomalias += 1
        if estado == "liquidada":
            liquidado_reservas += costo
        elif estado == "abierta":
            abierto += estimado
        elif estado == "no_liquidada":
            no_liquidado += estimado
    historico = sum(
        (Decimal(str(fila["costo_estimado_usd"])) for fila in filas_historicas),
        Decimal("0"),
    )
    liquidado = liquidado_reservas + historico
    return {
        "liquidado": liquidado,
        "liquidado_reservas": liquidado_reservas,
        "historico": historico,
        "abierto": abierto,
        "no_liquidado": no_liquidado,
        "liberado": liberado,
        "anomalias": anomalias,
        "estados": estados,
        "cantidad": len(filas),
    }


def _assert_invariante(
    app: Any, client: TestClient, legajo_id: str, limite: Decimal
) -> dict[str, Any]:
    sql = _ledger_sql(app, legajo_id)
    comprometido = sql["liquidado"] + sql["abierto"] + sql["no_liquidado"]
    assert comprometido <= limite, (comprometido, limite, sql)
    respuesta = client.get(f"/api/legajos/{legajo_id}/ejecucion")
    assert respuesta.status_code == 200, respuesta.text
    presupuesto: dict[str, Any] = respuesta.json()["presupuesto"]
    assert presupuesto is not None
    assert _dec(presupuesto["liquidado_usd"]) == sql["liquidado"]
    assert _dec(presupuesto["historico_usd"]) == sql["historico"]
    assert _dec(presupuesto["reservado_abierto_usd"]) == sql["abierto"]
    assert _dec(presupuesto["no_liquidado_usd"]) == sql["no_liquidado"]
    assert _dec(presupuesto["liberado_usd"]) == sql["liberado"]
    assert _dec(presupuesto["costo_real_total_usd"]) == sql["liquidado"]
    assert _dec(presupuesto["comprometido_usd"]) == comprometido
    assert presupuesto["anomalias_contrato"] == sql["anomalias"]
    assert len(presupuesto["reservas"]) == sql["cantidad"]
    assert _dec(presupuesto["limite_usd"]) == limite
    assert _dec(presupuesto["disponible_usd"]) == max(Decimal("0"), limite - comprometido)
    return presupuesto


def _crear_app_sintetica(
    pg_url: str,
    tmp_path: Path,
    gt: dict[str, Any],
    *,
    costo: Decimal,
    estimacion: Decimal,
    limite: str,
    errores: dict[Any, Any] | None = None,
    al_clasificar: Any = None,
    reloj: RelojControlable | None = None,
) -> tuple[Any, ProveedorFalsoControlado, RelojControlable]:
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    proveedor = ProveedorFalsoControlado(
        fixtures=fx_prov,
        errores=errores,
        costo_estimado_usd=costo,
        estimacion_maxima_usd=estimacion,
        al_clasificar=al_clasificar,
    )
    app, proveedor_ef, _ocr, reloj_ef = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        proveedor=proveedor,
        reloj=reloj,
        presupuesto_usd_legajo=limite,
        espera_segundos=30,
    )
    return app, proveedor_ef, reloj_ef


def test_entra_exacto_en_el_limite_y_liquida_todas_las_llamadas(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.08")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.08",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        worker = crear_worker(app, reloj)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.COMPLETADA
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "listo_para_aprobacion"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.08")
        assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
        assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0")
        assert len(presupuesto["reservas"]) == 8
        assert all(r["estado"] == "liquidada" for r in presupuesto["reservas"])
        assert all(_dec(r["costo_real_usd"]) == Decimal("0.01") for r in presupuesto["reservas"])
        assert all(_dec(r["liberado_usd"]) == Decimal("0") for r in presupuesto["reservas"])
        assert {r["paso"] for r in presupuesto["reservas"]} == {
            "clasificacion",
            "extraccion",
        }
        assert all(r["documento_id"] is not None for r in presupuesto["reservas"])
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "completada"
        assert _dec(tarea["limite_presupuesto_usd"]) == limite
        assert proveedor.total_llamadas == 8


def test_no_entra_en_el_limite_deniega_sin_llamar_ni_crear_reserva(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    sha_denegado = str(gt["documentos"][-1]["sha256"])
    limite = Decimal("0.075")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.075",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        worker = crear_worker(app, reloj)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert worker.trabajar_una_vez() is None
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        cuerpo = respuestas[0].json()
        assert cuerpo["estado"] == "error_procesamiento"
        assert cuerpo["campos"] == []

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "presupuesto_agotado"
        assert tarea["causa"] == "presupuesto_excedido"
        assert _dec(tarea["limite_presupuesto_usd"]) == limite
        assert len(tarea["intentos"]) == 1
        intento = tarea["intentos"][0]
        assert intento["estado"] == "fallido"
        assert intento["resultado"] == "presupuesto_denegado"
        assert intento["error_codigo"] == "presupuesto_excedido"
        assert intento["paso"] == "extraccion"
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "completado"
        assert pasos["extraccion"]["estado"] == "fallido"
        assert pasos["extraccion"]["error"]["codigo"] == "presupuesto_excedido"
        assert pasos["verificacion"]["estado"] == "pendiente"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.07")
        assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
        assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0")
        assert len(presupuesto["reservas"]) == 7
        assert all(r["estado"] == "liquidada" for r in presupuesto["reservas"])
        assert all(r["llamada_clave"] for r in presupuesto["reservas"])

        # La llamada denegada no invocó al Proveedor ni creó reserva/datos parciales.
        assert proveedor.total_llamadas == 7
        assert proveedor.llamadas_por_operacion.get(("extraer", sha_denegado), 0) == 0
        eventos = _eventos(client, legajo_id)
        tipos = [e["tipo_evento"] for e in eventos]
        assert "reintento_programado" not in tipos
        assert tipos.count("paso_fallido") == 1
        denegaciones = [e for e in eventos if e["tipo_evento"] == "presupuesto_denegado"]
        assert len(denegaciones) == 1
        payload = denegaciones[0]["payload"]
        assert _dec(payload["limite_usd"]) == limite
        assert _dec(payload["comprometido_usd"]) == Decimal("0.07")
        assert _dec(payload["estimado_usd"]) == Decimal("0.01")
        assert payload["paso"] == "extraccion"
        assert payload["trace_id"] == intento["trace_id"]
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        # El fixture del documento denegado no se consumió.
        assert str(fx_prov[sha_denegado]["clasificacion"]["tipo"]) == "recibo_sueldo"


def test_liquidacion_al_costo_real_libera_diferencia_y_habilita_mas_llamadas(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.06")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.005"),
        estimacion=Decimal("0.02"),
        limite="0.06",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        worker = crear_worker(app, reloj)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.COMPLETADA
        assert respuestas and respuestas[0].status_code == 200

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        # 8 llamadas x 0.005 real = 0.04; sin liberar la diferencia no habrían entrado 8 x 0.02.
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.04")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0.12")
        assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
        assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto["disponible_usd"]) == Decimal("0.02")
        assert len(presupuesto["reservas"]) == 8
        assert all(_dec(r["estimado_usd"]) == Decimal("0.02") for r in presupuesto["reservas"])
        assert all(_dec(r["costo_real_usd"]) == Decimal("0.005") for r in presupuesto["reservas"])
        assert all(_dec(r["liberado_usd"]) == Decimal("0.015") for r in presupuesto["reservas"])
        assert proveedor.total_llamadas == 8


def test_error_429_sin_cobro_libera_la_reserva_y_el_reintento_completa(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha_primero = str(gt["documentos"][0]["sha256"])
    limite = Decimal("0.08")
    error_429 = ErrorProveedor(
        "El Proveedor limitó la tasa de solicitudes.",
        codigo="proveedor_rate_limit",
        transitorio=True,
        cobro_confirmado=False,
        retry_after_segundos=5.0,
    )
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.08",
        errores={("clasificar", sha_primero): [error_429]},
    )
    kwargs = {
        "max_intentos_paso": 3,
        "backoff_base_segundos": 4,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, **kwargs)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        primero = worker.trabajar_una_vez()
        assert primero is not None
        assert primero.estado is EstadoTarea.EN_COLA
        assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=5)

        presupuesto_1 = _assert_invariante(app, client, legajo_id, limite)
        assert presupuesto_1["reservas"][0]["estado"] == "liberada"
        assert _dec(presupuesto_1["reservas"][0]["estimado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto_1["reservas"][0]["liberado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0.01")

        reloj.avanzar(5)
        segundo = worker.trabajar_una_vez()
        assert segundo is not None
        assert segundo.estado is EstadoTarea.COMPLETADA
        hilo.join(timeout=30)
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "listo_para_aprobacion"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.08")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0.01")
        assert presupuesto["reservas"][0]["estado"] == "liberada"
        assert len(presupuesto["reservas"]) == 9
        assert all(
            r["estado"] == "liquidada" for r in presupuesto["reservas"][1:]
        )
        assert proveedor.llamadas_por_operacion[("clasificar", sha_primero)] == 2
        assert proveedor.total_llamadas == 9


@pytest.mark.parametrize(
    "codigo",
    ["proveedor_timeout", "proveedor_conexion", "proveedor_error_servidor"],
)
def test_fallo_con_cobro_incierto_queda_no_liquidado_y_el_reintento_deniega(
    pg_url: str, tmp_path: Path, codigo: str
) -> None:
    gt = gt_limpio()
    sha_primero = str(gt["documentos"][0]["sha256"])
    limite = Decimal("0.01")
    error = ErrorProveedor(
        "Fallo con cobro incierto sintético.",
        codigo=codigo,
        transitorio=True,
        cobro_confirmado=False,
    )
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.01",
        errores={("clasificar", sha_primero): [error]},
    )
    worker = crear_worker(
        app,
        reloj,
        max_intentos_paso=2,
        backoff_base_segundos=4,
        backoff_tope_segundos=60,
        azar=_uniform_mitad,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        primero = worker.trabajar_una_vez()
        assert primero is not None
        assert primero.estado is EstadoTarea.EN_COLA
        assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)

        presupuesto_1 = _assert_invariante(app, client, legajo_id, limite)
        assert presupuesto_1["reservas"][0]["estado"] == "no_liquidada"
        assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0")
        assert _dec(presupuesto_1["reservado_abierto_usd"]) == Decimal("0")

        reloj.avanzar(2)
        segundo = worker.trabajar_una_vez()
        assert segundo is not None
        assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert worker.trabajar_una_vez() is None
        hilo.join(timeout=30)
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "presupuesto_agotado"
        assert tarea["causa"] == "presupuesto_excedido"
        assert [
            (i["numero"], i["estado"], i["resultado"], i["error_codigo"])
            for i in tarea["intentos"]
        ] == [
            (1, "fallido", "error_transitorio", codigo),
            (2, "fallido", "presupuesto_denegado", "presupuesto_excedido"),
        ]
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["error"]["codigo"] == "presupuesto_excedido"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert len(presupuesto["reservas"]) == 1
        assert presupuesto["reservas"][0]["estado"] == "no_liquidada"
        assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0")
        assert proveedor.llamadas_por_operacion[("clasificar", sha_primero)] == 1
        eventos = _eventos(client, legajo_id)
        tipos = [e["tipo_evento"] for e in eventos]
        assert tipos.count("reintento_programado") == 1
        assert tipos.count("presupuesto_denegado") == 1
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_caida_entre_reserva_y_confirmacion_pasa_a_no_liquidada_al_reclamar(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha_primero = str(gt["documentos"][0]["sha256"])
    limite = Decimal("0.01")
    entrada = threading.Event()
    liberar = threading.Event()
    estado = {"pausado": False}
    bloqueo = threading.Lock()

    def al_clasificar(_operacion: str, sha: str) -> None:
        if sha != sha_primero:
            return
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada.set()
            assert liberar.wait(timeout=30)

    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.01",
        al_clasificar=al_clasificar,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo_post, respuestas = _iniciar_procesar(client, legajo_id)
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        resultados1: list[Any] = []
        hilo_w1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        hilo_w1.start()
        assert entrada.wait(timeout=30)

        # El worker 1 reservó y quedó dentro de la llamada paga (reserva abierta).
        presupuesto_abierto = _assert_invariante(app, client, legajo_id, limite)
        assert presupuesto_abierto["reservas"][0]["estado"] == "abierta"
        assert _dec(presupuesto_abierto["reservado_abierto_usd"]) == Decimal("0.01")
        assert presupuesto_abierto["reservas"][0]["llamada_clave"].startswith(
            "clasificacion:documento:"
        )

        # Vence el arriendo: worker 2 reclama, abandona el intento y pasa la
        # reserva abierta a no_liquidada; al no caber otra reserva, deniega.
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
        assert resultado2.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        hilo_post.join(timeout=30)
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        presupuesto_2 = _assert_invariante(app, client, legajo_id, limite)
        assert len(presupuesto_2["reservas"]) == 1
        assert presupuesto_2["reservas"][0]["estado"] == "no_liquidada"
        assert _dec(presupuesto_2["no_liquidado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0")
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "presupuesto_agotado"
        assert [
            (i["numero"], i["estado"], i["resultado"]) for i in tarea["intentos"]
        ] == [
            (1, "abandonado", "abandonado"),
            (2, "fallido", "presupuesto_denegado"),
        ]
        assert tarea["intentos"][1]["error_codigo"] == "presupuesto_excedido"
        assert proveedor.llamadas_por_operacion[("clasificar", sha_primero)] == 1

        # Al liberar al worker vencido, su transacción con fencing se rechaza
        # y no deja escrituras ni liquida dos veces.
        liberar.set()
        hilo_w1.join(timeout=30)
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        presupuesto_final = _assert_invariante(app, client, legajo_id, limite)
        assert presupuesto_final["reservas"] == presupuesto_2["reservas"]
        assert proveedor.llamadas_por_operacion[("clasificar", sha_primero)] == 1
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_reintento_explicito_conserva_el_ledger_y_deniega_sin_ampliar_limite(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, fx_ocr = fixtures_para_gt(gt)
    sha_primero = str(gt["documentos"][0]["sha256"])
    error_timeout = ErrorProveedor(
        "timeout sintético",
        codigo="proveedor_timeout",
        transitorio=True,
        cobro_confirmado=False,
    )
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.01",
        errores={("clasificar", sha_primero): [error_timeout]},
    )
    kwargs = {
        "max_intentos_paso": 2,
        "backoff_base_segundos": 4,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, **kwargs)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo1, respuestas1 = _iniciar_procesar(client, legajo_id)
        primero = worker.trabajar_una_vez()
        assert primero is not None and primero.estado is EstadoTarea.EN_COLA
        reloj.avanzar(2)
        segundo = worker.trabajar_una_vez()
        assert segundo is not None
        assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        hilo1.join(timeout=30)
        assert respuestas1 and respuestas1[0].status_code == 200
        assert respuestas1[0].json()["estado"] == "error_procesamiento"
        assert (
            _dec(_assert_invariante(app, client, legajo_id, Decimal("0.01"))["no_liquidado_usd"])
            == Decimal("0.01")
        )

        # Reintento explícito sin ampliar el límite: tarea nueva, misma cota,
        # ledger previo conservado y nueva denegación sin llamada.
        hilo2, respuestas2 = _iniciar_procesar(client, legajo_id, tareas_esperadas=2)
        tercero = worker.trabajar_una_vez()
        assert tercero is not None
        assert tercero.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        hilo2.join(timeout=30)
        assert respuestas2 and respuestas2[0].status_code == 200
        assert respuestas2[0].json()["estado"] == "error_procesamiento"
        tareas = _tareas(client, legajo_id)
        assert [t["estado"] for t in tareas] == [
            "presupuesto_agotado",
            "presupuesto_agotado",
        ]
        assert _dec(tareas[1]["limite_presupuesto_usd"]) == Decimal("0.01")
        assert tareas[1]["intentos"][0]["resultado"] == "presupuesto_denegado"
        presupuesto_2 = _assert_invariante(app, client, legajo_id, Decimal("0.01"))
        assert presupuesto_2["reservas"][0]["estado"] == "no_liquidada"
        assert len(presupuesto_2["reservas"]) == 1
        assert proveedor.llamadas_por_operacion[("clasificar", sha_primero)] == 1

    # Límite ampliado en una instancia nueva sobre el mismo ledger: la tarea
    # nueva registra 0.09 y completa usando lo ya gastado/no liquidado.
    proveedor_ampliado = ProveedorFalsoControlado(
        fixtures=fx_prov,
        costo_estimado_usd=Decimal("0.01"),
        estimacion_maxima_usd=Decimal("0.01"),
    )
    settings_ampliado = crear_settings_durable(
        pg_url, tmp_path, presupuesto_usd_legajo="0.09", espera_segundos=30
    )
    app_ampliado = create_app(
        settings_ampliado,
        reloj=reloj,
        proveedor=proveedor_ampliado,
        ocr=OcrFalso(fixtures=fx_ocr),
        convertidor_pdf=ConvertidorPdfFalso(),
    )
    with TestClient(app_ampliado) as client3:
        hilo3, respuestas3 = _iniciar_procesar(client3, legajo_id, tareas_esperadas=3)
        worker3 = crear_worker(app_ampliado, reloj)
        cuarto = worker3.trabajar_una_vez()
        assert cuarto is not None
        assert cuarto.estado is EstadoTarea.COMPLETADA
        hilo3.join(timeout=30)
        assert respuestas3 and respuestas3[0].status_code == 200, respuestas3[0].text
        assert respuestas3[0].json()["estado"] == "listo_para_aprobacion"
        tareas = _tareas(client3, legajo_id)
        assert [t["estado"] for t in tareas] == [
            "presupuesto_agotado",
            "presupuesto_agotado",
            "completada",
        ]
        assert _dec(tareas[2]["limite_presupuesto_usd"]) == Decimal("0.09")
        presupuesto = _assert_invariante(
            app_ampliado, client3, legajo_id, Decimal("0.09")
        )
        assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.08")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0")
        assert len(presupuesto["reservas"]) == 9
        assert proveedor_ampliado.total_llamadas == 8
        assert client3.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_una_reserva_no_se_liquida_dos_veces(pg_url: str, tmp_path: Path) -> None:
    gt = gt_limpio()
    limite = Decimal("0.25")
    app, _proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0"),
        estimacion=Decimal("0"),
        limite="0.25",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        db = servicios.db
        tarea, creada = encolar_procesamiento(servicios, legajo_id)
        assert creada is True
        reclamada = reclamar_tarea(
            db, dueno="worker-idem", ahora=reloj(), arriendo_segundos=30
        )
        assert reclamada is not None
        with db.lectura() as con:
            fila_doc = con.execute(
                "SELECT id FROM documentos WHERE legajo_id = ? ORDER BY id ASC LIMIT 1",
                (legajo_id,),
            ).fetchone()
            assert fila_doc is not None
            documento_id = int(fila_doc["id"])
        reserva = reservar_presupuesto(
            db,
            legajo_id=legajo_id,
            tarea_id=reclamada.tarea.id,
            intento_id=reclamada.intento_id,
            llamada_clave="clasificacion:documento:1",
            estimado_usd=Decimal("0.01"),
            paso=NombrePaso.CLASIFICACION,
            documento_id=documento_id,
            operacion="clasificar",
            proveedor="falso",
            modelo="falso",
            version_prompt="clasificacion@1",
            version_precio=None,
            momento=reloj(),
        )
        uso = UsoProveedor(
            proveedor="falso",
            modelo="falso",
            version_prompt="clasificacion@1",
            tokens_entrada=0,
            tokens_salida=0,
            costo_estimado_usd=Decimal("0.006"),
            latencia_ms=0,
        )
        with db.transaccion() as con:
            liquidada1, anomalia1 = liquidar_reserva(
                con,
                reserva_id=reserva.id,
                costo_real_usd=Decimal("0.006"),
                momento=reloj(),
            )
            assert (liquidada1, anomalia1) == (True, False)
            insertar_uso_proveedor(
                con,
                legajo_id=legajo_id,
                paso=NombrePaso.CLASIFICACION,
                documento_id=documento_id,
                uso=uso,
                momento_txt=formatear_utc(reloj()),
                reserva_id=reserva.id,
            )
        with db.transaccion() as con:
            liquidada2, anomalia2 = liquidar_reserva(
                con,
                reserva_id=reserva.id,
                costo_real_usd=Decimal("0.009"),
                momento=reloj(),
            )
            assert (liquidada2, anomalia2) == (False, False)
            if liquidada2:  # pragma: no cover - nunca debe entrar
                insertar_uso_proveedor(
                    con,
                    legajo_id=legajo_id,
                    paso=NombrePaso.CLASIFICACION,
                    documento_id=documento_id,
                    uso=uso,
                    momento_txt=formatear_utc(reloj()),
                    reserva_id=reserva.id,
                )
        with pytest.raises(psycopg.IntegrityError), db.transaccion() as con:
            insertar_uso_proveedor(
                con,
                legajo_id=legajo_id,
                paso=NombrePaso.CLASIFICACION,
                documento_id=documento_id,
                uso=uso,
                momento_txt=formatear_utc(reloj()),
                reserva_id=reserva.id,
            )
        with db.lectura() as con:
            fila = con.execute(
                "SELECT estado, costo_real_usd, liberado_usd, anomalia_contrato "
                "FROM reservas_presupuesto WHERE id = ?",
                (reserva.id,),
            ).fetchone()
            assert fila is not None
            assert str(fila["estado"]) == "liquidada"
            assert _dec(fila["costo_real_usd"]) == Decimal("0.006")
            assert _dec(fila["liberado_usd"]) == Decimal("0.004")
            assert bool(fila["anomalia_contrato"]) is False
            usos = con.execute(
                "SELECT COUNT(*) AS n FROM uso_proveedor WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchone()
            assert usos is not None and int(usos["n"]) == 1

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.006")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0.004")
        assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
        assert presupuesto["reservas"][0]["estado"] == "liquidada"
        assert _dec(presupuesto["reservas"][0]["costo_real_usd"]) == Decimal("0.006")
        assert tarea.limite_presupuesto_usd == limite


def test_anomalia_de_contrato_real_mayor_que_estimacion_se_registra_y_corta(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.02")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.02"),
        estimacion=Decimal("0.01"),
        limite="0.02",
    )
    worker = crear_worker(app, reloj)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        assert worker.trabajar_una_vez() is None
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "anomalia_contrato_presupuesto"
        assert len(tarea["intentos"]) == 1
        intento = tarea["intentos"][0]
        assert intento["resultado"] == "error_permanente"
        assert intento["error_codigo"] == "anomalia_contrato_presupuesto"
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["error"]["codigo"] == "anomalia_contrato_presupuesto"
        assert proveedor.total_llamadas == 1

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.02")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0")
        assert presupuesto["anomalias_contrato"] == 1
        assert len(presupuesto["reservas"]) == 1
        reserva = presupuesto["reservas"][0]
        assert reserva["estado"] == "liquidada"
        assert reserva["anomalia_contrato"] is True
        assert _dec(reserva["estimado_usd"]) == Decimal("0.01")
        assert _dec(reserva["costo_real_usd"]) == Decimal("0.02")
        assert _dec(reserva["liberado_usd"]) == Decimal("0")
        assert _dec(presupuesto["disponible_usd"]) == Decimal("0")

        eventos = _eventos(client, legajo_id)
        anomalias = [e for e in eventos if e["tipo_evento"] == "anomalia_contrato_presupuesto"]
        assert len(anomalias) == 1
        payload = anomalias[0]["payload"]
        assert _dec(payload["estimado_usd"]) == Decimal("0.01")
        assert _dec(payload["costo_real_usd"]) == Decimal("0.02")
        assert _dec(payload["diferencia_usd"]) == Decimal("0.01")
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        # El UsoProveedor de la anomalía quedó registrado con el costo real.
        detalle = client.get(f"/api/legajos/{legajo_id}").json()
        assert detalle["uso_proveedor"]["llamadas"] == 1
        assert _dec(detalle["uso_proveedor"]["costo_estimado_usd"]) == Decimal("0.02")


def test_cache_de_clasificacion_y_extraccion_no_reserva_ni_llama(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.08")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.08",
    )
    with TestClient(app) as client:
        legajo_uno = subir_legajo_durable(client, gt)
        hilo_uno, respuestas_uno = _iniciar_procesar(client, legajo_uno)
        worker = crear_worker(app, reloj)
        primero = worker.trabajar_una_vez()
        assert primero is not None and primero.estado is EstadoTarea.COMPLETADA
        hilo_uno.join(timeout=30)
        assert respuestas_uno and respuestas_uno[0].status_code == 200
        assert proveedor.total_llamadas == 8
        presupuesto_uno = _assert_invariante(app, client, legajo_uno, limite)
        assert len(presupuesto_uno["reservas"]) == 8

        legajo_dos = subir_legajo_durable(client, gt)
        hilo_dos, respuestas_dos = _iniciar_procesar(client, legajo_dos)
        segundo = worker.trabajar_una_vez()
        assert segundo is not None and segundo.estado is EstadoTarea.COMPLETADA
        hilo_dos.join(timeout=30)
        assert respuestas_dos and respuestas_dos[0].status_code == 200
        assert respuestas_dos[0].json()["estado"] == "listo_para_aprobacion"
        assert proveedor.total_llamadas == 8
        presupuesto_dos = _assert_invariante(app, client, legajo_dos, limite)
        assert presupuesto_dos["reservas"] == []
        assert _dec(presupuesto_dos["liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto_dos["reservado_abierto_usd"]) == Decimal("0")
        assert _dec(presupuesto_dos["no_liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto_dos["liberado_usd"]) == Decimal("0")
        detalle_dos = client.get(f"/api/legajos/{legajo_dos}").json()
        assert detalle_dos["uso_proveedor"]["llamadas"] == 0
        assert client.get(f"/api/legajos/{legajo_dos}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_fallo_con_costo_real_informado_liquida_e_inserta_uso_proveedor(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha_primero = str(gt["documentos"][0]["sha256"])
    limite = Decimal("0.02")
    uso_error = UsoProveedor(
        proveedor="falso",
        modelo="falso",
        version_prompt="clasificacion@1",
        tokens_entrada=100,
        tokens_salida=20,
        costo_estimado_usd=Decimal("0.006"),
        latencia_ms=50,
        version_precio="sintetico@1",
        costo_origen="sintetico",
    )
    error = ErrorProveedor(
        "El Proveedor devolvió una respuesta inválida.",
        codigo="respuesta_invalida",
        transitorio=False,
        cobro_confirmado=True,
        uso=uso_error,
    )
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.02",
        errores={("clasificar", sha_primero): [error]},
    )
    worker = crear_worker(app, reloj)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "respuesta_invalida"
        assert tarea["intentos"][0]["resultado"] == "error_permanente"
        assert tarea["intentos"][0]["error_codigo"] == "respuesta_invalida"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert len(presupuesto["reservas"]) == 1
        reserva = presupuesto["reservas"][0]
        assert reserva["estado"] == "liquidada"
        assert _dec(reserva["estimado_usd"]) == Decimal("0.01")
        assert _dec(reserva["costo_real_usd"]) == Decimal("0.006")
        assert _dec(reserva["liberado_usd"]) == Decimal("0.004")
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.006")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0.004")
        assert proveedor.total_llamadas == 1
        with app.state.servicios.db.lectura() as con:
            fila = con.execute(
                "SELECT tokens_entrada, tokens_salida, costo_estimado_usd, reserva_id "
                "FROM uso_proveedor WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchone()
            assert fila is not None
            assert int(fila["tokens_entrada"]) == 100
            assert int(fila["tokens_salida"]) == 20
            assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.006")
            assert int(fila["reserva_id"]) == int(reserva["id"])


def test_error_4xx_sin_cobro_libera_la_reserva_y_falla_permanente(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha_primero = str(gt["documentos"][0]["sha256"])
    limite = Decimal("0.01")
    error = ErrorProveedor(
        "El Proveedor rechazó la solicitud (HTTP 400).",
        codigo="proveedor_solicitud_invalida",
        transitorio=False,
        cobro_confirmado=False,
    )
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.01",
        errores={("clasificar", sha_primero): error},
    )
    worker = crear_worker(app, reloj)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "proveedor_solicitud_invalida"
        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert len(presupuesto["reservas"]) == 1
        assert presupuesto["reservas"][0]["estado"] == "liberada"
        assert _dec(presupuesto["reservas"][0]["liberado_usd"]) == Decimal("0.01")
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0")
        assert _dec(presupuesto["liberado_usd"]) == Decimal("0.01")
        assert proveedor.total_llamadas == 1


def test_reintento_explicito_conserva_lo_liquidado_y_vuelve_a_denegar(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.05")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.05",
    )
    worker = crear_worker(app, reloj)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        hilo1, respuestas1 = _iniciar_procesar(client, legajo_id)
        primero = worker.trabajar_una_vez()
        hilo1.join(timeout=30)
        assert primero is not None
        assert primero.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert respuestas1 and respuestas1[0].status_code == 200
        assert respuestas1[0].json()["estado"] == "error_procesamiento"
        presupuesto_1 = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0.05")
        assert len(presupuesto_1["reservas"]) == 5
        assert all(r["estado"] == "liquidada" for r in presupuesto_1["reservas"])
        assert proveedor.total_llamadas == 5

        hilo2, respuestas2 = _iniciar_procesar(client, legajo_id, tareas_esperadas=2)
        segundo = worker.trabajar_una_vez()
        hilo2.join(timeout=30)
        assert segundo is not None
        assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert respuestas2 and respuestas2[0].status_code == 200
        tareas = _tareas(client, legajo_id)
        assert [t["estado"] for t in tareas] == [
            "presupuesto_agotado",
            "presupuesto_agotado",
        ]
        assert tareas[1]["intentos"][0]["resultado"] == "presupuesto_denegado"
        assert _dec(tareas[1]["limite_presupuesto_usd"]) == limite
        presupuesto_2 = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0.05")
        assert len(presupuesto_2["reservas"]) == 5
        # La caché de clasificación/extracción del primer intento no reservó ni llamó.
        assert proveedor.total_llamadas == 5
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def _app_opencode_durable(
    pg_url: str,
    tmp_path: Path,
    servidor: ServidorFalso,
    *,
    limite: str = "0.25",
    timeout_segundos: float | None = None,
    presupuesto_usd_corrida: Decimal | None = None,
    aplicar_presupuesto_corrida: bool = True,
) -> tuple[Any, ProveedorOpenCodeGo, RelojControlable]:
    opciones: dict[str, Any] = {
        "api_key": "clave-sintetica-presupuesto-19",
        "base_url": servidor.base_url,
        "sesion_id": "sesion-presupuesto-durable",
        "aplicar_presupuesto_corrida": aplicar_presupuesto_corrida,
    }
    if timeout_segundos is not None:
        opciones["timeout_segundos"] = timeout_segundos
    if presupuesto_usd_corrida is not None:
        opciones["presupuesto_usd_corrida"] = presupuesto_usd_corrida
    proveedor = ProveedorOpenCodeGo(**opciones)
    settings = crear_settings_durable(
        pg_url, tmp_path, presupuesto_usd_legajo=limite, espera_segundos=30
    )
    reloj = RelojControlable()
    app = create_app(
        settings,
        reloj=reloj,
        proveedor=proveedor,
        ocr=OcrFalso(fixtures={}),
        convertidor_pdf=ConvertidorPdfFalso(),
    )
    return app, proveedor, reloj


def _clasificacion_otro() -> str:
    return json.dumps({"tipo": "otro", "calidad": "legible", "confianza": "alta"})


def test_worker_durable_sin_tope_corrida_atiende_segundo_legajo_con_saldo_propio(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        for _ in range(2):
            servidor.encolar_chat(
                _clasificacion_otro(),
                prompt_tokens=100,
                completion_tokens=10,
                opencode={"billing_source": "go-plus", "list_cost": 0.01},
            )
        app, proveedor, reloj = _app_opencode_durable(
            pg_url,
            tmp_path,
            servidor,
            limite="0.25",
            presupuesto_usd_corrida=Decimal("0.01"),
            aplicar_presupuesto_corrida=False,
        )
        assert proveedor.aplicar_presupuesto_corrida is False
        worker = crear_worker(app, reloj)
        with TestClient(app) as client:
            def _procesar(nombre: str, contenido: bytes) -> str:
                subida = client.post(
                    "/api/legajos",
                    files=[("archivos", (nombre, contenido, "image/png"))],
                )
                assert subida.status_code == 201, subida.text
                legajo = str(subida.json()["id"])
                hilo, respuestas = _iniciar_procesar(client, legajo)
                resultado = worker.trabajar_una_vez()
                hilo.join(timeout=30)
                assert resultado is not None
                assert resultado.estado is EstadoTarea.COMPLETADA
                assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
                return legajo

            legajo_uno = _procesar("otro1.png", PNG_1X1)
            assert proveedor.costo_corrida_usd == Decimal("0.01")
            assert proveedor.costo_corrida_usd >= proveedor.presupuesto_usd_corrida
            legajo_dos = _procesar("otro2.png", _png_chico())
            assert proveedor.llamadas_http == 2
            assert len(servidor.peticiones) == 2
            assert proveedor.costo_corrida_usd == Decimal("0.02")
            for legajo in (legajo_uno, legajo_dos):
                presupuesto = _assert_invariante(
                    app, client, legajo, Decimal("0.25")
                )
                assert len(presupuesto["reservas"]) == 1
                reserva = presupuesto["reservas"][0]
                assert reserva["estado"] == "liquidada"
                assert _dec(reserva["costo_real_usd"]) == Decimal("0.01")
                assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.01")
                assert _dec(presupuesto["comprometido_usd"]) == Decimal("0.01")
            proveedor.cerrar()


def test_opencode_durable_reserva_estima_y_liquida_costo_real(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_otro(), prompt_tokens=100, completion_tokens=20
        )
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            worker = crear_worker(app, reloj)
            resultado = worker.trabajar_una_vez()
            assert resultado is not None
            assert resultado.estado is EstadoTarea.COMPLETADA
            hilo.join(timeout=30)
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] in {
                "requiere_revision",
                "listo_para_aprobacion",
            }
            limite = Decimal("0.25")
            presupuesto = _assert_invariante(app, client, legajo_id, limite)
            assert len(presupuesto["reservas"]) == 1
            reserva = presupuesto["reservas"][0]
            assert reserva["estado"] == "liquidada"
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert _dec(reserva["costo_real_usd"]) == Decimal("0.000027")
            assert _dec(reserva["liberado_usd"]) == Decimal("0.017023")
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.000027")
            assert _dec(presupuesto["liberado_usd"]) == Decimal("0.017023")
            assert proveedor.llamadas_http == 1
            assert len(servidor.peticiones) == 1
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT version_precio, costo_origen, reserva_id, costo_estimado_usd "
                    "FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert str(fila["version_precio"]) == proveedor.version_precio
                assert str(fila["costo_origen"]) == "tabla"
                assert int(fila["reserva_id"]) == int(reserva["id"])
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.000027")
            proveedor.cerrar()


def test_opencode_durable_429_libera_y_reintenta_con_retry_after(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=429,
                cuerpo={"error": "rate"},
                headers={"Retry-After": "5"},
            )
        )
        servidor.encolar_chat(
            _clasificacion_otro(), prompt_tokens=100, completion_tokens=20
        )
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=3,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=5)
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert presupuesto_1["reservas"][0]["estado"] == "liberada"
            assert _dec(presupuesto_1["reservas"][0]["estimado_usd"]) == Decimal(
                "0.017050"
            )
            assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 1

            reloj.avanzar(5)
            segundo = worker.trabajar_una_vez()
            assert segundo is not None
            assert segundo.estado is EstadoTarea.COMPLETADA
            hilo.join(timeout=30)
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            presupuesto = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto["reservas"]) == 2
            assert presupuesto["reservas"][0]["estado"] == "liberada"
            assert presupuesto["reservas"][1]["estado"] == "liquidada"
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.000027")
            assert _dec(presupuesto["liberado_usd"]) == Decimal("0.034073")
            assert proveedor.llamadas_http == 2
            assert len(servidor.peticiones) == 2
            eventos = _eventos(client, legajo_id)
            reintentos = [
                e for e in eventos if e["tipo_evento"] == "reintento_programado"
            ]
            assert len(reintentos) == 1
            assert reintentos[0]["payload"]["codigo_error"] == "proveedor_rate_limit"
            assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
                "valido"
            ] is True
            proveedor.cerrar()


def test_opencode_durable_arriendo_perdido_entre_reintentos_json_no_hace_segundo_http(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
            demora=0.4,
        )
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.017050"
        )
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            vencido = threading.Event()

            def _vencer_tras_primer_http() -> None:
                esperar_hasta(lambda: len(servidor.peticiones) == 1)
                reloj.avanzar(31)
                vencido.set()

            hilo_reloj = threading.Thread(target=_vencer_tras_primer_http)
            hilo_reloj.start()
            resultado1 = worker1.trabajar_una_vez()
            hilo_reloj.join(timeout=5)
            assert vencido.is_set()
            assert resultado1 is not None
            assert resultado1.fencing_rechazado is True
            assert resultado1.estado is None
            # El primer intento HTTP devolvió JSON inválido y el chequeo de
            # arriendo cortó antes del segundo: no hubo reintento pago.
            assert len(servidor.peticiones) == 1
            assert proveedor.llamadas_http == 1
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.017050")
            )
            assert len(presupuesto_1["reservas"]) == 1
            # El worker vencido no dejó escrituras: reserva abierta, sin uso ni liquidación.
            assert presupuesto_1["reservas"][0]["estado"] == "abierta"
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0")
            with app.state.servicios.db.lectura() as con:
                uso = con.execute(
                    "SELECT COUNT(*) FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert uso is not None and int(uso[0]) == 0

            # Otro worker reclama al vencer el arriendo: cierra la reserva huérfana
            # como no_liquidada (conservador) y el reintento deniega sin HTTP.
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
            assert resultado2.estado is EstadoTarea.PRESUPUESTO_AGOTADO
            hilo.join(timeout=30)
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"

            presupuesto_2 = _assert_invariante(
                app, client, legajo_id, Decimal("0.017050")
            )
            assert len(presupuesto_2["reservas"]) == 1
            assert presupuesto_2["reservas"][0]["estado"] == "no_liquidada"
            assert _dec(presupuesto_2["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 1
            assert len(servidor.peticiones) == 1
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "presupuesto_agotado"
            assert [
                (i["numero"], i["estado"], i["resultado"])
                for i in tarea["intentos"]
            ] == [
                (1, "abandonado", "abandonado"),
                (2, "fallido", "presupuesto_denegado"),
            ]
            assert tarea["intentos"][1]["error_codigo"] == "presupuesto_excedido"
            assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
                "valido"
            ] is True
            proveedor.cerrar()


def test_opencode_durable_json_invalido_con_cargo_y_luego_429_liquida_y_deniega_siguiente(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
        )
        servidor.encolar(
            RespuestaGuionada(
                status=429,
                cuerpo={"error": "rate"},
                headers={"Retry-After": "5"},
            )
        )
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.027"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=2,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=5)
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.027")
            )
            assert len(presupuesto_1["reservas"]) == 1
            reserva = presupuesto_1["reservas"][0]
            assert reserva["estado"] == "liquidada"
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert _dec(reserva["costo_real_usd"]) == Decimal("0.01")
            assert _dec(reserva["liberado_usd"]) == Decimal("0.007050")
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0.01")
            assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 2
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT tokens_entrada, tokens_salida, costo_estimado_usd, "
                    "reserva_id, costo_conocido FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert int(fila["tokens_entrada"]) == 100
                assert int(fila["tokens_salida"]) == 10
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.01")
                assert int(fila["reserva_id"]) == int(reserva["id"])
                assert bool(fila["costo_conocido"]) is True

            reloj.avanzar(5)
            segundo = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert segundo is not None
            assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "presupuesto_agotado"
            assert [
                (i["numero"], i["resultado"], i["error_codigo"])
                for i in tarea["intentos"]
            ] == [
                (1, "error_transitorio", "proveedor_rate_limit"),
                (2, "presupuesto_denegado", "presupuesto_excedido"),
            ]
            presupuesto_2 = _assert_invariante(
                app, client, legajo_id, Decimal("0.027")
            )
            assert len(presupuesto_2["reservas"]) == 1
            assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0.01")
            assert _dec(presupuesto_2["no_liquidado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 2
            assert len(servidor.peticiones) == 2
            proveedor.cerrar()


def test_opencode_durable_json_invalido_con_cargo_y_luego_5xx_queda_no_liquidado(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
        )
        servidor.encolar(RespuestaGuionada(status=503, cuerpo={"error": "servidor"}))
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.02"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=2,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.02")
            )
            assert len(presupuesto_1["reservas"]) == 1
            reserva = presupuesto_1["reservas"][0]
            assert reserva["estado"] == "no_liquidada"
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert reserva["costo_real_usd"] is None
            assert reserva["anomalia_contrato"] is False
            assert presupuesto_1["anomalias_contrato"] == 0
            assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 2
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT costo_estimado_usd, reserva_id, costo_conocido "
                    "FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.01")
                assert int(fila["reserva_id"]) == int(reserva["id"])
                assert bool(fila["costo_conocido"]) is True

            reloj.avanzar(2)
            segundo = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert segundo is not None
            assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            presupuesto_2 = _assert_invariante(
                app, client, legajo_id, Decimal("0.02")
            )
            assert len(presupuesto_2["reservas"]) == 1
            assert _dec(presupuesto_2["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0")
            assert proveedor.llamadas_http == 2
            proveedor.cerrar()


def test_opencode_durable_costo_desconocido_no_liquida_y_list_cost_cero_liquida(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        sin_usage = cuerpo_chat(_clasificacion_otro())
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        servidor.encolar_chat(
            _clasificacion_otro(),
            prompt_tokens=100,
            completion_tokens=20,
            opencode={"billing_source": "go-plus", "list_cost": 0},
        )
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(app, reloj)
        with TestClient(app) as client:
            def _procesar(contenido: bytes, nombre: str) -> str:
                subida = client.post(
                    "/api/legajos",
                    files=[("archivos", (nombre, contenido, "image/png"))],
                )
                assert subida.status_code == 201, subida.text
                legajo = str(subida.json()["id"])
                hilo, respuestas = _iniciar_procesar(client, legajo)
                resultado = worker.trabajar_una_vez()
                hilo.join(timeout=30)
                assert resultado is not None
                assert resultado.estado is EstadoTarea.COMPLETADA
                assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
                return legajo

            legajo_desconocido = _procesar(PNG_1X1, "otro.png")
            presupuesto_desc = _assert_invariante(
                app, client, legajo_desconocido, Decimal("0.25")
            )
            assert len(presupuesto_desc["reservas"]) == 1
            reserva_desc = presupuesto_desc["reservas"][0]
            assert reserva_desc["estado"] == "no_liquidada"
            assert _dec(reserva_desc["estimado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_desc["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_desc["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto_desc["liberado_usd"]) == Decimal("0")
            assert _dec(presupuesto_desc["disponible_usd"]) == Decimal("0.232950")
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT costo_estimado_usd, reserva_id, costo_conocido, costo_origen "
                    "FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_desconocido,),
                ).fetchone()
                assert fila is not None
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0")
                assert int(fila["reserva_id"]) == int(reserva_desc["id"])
                assert bool(fila["costo_conocido"]) is False
                assert str(fila["costo_origen"]) == "desconocido"

            legajo_cero = _procesar(_png_chico(), "otro2.png")
            presupuesto_cero = _assert_invariante(
                app, client, legajo_cero, Decimal("0.25")
            )
            assert len(presupuesto_cero["reservas"]) == 1
            reserva_cero = presupuesto_cero["reservas"][0]
            assert reserva_cero["estado"] == "liquidada"
            assert _dec(reserva_cero["costo_real_usd"]) == Decimal("0")
            assert _dec(reserva_cero["liberado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_cero["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto_cero["liberado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_cero["no_liquidado_usd"]) == Decimal("0")
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT costo_conocido, costo_origen FROM uso_proveedor "
                    "WHERE legajo_id = ?",
                    (legajo_cero,),
                ).fetchone()
                assert fila is not None
                assert bool(fila["costo_conocido"]) is True
                assert str(fila["costo_origen"]) == "proveedor"
            proveedor.cerrar()


def _png_chico() -> bytes:
    buffer = io.BytesIO()
    with Image.new("1", (2, 2)) as imagen:
        imagen.save(buffer, format="PNG")
    return buffer.getvalue()


def _png_grande(ancho: int = 3000, alto: int = 3000) -> bytes:
    buffer = io.BytesIO()
    with Image.new("1", (ancho, alto)) as imagen:
        imagen.save(buffer, format="PNG")
    return buffer.getvalue()


def test_opencode_durable_rechaza_documento_fuera_de_limite_sin_reservar_ni_llamar(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(app, reloj)
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("grande.png", _png_grande(), "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert resultado is not None
            assert resultado.estado is EstadoTarea.FALLIDA
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "fallida"
            assert tarea["causa"] == "documento_excede_limite"
            pasos = _pasos(client, legajo_id)
            assert pasos["clasificacion"]["estado"] == "fallido"
            assert pasos["clasificacion"]["error"]["codigo"] == "documento_excede_limite"
            presupuesto = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert presupuesto["reservas"] == []
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
            assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
            assert servidor.peticiones == []
            assert proveedor.llamadas_http == 0
            proveedor.cerrar()


def test_historico_uso_proveedor_sin_reserva_cuenta_en_el_ledger_sin_duplicarse(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.03")
    app, proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0.01"),
        estimacion=Decimal("0.01"),
        limite="0.03",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        db = app.state.servicios.db
        with db.transaccion() as con:
            con.execute(
                "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, "
                "modelo, version_prompt, tokens_entrada, tokens_salida, "
                "costo_estimado_usd, latencia_ms, trace_id, creado_en, version_precio, "
                "costo_origen, reserva_id, costo_conocido) "
                "VALUES (?, 'clasificacion', NULL, 'opencode-go', 'historico', "
                "'clasificacion@1', 10, 5, '0.02', 0, NULL, ?, NULL, NULL, NULL, TRUE)",
                (legajo_id, formatear_utc(reloj())),
            )
        hilo, respuestas = _iniciar_procesar(client, legajo_id)
        worker = crear_worker(app, reloj)
        resultado = worker.trabajar_una_vez()
        hilo.join(timeout=30)
        assert resultado is not None
        assert resultado.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto["historico_usd"]) == Decimal("0.02")
        assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.03")
        liquidado_detalle = sum(
            (
                _dec(r["costo_real_usd"]) or Decimal("0")
                for r in presupuesto["reservas"]
                if r["estado"] == "liquidada"
            ),
            Decimal("0"),
        )
        assert _dec(presupuesto["liquidado_usd"]) == liquidado_detalle + Decimal("0.02")
        assert len(presupuesto["reservas"]) == 1
        assert _dec(presupuesto["reservas"][0]["costo_real_usd"]) == Decimal("0.01")
        assert _dec(presupuesto["disponible_usd"]) == Decimal("0")
        assert proveedor.total_llamadas == 1

        # Reintento explícito sin ampliar el límite: vuelve a denegar y conserva histórico.
        hilo2, respuestas2 = _iniciar_procesar(client, legajo_id, tareas_esperadas=2)
        segundo = worker.trabajar_una_vez()
        hilo2.join(timeout=30)
        assert segundo is not None
        assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert respuestas2 and respuestas2[0].status_code == 200
        presupuesto_2 = _assert_invariante(app, client, legajo_id, limite)
        assert _dec(presupuesto_2["historico_usd"]) == Decimal("0.02")
        assert _dec(presupuesto_2["liquidado_usd"]) == Decimal("0.03")
        assert len(presupuesto_2["reservas"]) == 1
        assert proveedor.total_llamadas == 1


def test_ejecucion_totales_cuadran_con_detalle_y_estados_mixtos(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    limite = Decimal("0.25")
    app, _proveedor, reloj = _crear_app_sintetica(
        pg_url,
        tmp_path,
        gt,
        costo=Decimal("0"),
        estimacion=Decimal("0"),
        limite="0.25",
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        db = servicios.db
        encolar_procesamiento(servicios, legajo_id)
        reclamada = reclamar_tarea(
            db, dueno="worker-totales", ahora=reloj(), arriendo_segundos=30
        )
        assert reclamada is not None
        with db.lectura() as con:
            fila_doc = con.execute(
                "SELECT id FROM documentos WHERE legajo_id = ? ORDER BY id ASC LIMIT 1",
                (legajo_id,),
            ).fetchone()
            assert fila_doc is not None
            documento_id = int(fila_doc["id"])
        with db.transaccion() as con:
            con.execute(
                "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, "
                "modelo, version_prompt, tokens_entrada, tokens_salida, "
                "costo_estimado_usd, latencia_ms, trace_id, creado_en, version_precio, "
                "costo_origen, reserva_id, costo_conocido) "
                "VALUES (?, 'clasificacion', NULL, 'opencode-go', 'historico', "
                "'clasificacion@1', 10, 5, '0.05', 0, NULL, ?, NULL, NULL, NULL, TRUE)",
                (legajo_id, formatear_utc(reloj())),
            )

        def _reservar(clave: str, estimado: str) -> int:
            reserva = reservar_presupuesto(
                db,
                legajo_id=legajo_id,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                llamada_clave=clave,
                estimado_usd=Decimal(estimado),
                paso=NombrePaso.CLASIFICACION,
                documento_id=documento_id,
                operacion="clasificar",
                proveedor="falso",
                modelo="falso",
                version_prompt="clasificacion@1",
                version_precio=None,
                momento=reloj(),
            )
            return reserva.id

        r_liquidada = _reservar("clasificacion:documento:1", "0.01")
        with db.transaccion() as con:
            liquidada, _anomalia = liquidar_reserva(
                con,
                reserva_id=r_liquidada,
                costo_real_usd=Decimal("0.006"),
                momento=reloj(),
            )
            assert liquidada is True
            insertar_uso_proveedor(
                con,
                legajo_id=legajo_id,
                paso=NombrePaso.CLASIFICACION,
                documento_id=documento_id,
                uso=UsoProveedor(
                    proveedor="falso",
                    modelo="falso",
                    version_prompt="clasificacion@1",
                    tokens_entrada=10,
                    tokens_salida=5,
                    costo_estimado_usd=Decimal("0.006"),
                    latencia_ms=0,
                ),
                momento_txt=formatear_utc(reloj()),
                reserva_id=r_liquidada,
            )
        r_liberada = _reservar("clasificacion:documento:2", "0.02")
        with db.transaccion() as con:
            assert liberar_reserva(con, reserva_id=r_liberada, momento=reloj()) is True
        r_no_liq = _reservar("clasificacion:documento:3", "0.03")
        with db.transaccion() as con:
            assert marcar_no_liquidada(con, reserva_id=r_no_liq, momento=reloj()) is True
        _reservar("clasificacion:documento:4", "0.04")

        presupuesto = _assert_invariante(app, client, legajo_id, limite)
        reservas = presupuesto["reservas"]
        assert {r["estado"] for r in reservas} == {
            "liquidada",
            "liberada",
            "no_liquidada",
            "abierta",
        }
        liquidado_detalle = sum(
            (
                _dec(r["costo_real_usd"]) or Decimal("0")
                for r in reservas
                if r["estado"] == "liquidada"
            ),
            Decimal("0"),
        )
        abierto_detalle = sum(
            (
                _dec(r["estimado_usd"]) or Decimal("0")
                for r in reservas
                if r["estado"] == "abierta"
            ),
            Decimal("0"),
        )
        no_liq_detalle = sum(
            (
                _dec(r["estimado_usd"]) or Decimal("0")
                for r in reservas
                if r["estado"] == "no_liquidada"
            ),
            Decimal("0"),
        )
        liberado_detalle = sum(
            (_dec(r["liberado_usd"]) or Decimal("0") for r in reservas),
            Decimal("0"),
        )
        assert liquidado_detalle == Decimal("0.006")
        assert abierto_detalle == Decimal("0.04")
        assert no_liq_detalle == Decimal("0.03")
        assert liberado_detalle == Decimal("0.024")
        assert _dec(presupuesto["historico_usd"]) == Decimal("0.05")
        assert _dec(presupuesto["liquidado_usd"]) == liquidado_detalle + Decimal("0.05")
        assert _dec(presupuesto["reservado_abierto_usd"]) == abierto_detalle
        assert _dec(presupuesto["no_liquidado_usd"]) == no_liq_detalle
        assert _dec(presupuesto["liberado_usd"]) == liberado_detalle
        assert _dec(presupuesto["costo_real_total_usd"]) == liquidado_detalle + Decimal(
            "0.05"
        )
        assert _dec(presupuesto["comprometido_usd"]) == Decimal("0.126")
        assert _dec(presupuesto["disponible_usd"]) == Decimal("0.124")


@pytest.mark.parametrize(
    ("segunda", "timeout_segundos"),
    [
        (
            RespuestaGuionada(status=200, cuerpo={"choices": []}, demora=0.3),
            0.05,
        ),
        (RespuestaGuionada(status=503, cuerpo={"error": "servidor"}), None),
    ],
    ids=["timeout", "5xx_sin_usage"],
)
def test_opencode_durable_anomalia_con_cargo_previo_mayor_y_error_incierto(
    pg_url: str,
    tmp_path: Path,
    segunda: RespuestaGuionada,
    timeout_segundos: float | None,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        servidor.encolar(segunda)
        app, proveedor, reloj = _app_opencode_durable(
            pg_url,
            tmp_path,
            servidor,
            limite="0.03",
            timeout_segundos=timeout_segundos,
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=3,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert resultado is not None
            assert resultado.estado is EstadoTarea.FALLIDA
            assert worker.trabajar_una_vez() is None
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "fallida"
            assert tarea["causa"] == "anomalia_contrato_presupuesto"
            assert len(tarea["intentos"]) == 1
            intento = tarea["intentos"][0]
            assert intento["resultado"] == "error_permanente"
            assert intento["error_codigo"] == "anomalia_contrato_presupuesto"
            pasos = _pasos(client, legajo_id)
            assert pasos["clasificacion"]["estado"] == "fallido"
            assert pasos["clasificacion"]["error"]["codigo"] == (
                "anomalia_contrato_presupuesto"
            )

            presupuesto = _assert_invariante(app, client, legajo_id, Decimal("0.03"))
            assert len(presupuesto["reservas"]) == 1
            reserva = presupuesto["reservas"][0]
            assert reserva["estado"] == "liquidada"
            assert reserva["anomalia_contrato"] is True
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert _dec(reserva["costo_real_usd"]) == Decimal("0.02")
            assert _dec(reserva["liberado_usd"]) == Decimal("0")
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.02")
            assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
            assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
            assert presupuesto["anomalias_contrato"] == 1
            assert _dec(presupuesto["comprometido_usd"]) == Decimal("0.02")
            assert _dec(presupuesto["disponible_usd"]) == Decimal("0.01")
            assert proveedor.llamadas_http == 2
            with app.state.servicios.db.lectura() as con:
                usos = con.execute(
                    "SELECT tokens_entrada, tokens_salida, costo_estimado_usd, "
                    "reserva_id, costo_conocido FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
                assert len(usos) == 1
                assert int(usos[0]["tokens_entrada"]) == 100
                assert int(usos[0]["tokens_salida"]) == 10
                assert Decimal(str(usos[0]["costo_estimado_usd"])) == Decimal("0.02")
                assert int(usos[0]["reserva_id"]) == int(reserva["id"])
                assert bool(usos[0]["costo_conocido"]) is True
            eventos = _eventos(client, legajo_id)
            anomalias = [
                e for e in eventos if e["tipo_evento"] == "anomalia_contrato_presupuesto"
            ]
            assert len(anomalias) == 1
            payload = anomalias[0]["payload"]
            assert _dec(payload["estimado_usd"]) == Decimal("0.017050")
            assert _dec(payload["costo_real_usd"]) == Decimal("0.02")
            assert payload["remanente_incierto"] is True
            assert "reintento_programado" not in [e["tipo_evento"] for e in eventos]
            assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
                "valido"
            ] is True
            proveedor.cerrar()


def test_opencode_durable_500_con_usage_conocido_liquida_y_reintenta(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=500,
                cuerpo=cuerpo_chat(
                    _clasificacion_otro(),
                    prompt_tokens=100,
                    completion_tokens=20,
                    opencode={"billing_source": "go-plus", "list_cost": 0.01},
                ),
            )
        )
        servidor.encolar_chat(
            _clasificacion_otro(),
            prompt_tokens=50,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.0005},
        )
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=2,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto_1["reservas"]) == 1
            reserva_1 = presupuesto_1["reservas"][0]
            assert reserva_1["estado"] == "liquidada"
            assert _dec(reserva_1["estimado_usd"]) == Decimal("0.017050")
            assert _dec(reserva_1["costo_real_usd"]) == Decimal("0.01")
            assert _dec(reserva_1["liberado_usd"]) == Decimal("0.007050")
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0.01")
            assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0.007050")
            assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0")
            assert presupuesto_1["anomalias_contrato"] == 0
            assert proveedor.llamadas_http == 1
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT tokens_entrada, tokens_salida, costo_estimado_usd, "
                    "reserva_id, costo_conocido FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert int(fila["tokens_entrada"]) == 100
                assert int(fila["tokens_salida"]) == 20
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.01")
                assert int(fila["reserva_id"]) == int(reserva_1["id"])
                assert bool(fila["costo_conocido"]) is True
            eventos = _eventos(client, legajo_id)
            reintentos = [
                e for e in eventos if e["tipo_evento"] == "reintento_programado"
            ]
            assert len(reintentos) == 1
            assert reintentos[0]["payload"]["codigo_error"] == "proveedor_error_servidor"
            assert reintentos[0]["payload"]["cobro_confirmado"] is True

            reloj.avanzar(2)
            segundo = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert segundo is not None
            assert segundo.estado is EstadoTarea.COMPLETADA
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            presupuesto = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto["reservas"]) == 2
            assert all(r["estado"] == "liquidada" for r in presupuesto["reservas"])
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.0105")
            assert _dec(presupuesto["liberado_usd"]) == Decimal("0.0236")
            assert proveedor.llamadas_http == 2
            with app.state.servicios.db.lectura() as con:
                usos = con.execute(
                    "SELECT COUNT(*) AS n FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert usos is not None and int(usos["n"]) == 2
            proveedor.cerrar()


def test_opencode_durable_500_sin_usage_queda_no_liquidado_y_deniega_reintento(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(RespuestaGuionada(status=500, cuerpo={"error": "servidor"}))
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.02"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=2,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)
            presupuesto_1 = _assert_invariante(
                app, client, legajo_id, Decimal("0.02")
            )
            assert len(presupuesto_1["reservas"]) == 1
            reserva = presupuesto_1["reservas"][0]
            assert reserva["estado"] == "no_liquidada"
            assert _dec(presupuesto_1["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto_1["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto_1["liberado_usd"]) == Decimal("0")
            assert presupuesto_1["anomalias_contrato"] == 0
            assert proveedor.llamadas_http == 1
            with app.state.servicios.db.lectura() as con:
                usos = con.execute(
                    "SELECT COUNT(*) AS n FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert usos is not None and int(usos["n"]) == 0

            reloj.avanzar(2)
            segundo = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert segundo is not None
            assert segundo.estado is EstadoTarea.PRESUPUESTO_AGOTADO
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "presupuesto_agotado"
            assert [
                (i["numero"], i["resultado"], i["error_codigo"])
                for i in tarea["intentos"]
            ] == [
                (1, "error_transitorio", "proveedor_error_servidor"),
                (2, "presupuesto_denegado", "presupuesto_excedido"),
            ]
            presupuesto_2 = _assert_invariante(
                app, client, legajo_id, Decimal("0.02")
            )
            assert len(presupuesto_2["reservas"]) == 1
            assert _dec(presupuesto_2["no_liquidado_usd"]) == Decimal("0.017050")
            assert proveedor.llamadas_http == 1
            proveedor.cerrar()


def test_opencode_durable_anomalia_con_cargo_previo_mayor_y_resultado_sin_usage(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        sin_usage = cuerpo_chat(_clasificacion_otro())
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.03"
        )
        worker = crear_worker(app, reloj)
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert resultado is not None
            assert resultado.estado is EstadoTarea.FALLIDA
            assert worker.trabajar_una_vez() is None
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            tarea = _tareas(client, legajo_id)[0]
            assert tarea["estado"] == "fallida"
            assert tarea["causa"] == "anomalia_contrato_presupuesto"
            assert len(tarea["intentos"]) == 1
            intento = tarea["intentos"][0]
            assert intento["resultado"] == "error_permanente"
            assert intento["error_codigo"] == "anomalia_contrato_presupuesto"
            pasos = _pasos(client, legajo_id)
            assert pasos["clasificacion"]["estado"] == "fallido"
            assert pasos["clasificacion"]["error"]["codigo"] == (
                "anomalia_contrato_presupuesto"
            )
            # El resultado válido no continuó el pipeline: Extracción sigue pendiente.
            assert pasos["extraccion"]["estado"] == "pendiente"
            assert proveedor.llamadas_http == 2

            presupuesto = _assert_invariante(app, client, legajo_id, Decimal("0.03"))
            assert len(presupuesto["reservas"]) == 1
            reserva = presupuesto["reservas"][0]
            assert reserva["estado"] == "liquidada"
            assert reserva["anomalia_contrato"] is True
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert _dec(reserva["costo_real_usd"]) == Decimal("0.02")
            assert _dec(reserva["liberado_usd"]) == Decimal("0")
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0.02")
            assert _dec(presupuesto["reservado_abierto_usd"]) == Decimal("0")
            assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
            assert presupuesto["anomalias_contrato"] == 1
            assert _dec(presupuesto["comprometido_usd"]) == Decimal("0.02")
            assert _dec(presupuesto["disponible_usd"]) == Decimal("0.01")
            with app.state.servicios.db.lectura() as con:
                usos = con.execute(
                    "SELECT tokens_entrada, tokens_salida, costo_estimado_usd, "
                    "reserva_id, costo_conocido FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
                assert len(usos) == 1
                assert int(usos[0]["tokens_entrada"]) == 100
                assert int(usos[0]["tokens_salida"]) == 10
                assert Decimal(str(usos[0]["costo_estimado_usd"])) == Decimal("0.02")
                assert int(usos[0]["reserva_id"]) == int(reserva["id"])
                assert bool(usos[0]["costo_conocido"]) is False
            eventos = _eventos(client, legajo_id)
            anomalias = [
                e for e in eventos if e["tipo_evento"] == "anomalia_contrato_presupuesto"
            ]
            assert len(anomalias) == 1
            payload = anomalias[0]["payload"]
            assert _dec(payload["estimado_usd"]) == Decimal("0.017050")
            assert _dec(payload["costo_real_usd"]) == Decimal("0.02")
            assert payload["remanente_incierto"] is True
            assert "reintento_programado" not in [e["tipo_evento"] for e in eventos]
            assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
                "valido"
            ] is True
            proveedor.cerrar()


def test_opencode_durable_resultado_sin_usage_con_conocido_menor_que_estimado_continua(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
        )
        sin_usage = cuerpo_chat(_clasificacion_otro())
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(app, reloj)
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert resultado is not None
            assert resultado.estado is EstadoTarea.COMPLETADA
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] in {
                "requiere_revision",
                "listo_para_aprobacion",
            }
            pasos = _pasos(client, legajo_id)
            assert all(p["estado"] == "completado" for p in pasos.values())
            assert proveedor.llamadas_http == 2

            presupuesto = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto["reservas"]) == 1
            reserva = presupuesto["reservas"][0]
            assert reserva["estado"] == "no_liquidada"
            assert reserva["anomalia_contrato"] is False
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert reserva["costo_real_usd"] is None
            assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0")
            assert _dec(presupuesto["liberado_usd"]) == Decimal("0")
            assert presupuesto["anomalias_contrato"] == 0
            assert _dec(presupuesto["disponible_usd"]) == Decimal("0.232950")
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT costo_estimado_usd, reserva_id, costo_conocido "
                    "FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert Decimal(str(fila["costo_estimado_usd"])) == Decimal("0.01")
                assert int(fila["reserva_id"]) == int(reserva["id"])
                assert bool(fila["costo_conocido"]) is False
            eventos = _eventos(client, legajo_id)
            assert "anomalia_contrato_presupuesto" not in [
                e["tipo_evento"] for e in eventos
            ]
            proveedor.cerrar()


def _encolar_invalido_sin_usage(servidor: ServidorFalso) -> None:
    sin_usage = cuerpo_chat("no es json")
    sin_usage.pop("usage", None)
    servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))


def _assert_anomalia_contrato_por_cargo_parcial(
    app: Any,
    client: TestClient,
    legajo_id: str,
    resultado: Any,
    *,
    limite: Decimal,
    costo_conocido: Decimal,
) -> None:
    assert resultado is not None
    assert resultado.estado is EstadoTarea.FALLIDA
    tarea = _tareas(client, legajo_id)[0]
    assert tarea["estado"] == "fallida"
    assert tarea["causa"] == "anomalia_contrato_presupuesto"
    assert len(tarea["intentos"]) == 1
    intento = tarea["intentos"][0]
    assert intento["resultado"] == "error_permanente"
    assert intento["error_codigo"] == "anomalia_contrato_presupuesto"
    pasos = _pasos(client, legajo_id)
    assert pasos["clasificacion"]["estado"] == "fallido"
    assert pasos["clasificacion"]["error"]["codigo"] == "anomalia_contrato_presupuesto"
    assert pasos["extraccion"]["estado"] == "pendiente"

    presupuesto = _assert_invariante(app, client, legajo_id, limite)
    assert len(presupuesto["reservas"]) == 1
    reserva = presupuesto["reservas"][0]
    assert reserva["estado"] == "liquidada"
    assert reserva["anomalia_contrato"] is True
    assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
    assert _dec(reserva["costo_real_usd"]) == costo_conocido
    assert _dec(reserva["liberado_usd"]) == Decimal("0")
    assert _dec(presupuesto["liquidado_usd"]) == costo_conocido
    assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0")
    assert presupuesto["anomalias_contrato"] == 1
    assert _dec(presupuesto["comprometido_usd"]) == costo_conocido
    with app.state.servicios.db.lectura() as con:
        usos = con.execute(
            "SELECT costo_estimado_usd, reserva_id, costo_conocido "
            "FROM uso_proveedor WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchall()
        assert len(usos) == 1
        assert _dec(usos[0]["costo_estimado_usd"]) == costo_conocido
        assert int(usos[0]["reserva_id"]) == int(reserva["id"])
        assert bool(usos[0]["costo_conocido"]) is False
    eventos = _eventos(client, legajo_id)
    anomalias = [
        e for e in eventos if e["tipo_evento"] == "anomalia_contrato_presupuesto"
    ]
    assert len(anomalias) == 1
    payload = anomalias[0]["payload"]
    assert _dec(payload["estimado_usd"]) == Decimal("0.017050")
    assert _dec(payload["costo_real_usd"]) == costo_conocido
    assert payload["remanente_incierto"] is True
    assert "reintento_programado" not in [e["tipo_evento"] for e in eventos]
    assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
        "valido"
    ] is True


@pytest.mark.parametrize("status", [429, 503], ids=["429_con_usage", "5xx_con_usage"])
def test_opencode_durable_anomalia_parcial_con_segundo_error_http_con_usage(
    pg_url: str, tmp_path: Path, status: int
) -> None:
    with ServidorFalso() as servidor:
        _encolar_invalido_sin_usage(servidor)
        cuerpo_segundo = cuerpo_chat(
            _clasificacion_otro(),
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        servidor.encolar(
            RespuestaGuionada(
                status=status,
                cuerpo=cuerpo_segundo,
                headers={"Retry-After": "5"} if status == 429 else {},
            )
        )
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.03"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=3,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert worker.trabajar_una_vez() is None
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            _assert_anomalia_contrato_por_cargo_parcial(
                app,
                client,
                legajo_id,
                resultado,
                limite=Decimal("0.03"),
                costo_conocido=Decimal("0.02"),
            )
            assert proveedor.llamadas_http == 2
            assert len(servidor.peticiones) == 2
            proveedor.cerrar()


def test_opencode_durable_anomalia_parcial_con_json_invalido_con_cargo(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        _encolar_invalido_sin_usage(servidor)
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        _encolar_invalido_sin_usage(servidor)
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.03"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=3,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert worker.trabajar_una_vez() is None
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            _assert_anomalia_contrato_por_cargo_parcial(
                app,
                client,
                legajo_id,
                resultado,
                limite=Decimal("0.03"),
                costo_conocido=Decimal("0.02"),
            )
            assert proveedor.llamadas_http == 3
            assert len(servidor.peticiones) == 3
            proveedor.cerrar()


def test_opencode_durable_anomalia_parcial_con_resultado_valido_y_cargo_conocido(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        _encolar_invalido_sin_usage(servidor)
        servidor.encolar_chat(
            _clasificacion_otro(),
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        app, proveedor, reloj = _app_opencode_durable(
            pg_url, tmp_path, servidor, limite="0.03"
        )
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=3,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            resultado = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert worker.trabajar_una_vez() is None
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            assert respuestas[0].json()["estado"] == "error_procesamiento"
            _assert_anomalia_contrato_por_cargo_parcial(
                app,
                client,
                legajo_id,
                resultado,
                limite=Decimal("0.03"),
                costo_conocido=Decimal("0.02"),
            )
            assert proveedor.llamadas_http == 2
            proveedor.cerrar()


def test_opencode_durable_cargo_previo_parcial_menor_que_estimado_no_es_anomalia(
    pg_url: str, tmp_path: Path
) -> None:
    with ServidorFalso() as servidor:
        _encolar_invalido_sin_usage(servidor)
        servidor.encolar(
            RespuestaGuionada(
                status=503,
                cuerpo=cuerpo_chat(
                    _clasificacion_otro(),
                    prompt_tokens=100,
                    completion_tokens=10,
                    opencode={"billing_source": "go-plus", "list_cost": 0.01},
                ),
            )
        )
        app, proveedor, reloj = _app_opencode_durable(pg_url, tmp_path, servidor)
        worker = crear_worker(
            app,
            reloj,
            max_intentos_paso=2,
            backoff_base_segundos=4,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        with TestClient(app) as client:
            subida = client.post(
                "/api/legajos",
                files=[("archivos", ("otro.png", PNG_1X1, "image/png"))],
            )
            assert subida.status_code == 201, subida.text
            legajo_id = str(subida.json()["id"])
            hilo, respuestas = _iniciar_procesar(client, legajo_id)
            primero = worker.trabajar_una_vez()
            assert primero is not None
            assert primero.estado is EstadoTarea.EN_COLA
            presupuesto = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto["reservas"]) == 1
            reserva = presupuesto["reservas"][0]
            assert reserva["estado"] == "no_liquidada"
            assert reserva["anomalia_contrato"] is False
            assert _dec(reserva["estimado_usd"]) == Decimal("0.017050")
            assert reserva["costo_real_usd"] is None
            assert _dec(presupuesto["no_liquidado_usd"]) == Decimal("0.017050")
            assert _dec(presupuesto["liquidado_usd"]) == Decimal("0")
            assert presupuesto["anomalias_contrato"] == 0
            with app.state.servicios.db.lectura() as con:
                fila = con.execute(
                    "SELECT costo_estimado_usd, reserva_id, costo_conocido "
                    "FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
                assert fila is not None
                assert _dec(fila["costo_estimado_usd"]) == Decimal("0.01")
                assert int(fila["reserva_id"]) == int(reserva["id"])
                assert bool(fila["costo_conocido"]) is False
            eventos = _eventos(client, legajo_id)
            assert "anomalia_contrato_presupuesto" not in [
                e["tipo_evento"] for e in eventos
            ]
            assert "reintento_programado" in [e["tipo_evento"] for e in eventos]
            assert proveedor.llamadas_http == 2

            # El reintento posterior sí completa; el cargo parcial previo no cortó la tarea.
            servidor.encolar_chat(
                _clasificacion_otro(), prompt_tokens=100, completion_tokens=10
            )
            reloj.avanzar(2)
            segundo = worker.trabajar_una_vez()
            hilo.join(timeout=30)
            assert segundo is not None
            assert segundo.estado is EstadoTarea.COMPLETADA
            assert respuestas and respuestas[0].status_code == 200, respuestas[0].text
            presupuesto_final = _assert_invariante(
                app, client, legajo_id, Decimal("0.25")
            )
            assert len(presupuesto_final["reservas"]) == 2
            assert presupuesto_final["anomalias_contrato"] == 0
            assert proveedor.llamadas_http == 3
            proveedor.cerrar()
