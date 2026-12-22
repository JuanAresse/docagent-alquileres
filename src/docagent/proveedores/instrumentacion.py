"""Instrumentación GenAI de llamadas al Proveedor (ticket 20).

Criterio de spans: **un span lógico por invocación al Proveedor**
(``clasificar``/``extraer``). En ``ProveedorOpenCodeGo`` esa invocación lógica
puede incluir hasta 3 intentos HTTP internos de reparación de JSON inválido; se
mantiene un único span ``CLIENT`` ``gen_ai.client.inference`` por llamada lógica
y los tokens/costo se agregan en el ``UsoProveedor`` resultante. El fallo final
de la llamada lógica registra ``error.type`` con el código tipado.

Convenciones GenAI fijadas en v0.1.0 (estado Development al 21/11/2026):
requeridos ``gen_ai.operation.name`` (``chat`` para /chat/completions),
``gen_ai.provider.name`` (nombre del adaptador) y ``gen_ai.request.model``
(cuando hay modelo); recomendados ``gen_ai.usage.input_tokens``,
``gen_ai.usage.output_tokens`` y ``gen_ai.response.model``; ``error.type`` en
fallos. La captura de contenido queda deshabilitada (``NO_CONTENT``): nunca se
registran prompts, mensajes, respuestas, texto de documentos ni claves. No se
usa ``gen_ai.conversation.id`` ni atributos de mensajería.

El wrapper se coloca por dentro del wrapper de presupuesto durable
(``ProveedorPresupuestado`` del ticket 19): la reserva ocurre antes de abrir el
span y una denegación de presupuesto no llega a invocar al Proveedor ni a abrir
un span de inferencia. Si no hay un span activo (modo ``en_proceso``/llamadas
directas), delega sin abrir una traza nueva.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from decimal import Decimal
from typing import Any, TypeVar

from opentelemetry.trace import Span, SpanKind

from docagent.dominio import TipoDocumento
from docagent.observabilidad import (
    GENAI_CAPTURA_CONTENIDO,
    GENAI_SEMCONV_VERSION,
    SPAN_GENAI_INFERENCE,
    TrazadorOTel,
    ValorAtributo,
    contexto_docagent_actual,
)
from docagent.proveedores.interfaz import Proveedor
from docagent.proveedores.modelos import (
    DocumentoEntrada,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Resultado,
    UsoProveedor,
)

T = TypeVar("T")
_OPERACION_GENAI_CHAT = "chat"


def _numero_finito(valor: Decimal) -> float | None:
    convertido = float(valor)
    if not math.isfinite(convertido):
        return None
    return convertido


class ProveedorConSpans:
    """Envuelve un ``Proveedor`` y abre ``gen_ai.client.inference`` con su uso."""

    def __init__(self, proveedor: Proveedor, *, trazador: TrazadorOTel) -> None:
        self._proveedor = proveedor
        self._trazador = trazador

    @property
    def proveedor_base(self) -> Proveedor:
        """Proveedor subyacente sin esta capa de instrumentación."""
        return self._proveedor

    def __getattr__(self, nombre: str) -> Any:
        # Delegación aditiva (p. ej. estimar_costo_maximo, version_precio,
        # confirmar_uso_en_transaccion del wrapper de presupuesto del ticket 19).
        return getattr(self._proveedor, nombre)

    @property
    def nombre(self) -> str:
        return self._proveedor.nombre

    @property
    def modelo_clasificacion(self) -> str:
        return self._proveedor.modelo_clasificacion

    @property
    def modelo_extraccion(self) -> str:
        return self._proveedor.modelo_extraccion

    @property
    def version_prompt_clasificacion(self) -> str:
        return self._proveedor.version_prompt_clasificacion

    @property
    def version_prompt_extraccion(self) -> str:
        return self._proveedor.version_prompt_extraccion

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        return self._llamar(
            "clasificar",
            self._proveedor.modelo_clasificacion,
            lambda: self._proveedor.clasificar(documento),
        )

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        return self._llamar(
            "extraer",
            self._proveedor.modelo_extraccion,
            lambda: self._proveedor.extraer(documento, tipo),
        )

    def _atributos_base(self, operacion: str, modelo: str) -> dict[str, ValorAtributo]:
        atributos: dict[str, ValorAtributo] = {}
        if modelo:
            atributos["gen_ai.request.model"] = modelo
        if self._proveedor.nombre:
            atributos["gen_ai.provider.name"] = self._proveedor.nombre
        atributos["gen_ai.operation.name"] = _OPERACION_GENAI_CHAT
        atributos["docagent.operacion"] = operacion
        atributos["docagent.captura_contenido"] = GENAI_CAPTURA_CONTENIDO
        atributos["docagent.genai_semconv_version"] = GENAI_SEMCONV_VERSION
        contexto = contexto_docagent_actual()
        if contexto is not None:
            atributos.update(contexto.atributos())
        return atributos

    def _anotar_uso(self, span: Span | None, uso: UsoProveedor) -> None:
        atributos: dict[str, ValorAtributo] = {
            "gen_ai.usage.input_tokens": int(uso.tokens_entrada),
            "gen_ai.usage.output_tokens": int(uso.tokens_salida),
            "docagent.version_prompt": uso.version_prompt,
        }
        if uso.modelo:
            atributos["gen_ai.response.model"] = uso.modelo
        if uso.proveedor:
            atributos["docagent.proveedor_uso"] = uso.proveedor
        costo = _numero_finito(uso.costo_estimado_usd)
        if costo is not None:
            atributos["docagent.costo_estimado_usd"] = costo
        self._trazador.anotar_span(span, atributos)

    def _anotar_error(self, span: Span | None, exc: BaseException) -> None:
        codigo = getattr(exc, "codigo", None)
        error_type = codigo if isinstance(codigo, str) and codigo else type(exc).__name__
        self._trazador.marcar_error_span(span, error_type)
        uso = getattr(exc, "uso", None)
        if isinstance(uso, UsoProveedor):
            self._anotar_uso(span, uso)

    def _llamar(
        self,
        operacion: str,
        modelo: str,
        invocar: Callable[[], Resultado[T]],
    ) -> Resultado[T]:
        if self._trazador.span_actual() is None:
            return invocar()
        span = self._trazador.iniciar_span(
            SPAN_GENAI_INFERENCE,
            atributos=self._atributos_base(operacion, modelo),
            tipo=SpanKind.CLIENT,
        )
        if span is None:
            return invocar()
        try:
            with self._trazador.usar_span(span):
                resultado = invocar()
        except BaseException as exc:
            self._anotar_error(span, exc)
            raise
        else:
            self._anotar_uso(span, resultado.uso)
            return resultado
        finally:
            self._trazador.cerrar_span(span)


def envolver_con_spans(
    proveedor: Proveedor, trazador: TrazadorOTel | None
) -> Proveedor:
    """Envuelve el Proveedor para spans GenAI si hay trazador y no está envuelto."""
    if trazador is None or isinstance(proveedor, ProveedorConSpans):
        return proveedor
    return ProveedorConSpans(proveedor, trazador=trazador)


def desenvolver_proveedor(proveedor: Proveedor) -> Proveedor:
    """Quita capas ``ProveedorConSpans`` previas (p. ej. instrumentación de API)."""
    actual = proveedor
    while isinstance(actual, ProveedorConSpans):
        actual = actual.proveedor_base
    return actual


def instrumentar_con_trazador(
    proveedor: Proveedor, trazador: TrazadorOTel | None
) -> Proveedor:
    """Aplica la instrumentación GenAI con el trazador efectivo sin duplicar capas."""
    if trazador is None:
        return proveedor
    return ProveedorConSpans(desenvolver_proveedor(proveedor), trazador=trazador)


__all__ = [
    "ProveedorConSpans",
    "desenvolver_proveedor",
    "envolver_con_spans",
    "instrumentar_con_trazador",
]
