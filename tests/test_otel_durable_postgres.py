"""Propagación OTel/W3C en el modo durable (PostgreSQL real, ticket 20)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from ayudas_durable import (
    ProveedorFalsoControlado,
    RelojControlable,
    WorkerEnHilo,
    crear_app_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_recepcion import MOMENTO_FIJO
from ayudas_verificacion import fixtures_para_gt, gt_limpio, mutar_campo
from docagent.api.dependencias import crear_procesador, crear_revisor
from docagent.auditoria import Auditoria
from docagent.contrato import ConvertidorPdfFalso, ErrorConversionPdf
from docagent.db import crear_base_datos
from docagent.durable import Worker
from docagent.durable.orquestador import encolar_procesamiento
from docagent.durable.reintentos import PoliticaReintentos
from docagent.observabilidad import (
    GENAI_ATRIBUTOS_RECOMENDADOS,
    GENAI_ATRIBUTOS_REQUERIDOS,
    SPAN_GENAI_INFERENCE,
    crear_trazador,
)
from docagent.pipeline import Procesador
from docagent.pipeline.entradas import VERSION_GENERACION
from docagent.proveedores import ErrorProveedor

pytestmark = pytest.mark.postgres


class RegistroActivo(SpanProcessor):
    """Registra spans abiertos para verificar que no queden spans de intento/Paso."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._activos: dict[int, str] = {}
        self._tocados: list[tuple[int, str, bool]] = []

    def on_start(
        self, span: Span, parent_context: Context | None = None
    ) -> None:
        del parent_context
        with self._lock:
            self._activos[span.get_span_context().span_id] = span.name

    def on_end(self, span: ReadableSpan) -> None:
        with self._lock:
            self._activos.pop(span.context.span_id, None)
            self._tocados.append((span.context.span_id, span.name, True))

    def nombres_activos(self) -> list[str]:
        with self._lock:
            return sorted(self._activos.values())


def _provider_aislado() -> tuple[TracerProvider, InMemorySpanExporter, RegistroActivo]:
    exportador = InMemorySpanExporter()
    activo = RegistroActivo()
    provider = TracerProvider()
    provider.add_span_processor(activo)
    provider.add_span_processor(SimpleSpanProcessor(exportador))
    return provider, exportador, activo


def _uniform_mitad(a: float, b: float) -> float:
    return (a + b) / 2.0


def _span_por_nombre(
    spans: Sequence[ReadableSpan], nombre: str, *, trace_id: int | None = None
) -> list[ReadableSpan]:
    return [
        span
        for span in spans
        if span.name == nombre and (trace_id is None or span.context.trace_id == trace_id)
    ]


def _spans_intento(
    spans: Sequence[ReadableSpan], *, tipo: str, trace_id: int | None = None
) -> list[ReadableSpan]:
    return [
        span
        for span in _span_por_nombre(spans, "docagent.tarea.intento", trace_id=trace_id)
        if span.attributes is not None
        and span.attributes.get("docagent.tipo_tarea") == tipo
    ]


def _esperar_tareas(client: TestClient, legajo_id: str) -> None:
    esperar_hasta(
        lambda: len(
            client.get(f"/api/legajos/{legajo_id}/ejecucion").json()["tareas"]
        )
        >= 1
    )


def _post_en_hilo(client: TestClient, ruta: str, salida: list[Any]) -> threading.Thread:
    def _post() -> None:
        salida.append(client.post(ruta))

    hilo = threading.Thread(target=_post)
    hilo.start()
    return hilo


def _campos_trazas(db: Any, legajo_id: str) -> dict[str, list[dict[str, Any]]]:
    with db.lectura() as con:
        filas = con.execute(
            "SELECT id, traceparent, tracestate, origen, creado_en FROM trazas_legajo "
            "WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
    return {
        "trazas": [dict(fila) for fila in filas],
    }


def test_carrier_w3c_persistido_y_retry_con_nuevo_provider_comparte_traza_y_links(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    sha = str(gt["documentos"][0]["sha256"])
    proveedor = ProveedorFalsoControlado(
        fixtures=fx_prov,
        errores={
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
    provider1, exportador1, activo1 = _provider_aislado()
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        reloj=reloj,
        proveedor=proveedor,
        espera_segundos=30,
        tracer_provider=provider1,
    )
    kwargs: dict[str, Any] = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 1,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        respuestas: list[Any] = []
        hilo_post = _post_en_hilo(
            client, f"/api/legajos/{legajo_id}/procesar", respuestas
        )
        _esperar_tareas(client, legajo_id)
        worker1 = crear_worker(app, reloj, dueno="worker-1", **kwargs)
        resultado1 = worker1.trabajar_una_vez()
        assert resultado1 is not None
        assert resultado1.reintento_programado is True
        assert resultado1.disponible_en == MOMENTO_FIJO + timedelta(seconds=0.5)

        db = app.state.servicios.db
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert len(trazas) == 1
        assert trazas[0]["origen"] == "procesar"
        assert trazas[0]["tracestate"] is None
        partes = str(trazas[0]["traceparent"]).split("-")
        assert len(partes) == 4
        trace_a = partes[1]
        api_span_id = partes[2]
        assert len(trace_a) == 32 and len(api_span_id) == 16

        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT id, numero, estado, trace_id, span_id, resultado "
                    "FROM intentos_tarea ORDER BY numero ASC"
                ).fetchall()
            ]
        assert [(i["numero"], i["estado"], i["trace_id"]) for i in intentos] == [
            (1, "fallido", trace_a)
        ]
        span1 = str(intentos[0]["span_id"])
        assert len(span1) == 16 and span1 != api_span_id

        assert not [
            nombre
            for nombre in activo1.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]
        terminados1 = list(exportador1.get_finished_spans())
        intentos_span1 = _spans_intento(terminados1, tipo="procesar_legajo")
        assert len(intentos_span1) == 1
        span_intento1 = intentos_span1[0]
        assert f"{span_intento1.context.trace_id:032x}" == trace_a
        assert f"{span_intento1.context.span_id:016x}" == span1
        assert span_intento1.parent is not None
        assert f"{span_intento1.parent.span_id:016x}" == api_span_id
        assert not span_intento1.links
        assert span_intento1.attributes is not None
        assert span_intento1.attributes["docagent.legajo_id"] == legajo_id
        assert span_intento1.attributes["docagent.intento_numero"] == 1
        assert span_intento1.attributes["docagent.arriendo_epoca"] == 1
        assert span_intento1.attributes["docagent.presupuesto_limite_usd"] == 0.25
        assert span_intento1.attributes["docagent.contexto_padre_origen"] == "procesar"

        pasos1 = _span_por_nombre(terminados1, "docagent.paso.clasificacion")
        assert len(pasos1) == 1
        paso_clas1 = pasos1[0]
        assert f"{paso_clas1.context.trace_id:032x}" == trace_a
        assert paso_clas1.parent is not None
        assert f"{paso_clas1.parent.span_id:016x}" == span1
        assert paso_clas1.attributes is not None
        assert paso_clas1.attributes["docagent.paso"] == "clasificacion"
        assert paso_clas1.attributes["docagent.legajo_id"] == legajo_id
        assert paso_clas1.attributes["docagent.tarea_id"] == resultado1.tarea_id
        assert len(str(paso_clas1.attributes["docagent.checkpoint_hash"])) == 64
        assert paso_clas1.attributes["docagent.checkpoint_version"] == "clasificacion@1"
        assert paso_clas1.attributes["docagent.paso_intento"] == 1
        assert paso_clas1.attributes["error.type"] == "proveedor_timeout"
        genai1 = _span_por_nombre(terminados1, SPAN_GENAI_INFERENCE)
        assert genai1
        for span_genai1 in genai1:
            assert span_genai1.attributes is not None
            assert span_genai1.attributes["docagent.intento_numero"] == 1
            assert span_genai1.attributes["docagent.paso"] == "clasificacion"
            assert span_genai1.attributes["docagent.paso_intento"] == 1
            assert span_genai1.attributes["error.type"] == "proveedor_timeout"

        # Backoff: ningún span de intento/Paso abierto; el POST sigue esperando.
        assert hilo_post.is_alive()
        reloj.avanzar(1)
        provider2, exportador2, activo2 = _provider_aislado()
        trazador2 = crear_trazador(
            app.state.servicios.settings, componente="worker", tracer_provider=provider2
        )
        # Reinicio de proceso: conexión, Auditoría, Procesador, Worker y
        # TracerProvider nuevos (sin contextvars OTel en memoria del primero).
        servicios_reinicio = app.state.servicios
        db_reinicio = crear_base_datos(servicios_reinicio.settings.db_url)
        procesador_reinicio = Procesador(
            db=db_reinicio,
            auditoria=Auditoria(db_reinicio, reloj=reloj),
            proveedor=servicios_reinicio.proveedor,
            reloj=reloj,
            data_dir=servicios_reinicio.settings.data_dir,
            operador=servicios_reinicio.settings.operador,
            ocr=servicios_reinicio.ocr,
            config_reglas=servicios_reinicio.config_reglas,
            presupuesto_usd_legajo=servicios_reinicio.settings.presupuesto_usd_legajo,
        )
        worker2 = Worker(
            db=db_reinicio,
            procesador=procesador_reinicio,
            reloj=reloj,
            dueno="worker-2",
            arriendo_segundos=30.0,
            heartbeat_segundos=10.0,
            heartbeat_automatico=False,
            politica_reintentos=PoliticaReintentos(
                max_intentos=5,
                base_segundos=1,
                tope_segundos=60,
                uniform=_uniform_mitad,
            ),
            trazador=trazador2,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is not None
        assert resultado2.estado.value == "completada"
        hilo_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 200
        cuerpo = respuestas[0].json()
        assert cuerpo["estado"] == "listo_para_aprobacion"

        assert not [
            nombre
            for nombre in activo2.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]
        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT id, numero, estado, trace_id, span_id, resultado "
                    "FROM intentos_tarea ORDER BY numero ASC"
                ).fetchall()
            ]
        assert [(i["numero"], i["estado"], i["trace_id"]) for i in intentos] == [
            (1, "fallido", trace_a),
            (2, "completado", trace_a),
        ]
        span2 = str(intentos[1]["span_id"])
        assert span2 != span1 and len(span2) == 16

        terminados2 = list(exportador2.get_finished_spans())
        intentos_span2 = _spans_intento(terminados2, tipo="procesar_legajo")
        assert len(intentos_span2) == 1
        span_intento2 = intentos_span2[0]
        assert f"{span_intento2.context.trace_id:032x}" == trace_a
        assert f"{span_intento2.context.span_id:016x}" == span2
        assert span_intento2.parent is not None
        assert f"{span_intento2.parent.span_id:016x}" == api_span_id
        assert len(span_intento2.links) == 1
        enlace = span_intento2.links[0]
        assert f"{enlace.context.trace_id:032x}" == trace_a
        assert f"{enlace.context.span_id:016x}" == span1
        assert enlace.attributes == {"docagent.enlace": "intento_anterior"}

        nombres_pasos2 = {
            span.name
            for span in terminados2
            if span.name.startswith("docagent.paso.")
        }
        assert nombres_pasos2 == {
            "docagent.paso.clasificacion",
            "docagent.paso.extraccion",
            "docagent.paso.verificacion",
        }
        expected_paso_intento = {
            "clasificacion": 2,
            "extraccion": 1,
            "verificacion": 1,
        }
        for span_paso in terminados2:
            if not span_paso.name.startswith("docagent.paso."):
                continue
            assert f"{span_paso.context.trace_id:032x}" == trace_a
            assert span_paso.parent is not None
            assert f"{span_paso.parent.span_id:016x}" == span2
            assert span_paso.attributes is not None
            paso_nombre = span_paso.name.removeprefix("docagent.paso.")
            assert span_paso.attributes["docagent.paso"] == paso_nombre
            assert span_paso.attributes["docagent.legajo_id"] == legajo_id
            assert span_paso.attributes["docagent.intento_numero"] == 2
            assert span_paso.attributes["docagent.presupuesto_limite_usd"] == 0.25
            assert "docagent.checkpoint_hash" in span_paso.attributes
            assert (
                span_paso.attributes["docagent.paso_intento"]
                == expected_paso_intento[paso_nombre]
            )
        genai2 = _span_por_nombre(terminados2, SPAN_GENAI_INFERENCE)
        assert genai2
        pasos_con_genai: set[str] = set()
        for span_genai2 in genai2:
            assert span_genai2.attributes is not None
            assert span_genai2.attributes["docagent.intento_numero"] == 2
            paso_genai = str(span_genai2.attributes["docagent.paso"])
            assert (
                span_genai2.attributes["docagent.paso_intento"]
                == expected_paso_intento[paso_genai]
            )
            pasos_con_genai.add(paso_genai)
        assert pasos_con_genai == {"clasificacion", "extraccion"}

        # Auditoría y uso de P3 con el trace_id real del intento; cadena íntegra.
        with db.lectura() as con:
            trazas_uso = {
                str(fila["trace_id"])
                for fila in con.execute(
                    "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
                if fila["trace_id"] is not None
            }
        assert trazas_uso == {trace_a}
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        for tipo in (
            "reintento_programado",
            "paso_iniciado",
            "documento_clasificado",
            "documento_extraido",
            "paso_completado",
        ):
            del_tipo = [e for e in eventos if e["tipo_evento"] == tipo]
            assert del_tipo, tipo
            assert all(e["payload"].get("trace_id") == trace_a for e in del_tipo), tipo

        # El span HTTP de la API es el span real del carrier persistido.
        terminados1_tras_fin = list(exportador1.get_finished_spans())
        http_post = [
            span
            for span in terminados1_tras_fin
            if span.name == "docagent.http.request"
            and span.attributes is not None
            and span.attributes.get("http.route") == "/api/legajos/{legajo_id}/procesar"
            and span.attributes.get("http.response.status_code") == 200
        ]
        assert len(http_post) == 1
        assert f"{http_post[0].context.trace_id:032x}" == trace_a
        assert f"{http_post[0].context.span_id:016x}" == api_span_id
        assert http_post[0].attributes is not None
        assert http_post[0].attributes["http.request.method"] == "POST"


def _spans_http(spans: Sequence[ReadableSpan], ruta: str) -> list[ReadableSpan]:
    return [
        span
        for span in spans
        if span.name == "docagent.http.request"
        and span.attributes is not None
        and span.attributes.get("http.route") == ruta
        and span.attributes.get("http.response.status_code") in (200, 201)
    ]


def _claves_genai(atributos: dict[str, Any]) -> set[str]:
    return {clave for clave in atributos if clave.startswith("gen_ai.")}


def test_flujo_completo_otel_mismo_trace_en_api_worker_aprobacion_y_generacion(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    provider, exportador, activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            proc = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert proc.status_code == 200, proc.text
        assert proc.json()["estado"] == "listo_para_aprobacion"
        db = app.state.servicios.db
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar"]
        tp_proc = str(trazas[0]["traceparent"])
        trace_a = tp_proc.split("-")[1]
        api_proc_span = tp_proc.split("-")[2]
        assert trazas[0]["tracestate"] is None

        aprob = client.post(
            f"/api/legajos/{legajo_id}/aprobar",
            headers={"traceparent": tp_proc},
        )
        assert aprob.status_code == 200, aprob.text
        assert aprob.json()["estado"] == "aprobado"
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar"]
        tp_aprob = str(trazas[1]["traceparent"])
        assert tp_aprob.split("-")[1] == trace_a
        api_aprob_span = tp_aprob.split("-")[2]
        assert api_aprob_span != api_proc_span
        assert trazas[1]["tracestate"] is None

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            gen = client.post(
                f"/api/legajos/{legajo_id}/contrato",
                headers={"traceparent": tp_aprob},
            )
        assert gen.status_code == 201, gen.text
        assert gen.json()["version"] == 1
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar", "contrato"]
        tp_contrato = str(trazas[2]["traceparent"])
        assert tp_contrato.split("-")[1] == trace_a
        api_contrato_span = tp_contrato.split("-")[2]
        assert api_contrato_span not in {api_proc_span, api_aprob_span}

        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT t.tipo, i.numero, i.estado, i.trace_id, i.span_id "
                    "FROM intentos_tarea i JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? ORDER BY t.id ASC, i.numero ASC",
                    (legajo_id,),
                ).fetchall()
            ]
        assert len(intentos) == 2
        assert all(str(intento["trace_id"]) == trace_a for intento in intentos)
        span_proc = str(intentos[0]["span_id"])
        span_gen = str(intentos[1]["span_id"])
        assert all(len(valor) == 16 for valor in (span_proc, span_gen))
        assert len({span_proc, span_gen}) == 2
        assert span_proc not in {api_proc_span, api_aprob_span, api_contrato_span}
        assert span_gen not in {
            span_proc,
            api_proc_span,
            api_aprob_span,
            api_contrato_span,
        }

        assert not [
            nombre
            for nombre in activo.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]
        spans = list(exportador.get_finished_spans())

        http_proc = _spans_http(spans, "/api/legajos/{legajo_id}/procesar")
        http_aprob = _spans_http(spans, "/api/legajos/{legajo_id}/aprobar")
        http_contrato = _spans_http(spans, "/api/legajos/{legajo_id}/contrato")
        assert len(http_proc) == 1 and len(http_aprob) == 1 and len(http_contrato) == 1
        assert f"{http_proc[0].context.span_id:016x}" == api_proc_span
        assert f"{http_aprob[0].context.span_id:016x}" == api_aprob_span
        assert f"{http_contrato[0].context.span_id:016x}" == api_contrato_span
        assert all(
            f"{span.context.trace_id:032x}" == trace_a
            for span in (http_proc[0], http_aprob[0], http_contrato[0])
        )
        assert http_aprob[0].parent is not None
        assert f"{http_aprob[0].parent.span_id:016x}" == api_proc_span
        assert http_contrato[0].parent is not None
        assert f"{http_contrato[0].parent.span_id:016x}" == api_aprob_span

        intentos_proc = _spans_intento(spans, tipo="procesar_legajo")
        intentos_gen = _spans_intento(spans, tipo="generar_contrato")
        assert len(intentos_proc) == 1 and len(intentos_gen) == 1
        assert f"{intentos_proc[0].context.span_id:016x}" == span_proc
        assert f"{intentos_gen[0].context.span_id:016x}" == span_gen
        assert intentos_proc[0].parent is not None
        assert f"{intentos_proc[0].parent.span_id:016x}" == api_proc_span
        assert intentos_gen[0].parent is not None
        assert f"{intentos_gen[0].parent.span_id:016x}" == api_proc_span
        assert not intentos_proc[0].links
        assert len(intentos_gen[0].links) == 1
        enlace_aprobacion = intentos_gen[0].links[0]
        assert f"{enlace_aprobacion.context.trace_id:032x}" == trace_a
        assert f"{enlace_aprobacion.context.span_id:016x}" == api_aprob_span
        assert enlace_aprobacion.attributes == {"docagent.enlace": "aprobacion"}

        pasos_proc = [
            span for span in spans if span.name.startswith("docagent.paso.")
            and span.name != "docagent.paso.generacion"
        ]
        assert {span.name for span in pasos_proc} == {
            "docagent.paso.clasificacion",
            "docagent.paso.extraccion",
            "docagent.paso.verificacion",
        }
        for span_paso in pasos_proc:
            assert f"{span_paso.context.trace_id:032x}" == trace_a
            assert span_paso.parent is not None
            assert f"{span_paso.parent.span_id:016x}" == span_proc
            assert span_paso.attributes is not None
            assert "docagent.checkpoint_hash" in span_paso.attributes
            assert "docagent.paso_intento" in span_paso.attributes
        pasos_gen = _span_por_nombre(spans, "docagent.paso.generacion")
        assert len(pasos_gen) == 1
        paso_gen = pasos_gen[0]
        assert f"{paso_gen.context.trace_id:032x}" == trace_a
        assert paso_gen.parent is not None
        assert f"{paso_gen.parent.span_id:016x}" == span_gen
        assert paso_gen.attributes is not None
        assert paso_gen.attributes["docagent.paso"] == "generacion"
        assert paso_gen.attributes["docagent.checkpoint_version"] == VERSION_GENERACION
        assert len(str(paso_gen.attributes["docagent.checkpoint_hash"])) == 64

        spans_genai = _span_por_nombre(spans, SPAN_GENAI_INFERENCE)
        assert spans_genai, "debe haber spans GenAI por cada llamada al Proveedor"
        ids_pasos = {
            span.context.span_id for span in (*pasos_proc, *pasos_gen)
        }
        for span_genai in spans_genai:
            assert f"{span_genai.context.trace_id:032x}" == trace_a
            assert span_genai.parent is not None
            assert span_genai.parent.span_id in ids_pasos
            assert span_genai.kind.name == "CLIENT"
            assert span_genai.attributes is not None
            atributos = dict(span_genai.attributes)
            for clave in GENAI_ATRIBUTOS_REQUERIDOS:
                assert clave in atributos and atributos[clave] not in (None, "")
            for clave in GENAI_ATRIBUTOS_RECOMENDADOS:
                assert clave in atributos
            assert _claves_genai(atributos) == {
                *GENAI_ATRIBUTOS_REQUERIDOS,
                *GENAI_ATRIBUTOS_RECOMENDADOS,
            }
            assert atributos["gen_ai.provider.name"] == "falso"
            assert atributos["docagent.legajo_id"] == legajo_id
            assert "docagent.tarea_id" in atributos
            assert "docagent.paso" in atributos
            assert "docagent.intento_numero" in atributos
            assert "docagent.presupuesto_limite_usd" in atributos
            assert atributos["docagent.captura_contenido"] == "NO_CONTENT"
            assert "gen_ai.conversation.id" not in atributos
            assert "error.type" not in atributos
            assert not span_genai.events

        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        por_tipo = {evento["tipo_evento"]: evento for evento in eventos}
        for tipo in ("legajo_aprobado", "contrato_generado", "procesamiento_iniciado"):
            assert por_tipo[tipo]["payload"]["trace_id"] == trace_a, tipo
        worker_events = [
            evento
            for evento in eventos
            if evento["payload"].get("trace_id") is not None
            and evento["tipo_evento"]
            in {
                "paso_iniciado",
                "paso_completado",
                "documento_clasificado",
                "documento_extraido",
                "reintento_programado",
            }
        ]
        assert worker_events
        assert all(
            evento["payload"]["trace_id"] == trace_a for evento in worker_events
        )
        with db.lectura() as con:
            trazas_uso = [
                str(fila["trace_id"])
                for fila in con.execute(
                    "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
            ]
        assert trazas_uso and set(trazas_uso) == {trace_a}


def test_generacion_mantiene_traza_legajo_y_enlaza_aprobacion_en_otra_traza(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    provider, exportador, activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            proc = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert proc.status_code == 200, proc.text
        db = app.state.servicios.db
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        tp_proc = str(trazas[0]["traceparent"])
        trace_a = tp_proc.split("-")[1]
        api_proc_span = tp_proc.split("-")[2]

        aprob = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprob.status_code == 200, aprob.text
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar"]
        tp_aprob = str(trazas[1]["traceparent"])
        trace_b = tp_aprob.split("-")[1]
        api_aprob_span = tp_aprob.split("-")[2]
        assert trace_b != trace_a
        assert api_aprob_span != api_proc_span

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            gen = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert gen.status_code == 201, gen.text
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar", "contrato"]
        tp_contrato = str(trazas[2]["traceparent"])
        assert tp_contrato.split("-")[1] not in {trace_a, trace_b}

        spans = list(exportador.get_finished_spans())
        intentos_gen = _spans_intento(spans, tipo="generar_contrato")
        assert len(intentos_gen) == 1
        span_gen = intentos_gen[0]
        assert f"{span_gen.context.trace_id:032x}" == trace_a
        assert span_gen.parent is not None
        assert f"{span_gen.parent.span_id:016x}" == api_proc_span
        assert len(span_gen.links) == 1
        enlace = span_gen.links[0]
        assert f"{enlace.context.trace_id:032x}" == trace_b
        assert f"{enlace.context.span_id:016x}" == api_aprob_span
        assert enlace.attributes == {"docagent.enlace": "aprobacion"}
        assert not [
            nombre
            for nombre in activo.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        contrato_evento = next(e for e in eventos if e["tipo_evento"] == "contrato_generado")
        assert contrato_evento["payload"]["trace_id"] == trace_a
        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT t.tipo, i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? ORDER BY t.id ASC, i.numero ASC",
                    (legajo_id,),
                ).fetchall()
            ]
        assert all(str(intento["trace_id"]) == trace_a for intento in intentos)


def test_procesar_repetido_no_duplica_traza_y_aprobar_sin_span_no_persiste(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    provider, _exportador, _activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        trazador = servicios.trazador
        assert trazador is not None
        span = trazador.iniciar_span("manual.encolar")
        assert span is not None
        with trazador.usar_span(span):
            tarea1, creada1 = encolar_procesamiento(servicios, legajo_id)
            tarea2, creada2 = encolar_procesamiento(servicios, legajo_id)
            ctx_span = span.get_span_context()
        trazador.cerrar_span(span)
        assert creada1 is True and creada2 is False
        assert tarea1.id == tarea2.id
        trazas = _campos_trazas(servicios.db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar"]
        partes = str(trazas[0]["traceparent"]).split("-")
        assert partes[1] == f"{ctx_span.trace_id:032x}"
        assert partes[2] == f"{ctx_span.span_id:016x}"

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            esperar_hasta(
                lambda: client.get(f"/api/legajos/{legajo_id}").json()["estado"]
                == "listo_para_aprobacion"
            )
        assert trazador.span_actual() is None
        snapshot = crear_revisor(servicios).aprobar_legajo(legajo_id)
        assert snapshot.version == 1
        trazas = _campos_trazas(servicios.db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar"]
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        aprobado_evento = next(e for e in eventos if e["tipo_evento"] == "legajo_aprobado")
        assert aprobado_evento["payload"]["trace_id"] is None


class _ExportadorCaido(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> Any:
        del spans
        raise RuntimeError("colector OTLP caído sintético")

    def shutdown(self) -> None:
        return None


def test_exportador_caido_no_cambia_el_resultado_de_dominio(
    pg_url: str, tmp_path: Path
) -> None:
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(_ExportadorCaido()))
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            proc = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert proc.status_code == 200, proc.text
        assert proc.json()["estado"] == "listo_para_aprobacion"
        assert all(
            paso["estado"] == "completado" for paso in proc.json()["pasos"]
        )
        aprob = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprob.status_code == 200, aprob.text
        assert aprob.json()["estado"] == "aprobado"
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            gen = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert gen.status_code == 201, gen.text
        assert gen.json()["version"] == 1
        assert client.get(f"/api/legajos/{legajo_id}").json()["estado"] == "contrato_generado"
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True
        descarga = client.get(f"/api/legajos/{legajo_id}/contrato/1/pdf")
        assert descarga.status_code == 200


def _valores_pii_sinteticos(gt: dict[str, Any]) -> list[str]:
    valores: set[str] = set()
    for campos in gt["campos"].values():
        for nombre in (
            "apellidos",
            "nombres",
            "trabajador_nombre",
            "empleador",
            "inmueble_domicilio",
            "trabajador_cuil",
            "numero_dni",
            "locador_nombre",
            "locatario_nombre",
            "domicilio",
            "ingreso_neto",
            "ingreso_declarado",
            "monto_alquiler",
        ):
            valor = campos.get(nombre)
            if isinstance(valor, str) and len(valor) >= 4:
                valores.add(valor)
    for evidencias in gt.get("evidencias", {}).values():
        for evidencia in evidencias.values():
            valor = evidencia.get("fragmento")
            if isinstance(valor, str) and len(valor) >= 4:
                valores.add(valor)
    return sorted(valores)


def _texto_spans(spans: Sequence[ReadableSpan]) -> str:
    partes: list[str] = []
    for span in spans:
        partes.append(span.name)
        partes.append(repr(dict(span.attributes or {})))
        partes.append(repr(span.status))
        partes.append(repr(span.events))
        partes.append(repr(span.links))
        if span.resource is not None:
            partes.append(repr(dict(span.resource.attributes)))
    return "\n".join(partes)


def test_privacidad_spans_logs_auditoria_y_uso_sin_pii_ni_contenido(
    pg_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clave_falsa = "clave-sintetica-que-no-debe-filtrarse-556677"
    monkeypatch.setenv("OPENCODE_API_KEY", clave_falsa)
    gt = gt_limpio()
    mutar_campo(gt, "contrato", "locador_nombre", "PII-SINTETICA-LOCADOR-777777")
    provider, exportador, _activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            proc = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert proc.status_code == 200, proc.text
        aprob = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprob.status_code == 200, aprob.text
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            gen = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert gen.status_code == 201, gen.text
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        integridad = client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()
        ejecucion = client.get(f"/api/legajos/{legajo_id}/ejecucion").text
        with app.state.servicios.db.lectura() as con:
            uso = [
                dict(fila)
                for fila in con.execute(
                    "SELECT * FROM uso_proveedor WHERE legajo_id = ?", (legajo_id,)
                ).fetchall()
            ]
    salida = capsys.readouterr()
    spans = list(exportador.get_finished_spans())
    assert integridad["valido"] is True
    texto_spans = _texto_spans(spans)
    texto_auditoria = repr(eventos)
    texto_uso = repr(uso)
    texto_logs = salida.out + salida.err
    textos = {
        "spans": texto_spans,
        "auditoria": texto_auditoria,
        "uso": texto_uso,
        "logs": texto_logs,
        "ejecucion": ejecucion,
    }
    valores = [
        *_valores_pii_sinteticos(gt),
        "PII-SINTETICA-LOCADOR-777777",
        clave_falsa,
    ]
    for nombre, texto in textos.items():
        for valor in valores:
            assert valor not in texto, f"PII/contenido filtrado en {nombre}: {valor!r}"

    genai = _span_por_nombre(spans, SPAN_GENAI_INFERENCE)
    assert genai
    for span in genai:
        assert span.attributes is not None
        for clave in span.attributes:
            assert clave not in {
                "gen_ai.prompt",
                "gen_ai.completion",
                "gen_ai.input.messages",
                "gen_ai.output.messages",
                "gen_ai.system_instructions",
                "gen_ai.conversation.id",
                "error.message",
            }
        assert not span.events
        assert span.status.status_code.name != "ERROR"


def test_carrier_invalido_o_ausente_abre_traza_nueva_valida_con_fallback(
    pg_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    gt = gt_limpio()
    provider, exportador, activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        db = app.state.servicios.db
        with db.transaccion() as con:
            con.execute(
                "INSERT INTO trazas_legajo (legajo_id, traceparent, tracestate, origen, "
                "creado_en) VALUES (?, ?, NULL, 'procesar', ?)",
                (legajo_id, "traceparent-invalido", MOMENTO_FIJO),
            )
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-fallback")):
            resp = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert resp.status_code == 200, resp.text
        assert resp.json()["estado"] == "listo_para_aprobacion"
        salida_fallback = capsys.readouterr()
        assert "otel_carrier_invalido_fallback" in (
            salida_fallback.out + salida_fallback.err
        )
        with db.lectura() as con:
            trazas = [
                dict(fila)
                for fila in con.execute(
                    "SELECT traceparent, origen FROM trazas_legajo WHERE legajo_id = ? "
                    "ORDER BY id ASC",
                    (legajo_id,),
                ).fetchall()
            ]
            intento = dict(
                con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
            )
        trace_nuevo = str(intento["trace_id"])
        assert len(trace_nuevo) == 32 and trace_nuevo != "0" * 32
        assert len(str(intento["span_id"])) == 16
        assert trazas[0] == {"traceparent": "traceparent-invalido", "origen": "procesar"}
        assert len(trazas) == 2
        partes_fallback = str(trazas[1]["traceparent"]).split("-")
        assert trazas[1]["origen"] == "procesar"
        assert partes_fallback[1] == trace_nuevo
        assert partes_fallback[2] == str(intento["span_id"])
        spans = list(exportador.get_finished_spans())
        intento_span = _spans_intento(spans, tipo="procesar_legajo")[0]
        assert f"{intento_span.context.trace_id:032x}" == trace_nuevo
        assert intento_span.parent is None
        assert intento_span.attributes is not None
        assert intento_span.attributes["docagent.traza_origen"] == "nueva"
        assert not [
            nombre
            for nombre in activo.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]

        # Sin ninguna fila de traza: el worker también abre una traza nueva válida.
        legajo_sin = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        assert servicios.trazador is not None
        assert servicios.trazador.span_actual() is None
        encolar_procesamiento(servicios, legajo_sin)
        resultado = crear_worker(app, reloj, dueno="worker-sin-carrier").trabajar_una_vez()
        assert resultado is not None and resultado.estado is not None
        assert resultado.estado.value == "completada"
        with servicios.db.lectura() as con:
            trazas_sin = [
                dict(fila)
                for fila in con.execute(
                    "SELECT traceparent, origen FROM trazas_legajo WHERE legajo_id = ?",
                    (legajo_sin,),
                ).fetchall()
            ]
            intento_sin = dict(
                con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ?",
                    (legajo_sin,),
                ).fetchone()
            )
        assert len(trazas_sin) == 1 and trazas_sin[0]["origen"] == "procesar"
        assert (
            str(trazas_sin[0]["traceparent"]).split("-")[1]
            == str(intento_sin["trace_id"])
        )
        assert (
            str(trazas_sin[0]["traceparent"]).split("-")[2]
            == str(intento_sin["span_id"])
        )
        assert len(str(intento_sin["trace_id"])) == 32
        assert str(intento_sin["trace_id"]) != "0" * 32
        assert len(str(intento_sin["span_id"])) == 16
        intento_spans = [
            span
            for span in exportador.get_finished_spans()
            if span.name == "docagent.tarea.intento"
            and span.attributes is not None
            and span.attributes.get("docagent.legajo_id") == legajo_sin
        ]
        assert len(intento_spans) == 1
        assert intento_spans[0].attributes is not None
        assert intento_spans[0].attributes["docagent.traza_origen"] == "nueva"


def test_api_tracestate_malformado_no_filtra_valor_ni_rompe_request_y_valido_se_persiste(
    pg_url: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    gt = gt_limpio()
    provider, exportador, _activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    caplog.set_level(logging.DEBUG)
    marcador = "SECRETO_MARCADOR_API_TRACESTATE_9911"
    trace_a = "abcdef0123456789abcdef0123456789"
    span_a = "0123456789abcdef"
    traceparent_a = f"00-{trace_a}-{span_a}-01"
    malformado = f"foo={marcador}=extra, bad"
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-tracestate-1")):
            resp = client.post(
                f"/api/legajos/{legajo_id}/procesar",
                headers={
                    "traceparent": traceparent_a,
                    "tracestate": malformado,
                },
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["estado"] == "listo_para_aprobacion"
        salida = capsys.readouterr()
        db = app.state.servicios.db
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert len(trazas) == 1
        assert trazas[0]["origen"] == "procesar"
        partes = str(trazas[0]["traceparent"]).split("-")
        assert partes[1] == trace_a
        assert partes[2] != span_a
        assert trazas[0]["tracestate"] is None
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        ejecucion = client.get(f"/api/legajos/{legajo_id}/ejecucion").text
        spans = list(exportador.get_finished_spans())
        textos = {
            "stdout": salida.out + salida.err,
            "caplog": caplog.text,
            "registros": "\n".join(repr(r.__dict__) for r in caplog.records),
            "spans": _texto_spans(spans),
            "auditoria": repr(eventos),
            "ejecucion": ejecucion,
        }
        for nombre, texto in textos.items():
            assert marcador not in texto, nombre
        intento_span = _spans_intento(spans, tipo="procesar_legajo")[0]
        assert f"{intento_span.context.trace_id:032x}" == trace_a

        # Un tracestate válido se conserva y se persiste con el carrier del Legajo.
        caplog.clear()
        trace_b = "11112222333344445555666677778888"
        span_b = "1111222233334444"
        traceparent_b = f"00-{trace_b}-{span_b}-01"
        legajo_valido = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-tracestate-2")):
            resp_valido = client.post(
                f"/api/legajos/{legajo_valido}/procesar",
                headers={
                    "traceparent": traceparent_b,
                    "tracestate": "vendor=valor, otro=abc",
                },
            )
        assert resp_valido.status_code == 200, resp_valido.text
        assert resp_valido.json()["estado"] == "listo_para_aprobacion"
        trazas_validas = _campos_trazas(db, legajo_valido)["trazas"]
        assert len(trazas_validas) == 1
        assert str(trazas_validas[0]["traceparent"]).split("-")[1] == trace_b
        tracestate_persistido = trazas_validas[0]["tracestate"]
        assert isinstance(tracestate_persistido, str)
        assert tracestate_persistido.replace(" ", "") == "vendor=valor,otro=abc"
        assert marcador not in (capsys.readouterr().out)
        assert marcador not in caplog.text


def test_fallback_persistido_se_comparte_en_reintento_reinicio_aprobacion_y_generacion(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    sha = str(gt["documentos"][0]["sha256"])
    proveedor = ProveedorFalsoControlado(
        fixtures=fx_prov,
        errores={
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
    provider1, _exportador1, activo1 = _provider_aislado()
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        reloj=reloj,
        proveedor=proveedor,
        espera_segundos=30,
        tracer_provider=provider1,
    )
    kwargs: dict[str, Any] = {
        "max_intentos_paso": 5,
        "backoff_base_segundos": 1,
        "backoff_tope_segundos": 60,
        "azar": _uniform_mitad,
    }
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        db = servicios.db
        encolar_procesamiento(servicios, legajo_id)
        assert _campos_trazas(db, legajo_id)["trazas"] == []

        worker1 = crear_worker(app, reloj, dueno="worker-1", **kwargs)
        resultado1 = worker1.trabajar_una_vez()
        assert resultado1 is not None and resultado1.reintento_programado is True
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert len(trazas) == 1 and trazas[0]["origen"] == "procesar"
        partes = str(trazas[0]["traceparent"]).split("-")
        trace_t = partes[1]
        carrier_span = partes[2]
        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? ORDER BY i.numero ASC",
                    (legajo_id,),
                ).fetchall()
            ]
        assert [(str(i["trace_id"]), str(i["span_id"])) for i in intentos] == [
            (trace_t, carrier_span)
        ]
        assert not [
            nombre
            for nombre in activo1.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]

        reloj.avanzar(1)
        provider2, exportador2, activo2 = _provider_aislado()
        trazador2 = crear_trazador(
            servicios.settings, componente="worker", tracer_provider=provider2
        )
        worker2 = crear_worker(app, reloj, dueno="worker-2", trazador=trazador2, **kwargs)
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None and resultado2.estado is not None
        assert resultado2.estado.value == "completada"
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar"]
        with db.lectura() as con:
            intentos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? ORDER BY i.numero ASC",
                    (legajo_id,),
                ).fetchall()
            ]
        assert [str(i["trace_id"]) for i in intentos] == [trace_t, trace_t]
        assert str(intentos[0]["span_id"]) == carrier_span
        assert str(intentos[1]["span_id"]) != carrier_span
        spans2 = list(exportador2.get_finished_spans())
        attempt2 = _spans_intento(spans2, tipo="procesar_legajo")[0]
        assert f"{attempt2.context.trace_id:032x}" == trace_t
        assert f"{attempt2.context.span_id:016x}" == str(intentos[1]["span_id"])
        assert attempt2.parent is not None
        assert f"{attempt2.parent.span_id:016x}" == carrier_span
        assert len(attempt2.links) == 1
        assert f"{attempt2.links[0].context.span_id:016x}" == carrier_span
        assert not [
            nombre
            for nombre in activo2.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]

        aprob = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprob.status_code == 200, aprob.text
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar"]
        tp_aprob = str(trazas[1]["traceparent"])
        trace_b = tp_aprob.split("-")[1]
        api_aprob_span = tp_aprob.split("-")[2]
        assert trace_b != trace_t

        with WorkerEnHilo(
            crear_worker(app, reloj, dueno="worker-gen", trazador=trazador2, **kwargs)
        ):
            gen = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert gen.status_code == 201, gen.text
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["procesar", "aprobar", "contrato"]
        assert [i for i in trazas if i["origen"] == "procesar"] == [trazas[0]]
        with db.lectura() as con:
            fila_gen = dict(
                con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? AND t.tipo = 'generar_contrato'",
                    (legajo_id,),
                ).fetchone()
            )
            uso_traces = {
                str(fila["trace_id"])
                for fila in con.execute(
                    "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
                if fila["trace_id"] is not None
            }
        assert str(fila_gen["trace_id"]) == trace_t
        assert str(fila_gen["span_id"]) != str(intentos[1]["span_id"])
        spans2 = list(exportador2.get_finished_spans())
        gen_attempt = _spans_intento(spans2, tipo="generar_contrato")[0]
        assert f"{gen_attempt.context.trace_id:032x}" == trace_t
        assert gen_attempt.parent is not None
        assert f"{gen_attempt.parent.span_id:016x}" == carrier_span
        assert len(gen_attempt.links) == 1
        enlace = gen_attempt.links[0]
        assert f"{enlace.context.trace_id:032x}" == trace_b
        assert f"{enlace.context.span_id:016x}" == api_aprob_span
        assert uso_traces == {trace_t}
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        contrato_evento = next(e for e in eventos if e["tipo_evento"] == "contrato_generado")
        assert contrato_evento["payload"]["trace_id"] == trace_t
        assert client.get(f"/api/legajos/{legajo_id}/auditoria/integridad").json()[
            "valido"
        ] is True


def test_generacion_sin_procesar_ignora_trazas_ajenas_y_persiste_fallback(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    provider, exportador, _activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        assert (
            crear_procesador(servicios).procesar(legajo_id).value
            == "listo_para_aprobacion"
        )
        assert crear_revisor(servicios).aprobar_legajo(legajo_id).version == 1
        db = servicios.db
        assert _campos_trazas(db, legajo_id)["trazas"] == []
        trace_f = "f" * 32
        span_f = "1" * 16
        with db.transaccion() as con:
            con.execute(
                "INSERT INTO trazas_legajo (legajo_id, traceparent, tracestate, origen, "
                "creado_en) VALUES (?, ?, NULL, 'aprobar', ?)",
                (legajo_id, f"00-{trace_f}-{span_f}-01", MOMENTO_FIJO),
            )
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            gen = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert gen.status_code == 201, gen.text
        trazas = _campos_trazas(db, legajo_id)["trazas"]
        assert [t["origen"] for t in trazas] == ["aprobar", "contrato", "procesar"]
        fallback = trazas[2]
        partes = str(fallback["traceparent"]).split("-")
        trace_t = partes[1]
        carrier_span = partes[2]
        trace_contrato = str(trazas[1]["traceparent"]).split("-")[1]
        assert trace_t not in {trace_f, trace_contrato}
        with db.lectura() as con:
            fila_gen = dict(
                con.execute(
                    "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
                    "JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? AND t.tipo = 'generar_contrato'",
                    (legajo_id,),
                ).fetchone()
            )
        assert str(fila_gen["trace_id"]) == trace_t
        assert str(fila_gen["span_id"]) == carrier_span
        spans = list(exportador.get_finished_spans())
        attempt = _spans_intento(spans, tipo="generar_contrato")[0]
        assert f"{attempt.context.trace_id:032x}" == trace_t
        assert attempt.parent is None
        assert len(attempt.links) == 1
        assert f"{attempt.links[0].context.trace_id:032x}" == trace_f
        assert f"{attempt.links[0].context.span_id:016x}" == span_f
        paso_gen = _span_por_nombre(spans, "docagent.paso.generacion")[0]
        assert f"{paso_gen.context.trace_id:032x}" == trace_t
        assert paso_gen.parent is not None
        assert f"{paso_gen.parent.span_id:016x}" == carrier_span


def test_paso_intento_en_generacion_es_consistente_tras_fallo_y_reintento(
    pg_url: str, tmp_path: Path
) -> None:
    class ConvertidorFallaUna(ConvertidorPdfFalso):
        def __init__(self) -> None:
            super().__init__()
            self._fallo = False

        def convertir(self, docx: bytes) -> bytes:
            if not self._fallo:
                self._fallo = True
                raise ErrorConversionPdf(
                    "Fallo sintético de conversión PDF.",
                    codigo="pdf_conversion_fallida",
                )
            return super().convertir(docx)

    gt = gt_limpio()
    provider, exportador, activo = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        tracer_provider=provider,
        convertidor_pdf=ConvertidorFallaUna(),
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            proc = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert proc.status_code == 200, proc.text
        assert proc.json()["estado"] == "listo_para_aprobacion"
        aprob = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprob.status_code == 200, aprob.text
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen-1")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen-2")):
            ok = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert ok.status_code == 201, ok.text
        spans = list(exportador.get_finished_spans())
        pasos_gen = _span_por_nombre(spans, "docagent.paso.generacion")
        assert len(pasos_gen) == 2
        por_intento = {
            int(span.attributes["docagent.paso_intento"]): span
            for span in pasos_gen
            if span.attributes is not None
            and "docagent.paso_intento" in span.attributes
        }
        assert set(por_intento) == {1, 2}
        assert por_intento[1].attributes is not None
        assert por_intento[2].attributes is not None
        assert por_intento[1].attributes["error.type"] == "pdf_conversion_fallida"
        assert por_intento[2].attributes["docagent.resultado"] == "completado"
        assert por_intento[1].context.trace_id == por_intento[2].context.trace_id
        with app.state.servicios.db.lectura() as con:
            intentos_gen = [
                dict(fila)
                for fila in con.execute(
                    "SELECT t.id AS tarea_id, i.id AS intento_id, i.trace_id, i.span_id "
                    "FROM intentos_tarea i JOIN tareas_durables t ON t.id = i.tarea_id "
                    "WHERE t.legajo_id = ? AND t.tipo = 'generar_contrato' "
                    "ORDER BY i.id ASC",
                    (legajo_id,),
                ).fetchall()
            ]
        assert len(intentos_gen) == 2
        assert intentos_gen[0]["tarea_id"] != intentos_gen[1]["tarea_id"]
        assert intentos_gen[0]["trace_id"] == intentos_gen[1]["trace_id"]
        por_span = {
            f"{span.context.span_id:016x}": span
            for span in _spans_intento(spans, tipo="generar_contrato")
        }
        span_gen1 = por_span[str(intentos_gen[0]["span_id"])]
        span_gen2 = por_span[str(intentos_gen[1]["span_id"])]
        enlaces_gen2 = [
            (
                f"{link.context.trace_id:032x}",
                f"{link.context.span_id:016x}",
                link.attributes,
            )
            for link in span_gen2.links
        ]
        assert (
            f"{span_gen1.context.trace_id:032x}",
            f"{span_gen1.context.span_id:016x}",
            {"docagent.enlace": "intento_anterior"},
        ) in enlaces_gen2
        assert not [
            nombre
            for nombre in activo.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]


def test_reintento_explicito_de_procesar_enlaza_intento_previo_del_mismo_legajo_y_tipo(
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
                ErrorProveedor(
                    "respuesta inválida sintética",
                    codigo="proveedor_solicitud_invalida",
                    transitorio=False,
                    cobro_confirmado=False,
                )
            ]
        },
    )
    provider, exportador, activo = _provider_aislado()
    reloj = RelojControlable()
    app, _p, _o, _reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        reloj=reloj,
        proveedor=proveedor,
        espera_segundos=30,
        tracer_provider=provider,
    )
    with TestClient(app) as client:
        legajo_a = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-a1")):
            falla_a = client.post(f"/api/legajos/{legajo_a}/procesar")
        assert falla_a.status_code == 200, falla_a.text
        assert falla_a.json()["estado"] == "error_procesamiento"
        legajo_b = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-b")):
            ok_b = client.post(f"/api/legajos/{legajo_b}/procesar")
        assert ok_b.status_code == 200, ok_b.text
        assert ok_b.json()["estado"] == "listo_para_aprobacion"
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-a2")):
            reintento_a = client.post(f"/api/legajos/{legajo_a}/procesar")
        assert reintento_a.status_code == 200, reintento_a.text
        assert reintento_a.json()["estado"] == "listo_para_aprobacion"
        db = app.state.servicios.db
        filas_por_legajo: dict[str, list[dict[str, Any]]] = {}
        with db.lectura() as con:
            for legajo_id in (legajo_a, legajo_b):
                filas_por_legajo[legajo_id] = [
                    dict(fila)
                    for fila in con.execute(
                        "SELECT t.id AS tarea_id, i.id AS intento_id, i.trace_id, i.span_id "
                        "FROM intentos_tarea i JOIN tareas_durables t ON t.id = i.tarea_id "
                        "WHERE t.legajo_id = ? AND t.tipo = 'procesar_legajo' "
                        "ORDER BY i.id ASC",
                        (legajo_id,),
                    ).fetchall()
                ]
        intentos_a = filas_por_legajo[legajo_a]
        intentos_b = filas_por_legajo[legajo_b]
        assert len(intentos_a) == 2 and len(intentos_b) == 1
        assert intentos_a[0]["tarea_id"] != intentos_a[1]["tarea_id"]
        assert intentos_a[0]["trace_id"] == intentos_a[1]["trace_id"]
        spans = list(exportador.get_finished_spans())
        por_span = {
            f"{span.context.span_id:016x}": span
            for span in _spans_intento(spans, tipo="procesar_legajo")
        }
        span_a1 = por_span[str(intentos_a[0]["span_id"])]
        span_a2 = por_span[str(intentos_a[1]["span_id"])]
        span_b = por_span[str(intentos_b[0]["span_id"])]
        enlaces_a2 = [
            (f"{link.context.trace_id:032x}", f"{link.context.span_id:016x}")
            for link in span_a2.links
        ]
        assert (
            f"{span_a1.context.trace_id:032x}",
            f"{span_a1.context.span_id:016x}",
        ) in enlaces_a2
        assert (
            f"{span_b.context.trace_id:032x}",
            f"{span_b.context.span_id:016x}",
        ) not in enlaces_a2
        assert len(span_a2.links) == 1
        assert not [
            nombre
            for nombre in activo.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]


def _procesador_con_proveedor(
    app: Any, reloj: RelojControlable, proveedor: Any
) -> Procesador:
    servicios = app.state.servicios
    return Procesador(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=proveedor,
        reloj=reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
    )


def test_worker_directo_con_tracer_provider_instrumenta_proveedor_sin_envolver(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    provider_api, exportador_api, _activo_api = _provider_aislado()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, gt=gt, tracer_provider=provider_api
    )
    base = ProveedorFalsoControlado(fixtures=fx_prov)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        encolar_procesamiento(servicios, legajo_id)
        provider_worker, exportador_worker, activo_worker = _provider_aislado()
        worker = Worker(
            db=servicios.db,
            procesador=_procesador_con_proveedor(app, reloj, base),
            reloj=reloj,
            dueno="worker-directo",
            heartbeat_automatico=False,
            tracer_provider=provider_worker,
        )
        resultado = worker.trabajar_una_vez()
        assert resultado is not None and resultado.estado is not None
        assert resultado.estado.value == "completada"
        assert (
            client.get(f"/api/legajos/{legajo_id}").json()["estado"]
            == "listo_para_aprobacion"
        )
        spans_worker = list(exportador_worker.get_finished_spans())
        genai = _span_por_nombre(spans_worker, SPAN_GENAI_INFERENCE)
        total_llamadas = sum(base.llamadas_por_operacion.values())
        assert total_llamadas > 0
        assert len(genai) == total_llamadas
        paso_ids = {
            span.context.span_id
            for span in (
                *_span_por_nombre(spans_worker, "docagent.paso.clasificacion"),
                *_span_por_nombre(spans_worker, "docagent.paso.extraccion"),
            )
        }
        for span_genai in genai:
            assert span_genai.kind.name == "CLIENT"
            assert span_genai.parent is not None
            assert span_genai.parent.span_id in paso_ids
            assert span_genai.attributes is not None
            for clave in GENAI_ATRIBUTOS_REQUERIDOS:
                assert clave in span_genai.attributes
            assert span_genai.attributes["docagent.captura_contenido"] == "NO_CONTENT"
            assert "gen_ai.conversation.id" not in span_genai.attributes
            assert span_genai.attributes["docagent.legajo_id"] == legajo_id
        assert not _span_por_nombre(
            list(exportador_api.get_finished_spans()), SPAN_GENAI_INFERENCE
        )
        with servicios.db.lectura() as con:
            reservas = [
                dict(fila)
                for fila in con.execute(
                    "SELECT estado FROM reservas_presupuesto WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
            ]
            usos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
            ]
        assert len(reservas) == total_llamadas
        assert all(reserva["estado"] == "liquidada" for reserva in reservas)
        assert usos
        assert all(str(uso["trace_id"]) == resultado.trace_id for uso in usos)
        assert not [
            nombre
            for nombre in activo_worker.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]


def test_worker_directo_reinstrumenta_proveedor_api_con_su_tracer_sin_duplicar(
    pg_url: str, tmp_path: Path
) -> None:
    from docagent.proveedores.instrumentacion import ProveedorConSpans

    gt = gt_limpio()
    fx_prov, _fx_ocr = fixtures_para_gt(gt)
    provider_api, exportador_api, _activo_api = _provider_aislado()
    base = ProveedorFalsoControlado(fixtures=fx_prov)
    app, _p, _o, reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        tracer_provider=provider_api,
        proveedor=base,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        assert isinstance(servicios.proveedor, ProveedorConSpans)
        encolar_procesamiento(servicios, legajo_id)
        provider_worker, exportador_worker, activo_worker = _provider_aislado()
        worker = Worker(
            db=servicios.db,
            procesador=_procesador_con_proveedor(
                app, reloj, servicios.proveedor
            ),
            reloj=reloj,
            dueno="worker-reinstrumentado",
            heartbeat_automatico=False,
            tracer_provider=provider_worker,
        )
        resultado = worker.trabajar_una_vez()
        assert resultado is not None and resultado.estado is not None
        assert resultado.estado.value == "completada"
        spans_worker = list(exportador_worker.get_finished_spans())
        genai_worker = _span_por_nombre(spans_worker, SPAN_GENAI_INFERENCE)
        total_llamadas = sum(base.llamadas_por_operacion.values())
        assert total_llamadas > 0
        assert len(genai_worker) == total_llamadas
        assert not _span_por_nombre(
            list(exportador_api.get_finished_spans()), SPAN_GENAI_INFERENCE
        )
        for span_genai in genai_worker:
            assert span_genai.attributes is not None
            assert span_genai.attributes["docagent.captura_contenido"] == "NO_CONTENT"
            assert span_genai.attributes["docagent.legajo_id"] == legajo_id
        with servicios.db.lectura() as con:
            reservas = [
                dict(fila)
                for fila in con.execute(
                    "SELECT estado FROM reservas_presupuesto WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
            ]
            usos = [
                dict(fila)
                for fila in con.execute(
                    "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchall()
            ]
        assert len(reservas) == total_llamadas
        assert all(reserva["estado"] == "liquidada" for reserva in reservas)
        assert usos
        assert all(str(uso["trace_id"]) == resultado.trace_id for uso in usos)
        assert not [
            nombre
            for nombre in activo_worker.nombres_activos()
            if nombre.startswith(("docagent.tarea.intento", "docagent.paso."))
        ]
