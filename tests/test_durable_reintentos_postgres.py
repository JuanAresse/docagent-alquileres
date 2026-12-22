"""Reintentos/backoff durable contra PostgreSQL real (reloj y azar inyectados)."""

from __future__ import annotations

import random
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_durable import (
    ProveedorFalsoControlado,
    RelojControlable,
    crear_app_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_recepcion import MOMENTO_FIJO
from ayudas_verificacion import fixtures_para_gt, gt_limpio
from docagent.auditoria import Auditoria
from docagent.db import crear_base_datos
from docagent.durable import EstadoTarea, Worker
from docagent.durable.reintentos import PoliticaReintentos
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.proveedores import ErrorFalloSimulado, ErrorPresupuestoExcedido, ErrorProveedor

pytestmark = pytest.mark.postgres


def _uniform_mitad(a: float, b: float) -> float:
    """Azar determinista: devuelve el punto medio de la cota (jitter = cota/2)."""
    return (a + b) / 2.0


def _post_en_hilo(client: TestClient, legajo_id: str, salida: list[Any]) -> threading.Thread:
    def _post() -> None:
        salida.append(client.post(f"/api/legajos/{legajo_id}/procesar"))

    hilo = threading.Thread(target=_post)
    hilo.start()
    return hilo


def _tareas(client: TestClient, legajo_id: str) -> list[dict[str, Any]]:
    respuesta = client.get(f"/api/legajos/{legajo_id}/ejecucion")
    assert respuesta.status_code == 200, respuesta.text
    datos: list[dict[str, Any]] = respuesta.json()["tareas"]
    return datos


def _esperar_tareas(client: TestClient, legajo_id: str, cantidad: int = 1) -> None:
    esperar_hasta(lambda: len(_tareas(client, legajo_id)) >= cantidad)


def _eventos(client: TestClient, legajo_id: str) -> list[dict[str, Any]]:
    respuesta = client.get(f"/api/legajos/{legajo_id}/auditoria")
    assert respuesta.status_code == 200, respuesta.text
    eventos: list[dict[str, Any]] = respuesta.json()
    return eventos


def _pasos(client: TestClient, legajo_id: str) -> dict[str, dict[str, Any]]:
    detalle = client.get(f"/api/legajos/{legajo_id}")
    assert detalle.status_code == 200, detalle.text
    return {paso["paso"]: paso for paso in detalle.json()["pasos"]}


def _primer_sha(gt: dict[str, Any]) -> str:
    return str(gt["documentos"][0]["sha256"])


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


def _proveedor_con_errores(
    gt: dict[str, Any],
    errores: dict[str, Any],
    *,
    al_clasificar: Any = None,
) -> ProveedorFalsoControlado:
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    return ProveedorFalsoControlado(
        fixtures=fx_prov, errores=errores, al_clasificar=al_clasificar
    )


def test_timeout_luego_exito_reintenta_mismo_paso_y_confirma_un_solo_resultado(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    entrada = {"avanzado": False}

    def al_clasificar(_operacion: str, sha_doc: str) -> None:
        if sha_doc == sha and not entrada["avanzado"]:
            entrada["avanzado"] = True
            reloj.avanzar(2)

    reloj = RelojControlable()
    proveedor = _proveedor_con_errores(
        gt,
        {
            sha: [
                ErrorProveedor(
                    "El Proveedor no respondió dentro del tiempo de espera.",
                    codigo="proveedor_timeout",
                    transitorio=True,
                    cobro_confirmado=False,
                )
            ]
        },
        al_clasificar=al_clasificar,
    )
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    kwargs = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 10,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, dueno="worker-1", **kwargs)
    disponible_esperado = MOMENTO_FIJO + timedelta(seconds=7)

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        resultado1 = worker.trabajar_una_vez()
        assert resultado1 is not None
        assert resultado1.estado is EstadoTarea.EN_COLA
        assert resultado1.reintento_programado is True
        assert resultado1.disponible_en == disponible_esperado

        datos = _tareas(client, legajo_id)
        assert len(datos) == 1
        tarea = datos[0]
        assert tarea["estado"] == "en_cola"
        assert tarea["disponible_desde"].startswith(disponible_esperado.isoformat()[:19])
        assert tarea["arriendo_vencimiento"] is None
        assert tarea["causa"] is None
        assert len(tarea["intentos"]) == 1
        intento1 = tarea["intentos"][0]
        assert intento1["numero"] == 1
        assert intento1["estado"] == "fallido"
        assert intento1["resultado"] == "error_transitorio"
        assert intento1["error_codigo"] == "proveedor_timeout"
        assert intento1["disponible_en"].startswith(disponible_esperado.isoformat()[:19])
        assert intento1["duracion_segundos"] == 2.0
        assert intento1["paso"] == "clasificacion"

        pasos = _pasos(client, legajo_id)
        assert pasos["recepcion"]["estado"] == "completado"
        assert pasos["clasificacion"]["estado"] == "en_curso"
        assert pasos["clasificacion"]["intento"] == 1
        assert pasos["clasificacion"]["resultado"] is None
        assert pasos["clasificacion"]["error"] is None
        assert pasos["extraccion"]["estado"] == "pendiente"
        detalle = client.get(f"/api/legajos/{legajo_id}").json()
        assert detalle["estado"] == "en_procesamiento"

        eventos = _eventos(client, legajo_id)
        reintentos = [e for e in eventos if e["tipo_evento"] == "reintento_programado"]
        assert len(reintentos) == 1
        payload = reintentos[0]["payload"]
        assert payload["paso"] == "clasificacion"
        assert payload["intento"] == 1
        assert payload["intento_tarea"] == 1
        assert payload["codigo_error"] == "proveedor_timeout"
        assert payload["transitorio"] is True
        assert payload["cobro_confirmado"] is False
        assert payload["disponible_en"].startswith(disponible_esperado.isoformat()[:19])
        assert payload["trace_id"] == intento1["trace_id"]
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        ejecucion_txt = client.get(f"/api/legajos/{legajo_id}/ejecucion").text
        for valor in _valores_personales_sinteticos(gt):
            assert valor not in ejecucion_txt

        # Antes de disponible_desde no se toma la tarea (sin sleeps: reloj inyectado).
        assert worker.trabajar_una_vez() is None
        reloj.avanzar(5)
        worker2 = crear_worker(app, reloj, dueno="worker-2", **kwargs)
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA

        hilo_post.join(timeout=30)
        assert len(respuestas) == 1
        assert respuestas[0].status_code == 200, respuestas[0].text
        cuerpo = respuestas[0].json()
        assert cuerpo["estado"] == "listo_para_aprobacion"
        pasos_final = {p["paso"]: p for p in cuerpo["pasos"]}
        assert pasos_final["clasificacion"]["estado"] == "completado"
        assert pasos_final["clasificacion"]["intento"] == 2
        assert pasos_final["clasificacion"]["resultado"] is not None
        assert all(p["estado"] == "completado" for p in cuerpo["pasos"])

        ejecucion = _tareas(client, legajo_id)[0]
        assert ejecucion["estado"] == "completada"
        assert ejecucion["epoca"] == 2
        assert [
            (i["numero"], i["estado"], i["resultado"], i["error_codigo"])
            for i in ejecucion["intentos"]
        ] == [
            (1, "fallido", "error_transitorio", "proveedor_timeout"),
            (2, "completado", "completado", None),
        ]
        assert ejecucion["intentos"][1]["disponible_en"] is None
        assert ejecucion["intentos"][1]["paso"] == "verificacion"
        assert ejecucion["intentos"][1]["duracion_segundos"] == 0.0
        eventos_final = _eventos(client, legajo_id)
        assert (
            sum(
                1
                for e in eventos_final
                if e["tipo_evento"] == "paso_completado"
                and e["payload"].get("paso") == "clasificacion"
            )
            == 1
        )
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True

        for documento in gt["documentos"]:
            sha_doc = str(documento["sha256"])
            esperado_clasif = 2 if sha_doc == sha else 1
            assert (
                proveedor.llamadas_por_operacion.get(("clasificar", sha_doc))
                == esperado_clasif
            )
            assert proveedor.llamadas_por_operacion.get(("extraer", sha_doc)) == 1


def test_error_ocr_transitorio_reintenta_extraccion_y_reutiliza_cache_proveedor(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, fx_ocr = fixtures_para_gt(gt)
    sha_extraccion = next(
        str(documento["sha256"])
        for documento in gt["documentos"]
        if fx_prov[str(documento["sha256"])].get("extraccion") is not None
    )
    proveedor = ProveedorFalsoControlado(fixtures=fx_prov)
    ocr = OcrFalso(fixtures=fx_ocr, fallar_en={sha_extraccion})
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        reloj=reloj,
        proveedor=proveedor,
        ocr=ocr,
        espera_segundos=30,
    )
    worker = crear_worker(
        app,
        reloj,
        max_intentos_paso=5,
        backoff_base_segundos=4,
        backoff_tope_segundos=60,
        azar=_uniform_mitad,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        primero = worker.trabajar_una_vez()
        assert primero is not None
        assert primero.estado is EstadoTarea.EN_COLA
        assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "completado"
        assert pasos["extraccion"]["estado"] == "en_curso"
        assert pasos["extraccion"]["intento"] == 1
        assert pasos["extraccion"]["resultado"] is None
        eventos = _eventos(client, legajo_id)
        reintento = next(e for e in eventos if e["tipo_evento"] == "reintento_programado")
        assert reintento["payload"]["paso"] == "extraccion"
        assert reintento["payload"]["codigo_error"] == "fallo_simulado_ocr"
        assert reintento["payload"]["intento"] == 1

        reloj.avanzar(2)
        segundo = worker.trabajar_una_vez()
        assert segundo is not None
        assert segundo.estado is EstadoTarea.COMPLETADA
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        cuerpo = respuestas[0].json()
        assert cuerpo["estado"] in {"requiere_revision", "listo_para_aprobacion"}
        pasos_final = {p["paso"]: p for p in cuerpo["pasos"]}
        assert pasos_final["clasificacion"]["intento"] == 1
        assert pasos_final["extraccion"]["intento"] == 2
        assert pasos_final["extraccion"]["estado"] == "completado"
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "completada"
        assert [
            (i["numero"], i["resultado"], i["paso"]) for i in tarea["intentos"]
        ] == [
            (1, "error_transitorio", "extraccion"),
            (2, "completado", "verificacion"),
        ]
        # El resultado del Proveedor ya persistido en caché no se volvió a pedir.
        assert proveedor.llamadas_por_operacion.get(("extraer", sha_extraccion)) == 1
        assert ocr.llamadas_por_documento(sha_extraccion) == 2


def test_429_con_retry_after_respeta_el_piso_y_espera_persistida(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    proveedor = _proveedor_con_errores(
        gt,
        {
            sha: [
                ErrorProveedor(
                    "El Proveedor limitó la tasa de solicitudes.",
                    codigo="proveedor_rate_limit",
                    transitorio=True,
                    cobro_confirmado=False,
                    retry_after_segundos=5.0,
                )
            ]
        },
    )
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    kwargs = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 1,
        "backoff_tope_segundos": 10,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, **kwargs)
    disponible_esperado = MOMENTO_FIJO + timedelta(seconds=5)

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        resultado = worker.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.EN_COLA
        assert resultado.disponible_en == disponible_esperado
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "en_cola"
        assert tarea["intentos"][0]["disponible_en"].startswith(
            disponible_esperado.isoformat()[:19]
        )
        assert tarea["intentos"][0]["error_codigo"] == "proveedor_rate_limit"

        reloj.avanzar(4.9)
        assert worker.trabajar_una_vez() is None
        reloj.avanzar(0.1)
        resultado2 = worker.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "listo_para_aprobacion"


def test_5xx_hasta_agotar_maximo_falla_tarea_con_causa_intentos_agotados(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    error_5xx = ErrorProveedor(
        "El Proveedor respondió con un error de servidor (HTTP 503).",
        codigo="proveedor_error_servidor",
        transitorio=True,
        cobro_confirmado=False,
    )
    proveedor = _proveedor_con_errores(gt, {sha: [error_5xx, error_5xx]})
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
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
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        primero = worker.trabajar_una_vez()
        assert primero is not None
        assert primero.estado is EstadoTarea.EN_COLA
        assert primero.disponible_en == MOMENTO_FIJO + timedelta(seconds=2)
        assert worker.trabajar_una_vez() is None
        reloj.avanzar(2)

        segundo = worker.trabajar_una_vez()
        assert segundo is not None
        assert segundo.estado is EstadoTarea.FALLIDA
        assert worker.trabajar_una_vez() is None
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "intentos_agotados"
        assert [
            (i["numero"], i["estado"], i["resultado"], i["error_codigo"])
            for i in tarea["intentos"]
        ] == [
            (1, "fallido", "error_transitorio", "proveedor_error_servidor"),
            (2, "fallido", "intentos_agotados", "proveedor_error_servidor"),
        ]
        assert tarea["intentos"][0]["disponible_en"] is not None
        assert tarea["intentos"][1]["disponible_en"] is None
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["intento"] == 2
        assert pasos["clasificacion"]["error"]["codigo"] == "proveedor_error_servidor"
        assert pasos["clasificacion"]["error"]["transitorio"] is True
        assert pasos["clasificacion"]["resultado"] is None
        eventos = _eventos(client, legajo_id)
        assert [e["tipo_evento"] for e in eventos].count("reintento_programado") == 1
        assert [e["tipo_evento"] for e in eventos].count("paso_fallido") == 1
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        assert proveedor.llamadas_por_operacion[("clasificar", sha)] == 2


@pytest.mark.parametrize(
    ("error", "codigo"),
    [
        (
            ErrorProveedor(
                "El Proveedor rechazó la solicitud (HTTP 400).",
                codigo="proveedor_solicitud_invalida",
                transitorio=False,
                cobro_confirmado=False,
            ),
            "proveedor_solicitud_invalida",
        ),
        (
            ErrorProveedor(
                "El Proveedor devolvió una respuesta inválida.",
                codigo="respuesta_invalida",
                transitorio=False,
                cobro_confirmado=True,
            ),
            "respuesta_invalida",
        ),
    ],
)
def test_error_permanente_no_reintenta_y_conserva_clasificacion_p3(
    pg_url: str, tmp_path: Path, error: ErrorProveedor, codigo: str
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    proveedor = _proveedor_con_errores(gt, {sha: error})
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    worker = crear_worker(
        app,
        reloj,
        max_intentos_paso=5,
        backoff_base_segundos=1,
        backoff_tope_segundos=60,
        azar=_uniform_mitad,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        resultado = worker.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        assert worker.trabajar_una_vez() is None
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == codigo
        assert len(tarea["intentos"]) == 1
        intento = tarea["intentos"][0]
        assert intento["estado"] == "fallido"
        assert intento["resultado"] == "error_permanente"
        assert intento["error_codigo"] == codigo
        assert intento["disponible_en"] is None
        assert intento["paso"] == "clasificacion"
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["intento"] == 1
        assert pasos["clasificacion"]["error"]["codigo"] == codigo
        assert pasos["clasificacion"]["error"]["transitorio"] is False
        assert pasos["clasificacion"]["error"]["cobro_confirmado"] is error.cobro_confirmado
        eventos = _eventos(client, legajo_id)
        assert "reintento_programado" not in [e["tipo_evento"] for e in eventos]
        assert [e["tipo_evento"] for e in eventos].count("paso_fallido") == 1
        assert proveedor.llamadas_por_operacion[("clasificar", sha)] == 1


def test_error_de_validacion_de_dominio_tampoco_se_reintenta(
    pg_url: str, tmp_path: Path
) -> None:
    from docagent.dominio import ErrorValidacionDominio
    from docagent.proveedores import (
        DocumentoEntrada,
        PropuestaClasificacion,
        Resultado,
    )

    class ProveedorErrorDominio(ProveedorFalsoControlado):
        def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
            raise ErrorValidacionDominio(
                "Documento inválido sintético.", codigo="validacion_dominio"
            )

    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    proveedor = ProveedorErrorDominio(fixtures=fx_prov)
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    worker = crear_worker(app, reloj, max_intentos_paso=5)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)
        resultado = worker.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "validacion_dominio"
        assert tarea["intentos"][0]["resultado"] == "error_permanente"
        assert tarea["intentos"][0]["error_codigo"] == "validacion_dominio"


def test_backoff_persistente_sobrevive_reinicio_y_otro_worker_no_toma_antes(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    proveedor = _proveedor_con_errores(
        gt,
        {
            sha: [
                ErrorProveedor(
                    "timeout sintético",
                    codigo="proveedor_timeout",
                    transitorio=True,
                    cobro_confirmado=False,
                )
            ]
        },
    )
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    kwargs = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 8,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, dueno="worker-1", **kwargs)
    disponible_esperado = MOMENTO_FIJO + timedelta(seconds=4)

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)
        resultado = worker.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.EN_COLA
        assert resultado.disponible_en == disponible_esperado

        _esperar_hasta_algo = client.get(f"/api/legajos/{legajo_id}/ejecucion").json()
        tarea_id = int(_esperar_hasta_algo["tareas"][0]["id"])
        assert _esperar_hasta_algo["tareas"][0]["estado"] == "en_cola"

        # Otro worker del mismo proceso no toma la tarea antes del plazo.
        assert crear_worker(app, reloj, dueno="worker-otro", **kwargs).trabajar_una_vez() is None

        # Simula reinicio de worker: conexión, Procesador, Auditoría y Worker nuevos.
        servicios = app.state.servicios
        db_reinicio = crear_base_datos(pg_url)
        procesador_reinicio = Procesador(
            db=db_reinicio,
            auditoria=Auditoria(db_reinicio, reloj=reloj),
            proveedor=servicios.proveedor,
            reloj=reloj,
            data_dir=servicios.settings.data_dir,
            operador=servicios.settings.operador,
            ocr=servicios.ocr,
            config_reglas=servicios.config_reglas,
            presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
        )
        worker_reinicio = Worker(
            db=db_reinicio,
            procesador=procesador_reinicio,
            reloj=reloj,
            dueno="worker-reinicio",
            arriendo_segundos=30,
            heartbeat_segundos=10,
            heartbeat_automatico=False,
            politica_reintentos=PoliticaReintentos(
                max_intentos=5,
                base_segundos=8,
                tope_segundos=60,
                uniform=_uniform_mitad,
            ),
        )
        assert worker_reinicio.trabajar_una_vez() is None
        reloj.avanzar(3.9)
        assert worker_reinicio.trabajar_una_vez() is None
        reloj.avanzar(0.1)
        resultado_reinicio = worker_reinicio.trabajar_una_vez()
        assert resultado_reinicio is not None
        assert resultado_reinicio.tarea_id == tarea_id
        assert resultado_reinicio.estado is EstadoTarea.COMPLETADA
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "listo_para_aprobacion"
        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "completada"
        assert tarea["intentos"][0]["disponible_en"].startswith(
            disponible_esperado.isoformat()[:19]
        )


def test_dos_tareas_una_espera_y_otra_avanza(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    sha = _primer_sha(gt)

    class PrimerTimeoutControlado(ProveedorFalsoControlado):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            self._fallado = False

        def clasificar(self, documento: Any) -> Any:
            self._registrar_operacion("clasificar", str(documento.sha256))
            if not self._fallado and str(documento.sha256) == sha:
                self._fallado = True
                raise ErrorFalloSimulado(
                    "timeout sintético", codigo="proveedor_timeout", transitorio=True
                )
            return super().clasificar(documento)

    proveedor = PrimerTimeoutControlado(fixtures=fx_prov)
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    kwargs = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 20,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    worker = crear_worker(app, reloj, **kwargs)

    with TestClient(app) as client:
        legajo_uno = subir_legajo_durable(client, gt)
        respuestas_uno: list[Any] = []
        hilo_uno = _post_en_hilo(client, legajo_uno, respuestas_uno)
        _esperar_tareas(client, legajo_uno)
        legajo_dos = subir_legajo_durable(client, gt)
        respuestas_dos: list[Any] = []
        hilo_dos = _post_en_hilo(client, legajo_dos, respuestas_dos)
        _esperar_tareas(client, legajo_dos)

        # La primera tarea falla con timeout (intento 1) y queda esperando 10 s.
        resultado_uno = worker.trabajar_una_vez()
        assert resultado_uno is not None
        assert resultado_uno.estado is EstadoTarea.EN_COLA
        assert resultado_uno.disponible_en == MOMENTO_FIJO + timedelta(seconds=10)
        tarea_uno = _tareas(client, legajo_uno)[0]
        assert tarea_uno["estado"] == "en_cola"

        # La segunda tarea avanza y completa mientras la primera espera.
        resultado_dos = worker.trabajar_una_vez()
        assert resultado_dos is not None
        assert resultado_dos.legajo_id == legajo_dos
        assert resultado_dos.estado is EstadoTarea.COMPLETADA
        assert _tareas(client, legajo_uno)[0]["estado"] == "en_cola"
        assert _tareas(client, legajo_dos)[0]["estado"] == "completada"
        hilo_dos.join(timeout=30)
        assert respuestas_dos[0].status_code == 200
        assert respuestas_dos[0].json()["estado"] == "listo_para_aprobacion"
        assert hilo_uno.is_alive()

        reloj.avanzar(10)
        resultado_uno_ok = worker.trabajar_una_vez()
        assert resultado_uno_ok is not None
        assert resultado_uno_ok.legajo_id == legajo_uno
        assert resultado_uno_ok.estado is EstadoTarea.COMPLETADA
        hilo_uno.join(timeout=30)
        assert respuestas_uno[0].status_code == 200
        assert respuestas_uno[0].json()["estado"] == "listo_para_aprobacion"
        assert [
            (i["numero"], i["resultado"]) for i in _tareas(client, legajo_uno)[0]["intentos"]
        ] == [(1, "error_transitorio"), (2, "completado")]


def test_abandonado_por_arriendo_cuenta_para_el_maximo_y_no_reejecuta(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    entrada = threading.Event()
    liberar = threading.Event()
    estado = {"pausado": False}
    bloqueo = threading.Lock()

    def al_clasificar(_operacion: str, sha_doc: str) -> None:
        if sha_doc != sha:
            return
        with bloqueo:
            primero = not estado["pausado"]
            estado["pausado"] = True
        if primero:
            entrada.set()
            assert liberar.wait(timeout=30)

    proveedor = _proveedor_con_errores(gt, {}, al_clasificar=al_clasificar)
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    kwargs = {
        "max_intentos_paso": 1,
        "backoff_base_segundos": 1,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
            **kwargs,
        )
        resultados1: list[Any] = []
        hilo_worker1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        hilo_worker1.start()
        assert entrada.wait(timeout=30)
        assert _pasos(client, legajo_id)["clasificacion"]["estado"] == "en_curso"
        assert _pasos(client, legajo_id)["clasificacion"]["intento"] == 1

        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
            **kwargs,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.FALLIDA
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "intentos_agotados"
        assert tarea["epoca"] == 2
        assert [
            (i["numero"], i["estado"], i["resultado"], i["paso"], i["error_codigo"])
            for i in tarea["intentos"]
        ] == [
            (1, "abandonado", "abandonado", "clasificacion", None),
            (2, "fallido", "intentos_agotados", "clasificacion", "intentos_agotados"),
        ]
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["intento"] == 1
        assert pasos["clasificacion"]["error"]["codigo"] == "intentos_agotados"
        assert proveedor.llamadas_por_operacion.get(("clasificar", sha)) == 1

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
        liberar.set()
        hilo_worker1.join(timeout=30)
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        assert _snapshot() == antes
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_abandonado_antes_de_iniciar_paso_en_ventana_de_crasp_cuenta_para_el_maximo(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    proveedor = ProveedorFalsoControlado(fixtures=fx_prov)
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    servicios = app.state.servicios

    class CrashSimulado(BaseException):
        """Simula la muerte del proceso worker (no es un error de dominio)."""

    class ProcesadorCrasheaAntesDeIniciarPaso(Procesador):
        def ejecutar_paso(
            self,
            legajo_id: str,
            paso: Any,
            *,
            al_confirmar: Any = None,
            al_iniciar: Any = None,
        ) -> None:
            raise CrashSimulado()

    procesador_crashea = ProcesadorCrasheaAntesDeIniciarPaso(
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
    politica = PoliticaReintentos(
        max_intentos=2,
        base_segundos=1,
        tope_segundos=60,
        uniform=_uniform_mitad,
    )
    worker_crashea = Worker(
        db=servicios.db,
        procesador=procesador_crashea,
        reloj=reloj,
        dueno="worker-crashea",
        arriendo_segundos=30,
        heartbeat_segundos=10,
        heartbeat_automatico=False,
        politica_reintentos=politica,
    )

    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        # Primer crash: quedó asociado el Paso a la tarea, pero ejecutar_paso
        # nunca llegó a incrementar pasos.intento.
        with pytest.raises(CrashSimulado):
            worker_crashea.trabajar_una_vez()
        tarea_antes = _tareas(client, legajo_id)[0]
        assert tarea_antes["estado"] == "ejecutando"
        assert tarea_antes["intentos"][0]["estado"] == "ejecutando"
        assert tarea_antes["intentos"][0]["paso"] == "clasificacion"
        pasos_antes = _pasos(client, legajo_id)
        assert pasos_antes["clasificacion"]["estado"] == "pendiente"
        assert pasos_antes["clasificacion"]["intento"] == 0

        # Al reclamar, el intento abandonado consume un cupo (1 de 2) y el
        # segundo crash vuelve a caer en la misma ventana.
        reloj.avanzar(31)
        with pytest.raises(CrashSimulado):
            worker_crashea.trabajar_una_vez()
        pasos_segundo = _pasos(client, legajo_id)
        assert pasos_segundo["clasificacion"]["intento"] == 1
        assert len(_tareas(client, legajo_id)[0]["intentos"]) == 2

        # Tercer reclamo: el Paso ya agotó el máximo (2) y no se reejecuta.
        reloj.avanzar(31)
        worker_final = crear_worker(
            app,
            reloj,
            dueno="worker-final",
            max_intentos_paso=2,
            backoff_base_segundos=1,
            backoff_tope_segundos=60,
            azar=_uniform_mitad,
        )
        resultado = worker_final.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.FALLIDA
        assert worker_final.trabajar_una_vez() is None
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "fallida"
        assert tarea["causa"] == "intentos_agotados"
        assert [
            (i["numero"], i["estado"], i["resultado"], i["paso"], i["error_codigo"])
            for i in tarea["intentos"]
        ] == [
            (1, "abandonado", "abandonado", "clasificacion", None),
            (2, "abandonado", "abandonado", "clasificacion", None),
            (3, "fallido", "intentos_agotados", "clasificacion", "intentos_agotados"),
        ]
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["intento"] == 2
        assert pasos["clasificacion"]["error"]["codigo"] == "intentos_agotados"
        assert pasos["clasificacion"]["resultado"] is None
        assert proveedor.llamadas_por_operacion == {}
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_presupuesto_excedido_deja_tarea_presupuesto_agotado_sin_reintento(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    sha = _primer_sha(gt)
    proveedor = _proveedor_con_errores(gt, {sha: ErrorPresupuestoExcedido()})
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, reloj=reloj, proveedor=proveedor, espera_segundos=30
    )
    worker = crear_worker(
        app,
        reloj,
        max_intentos_paso=5,
        backoff_base_segundos=1,
        backoff_tope_segundos=60,
        azar=random.Random(7).uniform,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(client, legajo_id, respuestas)
        _esperar_tareas(client, legajo_id)

        resultado = worker.trabajar_una_vez()
        assert resultado is not None
        assert resultado.estado is EstadoTarea.PRESUPUESTO_AGOTADO
        assert worker.trabajar_una_vez() is None
        hilo_post.join(timeout=30)
        assert respuestas[0].status_code == 200, respuestas[0].text
        assert respuestas[0].json()["estado"] == "error_procesamiento"

        tarea = _tareas(client, legajo_id)[0]
        assert tarea["estado"] == "presupuesto_agotado"
        assert tarea["causa"] == "presupuesto_excedido"
        assert len(tarea["intentos"]) == 1
        intento = tarea["intentos"][0]
        assert intento["estado"] == "fallido"
        assert intento["resultado"] == "presupuesto_agotado"
        assert intento["error_codigo"] == "presupuesto_excedido"
        assert intento["disponible_en"] is None
        assert intento["paso"] == "clasificacion"
        pasos = _pasos(client, legajo_id)
        assert pasos["clasificacion"]["estado"] == "fallido"
        assert pasos["clasificacion"]["intento"] == 1
        assert pasos["clasificacion"]["error"]["codigo"] == "presupuesto_excedido"
        assert pasos["clasificacion"]["error"]["transitorio"] is False
        assert pasos["clasificacion"]["error"]["cobro_confirmado"] is False
        eventos = _eventos(client, legajo_id)
        assert "reintento_programado" not in [e["tipo_evento"] for e in eventos]
        assert [e["tipo_evento"] for e in eventos].count("paso_fallido") == 1
        assert proveedor.llamadas_por_operacion[("clasificar", sha)] == 1
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
