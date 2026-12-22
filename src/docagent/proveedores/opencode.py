"""ProveedorOpenCodeGo: adaptador real compatible OpenAI para OpenCode Go (ticket 10).

Contrato:
- Endpoint ``POST {base_url}/chat/completions`` con ``base_url`` por defecto
  ``https://opencode.ai/inference/go/openai/v1`` (nunca la Console
  ``/inference/openai/v1``). Headers obligatorios: ``Authorization: Bearer
  <OPENCODE_API_KEY>``, ``Content-Type: application/json``, ``User-Agent:
  docagent/1.0`` y ``x-opencode-session: <id estable>``.
- Cada ``DocumentoEntrada`` se envía como imágenes: PNG/JPG directos como data
  URL; PDF rasterizado a PNG con ``pdftoppm`` (poppler, presente en la imagen
  Docker); si el binario no está, error tipado ``pdftoppm_no_disponible``. Se
  envían como máximo ``max_paginas_envio`` páginas (las primeras).
- Prompts versionados ``clasificacion@1`` y ``extraccion@1`` (ver
  :mod:`docagent.proveedores.prompts`), temperatura 0 y ``max_tokens``
  configurable. La respuesta se extrae de ``choices[0].message.content``
  (tolera fences markdown), se valida con ``PropuestaClasificacion`` o
  ``PropuestaExtraccion`` (Pydantic ``frozen``/``extra=forbid``) y, si el
  contenido no es JSON válido o no valida, se reintenta hasta 2 veces (3
  intentos HTTP en total). Los tokens, el costo y la latencia de todos los
  intentos se agregan en un único ``UsoProveedor`` (el pipeline persiste una
  fila por llamada lógica).
- Costo: se usa ``usage.opencode.list_cost`` si es interpretable como USD
  (número, texto numérico o dict con moneda USD/ausente); si no, se estima con
  la tabla ``precios_usd_por_millon`` (por defecto ``deepseek-v4.1-flash``:
  USD 0,15/M entrada y USD 0,60/M salida, según la guía del hub). Si el modelo
  no está en la tabla y la respuesta no informa costo, se registra 0 con un log
  de advertencia ``costo_proveedor_no_disponible`` (nunca se inventa un
  precio). El origen elegido (``proveedor``, ``tabla`` o ``desconocido``) se
  registra en el log estructurado ``proveedor_llamada``.
- Errores tipados ``ErrorProveedor``: timeout y conexión → transitorios, sin
  cobro confirmado; 429 y 5xx → transitorios, sin cobro confirmado si la
  respuesta no informa usage/costo conocido; si el cuerpo trae usage válido
  (``list_cost`` o tokens con precio de tabla) se adjunta como costo conocido.
  Con ``retry_after_segundos`` parseado del header ``Retry-After`` (segundos
  numéricos o fecha HTTP relativa al instante actual, saneado a no negativo);
  401/403, 404, 402, 400 y otros 4xx → no transitorios, sin cobro confirmado;
  JSON inválido persistente tras 3 intentos → ``respuesta_invalida`` no
  transitorio con ``cobro_confirmado=True``. En v1 no se reintentan errores
  transitorios: una sola llamada HTTP y el error sube. Solo se reintenta el
  contenido inválido dentro de la llamada lógica; el worker durable es la
  única capa que reintenta timeouts/429/5xx.
- Presupuesto por corrida: acumulador en la instancia (``costo_corrida_usd``)
  que suma el costo de cada intento HTTP apenas llega la respuesta (incluidos
  los intentos con JSON inválido). Antes de cada intento HTTP se verifica que
  el acumulado no haya alcanzado ``presupuesto_usd_corrida``; si ya lo
  alcanzó, no se hace la llamada y se lanza ``ErrorPresupuestoExcedido``
  (``presupuesto_excedido``). El presupuesto por legajo lo verifica el
  pipeline contra ``uso_proveedor`` antes de invocar al Proveedor. Las
  llamadas son secuenciales: una llamada en curso puede exceder el tope como
  máximo en su propio costo. ``aplicar_presupuesto_corrida=False`` desactiva
  solo esta guardia (la usa el worker durable, donde la autoridad presupuestaria
  es el ledger P6 por Legajo); el costo se sigue acumulando para reportes. El
  modo en proceso, las Evaluaciones y la factory por defecto mantienen la
  guardia activa.
- Contrato de estimación (ticket 19, revisión Codex): ``estimar_costo_maximo``
  devuelve una cota máxima garantizada en USD ``Decimal`` por llamada lógica,
  usando la tabla de precios versionada (``version_precio`` = ``precios@<hash>``)
  y los máximos configurados: ``max_paginas_envio * 5120 +
  4096`` tokens de entrada y ``max_tokens`` de salida, multiplicados por
  ``MAX_INTENTOS_JSON`` (cada intento HTTP de reparación de JSON puede cobrarse)
  y redondeados hacia arriba a 6 decimales. La cota se garantiza acotando las
  entradas antes de llamar: imágenes PNG/JPG <= 2560 px de lado y <= 6.000.000
  píxeles (fórmula conservadora 85 + 170 por tile 512x512 = máximo 4335 tokens
  por página, debajo de 5120), PDF validado con pypdf a DPI 72..200 (páginas
  rasterizadas <= esos límites) y prompt de sistema+usuario <= 4096 bytes UTF-8
  (tokens <= bytes). Un documento/configuración fuera de límites falla antes de
  reservar y llamar (``documento_excede_limite``/``documento_invalido``/
  ``prompt_excede_limite``). Si el modelo no tiene precio en la tabla se lanza
  ``proveedor_sin_precio`` sin llamar. El wrapper durable detecta
  ``costo_real > estimado`` como anomalía de contrato; el adaptador adjunta el
  uso acumulado de intentos JSON previos a errores posteriores (``con_uso``),
  informa ``costo_real_usd``/``uso`` en ``respuesta_invalida``, marca
  ``cobro_incierto=True`` en timeout/conexión/5xx (no en 429/4xx) y marca
  ``costo_conocido=False`` cuando falta usage válido o precio y no hay
  ``list_cost`` explícito (un ``list_cost=0`` confirmado sí es conocido).
- La clave nunca aparece en ``repr``, logs, errores ni ``UsoProveedor``; los
  logs estructurados solo llevan metadatos (modelo, prompt, intento, tokens,
  costo, latencia, sesión, billing_source/list_cost/allowance) y nunca el
  contenido del documento ni los prompts.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import math
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from io import BytesIO
from pathlib import Path
from typing import Any, TypeVar

import httpx
from PIL import Image, UnidentifiedImageError
from pydantic import SecretStr
from pypdf import PdfReader

from docagent.config import PrecioModelo, validar_url_base_proveedor
from docagent.dominio import ErrorNoDisponible, TipoDocumento
from docagent.proveedores.arriendo import verificar_arriendo_actual
from docagent.proveedores.errores import ErrorPresupuestoExcedido, ErrorProveedor
from docagent.proveedores.modelos import (
    VERSION_PROMPT_CLASIFICACION,
    VERSION_PROMPT_EXTRACCION,
    DocumentoEntrada,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Resultado,
    UsoProveedor,
)
from docagent.proveedores.prompts import (
    construir_prompt_clasificacion,
    construir_prompt_extraccion,
)

logger = logging.getLogger("docagent.proveedores.opencode")

NOMBRE_PROVEEDOR = "opencode-go"
USER_AGENT = "docagent/1.0"
TEMPERATURA = 0
MAX_INTENTOS_JSON = 3
URL_BASE_POR_DEFECTO = "https://opencode.ai/inference/go/openai/v1"
MODELOS_CON_RAZONAMIENTO: frozenset[str] = frozenset(
    {"claude-haiku-5-5", "gpt-5.6-luna", "glm-5.4", "kimi-k3"}
)
# Cota máxima conservadora de tokens de entrada por página enviada y por
# prompt de sistema/usuario. Cada imagen se acota ANTES de enviarla a
# MAX_LADO_IMAGEN_PX de lado y MAX_PIXELES_POR_PAGINA píxeles totales; con la
# fórmula conservadora de tiles (85 base + 170 por tile de 512x512) el peor
# caso es 85 + 170 * ceil(2560/512)^2 = 4335 tokens por página, por debajo de
# TOKENS_ENTRADA_MAX_POR_PAGINA = 5120. El prompt de sistema+usuario se limita
# a MAX_BYTES_PROMPT bytes y los tokens nunca superan los bytes UTF-8, por lo
# que TOKENS_ENTRADA_MAX_PROMPT = 4096 es cota segura. La estimación garantizada
# de una llamada lógica multiplica el máximo por intento por MAX_INTENTOS_JSON,
# porque cada reintento interno de reparación de JSON puede cobrarse.
MAX_LADO_IMAGEN_PX = 2560
MAX_PIXELES_POR_PAGINA = 6_000_000
MAX_DPI_PERMITIDO = 200
MIN_DPI_PERMITIDO = 72
LADO_TILE_PX = 512
TOKENS_BASE_IMAGEN = 85
TOKENS_POR_TILE = 170
MAX_TILES_POR_PAGINA = math.ceil(MAX_LADO_IMAGEN_PX / LADO_TILE_PX) ** 2
TOKENS_IMAGEN_MAX_POR_PAGINA = TOKENS_BASE_IMAGEN + TOKENS_POR_TILE * MAX_TILES_POR_PAGINA
TOKENS_ENTRADA_MAX_POR_PAGINA = 5120
MAX_BYTES_PROMPT = 4096
TOKENS_ENTRADA_MAX_PROMPT = MAX_BYTES_PROMPT
_RE_SESION = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_T = TypeVar("_T")


def calcular_tokens_imagen_maximos(ancho_px: int, alto_px: int) -> int:
    """Cota conservadora de tokens de una imagen (85 + 170 por tile 512x512)."""
    tiles_x = math.ceil(max(0, ancho_px) / LADO_TILE_PX)
    tiles_y = math.ceil(max(0, alto_px) / LADO_TILE_PX)
    return TOKENS_BASE_IMAGEN + TOKENS_POR_TILE * tiles_x * tiles_y


def _usage_tokens_valido(usage: Mapping[str, Any]) -> bool:
    """True si ``prompt_tokens`` y ``completion_tokens`` son enteros no negativos."""
    for clave in ("prompt_tokens", "completion_tokens"):
        valor = usage.get(clave)
        if isinstance(valor, bool) or valor is None:
            return False
        if isinstance(valor, int):
            if valor < 0:
                return False
        elif isinstance(valor, float):
            if not math.isfinite(valor) or valor < 0 or not valor.is_integer():
                return False
        elif isinstance(valor, str):
            if not valor.strip().isdigit():
                return False
        else:
            return False
    return True


def precios_por_defecto() -> dict[str, PrecioModelo]:
    """Tabla de precios por defecto (solo el modelo con precio citado en el hub)."""
    return {
        "deepseek-v4.1-flash": PrecioModelo(
            entrada=Decimal("0.15"), salida=Decimal("0.60")
        )
    }


def _decimal_texto(valor: Decimal) -> str:
    """Texto decimal canónico y estable (sin ceros finales ni exponente)."""
    normalizado = valor.normalize()
    if normalizado == 0:
        return "0"
    return format(normalizado, "f")


def version_tabla_precios(tabla: Mapping[str, PrecioModelo]) -> str:
    """Versión estable de la tabla de precios (``precios@<sha256 corto>``)."""
    contenido = {
        modelo: {
            "entrada": _decimal_texto(precio.entrada),
            "salida": _decimal_texto(precio.salida),
        }
        for modelo, precio in sorted(tabla.items())
    }
    crudo = json.dumps(contenido, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"precios@{hashlib.sha256(crudo).hexdigest()[:12]}"


def parsear_retry_after(
    valor: str | None, *, ahora: datetime | None = None
) -> float | None:
    """Interpreta ``Retry-After`` como segundos no negativos, o ``None`` si no es válido.

    Acepta segundos numéricos (``"3"``, ``"1.5"``) o una fecha HTTP
    (RFC 7231, p. ej. ``Wed, 21 Oct 2015 07:28:00 GMT``) que se convierte a
    segundos desde ``ahora`` (UTC). Un valor en el pasado o negativo se sanea
    a ``0.0``. ``ahora`` es inyectable para tests deterministas.
    """
    if valor is None:
        return None
    texto = valor.strip()
    if not texto:
        return None
    try:
        segundos = float(texto)
    except ValueError:
        segundos = None
    if segundos is not None:
        if not math.isfinite(segundos):
            return None
        return max(0.0, segundos)
    try:
        fecha = parsedate_to_datetime(texto)
    except (TypeError, ValueError, IndexError):
        return None
    try:
        if fecha.tzinfo is None:
            fecha = fecha.replace(tzinfo=UTC)
        referencia = datetime.now(UTC) if ahora is None else ahora
        if referencia.tzinfo is None:
            referencia = referencia.replace(tzinfo=UTC)
        delta = (fecha.astimezone(UTC) - referencia.astimezone(UTC)).total_seconds()
    except (OverflowError, OSError, ValueError):
        return None
    return max(0.0, delta)


def _billing_source(fuentes: set[str]) -> str | None:
    if not fuentes:
        return None
    if len(fuentes) == 1:
        return next(iter(fuentes))
    return "mixto"


def _entero_no_negativo(valor: object) -> int:
    if isinstance(valor, bool):
        return 0
    if isinstance(valor, int):
        return valor if valor >= 0 else 0
    if isinstance(valor, float) and valor.is_integer() and valor >= 0:
        return int(valor)
    if isinstance(valor, str) and valor.strip().isdigit():
        return int(valor.strip())
    return 0


def _decimal_usd(valor: object) -> Decimal | None:
    """Interpreta un valor como monto USD no negativo; ``None`` si no se puede."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, dict):
        moneda = valor.get("moneda", valor.get("currency"))
        if moneda is not None and (
            not isinstance(moneda, str) or moneda.strip().upper() not in {"USD", "US$"}
        ):
            return None
        claves_monto = (
            "usd",
            "monto_usd",
            "amount_usd",
            "amount",
            "monto",
            "total",
            "valor",
            "value",
        )
        for clave in claves_monto:
            if clave in valor:
                return _decimal_usd(valor[clave])
        return None
    if isinstance(valor, Decimal):
        numero = valor
    elif isinstance(valor, (int, float)):
        try:
            numero = Decimal(str(valor))
        except InvalidOperation:
            return None
    elif isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            return None
        for prefijo in ("USD", "US$", "$"):
            if texto.upper().startswith(prefijo):
                texto = texto[len(prefijo) :].strip()
        if texto.upper().endswith("USD"):
            texto = texto[:-3].strip()
        try:
            numero = Decimal(texto)
        except InvalidOperation:
            return None
    else:
        return None
    if not numero.is_finite() or numero < 0:
        return None
    return numero


def _numero_pagina(ruta: Path) -> int:
    sufijo = ruta.stem.rsplit("-", 1)[-1]
    return int(sufijo) if sufijo.isdigit() else 0


class ProveedorOpenCodeGo:
    """Proveedor real multimodal/PDF contra OpenCode Go (API compatible OpenAI)."""

    def __init__(
        self,
        *,
        api_key: str | SecretStr | None,
        base_url: str = URL_BASE_POR_DEFECTO,
        modelo_clasificacion: str = "deepseek-v4.1-flash",
        modelo_extraccion: str = "deepseek-v4.1-flash",
        sesion_id: str | None = None,
        max_paginas_envio: int = 5,
        max_tokens: int = 2048,
        precios_usd_por_millon: Mapping[str, PrecioModelo] | None = None,
        presupuesto_usd_corrida: Decimal = Decimal("3.00"),
        aplicar_presupuesto_corrida: bool = True,
        timeout_segundos: float = 60.0,
        resolucion_dpi: int = 200,
        binario_pdftoppm: str = "pdftoppm",
    ) -> None:
        valor_clave = (
            api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
        )
        if valor_clave is None or not valor_clave.strip():
            raise ErrorNoDisponible(
                "Falta OPENCODE_API_KEY para usar el Proveedor 'opencode-go'. "
                "Definila en el entorno o en .env.local (nunca se imprime).",
                codigo="proveedor_sin_clave",
            )
        self._clave = SecretStr(valor_clave.strip())

        self._url_base = self._validar_base_url(base_url)
        self._modelo_clasificacion = self._texto_no_vacio(modelo_clasificacion, "modelo")
        self._modelo_extraccion = self._texto_no_vacio(modelo_extraccion, "modelo")
        if max_paginas_envio <= 0:
            raise self._config_invalida("DOCAGENT_MAX_PAGINAS_ENVIO debe ser mayor que cero.")
        if max_tokens <= 0:
            raise self._config_invalida("DOCAGENT_MAX_TOKENS debe ser mayor que cero.")
        if timeout_segundos <= 0:
            raise self._config_invalida("El timeout del Proveedor debe ser positivo.")
        if not (MIN_DPI_PERMITIDO <= resolucion_dpi <= MAX_DPI_PERMITIDO):
            raise self._config_invalida(
                "La resolución de rasterizado debe estar entre "
                f"{MIN_DPI_PERMITIDO} y {MAX_DPI_PERMITIDO} DPI."
            )
        presupuesto = Decimal(presupuesto_usd_corrida)
        if not presupuesto.is_finite() or presupuesto <= 0:
            raise self._config_invalida("El presupuesto de corrida debe ser mayor que cero.")
        self._max_paginas_envio = int(max_paginas_envio)
        self._max_tokens = int(max_tokens)
        self._timeout = float(timeout_segundos)
        self._dpi = int(resolucion_dpi)
        self._binario_pdftoppm = binario_pdftoppm
        self._presupuesto_corrida = presupuesto
        self._aplicar_presupuesto_corrida = bool(aplicar_presupuesto_corrida)

        tabla = precios_por_defecto() if precios_usd_por_millon is None else precios_usd_por_millon
        self._precios: dict[str, PrecioModelo] = dict(tabla)
        self._version_precio = version_tabla_precios(self._precios)

        if sesion_id is None:
            self._sesion_id = f"docagent-{uuid.uuid4().hex}"
        else:
            limpio = sesion_id.strip()
            if not limpio:
                self._sesion_id = f"docagent-{uuid.uuid4().hex}"
            elif _RE_SESION.fullmatch(limpio):
                self._sesion_id = limpio
            else:
                raise self._config_invalida(
                    "OPENCODE_SESSION_ID solo admite letras, dígitos, '.', '_', ':', '-' "
                    "(1 a 128 caracteres, sin espacios)."
                )

        self._costo_corrida = Decimal("0")
        self._llamadas_http = 0
        self._ultimo_usage_opencode: dict[str, Any] | None = None
        self._llamadas_http_por_modelo: dict[str, int] = {}
        self._uso_por_modelo: dict[str, dict[str, Any]] = {}
        # Cliente HTTP reutilizado por instancia (un solo contexto TLS por corrida).
        # Para http:// (servidor falso local) no hace falta construir un contexto SSL.
        self._verificar_tls = self._url_base.startswith("https://")
        self._cliente: httpx.Client | None = None

    # ----------------------------------------------------------- propiedades

    @property
    def nombre(self) -> str:
        return NOMBRE_PROVEEDOR

    @property
    def modelo_clasificacion(self) -> str:
        return self._modelo_clasificacion

    @property
    def modelo_extraccion(self) -> str:
        return self._modelo_extraccion

    @property
    def version_prompt_clasificacion(self) -> str:
        return VERSION_PROMPT_CLASIFICACION

    @property
    def version_prompt_extraccion(self) -> str:
        return VERSION_PROMPT_EXTRACCION

    @property
    def sesion_id(self) -> str:
        """Id estable enviado en ``x-opencode-session`` (no es secreto)."""
        return self._sesion_id

    @property
    def costo_corrida_usd(self) -> Decimal:
        """Costo acumulado por esta instancia (corrida) en USD."""
        return self._costo_corrida

    @property
    def llamadas_http(self) -> int:
        """Cantidad de intentos HTTP efectuados por esta instancia."""
        return self._llamadas_http

    @property
    def presupuesto_usd_corrida(self) -> Decimal:
        """Tope de presupuesto de corrida configurado en esta instancia (USD)."""
        return self._presupuesto_corrida

    @property
    def aplicar_presupuesto_corrida(self) -> bool:
        """``True`` si esta instancia corta al alcanzar el tope de corrida."""
        return self._aplicar_presupuesto_corrida

    @property
    def version_precio(self) -> str:
        """Versión de la tabla de precios usada para estimar y liquidar costos."""
        return self._version_precio

    def estimar_costo_maximo(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None = None,
    ) -> Decimal:
        """Cota máxima garantizada en USD de una llamada lógica paga.

        Valida antes de cotizar que el documento sea acotable (imagen con
        dimensiones/píxeles dentro de los límites, PDF con páginas cuyo
        rasterizado a la DPI configurada entra en esos límites, y prompt dentro
        de ``MAX_BYTES_PROMPT``). Luego usa los máximos configurados
        (``max_paginas_envio`` por ``TOKENS_ENTRADA_MAX_POR_PAGINA`` +
        ``TOKENS_ENTRADA_MAX_PROMPT`` de entrada, ``max_tokens`` de salida) con
        la tabla de precios versionada y los hasta ``MAX_INTENTOS_JSON``
        intentos HTTP que puede cobrar la llamada lógica. Se redondea hacia
        arriba a 6 decimales para no subestimar nunca.
        """
        if operacion == "clasificar":
            modelo = self._modelo_clasificacion
        elif operacion == "extraer":
            modelo = self._modelo_extraccion
        else:
            raise ValueError("La operación debe ser 'clasificar' o 'extraer'.")
        precio = self._precios.get(modelo)
        if precio is None:
            raise ErrorProveedor(
                "No hay precio configurado para el modelo del Proveedor; no se puede "
                "garantizar una cota máxima de costo.",
                codigo="proveedor_sin_precio",
                transitorio=False,
                cobro_confirmado=False,
            )
        self._validar_documento(documento)
        self._validar_prompt_para(operacion, documento, tipo)
        tokens_entrada_max = (
            self._max_paginas_envio * TOKENS_ENTRADA_MAX_POR_PAGINA
            + TOKENS_ENTRADA_MAX_PROMPT
        )
        costo_intento = (
            Decimal(tokens_entrada_max) * precio.entrada
            + Decimal(self._max_tokens) * precio.salida
        ) / Decimal(1_000_000)
        costo_logico = costo_intento * Decimal(MAX_INTENTOS_JSON)
        return costo_logico.quantize(Decimal("0.000001"), rounding=ROUND_UP)

    @property
    def ultimo_usage_opencode(self) -> dict[str, Any] | None:
        """Copia del último bloque ``usage.opencode`` observado (metadatos, sin secretos)."""
        if self._ultimo_usage_opencode is None:
            return None
        return copy.deepcopy(self._ultimo_usage_opencode)

    def resumen_uso_opencode(self) -> dict[str, Any]:
        """Resumen agregado de ``usage.opencode`` por modelo (sin secretos).

        Incluye llamadas HTTP efectuadas por modelo, tokens de
        ``prompt_tokens``/``completion_tokens`` y de ``usage.opencode.tokens``,
        suma de ``list_cost``/``allowance`` en USD (texto decimal canónico) y
        ``billing_source``. Las llamadas fallidas o sin ``usage`` cuentan en
        ``llamadas_http`` pero no suman tokens ni costo.
        """
        modelos = sorted(set(self._llamadas_http_por_modelo) | set(self._uso_por_modelo))
        por_modelo: dict[str, dict[str, Any]] = {}
        total_llamadas_http = 0
        total_llamadas_usage = 0
        total_tokens_entrada = 0
        total_tokens_salida = 0
        total_tokens_opencode: dict[str, int] = {}
        total_list_cost = Decimal("0")
        total_allowance = Decimal("0")
        total_billing: set[str] = set()

        for modelo in modelos:
            datos = self._uso_por_modelo.get(modelo, {})
            llamadas_http = self._llamadas_http_por_modelo.get(modelo, 0)
            tokens_opencode: dict[str, int] = dict(datos.get("tokens_opencode", {}))
            billing: set[str] = set(datos.get("billing_sources", set()))
            list_cost: Decimal = datos.get("list_cost_usd", Decimal("0"))
            allowance: Decimal = datos.get("allowance_usd", Decimal("0"))
            tokens_entrada = int(datos.get("tokens_entrada", 0))
            tokens_salida = int(datos.get("tokens_salida", 0))
            llamadas_usage = int(datos.get("llamadas_con_usage_opencode", 0))
            por_modelo[modelo] = {
                "proveedor": self.nombre,
                "modelo": modelo,
                "llamadas_http": llamadas_http,
                "llamadas_con_usage_opencode": llamadas_usage,
                "tokens_entrada": tokens_entrada,
                "tokens_salida": tokens_salida,
                "tokens_opencode": dict(sorted(tokens_opencode.items())),
                "list_cost_usd": _decimal_texto(list_cost),
                "allowance_usd": _decimal_texto(allowance),
                "billing_source": _billing_source(billing),
            }
            total_llamadas_http += llamadas_http
            total_llamadas_usage += llamadas_usage
            total_tokens_entrada += tokens_entrada
            total_tokens_salida += tokens_salida
            for clave, valor in tokens_opencode.items():
                total_tokens_opencode[clave] = total_tokens_opencode.get(clave, 0) + valor
            total_list_cost += list_cost
            total_allowance += allowance
            total_billing.update(billing)

        return {
            "proveedor": self.nombre,
            "sesion_id": self._sesion_id,
            "costo_corrida_usd": _decimal_texto(self._costo_corrida),
            "por_modelo": por_modelo,
            "total": {
                "llamadas_http": total_llamadas_http,
                "llamadas_con_usage_opencode": total_llamadas_usage,
                "tokens_entrada": total_tokens_entrada,
                "tokens_salida": total_tokens_salida,
                "tokens_opencode": dict(sorted(total_tokens_opencode.items())),
                "list_cost_usd": _decimal_texto(total_list_cost),
                "allowance_usd": _decimal_texto(total_allowance),
                "billing_source": _billing_source(total_billing),
            },
        }

    def __repr__(self) -> str:
        return (
            f"ProveedorOpenCodeGo(modelo_clasificacion={self._modelo_clasificacion!r}, "
            f"modelo_extraccion={self._modelo_extraccion!r}, sesion_id={self._sesion_id!r})"
        )

    def cerrar(self) -> None:
        """Cierra el cliente HTTP reutilizado (opcional; el Proveedor sigue usable)."""
        if self._cliente is not None:
            self._cliente.close()
            self._cliente = None

    def _cliente_http(self) -> httpx.Client:
        if self._cliente is None:
            self._cliente = httpx.Client(
                timeout=self._timeout,
                follow_redirects=False,
                verify=self._verificar_tls,
            )
        return self._cliente

    # ------------------------------------------------------------ validación

    @staticmethod
    def _config_invalida(mensaje: str) -> ErrorNoDisponible:
        return ErrorNoDisponible(mensaje, codigo="proveedor_configuracion_invalida")

    @staticmethod
    def _texto_no_vacio(valor: str, nombre: str) -> str:
        limpio = valor.strip()
        if not limpio:
            raise ProveedorOpenCodeGo._config_invalida(
                f"El {nombre} configurado para el Proveedor no puede estar vacío."
            )
        return limpio

    @staticmethod
    def _validar_base_url(base_url: str) -> str:
        try:
            return validar_url_base_proveedor(base_url)
        except ValueError as exc:
            raise ProveedorOpenCodeGo._config_invalida(str(exc)) from exc

    # --------------------------------------------------------------- prompts

    @staticmethod
    def _error_limite(mensaje: str, codigo: str = "documento_excede_limite") -> ErrorProveedor:
        return ErrorProveedor(
            mensaje,
            codigo=codigo,
            transitorio=False,
            cobro_confirmado=False,
        )

    @staticmethod
    def _validar_dimensiones(ancho: int, alto: int, contexto: str) -> None:
        if ancho <= 0 or alto <= 0:
            raise ProveedorOpenCodeGo._error_limite(
                f"El documento {contexto} no tiene dimensiones válidas.",
                codigo="documento_invalido",
            )
        if (
            ancho > MAX_LADO_IMAGEN_PX
            or alto > MAX_LADO_IMAGEN_PX
            or ancho * alto > MAX_PIXELES_POR_PAGINA
        ):
            raise ProveedorOpenCodeGo._error_limite(
                f"El documento {contexto} excede el máximo de {MAX_LADO_IMAGEN_PX} px "
                f"de lado y {MAX_PIXELES_POR_PAGINA} píxeles por página."
            )
        if calcular_tokens_imagen_maximos(ancho, alto) > TOKENS_ENTRADA_MAX_POR_PAGINA:
            raise ProveedorOpenCodeGo._error_limite(
                f"El documento {contexto} excede la cota de tokens por página."
            )

    def _validar_imagen_bytes(self, contenido: bytes, contexto: str) -> None:
        try:
            with Image.open(BytesIO(contenido)) as imagen:
                ancho, alto = imagen.size
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            Image.DecompressionBombError,
        ) as exc:
            raise ProveedorOpenCodeGo._error_limite(
                f"La imagen del documento {contexto} no se pudo interpretar para acotar "
                "su costo máximo.",
                codigo="documento_invalido",
            ) from exc
        self._validar_dimensiones(int(ancho), int(alto), contexto)

    def _validar_pdf(self, documento: DocumentoEntrada) -> None:
        try:
            lector = PdfReader(BytesIO(documento.contenido))
            paginas = list(lector.pages)
        except Exception as exc:
            raise self._error_limite(
                "El documento PDF no se pudo interpretar para acotar su costo máximo.",
                codigo="documento_invalido",
            ) from exc
        if not paginas:
            raise self._error_limite(
                "El documento PDF no tiene páginas para acotar su costo máximo.",
                codigo="documento_invalido",
            )
        cantidad = min(len(paginas), documento.paginas, self._max_paginas_envio)
        for numero in range(cantidad):
            try:
                caja = paginas[numero].mediabox
                ancho_pt = float(caja.width)
                alto_pt = float(caja.height)
            except Exception as exc:
                raise self._error_limite(
                    "El documento PDF tiene una página con dimensiones inválidas.",
                    codigo="documento_invalido",
                ) from exc
            if not math.isfinite(ancho_pt) or not math.isfinite(alto_pt):
                raise self._error_limite(
                    "El documento PDF tiene una página con dimensiones inválidas.",
                    codigo="documento_invalido",
                )
            ancho_px = math.ceil(ancho_pt / 72.0 * self._dpi)
            alto_px = math.ceil(alto_pt / 72.0 * self._dpi)
            self._validar_dimensiones(ancho_px, alto_px, f"PDF página {numero + 1}")

    def _validar_documento(self, documento: DocumentoEntrada) -> None:
        if documento.tipo_archivo == "pdf":
            self._validar_pdf(documento)
        else:
            self._validar_imagen_bytes(documento.contenido, "imagen")

    def _validar_prompt_bytes(self, sistema: str, usuario: str) -> None:
        total = len(sistema.encode("utf-8")) + len(usuario.encode("utf-8"))
        if total > MAX_BYTES_PROMPT:
            raise self._error_limite(
                f"El prompt del Proveedor ({total} bytes) excede el máximo de "
                f"{MAX_BYTES_PROMPT} bytes.",
                codigo="prompt_excede_limite",
            )

    def _validar_prompt_para(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None,
    ) -> None:
        paginas_enviadas = min(documento.paginas, self._max_paginas_envio)
        if operacion == "clasificar":
            sistema, usuario = construir_prompt_clasificacion(
                paginas_enviadas=paginas_enviadas, paginas_totales=documento.paginas
            )
            self._validar_prompt_bytes(sistema, usuario)
            return
        tipos: tuple[TipoDocumento, ...] = (
            tuple(TipoDocumento) if tipo is None else (tipo,)
        )
        for tipo_actual in tipos:
            sistema, usuario = construir_prompt_extraccion(
                tipo_actual,
                paginas_enviadas=paginas_enviadas,
                paginas_totales=documento.paginas,
            )
            self._validar_prompt_bytes(sistema, usuario)

    def _paginas_como_data_urls(self, documento: DocumentoEntrada) -> list[str]:
        if documento.tipo_archivo == "pdf":
            return self._rasterizar_pdf(documento)
        self._validar_imagen_bytes(documento.contenido, "imagen")
        mime = "image/png" if documento.tipo_archivo == "png" else "image/jpeg"
        codificado = base64.b64encode(documento.contenido).decode("ascii")
        return [f"data:{mime};base64,{codificado}"]

    def _rasterizar_pdf(self, documento: DocumentoEntrada) -> list[str]:
        ejecutable = shutil.which(self._binario_pdftoppm)
        if ejecutable is None:
            raise ErrorProveedor(
                "El binario 'pdftoppm' (poppler) no está disponible para rasterizar el PDF.",
                codigo="pdftoppm_no_disponible",
                transitorio=False,
                cobro_confirmado=False,
            )
        cantidad = min(documento.paginas, self._max_paginas_envio)
        with tempfile.TemporaryDirectory(prefix="docagent-proveedor-") as directorio:
            base = Path(directorio)
            ruta_pdf = base / "documento.pdf"
            ruta_pdf.write_bytes(documento.contenido)
            prefijo = base / "pagina"
            try:
                completado = subprocess.run(
                    [
                        ejecutable,
                        "-r",
                        str(self._dpi),
                        "-f",
                        "1",
                        "-l",
                        str(cantidad),
                        "-png",
                        str(ruta_pdf),
                        str(prefijo),
                    ],
                    capture_output=True,
                    timeout=self._timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise ErrorProveedor(
                    "El rasterizado del PDF agotó el tiempo de espera.",
                    codigo="pdftoppm_timeout",
                    transitorio=True,
                    cobro_confirmado=False,
                ) from None
            except OSError:
                raise ErrorProveedor(
                    "No se pudo ejecutar 'pdftoppm' para rasterizar el PDF.",
                    codigo="pdftoppm_no_disponible",
                    transitorio=False,
                    cobro_confirmado=False,
                ) from None
            if completado.returncode != 0:
                raise ErrorProveedor(
                    "El documento PDF no se pudo rasterizar.",
                    codigo="pdf_no_rasterizable",
                    transitorio=False,
                    cobro_confirmado=False,
                )
            imagenes = sorted(base.glob("pagina-*.png"), key=_numero_pagina)[:cantidad]
            if not imagenes:
                raise ErrorProveedor(
                    "El documento PDF no produjo páginas rasterizadas.",
                    codigo="pdf_no_rasterizable",
                    transitorio=False,
                    cobro_confirmado=False,
                )
            resultado: list[str] = []
            for ruta in imagenes:
                datos = ruta.read_bytes()
                self._validar_imagen_bytes(datos, "PDF rasterizado")
                resultado.append(
                    "data:image/png;base64," + base64.b64encode(datos).decode("ascii")
                )
            return resultado

    def _cuerpo_chat(
        self,
        *,
        modelo: str,
        sistema: str,
        usuario: str,
        imagenes: list[str],
    ) -> dict[str, Any]:
        contenido_usuario: list[dict[str, Any]] = [{"type": "text", "text": usuario}]
        for data_url in imagenes:
            contenido_usuario.append({"type": "image_url", "image_url": {"url": data_url}})
        cuerpo: dict[str, Any] = {
            "model": modelo,
            "messages": [
                {"role": "system", "content": sistema},
                {"role": "user", "content": contenido_usuario},
            ],
            "temperature": TEMPERATURA,
            "max_tokens": self._max_tokens,
        }
        if modelo in MODELOS_CON_RAZONAMIENTO:
            cuerpo["reasoning_effort"] = "low"
        return cuerpo

    # ------------------------------------------------------------------ API

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        self._verificar_presupuesto_corrida()
        imagenes = self._paginas_como_data_urls(documento)
        sistema, usuario = construir_prompt_clasificacion(
            paginas_enviadas=len(imagenes), paginas_totales=documento.paginas
        )
        self._validar_prompt_bytes(sistema, usuario)
        cuerpo = self._cuerpo_chat(
            modelo=self._modelo_clasificacion,
            sistema=sistema,
            usuario=usuario,
            imagenes=imagenes,
        )
        propuesta, uso = self._solicitar(
            cuerpo=cuerpo,
            modelo=self._modelo_clasificacion,
            version_prompt=self.version_prompt_clasificacion,
            validador=PropuestaClasificacion.model_validate,
        )
        return Resultado[PropuestaClasificacion](propuesta=propuesta, uso=uso)

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        self._verificar_presupuesto_corrida()
        imagenes = self._paginas_como_data_urls(documento)
        sistema, usuario = construir_prompt_extraccion(
            tipo, paginas_enviadas=len(imagenes), paginas_totales=documento.paginas
        )
        self._validar_prompt_bytes(sistema, usuario)
        cuerpo = self._cuerpo_chat(
            modelo=self._modelo_extraccion,
            sistema=sistema,
            usuario=usuario,
            imagenes=imagenes,
        )
        propuesta, uso = self._solicitar(
            cuerpo=cuerpo,
            modelo=self._modelo_extraccion,
            version_prompt=self.version_prompt_extraccion,
            validador=PropuestaExtraccion.model_validate,
        )
        return Resultado[PropuestaExtraccion](propuesta=propuesta, uso=uso)

    # ------------------------------------------------------------- transporte

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._clave.get_secret_value()}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "x-opencode-session": self._sesion_id,
        }

    def _fallo(
        self,
        codigo: str,
        mensaje: str,
        *,
        transitorio: bool,
        cobro_confirmado: bool,
        intento: int,
        modelo: str,
        version_prompt: str,
        http_status: int | None = None,
        retry_after_segundos: float | None = None,
        cobro_incierto: bool = False,
        uso: UsoProveedor | None = None,
        costo_real_usd: Decimal | None = None,
    ) -> ErrorProveedor:
        logger.warning(
            "proveedor_error",
            extra={
                "datos": {
                    "proveedor": self.nombre,
                    "modelo": modelo,
                    "version_prompt": version_prompt,
                    "intento": intento,
                    "sesion_id": self._sesion_id,
                    "codigo": codigo,
                    "transitorio": transitorio,
                    "cobro_confirmado": cobro_confirmado,
                    "cobro_incierto": cobro_incierto,
                    "http_status": http_status,
                    "retry_after_segundos": retry_after_segundos,
                }
            },
        )
        return ErrorProveedor(
            mensaje,
            codigo=codigo,
            transitorio=transitorio,
            cobro_confirmado=cobro_confirmado,
            retry_after_segundos=retry_after_segundos,
            cobro_incierto=cobro_incierto,
            uso=uso,
            costo_real_usd=costo_real_usd,
        )

    def _post_chat(
        self,
        cuerpo: dict[str, Any],
        *,
        intento: int,
        modelo: str,
        version_prompt: str,
    ) -> httpx.Response:
        url = f"{self._url_base}/chat/completions"
        self._llamadas_http += 1
        self._llamadas_http_por_modelo[modelo] = (
            self._llamadas_http_por_modelo.get(modelo, 0) + 1
        )
        try:
            inicio = time.perf_counter()
            respuesta = self._cliente_http().post(url, json=cuerpo, headers=self._headers())
        except httpx.TimeoutException:
            raise self._fallo(
                "proveedor_timeout",
                "El Proveedor no respondió dentro del tiempo de espera.",
                transitorio=True,
                cobro_confirmado=False,
                cobro_incierto=True,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
            ) from None
        except httpx.TransportError:
            raise self._fallo(
                "proveedor_conexion",
                "No se pudo conectar con el Proveedor.",
                transitorio=True,
                cobro_confirmado=False,
                cobro_incierto=True,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
            ) from None
        except httpx.HTTPError:
            raise self._fallo(
                "proveedor_conexion",
                "No se pudo completar la comunicación con el Proveedor.",
                transitorio=True,
                cobro_confirmado=False,
                cobro_incierto=True,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
            ) from None

        estado = respuesta.status_code
        if estado == 429:
            retry_after = parsear_retry_after(respuesta.headers.get("Retry-After"))
            datos_429: object
            try:
                datos_429 = respuesta.json()
            except ValueError:
                datos_429 = None
            (
                tokens_entrada_429,
                tokens_salida_429,
                costo_429,
                origen_429,
                opencode_429,
                conocido_429,
            ) = self._parsear_usage(datos_429, modelo, loguear_desconocido=False)
            if conocido_429:
                latencia_ms = max(0, round((time.perf_counter() - inicio) * 1000))
                uso_429 = UsoProveedor(
                    proveedor=self.nombre,
                    modelo=modelo,
                    version_prompt=version_prompt,
                    tokens_entrada=tokens_entrada_429,
                    tokens_salida=tokens_salida_429,
                    costo_estimado_usd=costo_429,
                    latencia_ms=latencia_ms,
                    version_precio=self._version_precio,
                    costo_origen=origen_429,
                    costo_conocido=True,
                )
                self._costo_corrida += costo_429
                self._registrar_usage_opencode(
                    modelo=modelo,
                    tokens_entrada=tokens_entrada_429,
                    tokens_salida=tokens_salida_429,
                    opencode=opencode_429,
                )
                if opencode_429 is not None:
                    self._ultimo_usage_opencode = copy.deepcopy(opencode_429)
                raise self._fallo(
                    "proveedor_rate_limit",
                    f"El Proveedor limitó la tasa de solicitudes (HTTP {estado}).",
                    transitorio=True,
                    cobro_confirmado=True,
                    cobro_incierto=False,
                    uso=uso_429,
                    intento=intento,
                    modelo=modelo,
                    version_prompt=version_prompt,
                    http_status=estado,
                    retry_after_segundos=retry_after,
                )
            raise self._fallo(
                "proveedor_rate_limit",
                f"El Proveedor limitó la tasa de solicitudes (HTTP {estado}).",
                transitorio=True,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
                retry_after_segundos=retry_after,
            )
        if 500 <= estado <= 599:
            retry_after = parsear_retry_after(respuesta.headers.get("Retry-After"))
            datos_5xx: object
            try:
                datos_5xx = respuesta.json()
            except ValueError:
                datos_5xx = None
            (
                tokens_entrada_5xx,
                tokens_salida_5xx,
                costo_5xx,
                origen_5xx,
                opencode_5xx,
                conocido_5xx,
            ) = self._parsear_usage(datos_5xx, modelo, loguear_desconocido=False)
            if conocido_5xx:
                latencia_ms = max(0, round((time.perf_counter() - inicio) * 1000))
                uso_5xx = UsoProveedor(
                    proveedor=self.nombre,
                    modelo=modelo,
                    version_prompt=version_prompt,
                    tokens_entrada=tokens_entrada_5xx,
                    tokens_salida=tokens_salida_5xx,
                    costo_estimado_usd=costo_5xx,
                    latencia_ms=latencia_ms,
                    version_precio=self._version_precio,
                    costo_origen=origen_5xx,
                    costo_conocido=True,
                )
                self._costo_corrida += costo_5xx
                self._registrar_usage_opencode(
                    modelo=modelo,
                    tokens_entrada=tokens_entrada_5xx,
                    tokens_salida=tokens_salida_5xx,
                    opencode=opencode_5xx,
                )
                if opencode_5xx is not None:
                    self._ultimo_usage_opencode = copy.deepcopy(opencode_5xx)
                raise self._fallo(
                    "proveedor_error_servidor",
                    f"El Proveedor respondió con un error de servidor (HTTP {estado}).",
                    transitorio=True,
                    cobro_confirmado=True,
                    cobro_incierto=False,
                    uso=uso_5xx,
                    intento=intento,
                    modelo=modelo,
                    version_prompt=version_prompt,
                    http_status=estado,
                    retry_after_segundos=retry_after,
                )
            raise self._fallo(
                "proveedor_error_servidor",
                f"El Proveedor respondió con un error de servidor (HTTP {estado}).",
                transitorio=True,
                cobro_confirmado=False,
                cobro_incierto=True,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
                retry_after_segundos=retry_after,
            )
        if estado in (401, 403):
            raise self._fallo(
                "proveedor_no_autorizado",
                f"El Proveedor rechazó la autenticación o los permisos (HTTP {estado}). "
                "Revisá OPENCODE_API_KEY.",
                transitorio=False,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
            )
        if estado == 404:
            raise self._fallo(
                "proveedor_no_encontrado",
                "El Proveedor no encontró el recurso solicitado (HTTP 404). Revisá "
                "OPENCODE_GO_BASE_URL y el modelo configurado.",
                transitorio=False,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
            )
        if estado == 402:
            raise self._fallo(
                "proveedor_pago_requerido",
                "El Proveedor respondió que se requiere pago (HTTP 402). Verificá que "
                "OPENCODE_GO_BASE_URL apunte a /inference/go/openai/v1 y no a la Console.",
                transitorio=False,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
            )
        if 400 <= estado <= 499:
            raise self._fallo(
                "proveedor_solicitud_invalida",
                f"El Proveedor rechazó la solicitud (HTTP {estado}). Revisá la configuración "
                "del Proveedor y el modelo.",
                transitorio=False,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
            )
        if not 200 <= estado <= 299:
            raise self._fallo(
                "proveedor_respuesta_http",
                f"El Proveedor respondió con un estado inesperado (HTTP {estado}).",
                transitorio=False,
                cobro_confirmado=False,
                intento=intento,
                modelo=modelo,
                version_prompt=version_prompt,
                http_status=estado,
            )
        return respuesta

    # ---------------------------------------------------------- uso y parseo

    def _verificar_presupuesto_corrida(self) -> None:
        if not self._aplicar_presupuesto_corrida:
            return
        if self._costo_corrida >= self._presupuesto_corrida:
            logger.warning(
                "proveedor_presupuesto_excedido",
                extra={
                    "datos": {
                        "proveedor": self.nombre,
                        "alcance": "corrida",
                        "limite_usd": str(self._presupuesto_corrida),
                        "acumulado_usd": str(self._costo_corrida),
                        "sesion_id": self._sesion_id,
                    }
                },
            )
            raise ErrorPresupuestoExcedido(
                "Presupuesto de la corrida agotado: el costo acumulado alcanzó el tope "
                "configurado; no se realizó la llamada al Proveedor."
            )

    @staticmethod
    def _contenido_texto(datos: object) -> str | None:
        if not isinstance(datos, dict):
            return None
        elecciones = datos.get("choices")
        if not isinstance(elecciones, list) or not elecciones:
            return None
        primera = elecciones[0]
        if not isinstance(primera, dict):
            return None
        mensaje = primera.get("message")
        if not isinstance(mensaje, dict):
            return None
        contenido = mensaje.get("content")
        if isinstance(contenido, str):
            return contenido
        if isinstance(contenido, list):
            partes: list[str] = []
            for parte in contenido:
                if isinstance(parte, dict) and isinstance(parte.get("text"), str):
                    partes.append(parte["text"])
            return "".join(partes) if partes else None
        return None

    @staticmethod
    def _parsear_json(texto: str) -> Any:
        limpio = texto.strip()
        if limpio.startswith("```"):
            lineas = limpio.splitlines()
            if lineas and lineas[0].strip().startswith("```"):
                lineas = lineas[1:]
            if lineas and lineas[-1].strip() == "```":
                lineas = lineas[:-1]
            limpio = "\n".join(lineas).strip()
        try:
            return json.loads(limpio)
        except json.JSONDecodeError:
            inicio = limpio.find("{")
            fin = limpio.rfind("}")
            if inicio != -1 and fin > inicio:
                return json.loads(limpio[inicio : fin + 1])
            raise

    def _log_costo_desconocido(
        self, *, modelo: str, tokens_entrada: int, tokens_salida: int
    ) -> None:
        logger.warning(
            "costo_proveedor_no_disponible",
            extra={
                "datos": {
                    "proveedor": self.nombre,
                    "modelo": modelo,
                    "tokens_entrada": tokens_entrada,
                    "tokens_salida": tokens_salida,
                }
            },
        )

    def _parsear_usage(
        self, datos: object, modelo: str, *, loguear_desconocido: bool = True
    ) -> tuple[int, int, Decimal, str, dict[str, Any] | None, bool]:
        """Devuelve uso y si el costo es conocido (``False`` = desconocido)."""
        if not isinstance(datos, dict):
            return 0, 0, Decimal("0"), "desconocido", None, False
        usage_crudo = datos.get("usage")
        usage: dict[str, Any] = usage_crudo if isinstance(usage_crudo, dict) else {}
        tokens_entrada = _entero_no_negativo(usage.get("prompt_tokens"))
        tokens_salida = _entero_no_negativo(usage.get("completion_tokens"))
        opencode_crudo = usage.get("opencode")
        opencode: dict[str, Any] | None = (
            opencode_crudo if isinstance(opencode_crudo, dict) else None
        )

        costo_informado = (
            _decimal_usd(opencode.get("list_cost")) if opencode is not None else None
        )
        if costo_informado is not None:
            return tokens_entrada, tokens_salida, costo_informado, "proveedor", opencode, True

        precio = self._precios.get(modelo)
        if precio is not None:
            if _usage_tokens_valido(usage):
                costo = (
                    Decimal(tokens_entrada) * precio.entrada
                    + Decimal(tokens_salida) * precio.salida
                ) / Decimal(1_000_000)
                costo = costo.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
                return tokens_entrada, tokens_salida, costo, "tabla", opencode, True
            if loguear_desconocido:
                self._log_costo_desconocido(
                    modelo=modelo, tokens_entrada=tokens_entrada, tokens_salida=tokens_salida
                )
            return 0, 0, Decimal("0"), "desconocido", opencode, False

        if loguear_desconocido:
            self._log_costo_desconocido(
                modelo=modelo, tokens_entrada=tokens_entrada, tokens_salida=tokens_salida
            )
        return tokens_entrada, tokens_salida, Decimal("0"), "desconocido", opencode, False

    def _registrar_usage_opencode(
        self,
        *,
        modelo: str,
        tokens_entrada: int,
        tokens_salida: int,
        opencode: dict[str, Any] | None,
    ) -> None:
        datos = self._uso_por_modelo.setdefault(
            modelo,
            {
                "llamadas_con_usage_opencode": 0,
                "tokens_entrada": 0,
                "tokens_salida": 0,
                "tokens_opencode": {},
                "list_cost_usd": Decimal("0"),
                "allowance_usd": Decimal("0"),
                "billing_sources": set(),
            },
        )
        datos["tokens_entrada"] = int(datos["tokens_entrada"]) + tokens_entrada
        datos["tokens_salida"] = int(datos["tokens_salida"]) + tokens_salida
        if opencode is None:
            return
        datos["llamadas_con_usage_opencode"] = int(datos["llamadas_con_usage_opencode"]) + 1
        billing = opencode.get("billing_source")
        if isinstance(billing, str) and billing.strip():
            datos["billing_sources"].add(billing.strip())
        list_cost = _decimal_usd(opencode.get("list_cost"))
        if list_cost is not None:
            datos["list_cost_usd"] = datos["list_cost_usd"] + list_cost
        allowance = _decimal_usd(opencode.get("allowance"))
        if allowance is not None:
            datos["allowance_usd"] = datos["allowance_usd"] + allowance
        tokens_crudo = opencode.get("tokens")
        if isinstance(tokens_crudo, dict):
            tokens_acumulados: dict[str, int] = datos["tokens_opencode"]
            for clave, valor in tokens_crudo.items():
                if not isinstance(clave, str):
                    continue
                cantidad = _entero_no_negativo(valor)
                tokens_acumulados[clave] = tokens_acumulados.get(clave, 0) + cantidad

    @staticmethod
    def _metadata_opencode(opencode: dict[str, Any] | None) -> dict[str, Any]:
        if opencode is None:
            return {}
        metadatos: dict[str, Any] = {}
        for clave in ("billing_source", "list_cost", "allowance"):
            if clave in opencode:
                valor = opencode[clave]
                if valor is None or isinstance(valor, (str, int, float, bool)):
                    metadatos[clave] = valor
        return metadatos

    def _solicitar(
        self,
        *,
        cuerpo: dict[str, Any],
        modelo: str,
        version_prompt: str,
        validador: Callable[[Any], _T],
    ) -> tuple[_T, UsoProveedor]:
        tokens_entrada_total = 0
        tokens_salida_total = 0
        # ``costo_total`` acumula siempre los cargos conocidos: un intento sin
        # usage/precio aporta 0 y deja ``costo_total_conocido=False``, pero el
        # subtotal conocido se conserva para detectar anomalías de contrato.
        costo_total = Decimal("0")
        costo_total_conocido = True
        latencia_total_ms = 0
        origenes_costo: set[str] = set()

        def _origen_agregado() -> str:
            if len(origenes_costo) == 1:
                return next(iter(origenes_costo))
            if origenes_costo:
                return "mixto"
            return "desconocido"

        for intento in range(1, MAX_INTENTOS_JSON + 1):
            # Chequeo de arriendo inyectable antes de cada intento HTTP: si el
            # worker perdió el arriendo durante el intento anterior (p. ej. JSON
            # inválido), no se hace otro HTTP pago y el fencing sube tal cual.
            verificar_arriendo_actual()
            inicio = time.perf_counter()
            try:
                self._verificar_presupuesto_corrida()
                respuesta = self._post_chat(
                    cuerpo, intento=intento, modelo=modelo, version_prompt=version_prompt
                )
            except ErrorProveedor as exc:
                if intento > 1:
                    if exc.uso is not None:
                        uso_actual = exc.uso
                        origen_actual = uso_actual.costo_origen
                        origenes_combinados = set(origenes_costo)
                        if origen_actual is not None:
                            origenes_combinados.add(origen_actual)
                        if len(origenes_combinados) == 1:
                            origen_total = next(iter(origenes_combinados))
                        elif origenes_combinados:
                            origen_total = "mixto"
                        else:
                            origen_total = "desconocido"
                        uso_previo = UsoProveedor(
                            proveedor=self.nombre,
                            modelo=modelo,
                            version_prompt=version_prompt,
                            tokens_entrada=tokens_entrada_total
                            + uso_actual.tokens_entrada,
                            tokens_salida=tokens_salida_total
                            + uso_actual.tokens_salida,
                            costo_estimado_usd=costo_total
                            + uso_actual.costo_estimado_usd,
                            latencia_ms=latencia_total_ms + uso_actual.latencia_ms,
                            version_precio=self._version_precio,
                            costo_origen=origen_total,
                            costo_conocido=costo_total_conocido
                            and uso_actual.costo_conocido,
                        )
                    else:
                        uso_previo = UsoProveedor(
                            proveedor=self.nombre,
                            modelo=modelo,
                            version_prompt=version_prompt,
                            tokens_entrada=tokens_entrada_total,
                            tokens_salida=tokens_salida_total,
                            costo_estimado_usd=costo_total,
                            latencia_ms=latencia_total_ms,
                            version_precio=self._version_precio,
                            costo_origen=_origen_agregado(),
                            costo_conocido=costo_total_conocido,
                        )
                    raise exc.con_uso(uso_previo) from None
                raise
            latencia_ms = max(0, round((time.perf_counter() - inicio) * 1000))

            datos: object
            try:
                datos = respuesta.json()
            except ValueError:
                datos = None

            (
                tokens_entrada,
                tokens_salida,
                costo_intento,
                costo_origen,
                opencode,
                costo_intento_conocido,
            ) = self._parsear_usage(datos, modelo)
            tokens_entrada_total += tokens_entrada
            tokens_salida_total += tokens_salida
            costo_total += costo_intento
            if not costo_intento_conocido:
                costo_total_conocido = False
            origenes_costo.add(costo_origen)
            latencia_total_ms += latencia_ms
            self._costo_corrida += costo_intento
            self._registrar_usage_opencode(
                modelo=modelo,
                tokens_entrada=tokens_entrada,
                tokens_salida=tokens_salida,
                opencode=opencode,
            )
            if opencode is not None:
                self._ultimo_usage_opencode = copy.deepcopy(opencode)

            propuesta: _T | None = None
            valida = False
            try:
                texto = self._contenido_texto(datos)
                if texto is None or not texto.strip():
                    raise ValueError("contenido vacío")
                propuesta = validador(self._parsear_json(texto))
                valida = True
            except (ValueError, TypeError):
                propuesta = None

            logger.info(
                "proveedor_llamada",
                extra={
                    "datos": {
                        "proveedor": self.nombre,
                        "modelo": modelo,
                        "version_prompt": version_prompt,
                        "temperatura": TEMPERATURA,
                        "intento": intento,
                        "intentos_maximos": MAX_INTENTOS_JSON,
                        "sesion_id": self._sesion_id,
                        "valida": valida,
                        "tokens_entrada": tokens_entrada,
                        "tokens_salida": tokens_salida,
                        "costo_estimado_usd": str(costo_intento),
                        "costo_origen": costo_origen,
                        "costo_conocido": costo_intento_conocido,
                        "latencia_ms": latencia_ms,
                        "http_status": respuesta.status_code,
                        **self._metadata_opencode(opencode),
                    }
                },
            )

            if propuesta is None:
                if intento == MAX_INTENTOS_JSON:
                    uso_error = UsoProveedor(
                        proveedor=self.nombre,
                        modelo=modelo,
                        version_prompt=version_prompt,
                        tokens_entrada=tokens_entrada_total,
                        tokens_salida=tokens_salida_total,
                        costo_estimado_usd=costo_total,
                        latencia_ms=latencia_total_ms,
                        version_precio=self._version_precio,
                        costo_origen=_origen_agregado(),
                        costo_conocido=costo_total_conocido,
                    )
                    raise self._fallo(
                        "respuesta_invalida",
                        "El Proveedor devolvió una respuesta que no es JSON válido o no cumple "
                        f"el esquema esperado tras {MAX_INTENTOS_JSON} intentos.",
                        transitorio=False,
                        cobro_confirmado=True,
                        intento=intento,
                        modelo=modelo,
                        version_prompt=version_prompt,
                        http_status=respuesta.status_code,
                        uso=uso_error,
                    )
                continue

            uso = UsoProveedor(
                proveedor=self.nombre,
                modelo=modelo,
                version_prompt=version_prompt,
                tokens_entrada=tokens_entrada_total,
                tokens_salida=tokens_salida_total,
                costo_estimado_usd=costo_total,
                latencia_ms=latencia_total_ms,
                version_precio=self._version_precio,
                costo_origen=_origen_agregado(),
                costo_conocido=costo_total_conocido,
            )
            return propuesta, uso

        raise AssertionError("bucle de intentos inalcanzable")  # pragma: no cover


__all__ = [
    "LADO_TILE_PX",
    "MAX_BYTES_PROMPT",
    "MAX_DPI_PERMITIDO",
    "MAX_INTENTOS_JSON",
    "MAX_LADO_IMAGEN_PX",
    "MAX_PIXELES_POR_PAGINA",
    "MAX_TILES_POR_PAGINA",
    "MIN_DPI_PERMITIDO",
    "MODELOS_CON_RAZONAMIENTO",
    "NOMBRE_PROVEEDOR",
    "TEMPERATURA",
    "TOKENS_BASE_IMAGEN",
    "TOKENS_ENTRADA_MAX_POR_PAGINA",
    "TOKENS_ENTRADA_MAX_PROMPT",
    "TOKENS_IMAGEN_MAX_POR_PAGINA",
    "TOKENS_POR_TILE",
    "URL_BASE_POR_DEFECTO",
    "USER_AGENT",
    "ProveedorOpenCodeGo",
    "calcular_tokens_imagen_maximos",
    "parsear_retry_after",
    "precios_por_defecto",
    "version_tabla_precios",
]
