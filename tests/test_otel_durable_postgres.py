"""Propagación OTel/W3C en el modo durable (PostgreSQL real, ticket 20)."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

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
from docagent.observabilidad import crear_trazador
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
            if nombre.startswith(("docagent.intento.", "docagent.paso."))
        ]
        terminados1 = list(exportador1.get_finished_spans())
        intentos_span1 = _span_por_nombre(terminados1, "docagent.intento.procesar_legajo")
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
        assert paso_clas1.attributes["error.type"] == "proveedor_timeout"

        # Backoff: ningún span de intento/Paso abierto; el POST sigue esperando.
        assert hilo_post.is_alive()
        reloj.avanzar(1)
        provider2, exportador2, activo2 = _provider_aislado()
        trazador2 = crear_trazador(
            app.state.servicios.settings, componente="worker", tracer_provider=provider2
        )
        worker2 = crear_worker(
            app, reloj, dueno="worker-2", trazador=trazador2, **kwargs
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
            if nombre.startswith(("docagent.intento.", "docagent.paso."))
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
        intentos_span2 = _span_por_nombre(terminados2, "docagent.intento.procesar_legajo")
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
        for span_paso in terminados2:
            if not span_paso.name.startswith("docagent.paso."):
                continue
            assert f"{span_paso.context.trace_id:032x}" == trace_a
            assert span_paso.parent is not None
            assert f"{span_paso.parent.span_id:016x}" == span2
            assert span_paso.attributes is not None
            assert span_paso.attributes["docagent.paso"] == span_paso.name.removeprefix(
                "docagent.paso."
            )
            assert span_paso.attributes["docagent.legajo_id"] == legajo_id
            assert span_paso.attributes["docagent.intento_numero"] == 2
            assert span_paso.attributes["docagent.presupuesto_limite_usd"] == 0.25
            assert "docagent.checkpoint_hash" in span_paso.attributes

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
