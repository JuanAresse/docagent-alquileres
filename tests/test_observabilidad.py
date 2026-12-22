"""OTel: configuración, trazador inyectable, carrier W3C y spans (ticket 20)."""

from __future__ import annotations

import logging
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from opentelemetry import baggage
from opentelemetry import context as otel_context
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from pydantic import ValidationError

from ayudas_recepcion import PNG_1X1
from docagent.config import Settings
from docagent.dominio import TipoDocumento
from docagent.observabilidad import (
    GENAI_ATRIBUTOS_RECOMENDADOS,
    GENAI_ATRIBUTOS_REQUERIDOS,
    GENAI_CAPTURA_CONTENIDO,
    SPAN_GENAI_INFERENCE,
    ContextoDocAgent,
    con_contexto_docagent,
    con_trace_id,
    crear_trazador,
    nuevo_trace_id,
    trace_id_actual,
)
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorProveedor,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Proveedor,
    ProveedorOpenCodeGo,
    Resultado,
    UsoProveedor,
)
from docagent.proveedores.instrumentacion import ProveedorConSpans, envolver_con_spans
from servidor_http_falso import ServidorFalso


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

    nombres = [s.name for s in exportador.get_finished_spans()]
    assert "prueba.w3c" in nombres
    assert "prueba.hijo" in nombres


def test_trazador_propaga_tracestate_y_descarta_baggage(
    entorno_limpio: Path,
) -> None:
    provider, _exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    trace_id = "1" * 32
    parent_span = "2" * 16
    padre = TraceContextTextMapPropagator().extract(
        {
            "traceparent": f"00-{trace_id}-{parent_span}-01",
            "tracestate": "vendor=valor",
        }
    )
    span = trazador.iniciar_span("prueba.tracestate", padre=padre)
    assert span is not None
    token = otel_context.attach(baggage.set_baggage("secreto", "no-debe-viajar"))
    try:
        with trazador.usar_span(span):
            carrier = trazador.inyectar_actual()
    finally:
        otel_context.detach(token)
        trazador.cerrar_span(span)
    assert carrier is not None
    assert carrier.traceparent.split("-")[1] == trace_id
    assert carrier.traceparent.split("-")[2] != parent_span
    assert carrier.tracestate == "vendor=valor"
    assert set(carrier.__dict__) == {"traceparent", "tracestate"}
    assert "baggage" not in repr(carrier)


def test_crear_trazador_no_falla_si_no_se_puede_construir_exportador(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.observabilidad as observabilidad

    def _fallar(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise RuntimeError("colector no configurable")

    monkeypatch.setattr(observabilidad, "OTLPSpanExporter", _fallar)
    settings = Settings(
        _env_file=None,
        otel_habilitado=True,
        otel_endpoint="http://127.0.0.1:4318/v1/traces",
    )
    trazador = crear_trazador(settings, componente="api")
    try:
        span = trazador.iniciar_span("prueba.exportador")
        assert span is not None
        with trazador.usar_span(span):
            assert trazador.trace_id_actual() is not None
        trazador.cerrar_span(span)
    finally:
        trazador.cerrar()


def test_trazador_sobrevive_exportador_que_lanza_en_end(entorno_limpio: Path) -> None:
    class ExportadorCaido(SpanExporter):
        def export(self, spans: object) -> None:
            del spans
            raise RuntimeError("colector caído")

        def shutdown(self) -> None:
            return None

    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(ExportadorCaido()))
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    span = trazador.iniciar_span("prueba.exportador.caido")
    assert span is not None
    with trazador.usar_span(span):
        assert trazador.trace_id_actual() is not None
    trazador.cerrar_span(span)
    assert trazador.trace_id_actual() is None


def test_trace_id_actual_mantiene_fallback_legacy_y_genera_32_hex() -> None:
    assert len(nuevo_trace_id()) == 32
    assert trace_id_actual() is None
    with con_trace_id("a" * 32):
        assert trace_id_actual() == "a" * 32
    assert trace_id_actual() is None


def test_tracestate_malformado_se_descarta_sin_loguear_ni_filtrar_valor(
    entorno_limpio: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    provider, _exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    trace_id = "1" * 32
    span_id = "2" * 16
    traceparent = f"00-{trace_id}-{span_id}-01"
    marcador = "SECRETO_MARCADOR_TRACESTATE_XYZ"
    malformados = [
        f"foo={marcador}, bad",
        f"foo={marcador}=extra",
        f"foo={marcador}, foo=duplicado",
        f"Foo={marcador}",
        f"foo={marcador}\nbar=baz",
        f"foo={marcador} ",
        f"foo={marcador},",
        f"foo={marcador}\u0000",
        f"foo={marcador}\tbar",
        ",".join(f"k{i}=v" for i in range(32)) + f",kx={marcador}",
        f"foo={marcador}" + "a" * 520,
        f"bad key={marcador}",
        f"foo = {marcador}",
        f"foo={marcador}," + "a" * 500,
    ]
    caplog.set_level(logging.DEBUG)

    class _CapturaHandler(logging.Handler):
        def __init__(self) -> None:
            super().__init__()
            self.registros: list[logging.LogRecord] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.registros.append(record)

    captura = _CapturaHandler()
    logger_obs = logging.getLogger("docagent.observabilidad")
    nivel_previo = logger_obs.level
    logger_obs.addHandler(captura)
    logger_obs.setLevel(logging.DEBUG)
    try:
        for tracestate in malformados:
            caplog.clear()
            captura.registros.clear()
            contexto = trazador.extraer_contexto(traceparent, tracestate)
            assert contexto is not None, tracestate[:30]
            from opentelemetry.trace import get_current_span

            ctx_span = get_current_span(contexto).get_span_context()
            assert ctx_span.trace_id == int(trace_id, 16)
            assert not ctx_span.trace_state or len(ctx_span.trace_state) == 0
            registros = "\n".join(repr(record.__dict__) for record in caplog.records)
            assert marcador not in caplog.text
            assert marcador not in registros
            assert any(
                record.getMessage() == "otel_tracestate_invalido_descartado"
                and isinstance(record.__dict__.get("datos"), dict)
                and record.__dict__["datos"].get("motivo")
                and "longitud" in record.__dict__["datos"]
                and marcador not in repr(record.__dict__)
                for record in captura.registros
            )
    finally:
        logger_obs.removeHandler(captura)
        logger_obs.setLevel(nivel_previo)

    caplog.clear()
    valido = trazador.extraer_contexto(traceparent, "vendor=valor, otro=abc")
    assert valido is not None
    from opentelemetry.trace import get_current_span

    sc_valido = get_current_span(valido).get_span_context()
    assert sc_valido.trace_id == int(trace_id, 16)
    assert sc_valido.trace_state is not None
    assert sc_valido.trace_state.get("vendor") == "valor"
    assert sc_valido.trace_state.get("otro") == "abc"


def test_traceparent_invalido_se_rechaza_estrictamente(
    entorno_limpio: Path,
) -> None:
    provider, _exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="api", tracer_provider=provider
    )
    validos = [
        "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
    ]
    for tp in validos:
        assert trazador.extraer_contexto(tp, None) is not None
    invalidos = [
        "00-" + "A" * 32 + "-" + "2" * 16 + "-01",
        "00-" + "1" * 32 + "-" + "2" * 16 + "-01-extra",
        "ff-" + "1" * 32 + "-" + "2" * 16 + "-01",
        "00-" + "0" * 32 + "-" + "2" * 16 + "-01",
        "00-" + "1" * 32 + "-" + "0" * 16 + "-01",
        " " + "00-" + "1" * 32 + "-" + "2" * 16 + "-01",
        "00-" + "1" * 32 + "-" + "2" * 16 + "-01 ",
        "00-" + "1" * 32 + "-" + "2" * 16 + "-0",
        "00-" + "1" * 31 + "-" + "2" * 16 + "-01",
    ]
    for tp in invalidos:
        assert trazador.extraer_contexto(tp, None) is None, tp


CLAVE_OPENCODE_FALSA = "clave-sintetica-otel-opencode-go"
CONTEXTO_EJEMPLO = ContextoDocAgent(
    legajo_id="legajo-sintetico-20",
    tarea_id=7,
    tipo_tarea="procesar_legajo",
    intento_numero=2,
    paso="clasificacion",
    paso_intento=1,
    checkpoint_version="clasificacion@1",
    checkpoint_hash="a" * 64,
    arriendo_epoca=3,
    arriendo_dueno="worker-otel-test",
    presupuesto_limite_usd=Decimal("0.25"),
)


def _documento_entrada(*, doc_id: int = 5, contenido: bytes = PNG_1X1) -> DocumentoEntrada:
    return DocumentoEntrada(
        id=doc_id,
        sha256="b" * 64,
        tipo_archivo="png",
        paginas=1,
        contenido=contenido,
    )


def _uso_sintetico(*, modelo: str = "modelo-clas-x") -> UsoProveedor:
    return UsoProveedor(
        proveedor="proveedor-x",
        modelo=modelo,
        version_prompt="clasificacion@1",
        tokens_entrada=120,
        tokens_salida=45,
        costo_estimado_usd=Decimal("0.001250"),
        latencia_ms=15,
    )


class _ProveedorStub:
    nombre = "proveedor-x"
    modelo_clasificacion = "modelo-clas-x"
    modelo_extraccion = "modelo-ext-x"
    version_prompt_clasificacion = "clasificacion@1"
    version_prompt_extraccion = "extraccion@1"

    def __init__(
        self,
        *,
        uso_clasificacion: UsoProveedor | None = None,
        uso_extraccion: UsoProveedor | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._uso_clasificacion = uso_clasificacion or _uso_sintetico()
        self._uso_extraccion = uso_extraccion or _uso_sintetico(modelo="modelo-ext-x")
        self._error = error

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        del documento
        if self._error is not None:
            raise self._error
        return Resultado[PropuestaClasificacion](
            propuesta=PropuestaClasificacion(
                tipo=TipoDocumento.DNI, calidad="legible", confianza="alta"
            ),
            uso=self._uso_clasificacion,
        )

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        del documento, tipo
        if self._error is not None:
            raise self._error
        return Resultado[PropuestaExtraccion](
            propuesta=PropuestaExtraccion(campos={}),
            uso=self._uso_extraccion,
        )

    def estimar_costo_maximo(
        self, operacion: str, documento: DocumentoEntrada, tipo: TipoDocumento | None = None
    ) -> Decimal:
        del operacion, documento, tipo
        return Decimal("0.020000")


def test_proveedor_con_spans_abre_span_cliente_genai_con_atributos_y_sin_contenido(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider
    )
    stub = _ProveedorStub()
    envuelto = ProveedorConSpans(stub, trazador=trazador)
    assert isinstance(envuelto, Proveedor)
    assert envolver_con_spans(envuelto, trazador) is envuelto
    estimar = envuelto.estimar_costo_maximo
    assert estimar("clasificar", _documento_entrada()) == Decimal("0.020000")

    padre = trazador.iniciar_span("docagent.paso.clasificacion")
    assert padre is not None
    with trazador.usar_span(padre), con_contexto_docagent(CONTEXTO_EJEMPLO):
        resultado = envuelto.clasificar(_documento_entrada())
    trazador.cerrar_span(padre)
    assert resultado.uso.tokens_entrada == 120

    spans = list(exportador.get_finished_spans())
    genai = [span for span in spans if span.name == SPAN_GENAI_INFERENCE]
    assert len(genai) == 1
    span = genai[0]
    assert span.kind is SpanKind.CLIENT
    assert span.parent is not None
    assert span.context.trace_id == padre.get_span_context().trace_id
    assert span.parent.span_id == padre.get_span_context().span_id
    assert span.attributes is not None
    atributos = dict(span.attributes)
    for clave in GENAI_ATRIBUTOS_REQUERIDOS:
        assert clave in atributos and atributos[clave] not in (None, ""), clave
    assert atributos["gen_ai.operation.name"] == "chat"
    assert atributos["gen_ai.provider.name"] == "proveedor-x"
    assert atributos["gen_ai.request.model"] == "modelo-clas-x"
    assert atributos["gen_ai.usage.input_tokens"] == 120
    assert atributos["gen_ai.usage.output_tokens"] == 45
    assert atributos["gen_ai.response.model"] == "modelo-clas-x"
    assert atributos["docagent.legajo_id"] == "legajo-sintetico-20"
    assert atributos["docagent.tarea_id"] == 7
    assert atributos["docagent.tipo_tarea"] == "procesar_legajo"
    assert atributos["docagent.intento_numero"] == 2
    assert atributos["docagent.paso"] == "clasificacion"
    assert atributos["docagent.paso_intento"] == 1
    assert atributos["docagent.checkpoint_version"] == "clasificacion@1"
    assert atributos["docagent.checkpoint_hash"] == "a" * 64
    assert atributos["docagent.arriendo_epoca"] == 3
    assert atributos["docagent.arriendo_dueno"] == "worker-otel-test"
    assert atributos["docagent.presupuesto_limite_usd"] == 0.25
    assert atributos["docagent.operacion"] == "clasificar"
    assert atributos["docagent.captura_contenido"] == GENAI_CAPTURA_CONTENIDO == "NO_CONTENT"
    claves_genai = {clave for clave in atributos if clave.startswith("gen_ai.")}
    assert claves_genai == {
        *GENAI_ATRIBUTOS_REQUERIDOS,
        *GENAI_ATRIBUTOS_RECOMENDADOS,
    }
    assert "gen_ai.conversation.id" not in atributos
    for prohibida in (
        "gen_ai.prompt",
        "gen_ai.completion",
        "gen_ai.input.messages",
        "gen_ai.output.messages",
        "gen_ai.system_instructions",
        "error.message",
    ):
        assert prohibida not in atributos
    assert not span.events
    assert span.status.status_code is not StatusCode.ERROR
    assert not any(
        isinstance(valor, str) and "proveedor-x" not in valor and "clave" in valor.lower()
        for valor in atributos.values()
    )


def test_proveedor_con_spans_extraer_usa_modelo_extraccion_y_contexto_paso(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider
    )
    envuelto = ProveedorConSpans(_ProveedorStub(), trazador=trazador)
    contexto = replace(
        CONTEXTO_EJEMPLO, paso="extraccion", checkpoint_version="extraccion@1"
    )
    padre = trazador.iniciar_span("docagent.paso.extraccion")
    assert padre is not None
    with trazador.usar_span(padre), con_contexto_docagent(contexto):
        resultado = envuelto.extraer(_documento_entrada(), TipoDocumento.RECIBO_SUELDO)
    trazador.cerrar_span(padre)
    assert resultado.uso.modelo == "modelo-ext-x"
    span = next(s for s in exportador.get_finished_spans() if s.name == SPAN_GENAI_INFERENCE)
    assert span.attributes is not None
    assert span.attributes["gen_ai.request.model"] == "modelo-ext-x"
    assert span.attributes["gen_ai.response.model"] == "modelo-ext-x"
    assert span.attributes["docagent.operacion"] == "extraer"
    assert span.attributes["docagent.paso"] == "extraccion"
    assert span.attributes["docagent.checkpoint_version"] == "extraccion@1"


def test_proveedor_con_spans_registra_error_type_sin_mensaje_ni_contenido(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider
    )
    secreto = "clave-sintetica-secreta-987654321"
    error = ErrorProveedor(
        f"Fallo con {secreto} y documento sintético confidencial.",
        codigo="proveedor_timeout",
        transitorio=True,
        cobro_confirmado=False,
    )
    envuelto = ProveedorConSpans(_ProveedorStub(error=error), trazador=trazador)
    padre = trazador.iniciar_span("docagent.paso.clasificacion")
    assert padre is not None
    with (
        trazador.usar_span(padre),
        con_contexto_docagent(CONTEXTO_EJEMPLO),
        pytest.raises(ErrorProveedor),
    ):
        envuelto.clasificar(_documento_entrada())
    trazador.cerrar_span(padre)
    span = next(s for s in exportador.get_finished_spans() if s.name == SPAN_GENAI_INFERENCE)
    assert span.attributes is not None
    assert span.attributes["error.type"] == "proveedor_timeout"
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == "proveedor_timeout"
    representacion = repr((dict(span.attributes), span.status, span.events))
    assert secreto not in representacion
    assert "confidencial" not in representacion
    assert not span.events
    assert "error.message" not in span.attributes

    provider2, exportador2 = _provider_con_exportador()
    trazador2 = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider2
    )
    envuelto2 = ProveedorConSpans(
        _ProveedorStub(error=RuntimeError(f"detalle {secreto}")), trazador=trazador2
    )
    padre2 = trazador2.iniciar_span("docagent.paso.clasificacion")
    assert padre2 is not None
    with trazador2.usar_span(padre2), pytest.raises(RuntimeError):
        envuelto2.clasificar(_documento_entrada())
    trazador2.cerrar_span(padre2)
    span2 = next(
        s for s in exportador2.get_finished_spans() if s.name == SPAN_GENAI_INFERENCE
    )
    assert span2.attributes is not None
    assert span2.attributes["error.type"] == "RuntimeError"
    assert secreto not in repr((dict(span2.attributes), span2.status, span2.events))


def test_proveedor_con_spans_sin_span_activo_delega_sin_abrir_span(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider
    )
    envuelto = ProveedorConSpans(_ProveedorStub(), trazador=trazador)
    resultado = envuelto.clasificar(_documento_entrada())
    assert resultado.uso.tokens_salida == 45
    assert exportador.get_finished_spans() == ()


def test_proveedor_con_spans_opencode_reintentos_json_un_span_logico_sin_contenido(
    entorno_limpio: Path,
) -> None:
    provider, exportador = _provider_con_exportador()
    trazador = crear_trazador(
        Settings(_env_file=None), componente="worker", tracer_provider=provider
    )
    marcador_respuesta = "RESPUESTA-SINTETICA-SECRETA-123"
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            f"no es json {marcador_respuesta}", prompt_tokens=10, completion_tokens=2
        )
        servidor.encolar_chat(
            '{"tipo": "pasaporte", "calidad": "legible", "confianza": "alta"}',
            prompt_tokens=20,
            completion_tokens=4,
        )
        servidor.encolar_chat(
            '{"tipo": "dni", "calidad": "legible", "confianza": "alta"}',
            prompt_tokens=30,
            completion_tokens=6,
        )
        proveedor = ProveedorOpenCodeGo(
            api_key=CLAVE_OPENCODE_FALSA,
            base_url=servidor.base_url,
            sesion_id="sesion-otel",
            modelo_clasificacion="modelo-clas-x",
            modelo_extraccion="modelo-ext-x",
        )
        envuelto = ProveedorConSpans(proveedor, trazador=trazador)
        padre = trazador.iniciar_span("docagent.paso.clasificacion")
        assert padre is not None
        with trazador.usar_span(padre), con_contexto_docagent(CONTEXTO_EJEMPLO):
            resultado = envuelto.clasificar(_documento_entrada())
        trazador.cerrar_span(padre)
        proveedor.cerrar()
    assert resultado.uso.tokens_entrada == 60
    assert resultado.uso.tokens_salida == 12
    assert len(servidor.peticiones) == 3
    spans = list(exportador.get_finished_spans())
    genai = [span for span in spans if span.name == SPAN_GENAI_INFERENCE]
    assert len(genai) == 1
    span = genai[0]
    assert span.kind is SpanKind.CLIENT
    assert span.attributes is not None
    atributos = dict(span.attributes)
    assert atributos["gen_ai.usage.input_tokens"] == 60
    assert atributos["gen_ai.usage.output_tokens"] == 12
    assert atributos["gen_ai.provider.name"] == "opencode-go"
    assert atributos["gen_ai.request.model"] == "modelo-clas-x"
    assert atributos["gen_ai.response.model"] == "modelo-clas-x"
    assert atributos["docagent.captura_contenido"] == "NO_CONTENT"
    claves_genai = {
        clave for clave in atributos if clave.startswith("gen_ai.")
    }
    assert claves_genai == {
        *GENAI_ATRIBUTOS_REQUERIDOS,
        *GENAI_ATRIBUTOS_RECOMENDADOS,
    }
    representacion = repr((atributos, span.status, span.events))
    assert CLAVE_OPENCODE_FALSA not in representacion
    assert marcador_respuesta not in representacion
    assert "no es json" not in representacion
    assert "pasaporte" not in representacion
    for peticion in servidor.peticiones:
        assert isinstance(peticion.cuerpo, dict)
    assert not span.events
