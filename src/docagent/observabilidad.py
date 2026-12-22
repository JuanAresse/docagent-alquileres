"""Observabilidad OTel/W3C: trazador inyectable, contexto y atributos de DocAgent.

El contexto de traza se propaga entre procesos con el carrier W3C persistido por
Legajo (``trazas_legajo``): solo ``traceparent`` y, si existe, ``tracestate``;
``baggage`` se descarta. En pruebas se inyecta un ``TracerProvider`` aislado con
``SimpleSpanProcessor(InMemorySpanExporter())``; en ejecución el exportador
OTLP/HTTP por lotes es opcional (``DOCAGENT_OTEL_HABILITADO``) y un exportador
caído o ausente nunca bloquea ni cambia el resultado de dominio.

``trace_id_actual()`` conserva el ``ContextVar`` histórico (``con_trace_id``)
como override de compatibilidad para tests deterministas sin OTel y, si no hay
override, devuelve el ``trace_id`` real del span OTel activo (32 hex). En modo
``en_proceso`` no se activan spans de API, así que P3 sigue viendo ``None``.

``ContextoDocAgent`` transporta en un ``ContextVar`` los metadatos internos que
se copian como atributos ``docagent.*`` en spans de intento, Paso y GenAI: solo
IDs, hashes, época de arriendo y límite de presupuesto; nunca PII ni contenido.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import (
    Link,
    Span,
    SpanContext,
    SpanKind,
    Status,
    StatusCode,
    TraceFlags,
    Tracer,
    TraceState,
    set_span_in_context,
    use_span,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

if TYPE_CHECKING:
    from docagent.config import Settings

logger = logging.getLogger("docagent.observabilidad")

type ComponenteOTel = Literal["api", "worker"]
type ValorAtributo = str | bool | int | float

NOMBRE_INSTRUMENTACION = "docagent"
SPAN_INTENTO_PREFIJO = "docagent.intento."
SPAN_PASO_PREFIJO = "docagent.paso."
SPAN_GENAI_INFERENCE = "gen_ai.client.inference"

# Convenciones GenAI fijadas en v0.1.0 (estado Development al 21/11/2026).
GENAI_SEMCONV_VERSION = "0.1.0"
GENAI_CAPTURA_CONTENIDO = "NO_CONTENT"
GENAI_ATRIBUTOS_REQUERIDOS: tuple[str, ...] = (
    "gen_ai.operation.name",
    "gen_ai.provider.name",
    "gen_ai.request.model",
)
GENAI_ATRIBUTOS_RECOMENDADOS: tuple[str, ...] = (
    "gen_ai.usage.input_tokens",
    "gen_ai.usage.output_tokens",
    "gen_ai.response.model",
)

_CLAVES_CARRIER_PERMITIDAS = frozenset({"traceparent", "tracestate"})
_RE_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")
_RE_TRACE_ID = re.compile(r"^[0-9a-f]{32}$")
_RE_SPAN_ID = re.compile(r"^[0-9a-f]{16}$")
_RE_TRACESTATE_CLAVE_SIMPLE = re.compile(r"^[a-z][_0-9a-z\-*/]{0,255}$")
_RE_TRACESTATE_CLAVE_MULTI = re.compile(
    r"^[a-z0-9][_0-9a-z\-*/]{0,240}@[a-z][_0-9a-z\-*/]{0,13}$"
)
_RE_TRACESTATE_VALOR = re.compile(
    r"^[\x20-\x2b\x2d-\x3c\x3e-\x7e]{0,255}[\x21-\x2b\x2d-\x3c\x3e-\x7e]$"
)
_MAX_TRACESTATE = 512
_MAX_TRACESTATE_MIEMBROS = 32
_MAX_TRACEPARENT = 512
_CERO_TRACE_ID = "0" * 32
_CERO_SPAN_ID = "0" * 16

_TRACE_ID_ACTUAL: ContextVar[str | None] = ContextVar("docagent_trace_id", default=None)
_CONTEXTO_DOCAGENT: ContextVar[ContextoDocAgent | None] = ContextVar(
    "docagent_contexto", default=None
)


def trace_id_actual() -> str | None:
    """``trace_id`` activo: override legacy si existe, si no el span OTel actual."""
    override = _TRACE_ID_ACTUAL.get()
    if override is not None:
        return override
    contexto_span = trace.get_current_span().get_span_context()
    if contexto_span.is_valid and contexto_span.trace_id:
        return f"{contexto_span.trace_id:032x}"
    return None


def nuevo_trace_id() -> str:
    """Genera un ``trace_id`` hexadecimal de 32 caracteres (fallback válido W3C)."""
    while True:
        valor = uuid4().hex
        if valor != _CERO_TRACE_ID:
            return valor


@contextmanager
def con_trace_id(valor: str | None) -> Iterator[None]:
    """Fija ``valor`` como ``trace_id`` activo durante el bloque (compatibilidad)."""
    token = _TRACE_ID_ACTUAL.set(valor)
    try:
        yield
    finally:
        _TRACE_ID_ACTUAL.reset(token)


@dataclass(frozen=True)
class CarrierW3C:
    """Solo las claves de traza W3C admitidas (nunca ``baggage``)."""

    traceparent: str
    tracestate: str | None = None


@dataclass(frozen=True)
class ContextoDocAgent:
    """Metadatos internos sin PII que se copian como atributos ``docagent.*``."""

    legajo_id: str | None = None
    tarea_id: int | None = None
    tipo_tarea: str | None = None
    intento_numero: int | None = None
    paso: str | None = None
    paso_intento: int | None = None
    checkpoint_version: str | None = None
    checkpoint_hash: str | None = None
    arriendo_epoca: int | None = None
    arriendo_dueno: str | None = None
    presupuesto_limite_usd: Decimal | None = None

    def atributos(self) -> dict[str, ValorAtributo]:
        limite: float | None = None
        if self.presupuesto_limite_usd is not None:
            valor = float(self.presupuesto_limite_usd)
            if math.isfinite(valor):
                limite = valor
        pares: tuple[tuple[str, ValorAtributo | None], ...] = (
            ("docagent.legajo_id", self.legajo_id),
            ("docagent.tarea_id", self.tarea_id),
            ("docagent.tipo_tarea", self.tipo_tarea),
            ("docagent.intento_numero", self.intento_numero),
            ("docagent.paso", self.paso),
            ("docagent.paso_intento", self.paso_intento),
            ("docagent.checkpoint_version", self.checkpoint_version),
            ("docagent.checkpoint_hash", self.checkpoint_hash),
            ("docagent.arriendo_epoca", self.arriendo_epoca),
            ("docagent.arriendo_dueno", self.arriendo_dueno),
            ("docagent.presupuesto_limite_usd", limite),
        )
        return {clave: valor for clave, valor in pares if valor is not None}


def contexto_docagent_actual() -> ContextoDocAgent | None:
    return _CONTEXTO_DOCAGENT.get()


@contextmanager
def con_contexto_docagent(contexto: ContextoDocAgent | None) -> Iterator[None]:
    token = _CONTEXTO_DOCAGENT.set(contexto)
    try:
        yield
    finally:
        _CONTEXTO_DOCAGENT.reset(token)


def _validar_traceparent(traceparent: str) -> bool:
    if not isinstance(traceparent, str) or not traceparent:
        return False
    if len(traceparent) > _MAX_TRACEPARENT:
        return False
    coincidencia = _RE_TRACEPARENT.fullmatch(traceparent)
    if coincidencia is None:
        return False
    trace_id, span_id, _flags = coincidencia.groups()
    return trace_id != _CERO_TRACE_ID and span_id != _CERO_SPAN_ID


def _validar_tracestate(tracestate: object) -> tuple[str | None, str | None]:
    """Valida estrictamente W3C tracestate antes de tocar el propagador OTel.

    Devuelve ``(valor_valido, motivo)``. Si hay cualquier formato inválido
    descarta el header completo (incluidos controles, no ASCII, miembros
    vacíos, claves duplicadas o >32 miembros / >512 bytes). El motivo es
    genérico y nunca incluye el valor recibido.
    """
    if not isinstance(tracestate, str):
        return None, "tipo_invalido"
    try:
        largo_bytes = len(tracestate.encode("utf-8"))
    except UnicodeEncodeError:
        return None, "codificacion_invalida"
    if largo_bytes == 0:
        return None, "vacio"
    if largo_bytes > _MAX_TRACESTATE or len(tracestate) > _MAX_TRACESTATE:
        return None, "longitud_excedida"
    if not tracestate.isascii():
        return None, "caracter_no_ascii"
    if tracestate != tracestate.strip(" \t"):
        return None, "espacios_exteriores"
    partes = tracestate.split(",")
    if len(partes) > _MAX_TRACESTATE_MIEMBROS:
        return None, "demasiados_miembros"
    vistos: set[str] = set()
    for indice, parte in enumerate(partes):
        miembro = parte
        if indice > 0:
            miembro = miembro.lstrip(" \t")
        if indice < len(partes) - 1:
            miembro = miembro.rstrip(" \t")
        if not miembro:
            return None, "miembro_vacio"
        if miembro.count("=") != 1:
            return None, "formato_invalido"
        clave, valor = miembro.split("=", 1)
        if not (
            _RE_TRACESTATE_CLAVE_SIMPLE.fullmatch(clave)
            or _RE_TRACESTATE_CLAVE_MULTI.fullmatch(clave)
        ):
            return None, "clave_invalida"
        if clave in vistos:
            return None, "clave_duplicada"
        vistos.add(clave)
        if not _RE_TRACESTATE_VALOR.fullmatch(valor):
            return None, "valor_invalido"
    return tracestate, None


class TrazadorOTel:
    """Envoltorio inyectable sobre un ``Tracer`` OTel y el propagador W3C."""

    def __init__(
        self,
        tracer: Tracer,
        *,
        proveedor: TracerProvider | None = None,
        propio: bool = False,
        con_exportador: bool = False,
        servicio: str | None = None,
        propagador: TraceContextTextMapPropagator | None = None,
    ) -> None:
        self._tracer = tracer
        self._proveedor = proveedor
        self._propio = propio
        self._con_exportador = con_exportador
        self._servicio = servicio
        self._propagador = propagador if propagador is not None else TraceContextTextMapPropagator()

    @property
    def tracer(self) -> Tracer:
        return self._tracer

    @property
    def proveedor(self) -> TracerProvider | None:
        return self._proveedor

    @property
    def servicio(self) -> str | None:
        return self._servicio

    def span_actual(self) -> Span | None:
        span = trace.get_current_span()
        contexto = span.get_span_context()
        if contexto is None or not contexto.is_valid or contexto.trace_id == 0:
            return None
        return span

    def trace_id_actual(self) -> str | None:
        span = self.span_actual()
        if span is None:
            return None
        trace_id = span.get_span_context().trace_id
        if not trace_id:
            return None
        return f"{trace_id:032x}"

    def span_id_actual(self) -> str | None:
        span = self.span_actual()
        if span is None:
            return None
        span_id = span.get_span_context().span_id
        if not span_id:
            return None
        return f"{span_id:016x}"

    def _carrier_desde_contexto(self, contexto: Context) -> CarrierW3C | None:
        carrier: dict[str, str] = {}
        try:
            self._propagador.inject(carrier, context=contexto)
        except Exception as exc:
            logger.warning(
                "otel_carrier_no_inyectado",
                extra={"datos": {"error": type(exc).__name__}},
            )
            return None
        carrier = {
            clave: valor
            for clave, valor in carrier.items()
            if clave in _CLAVES_CARRIER_PERMITIDAS
        }
        traceparent_crudo = carrier.get("traceparent")
        if not isinstance(traceparent_crudo, str) or not _validar_traceparent(
            traceparent_crudo
        ):
            return None
        tracestate: str | None = None
        tracestate_crudo = carrier.get("tracestate")
        if isinstance(tracestate_crudo, str) and tracestate_crudo:
            valido, motivo = _validar_tracestate(tracestate_crudo)
            if valido is not None:
                tracestate = valido
            else:
                logger.debug(
                    "otel_tracestate_inyectado_descartado",
                    extra={
                        "datos": {
                            "motivo": motivo or "formato_invalido",
                            "longitud": len(tracestate_crudo),
                        }
                    },
                )
        return CarrierW3C(traceparent=traceparent_crudo, tracestate=tracestate)

    def inyectar_actual(self) -> CarrierW3C | None:
        """Inyecta el span activo con el propagador W3C (sin otros headers)."""
        if self.span_actual() is None:
            return None
        return self._carrier_desde_contexto(otel_context.get_current())

    def carrier_de_span(self, span: Span) -> CarrierW3C | None:
        """Inyecta el carrier W3C de un span concreto (p. ej. fallback del worker)."""
        contexto_span = span.get_span_context()
        if contexto_span is None or not contexto_span.is_valid:
            return None
        return self._carrier_desde_contexto(set_span_in_context(span))

    def extraer_contexto(
        self, traceparent: str | None, tracestate: str | None = None
    ) -> Context | None:
        """Extrae el contexto remoto de un carrier persistido; inválido -> ``None``."""
        if not isinstance(traceparent, str) or not _validar_traceparent(traceparent):
            return None
        carrier: dict[str, str] = {"traceparent": traceparent}
        if tracestate is not None:
            valido, motivo = _validar_tracestate(tracestate)
            if valido is not None:
                carrier["tracestate"] = valido
            else:
                logger.debug(
                    "otel_tracestate_invalido_descartado",
                    extra={
                        "datos": {
                            "motivo": motivo or "formato_invalido",
                            "longitud": len(tracestate),
                        }
                    },
                )
        try:
            contexto = self._propagador.extract(carrier)
            span_contexto = trace.get_current_span(contexto).get_span_context()
        except Exception as exc:
            logger.warning(
                "otel_carrier_no_extraido",
                extra={"datos": {"error": type(exc).__name__}},
            )
            return None
        if (
            span_contexto is None
            or not span_contexto.is_valid
            or span_contexto.trace_id == 0
            or span_contexto.span_id == 0
        ):
            return None
        return contexto

    def enlace(
        self,
        trace_id: str | None,
        span_id: str | None,
        *,
        atributos: Mapping[str, str] | None = None,
    ) -> Link | None:
        """Crea un Link OTel a partir de IDs persistidos; inválidos -> ``None``."""
        if not isinstance(trace_id, str) or not isinstance(span_id, str):
            return None
        if not _RE_TRACE_ID.fullmatch(trace_id) or not _RE_SPAN_ID.fullmatch(span_id):
            return None
        if trace_id == _CERO_TRACE_ID or span_id == _CERO_SPAN_ID:
            return None
        span_contexto = SpanContext(
            trace_id=int(trace_id, 16),
            span_id=int(span_id, 16),
            is_remote=True,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
            trace_state=TraceState(),
        )
        return self.enlace_contexto(span_contexto, atributos=atributos)

    def enlace_contexto(
        self,
        span_contexto: SpanContext,
        *,
        atributos: Mapping[str, str] | None = None,
    ) -> Link:
        return Link(
            span_contexto,
            attributes=dict(atributos) if atributos else None,
        )

    def enlace_desde_traceparent(
        self,
        traceparent: str | None,
        *,
        atributos: Mapping[str, str] | None = None,
    ) -> Link | None:
        if not isinstance(traceparent, str):
            return None
        contexto = self.extraer_contexto(traceparent, None)
        if contexto is None:
            return None
        span_contexto = trace.get_current_span(contexto).get_span_context()
        if not span_contexto.is_valid:
            return None
        return self.enlace_contexto(span_contexto, atributos=atributos)

    def iniciar_span(
        self,
        nombre: str,
        *,
        padre: Context | None = None,
        enlaces: Sequence[Link] | None = None,
        atributos: Mapping[str, ValorAtributo] | None = None,
        tipo: SpanKind = SpanKind.INTERNAL,
    ) -> Span | None:
        """Inicia un span; ``padre=None`` usa el contexto activo; ``Context()`` lo ignora."""
        limpios = {clave: valor for clave, valor in (atributos or {}).items()}
        try:
            return self._tracer.start_span(
                nombre,
                context=padre,
                kind=tipo,
                attributes=limpios or None,
                links=list(enlaces) if enlaces else None,
            )
        except Exception as exc:
            logger.warning(
                "otel_span_no_creado",
                extra={"datos": {"error": type(exc).__name__}},
            )
            return None

    @contextmanager
    def usar_span(self, span: Span | None) -> Iterator[Span | None]:
        """Activa ``span`` como contexto actual sin cerrarlo al salir del bloque."""
        if span is None:
            yield None
            return
        with use_span(
            span,
            end_on_exit=False,
            record_exception=False,
            set_status_on_exception=False,
        ) as activo:
            yield activo

    def anotar_span(
        self, span: Span | None, atributos: Mapping[str, ValorAtributo]
    ) -> None:
        if span is None:
            return
        try:
            for clave, valor in atributos.items():
                span.set_attribute(clave, valor)
        except Exception as exc:
            logger.warning(
                "otel_span_atributo_fallido",
                extra={"datos": {"error": type(exc).__name__}},
            )

    def marcar_error_span(
        self,
        span: Span | None,
        codigo: str,
        *,
        atributos: Mapping[str, ValorAtributo] | None = None,
    ) -> None:
        """Marca error con código/tipo (nunca mensajes ni contenido)."""
        if span is None:
            return
        self.anotar_span(span, {**({"error.type": codigo} if codigo else {}), **(atributos or {})})
        try:
            span.set_status(Status(StatusCode.ERROR, codigo))
        except Exception as exc:
            logger.warning(
                "otel_span_estado_fallido",
                extra={"datos": {"error": type(exc).__name__}},
            )

    def cerrar_span(self, span: Span | None) -> None:
        """Cierra el span sin dejar que una falla de exportador afecte el dominio."""
        if span is None:
            return
        try:
            span.end()
        except Exception as exc:
            logger.warning(
                "otel_span_cierre_fallido",
                extra={"datos": {"error": type(exc).__name__}},
            )

    def cerrar(self) -> None:
        """Apaga el provider propio con exportador batch de forma best-effort."""
        if not self._propio or not self._con_exportador or self._proveedor is None:
            return
        try:
            self._proveedor.shutdown()
        except Exception as exc:
            logger.warning(
                "otel_provider_cierre_fallido",
                extra={"datos": {"error": type(exc).__name__}},
            )


def _crear_provider_sin_exportador(nombre_servicio: str) -> tuple[TracerProvider, Tracer]:
    from docagent import __version__

    recurso = Resource.create(
        {"service.name": nombre_servicio, "service.version": __version__}
    )
    proveedor = TracerProvider(resource=recurso)
    return proveedor, proveedor.get_tracer(
        NOMBRE_INSTRUMENTACION, instrumenting_library_version=__version__
    )


def trazador_desde_provider(
    tracer_provider: TracerProvider, *, servicio: str | None = None
) -> TrazadorOTel:
    """Crea un envoltorio sobre un provider existente sin apropiarse de él."""
    from docagent import __version__

    tracer = tracer_provider.get_tracer(
        NOMBRE_INSTRUMENTACION, instrumenting_library_version=__version__
    )
    return TrazadorOTel(tracer, proveedor=tracer_provider, propio=False, servicio=servicio)


def crear_trazador(
    settings: Settings,
    *,
    componente: ComponenteOTel,
    tracer_provider: TracerProvider | None = None,
) -> TrazadorOTel:
    """Crea el trazador del componente; un provider inyectado no se modifica."""
    nombre_servicio = (
        settings.otel_service_name_api
        if componente == "api"
        else settings.otel_service_name_worker
    )
    if tracer_provider is not None:
        return trazador_desde_provider(tracer_provider, servicio=nombre_servicio)
    proveedor, tracer = _crear_provider_sin_exportador(nombre_servicio)
    con_exportador = False
    if settings.otel_habilitado:
        try:
            exportador = OTLPSpanExporter(
                endpoint=settings.otel_endpoint,
                timeout=settings.otel_timeout_segundos,
            )
            procesador = BatchSpanProcessor(
                exportador,
                schedule_delay_millis=1000,
                export_timeout_millis=max(1, int(settings.otel_timeout_segundos * 1000)),
            )
            proveedor.add_span_processor(procesador)
            con_exportador = True
        except Exception as exc:
            logger.warning(
                "otel_exportador_no_configurado",
                extra={
                    "datos": {
                        "componente": componente,
                        "error": type(exc).__name__,
                    }
                },
            )
    return TrazadorOTel(
        tracer,
        proveedor=proveedor,
        propio=True,
        con_exportador=con_exportador,
        servicio=nombre_servicio,
    )


def crear_trazador_por_defecto(componente: ComponenteOTel = "worker") -> TrazadorOTel:
    """Trazador interno sin exportador para constructores directos/tests."""
    nombre_servicio = f"docagent-{componente}"
    proveedor, tracer = _crear_provider_sin_exportador(nombre_servicio)
    return TrazadorOTel(
        tracer,
        proveedor=proveedor,
        propio=True,
        servicio=nombre_servicio,
    )


def contexto_con_cambios(
    base: ContextoDocAgent | None, **cambios: object
) -> ContextoDocAgent:
    """Copia ``base`` aplicando cambios tipados (uso interno del worker)."""
    actual = base if base is not None else ContextoDocAgent()
    return replace(actual, **cambios)  # type: ignore[arg-type]


__all__ = [
    "GENAI_ATRIBUTOS_RECOMENDADOS",
    "GENAI_ATRIBUTOS_REQUERIDOS",
    "GENAI_CAPTURA_CONTENIDO",
    "GENAI_SEMCONV_VERSION",
    "NOMBRE_INSTRUMENTACION",
    "SPAN_GENAI_INFERENCE",
    "SPAN_INTENTO_PREFIJO",
    "SPAN_PASO_PREFIJO",
    "CarrierW3C",
    "ComponenteOTel",
    "ContextoDocAgent",
    "TrazadorOTel",
    "ValorAtributo",
    "con_contexto_docagent",
    "con_trace_id",
    "contexto_con_cambios",
    "contexto_docagent_actual",
    "crear_trazador",
    "crear_trazador_por_defecto",
    "nuevo_trace_id",
    "trace_id_actual",
    "trazador_desde_provider",
]
