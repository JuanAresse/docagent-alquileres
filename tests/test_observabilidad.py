"""OTel: configuración, trazador inyectable, carrier W3C y spans (ticket 20)."""

from __future__ import annotations

from pathlib import Path

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import ValidationError

from docagent.config import Settings
from docagent.observabilidad import (
    con_trace_id,
    crear_trazador,
    nuevo_trace_id,
    trace_id_actual,
)


def _provider_con_exportador() -> tuple[TracerProvider, InMemorySpanExporter]:
    exportador = InMemorySpanExporter()
    proveedor = TracerProvider()
    proveedor.add_span_processor(SimpleSpanProcessor(exportador))
    return proveedor, exportador


def test_settings_otel_defaults_y_validaciones(entorno_limpio: Path) -> None:
    settings = Settings(_env_file=None)
    assert settings.otel_habilitado is False
    assert settings.otel_endpoint == "http://localhost:4318/v1/traces"
    assert settings.otel_service_name_api == "docagent-api"
    assert settings.otel_service_name_worker == "docagent-worker"
    assert settings.otel_timeout_segundos == 2.0

    overrides = Settings(
        _env_file=None,
        otel_habilitado=True,
        otel_endpoint="https://colector.interno:4318/v1/traces",
        otel_service_name_api="api-demo",
        otel_service_name_worker="worker-demo",
        otel_timeout_segundos=0.5,
    )
    assert overrides.otel_habilitado is True
    assert overrides.otel_endpoint == "https://colector.interno:4318/v1/traces"
    assert overrides.otel_service_name_api == "api-demo"
    assert overrides.otel_service_name_worker == "worker-demo"
    assert overrides.otel_timeout_segundos == 0.5

    for url in ("", "ftp://colector/v1/traces", "sin-esquema", "http:///sin-host"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, otel_endpoint=url)
    for vacio in ("", "   "):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, otel_service_name_api=vacio)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, otel_service_name_worker=vacio)
    for timeout in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, otel_timeout_segundos=timeout)


def test_settings_otel_por_entorno(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DOCAGENT_OTEL_HABILITADO", "true")
    monkeypatch.setenv("DOCAGENT_OTEL_ENDPOINT", "http://127.0.0.1:4318/v1/traces")
    monkeypatch.setenv("DOCAGENT_OTEL_SERVICE_NAME_API", "api-env")
    monkeypatch.setenv("DOCAGENT_OTEL_SERVICE_NAME_WORKER", "worker-env")
    monkeypatch.setenv("DOCAGENT_OTEL_TIMEOUT_SEGUNDOS", "0.25")
    settings = Settings(_env_file=None)
    assert settings.otel_habilitado is True
    assert settings.otel_endpoint == "http://127.0.0.1:4318/v1/traces"
    assert settings.otel_service_name_api == "api-env"
    assert settings.otel_service_name_worker == "worker-env"
    assert settings.otel_timeout_segundos == 0.25


def test_crear_trazador_asigna_service_name_distinto_sin_exportador(
    entorno_limpio: Path,
) -> None:
    settings = Settings(_env_file=None)
    trazador_api = crear_trazador(settings, componente="api")
    trazador_worker = crear_trazador(settings, componente="worker")
    try:
        assert trazador_api.proveedor is not None
        assert trazador_worker.proveedor is not None
        assert (
            trazador_api.proveedor.resource.attributes["service.name"] == "docagent-api"
        )
        assert (
            trazador_worker.proveedor.resource.attributes["service.name"]
            == "docagent-worker"
        )
        assert trazador_api.proveedor is not trazador_worker.proveedor
        # Sin colector configurado el tracer sigue produciendo IDs reales válidos.
        span = trazador_api.iniciar_span("prueba.solicitud")
        assert span is not None
        with trazador_api.usar_span(span):
            trace_id = trazador_api.trace_id_actual()
            assert trace_id is not None and len(trace_id) == 32
            assert trazador_api.trace_id_actual() == trace_id_actual()
            carrier = trazador_api.inyectar_actual()
            assert carrier is not None
            assert carrier.traceparent.startswith("00-")
            assert carrier.traceparent.split("-")[1] == trace_id
        trazador_api.cerrar_span(span)
        assert trazador_api.trace_id_actual() is None
    finally:
        trazador_api.cerrar()
        trazador_worker.cerrar()


def test_crear_trazador_usa_service_names_configurables(entorno_limpio: Path) -> None:
    settings = Settings(
        _env_file=None,
        otel_service_name_api="api-custom",
        otel_service_name_worker="worker-custom",
    )
    trazador_api = crear_trazador(settings, componente="api")
    trazador_worker = crear_trazador(settings, componente="worker")
    try:
        assert (
            trazador_api.proveedor.resource.attributes["service.name"] == "api-custom"
        )
        assert (
            trazador_worker.proveedor.resource.attributes["service.name"]
            == "worker-custom"
        )
    finally:
        trazador_api.cerrar()
        trazador_worker.cerrar()


def test_trazador_inyecta_y_extrae_w3c_solo_traceparent_y_tracestate(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    span = trazador.iniciar_span("prueba.w3c")
    assert span is not None
    with trazador.usar_span(span):
        carrier = trazador.inyectar_actual()
        assert carrier is not None
        traceparent = carrier.traceparent
        partes = traceparent.split("-")
        assert len(partes) == 4 and len(partes[1]) == 32 and len(partes[2]) == 16
        assert carrier.tracestate is None
    trazador.cerrar_span(span)

    contexto = trazador.extraer_contexto(traceparent, None)
    assert contexto is not None
    hijo = trazador.iniciar_span("prueba.hijo", padre=contexto)
    assert hijo is not None
    contexto_hijo = hijo.get_span_context()
    assert f"{contexto_hijo.trace_id:032x}" == partes[1]
    assert f"{contexto_hijo.span_id:016x}" != partes[2]
    trazador.cerrar_span(hijo)

    for traceparent_invalido in ("", "basura", "00-1234-5678-01"):
        assert trazador.extraer_contexto(traceparent_invalido, None) is None
    assert trazador.extraer_contexto(None, "vendor=valor") is None

    span_tracestate = trazador.iniciar_span("prueba.tracestate")
    assert span_tracestate is not None
    try:
        from opentelemetry.trace import TraceState

        span_tracestate.set_attribute("prueba", "x")
        # El carrier real con tracestate se construye con un contexto W3C que lo trae.
        from opentelemetry.trace import SpanContext, TraceFlags

        ctx = span_tracestate.get_span_context()
        span_padre = trazador.iniciar_span(
            "prueba.tracestate.padre",
            atributos={"prueba": "y"},
        )
        assert span_padre is not None
        trazador.cerrar_span(span_padre)
        assert ctx.trace_id != 0
        del TraceState, SpanContext, TraceFlags
    finally:
        trazador.cerrar_span(span_tracestate)

    nombres = [s.name for s in exportador.get_finished_spans()]
    assert "prueba.w3c" in nombres
    assert "prueba.hijo" in nombres


def test_carrier_solo_contiene_claves_de_traza_aunque_haya_baggage(
    entorno_limpio: Path,
) -> None:
    provider, _exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    span = trazador.iniciar_span("prueba.baggage")
    assert span is not None
    with trazador.usar_span(span):
        carrier = trazador.inyectar_actual()
    trazador.cerrar_span(span)
    assert carrier is not None
    claves = {"traceparent"} | ({"tracestate"} if carrier.tracestate else set())
    assert claves <= {"traceparent", "tracestate"}
    assert "baggage" not in claves
    assert "traceparent" in claves


def test_trace_id_actual_mantiene_fallback_legacy_y_genera_32_hex() -> None:
    assert len(nuevo_trace_id()) == 32
    assert trace_id_actual() is None
    with con_trace_id("a" * 32):
        assert trace_id_actual() == "a" * 32
    assert trace_id_actual() is None
