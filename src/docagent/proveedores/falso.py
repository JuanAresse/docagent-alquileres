"""ProveedorFalso: adaptador determinista sin red que responde desde fixtures.

Formato exacto de ``fixtures`` (clave = SHA-256 hexadecimal del Documento)::

    {
        "<sha256>": {
            "clasificacion": {
                "tipo": "dni" | "recibo_sueldo" | "contrato_alquiler" | "otro",
                "calidad": "legible" | "rotado" | "borroso" | "ilegible",
                "confianza": "alta" | "media" | "baja",
            },
            "extraccion": {  # opcional; si falta -> ErrorExtraccionNoDisponible
                "campos": {
                    "<campo_canonico>": {
                        "valor": "<valor crudo>",
                        "evidencia": {
                            "pagina": 1,
                            "fragmento": "<texto visible en la página>",
                            "bbox": [x0, y0, x1, y1],  # opcional o null
                        },
                    }
                }
            }
        }
    }

Cada valor puede ser también un ``FixtureDocumento`` ya validado. ``fallar_en``
hace fallar una sola vez a esos hashes; ``fallar_siempre`` los hace fallar en
cada llamada. El contador ``llamadas`` cuenta intentos por documento (incluidos
los fallidos). El uso es simbólico: costo 0, tokens 0 y latencia 0.

``errores`` permite guionar errores tipados de P6 por hash de Documento sin
cambiar el comportamiento por defecto de P3: una secuencia de
``ErrorProveedor`` se consume en orden (timeout, 429 con ``Retry-After``, 5xx,
etc.) y luego el Documento responde normal; un único ``ErrorProveedor`` se
lanza en cada llamada (error permanente o transitorio sostenido). La clave
puede ser el hash (aplica a cualquier operación) o una tupla
``("clasificar" | "extraer", hash)`` para acotar la falla a esa operación. El
contador ``llamadas`` incluye también estas llamadas fallidas.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from docagent.dominio import TipoDocumento
from docagent.fixtures import FixturesPorHash
from docagent.proveedores.errores import (
    ErrorExtraccionNoDisponible,
    ErrorFalloSimulado,
    ErrorFixtureAusente,
    ErrorProveedor,
)
from docagent.proveedores.modelos import (
    VERSION_PROMPT_CLASIFICACION,
    VERSION_PROMPT_EXTRACCION,
    DocumentoEntrada,
    FixtureDocumento,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Resultado,
    UsoProveedor,
    fixture_desde_crudo,
)

_OPERACIONES_VALIDAS = frozenset({"clasificar", "extraer"})
ValorCosto = Decimal | str | int


def _normalizar_fixture(valor: Any) -> FixtureDocumento:
    if isinstance(valor, FixtureDocumento):
        return valor
    if isinstance(valor, Mapping):
        return fixture_desde_crudo(dict(valor))
    return fixture_desde_crudo(valor)


def _a_usd(valor: ValorCosto, nombre: str) -> Decimal:
    try:
        numero = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{nombre} debe ser un monto decimal en USD.") from exc
    if not numero.is_finite() or numero < 0:
        raise ValueError(f"{nombre} debe ser un monto decimal finito no negativo.")
    return numero


def _secuencia_usd(
    valor: ValorCosto | Sequence[ValorCosto], nombre: str
) -> list[Decimal]:
    if isinstance(valor, bool):
        raise TypeError(f"{nombre} debe ser un monto o una secuencia de montos.")
    if isinstance(valor, (str, Decimal, int)):
        return [_a_usd(valor, nombre)]
    if isinstance(valor, Sequence):
        if not valor:
            raise ValueError(f"{nombre} no puede ser una secuencia vacía.")
        return [_a_usd(item, nombre) for item in valor]
    raise TypeError(f"{nombre} debe ser un monto o una secuencia de montos.")


def _valor_secuencia(valores: list[Decimal], indice: int) -> Decimal:
    return valores[min(indice, len(valores) - 1)]


class ProveedorFalso:
    """Proveedor determinista con fixtures por SHA-256 y fallos configurables."""

    def __init__(
        self,
        fixtures: Mapping[str, FixtureDocumento | Mapping[str, Any]] | str | Path | None = None,
        *,
        modelo_clasificacion: str = "falso",
        modelo_extraccion: str = "falso",
        fallar_en: Iterable[str] = (),
        fallar_siempre: Iterable[str] = (),
        errores: Mapping[
            str | tuple[str, str], ErrorProveedor | Sequence[ErrorProveedor]
        ]
        | None = None,
        costo_estimado_usd: ValorCosto = Decimal("0"),
        estimacion_maxima_usd: ValorCosto | None = None,
        costos_por_operacion: Mapping[str, ValorCosto | Sequence[ValorCosto]] | None = None,
        estimaciones_por_operacion: Mapping[str, ValorCosto | Sequence[ValorCosto]]
        | None = None,
    ) -> None:
        self._fuente: FixturesPorHash[FixtureDocumento] = FixturesPorHash(
            fixtures, normalizar=_normalizar_fixture
        )
        self._modelo_clasificacion = modelo_clasificacion
        self._modelo_extraccion = modelo_extraccion
        self._costo_base = _a_usd(costo_estimado_usd, "costo_estimado_usd")
        self._estimacion_base = (
            self._costo_base
            if estimacion_maxima_usd is None
            else _a_usd(estimacion_maxima_usd, "estimacion_maxima_usd")
        )
        self._costos_por_operacion: dict[str, list[Decimal]] = {}
        self._estimaciones_por_operacion: dict[str, list[Decimal]] = {}
        for nombre, mapa in (
            ("costos_por_operacion", costos_por_operacion),
            ("estimaciones_por_operacion", estimaciones_por_operacion),
        ):
            for operacion, valor in (mapa or {}).items():
                if operacion not in _OPERACIONES_VALIDAS:
                    raise ValueError(
                        f"La operación de {nombre} debe ser 'clasificar' o 'extraer'."
                    )
                secuencia = _secuencia_usd(valor, f"{nombre}[{operacion}]")
                if nombre == "costos_por_operacion":
                    self._costos_por_operacion[operacion] = secuencia
                else:
                    self._estimaciones_por_operacion[operacion] = secuencia
        self._costos_sinteticos = bool(
            self._costo_base != 0
            or self._estimacion_base != self._costo_base
            or self._costos_por_operacion
            or self._estimaciones_por_operacion
        )
        self._indices_operacion: dict[str, int] = {}
        self._fallar_en: set[str] = set(fallar_en)
        self._fallar_siempre: set[str] = set(fallar_siempre)
        self._errores_siempre: dict[tuple[str | None, str], ErrorProveedor] = {}
        self._errores_secuencia: dict[tuple[str | None, str], list[ErrorProveedor]] = {}
        for clave, error in (errores or {}).items():
            if isinstance(clave, tuple):
                if len(clave) != 2 or not all(isinstance(parte, str) for parte in clave):
                    raise TypeError("La clave de errores debe ser un hash o (operación, hash).")
                operacion, sha256 = clave[0], clave[1]
                if operacion not in {"clasificar", "extraer"}:
                    raise ValueError(
                        "La operación de errores debe ser 'clasificar' o 'extraer'."
                    )
                destino: tuple[str | None, str] = (operacion, sha256)
            else:
                destino = (None, str(clave))
            if isinstance(error, ErrorProveedor):
                self._errores_siempre[destino] = error
            elif isinstance(error, Sequence):
                self._errores_secuencia[destino] = list(error)
            else:
                raise TypeError(
                    "Cada entrada de errores debe ser un ErrorProveedor o una secuencia de ellos."
                )
        self._llamadas: dict[str, int] = {}
        self._lock = threading.Lock()

    @property
    def nombre(self) -> str:
        return "falso"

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
    def llamadas(self) -> dict[str, int]:
        """Copia del contador de llamadas por SHA-256 de Documento."""
        return dict(self._llamadas)

    @property
    def total_llamadas(self) -> int:
        return sum(self._llamadas.values())

    def llamadas_por_documento(self, sha256: str) -> int:
        return self._llamadas.get(sha256, 0)

    @staticmethod
    def _validar_operacion(operacion: str) -> None:
        if operacion not in _OPERACIONES_VALIDAS:
            raise ValueError("La operación debe ser 'clasificar' o 'extraer'.")

    def _costo_de(self, operacion: str, indice: int) -> Decimal:
        secuencia = self._costos_por_operacion.get(operacion)
        if secuencia is not None:
            return _valor_secuencia(secuencia, indice)
        return self._costo_base

    def _estimacion_de(self, operacion: str, indice: int) -> Decimal:
        secuencia = self._estimaciones_por_operacion.get(operacion)
        if secuencia is not None:
            return _valor_secuencia(secuencia, indice)
        costo = self._costos_por_operacion.get(operacion)
        if costo is not None:
            return _valor_secuencia(costo, indice)
        return self._estimacion_base

    def estimar_costo_maximo(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None = None,
    ) -> Decimal:
        """Cota máxima sintética configurable (por defecto 0, igual que el costo)."""
        del documento, tipo
        self._validar_operacion(operacion)
        with self._lock:
            indice = self._indices_operacion.get(operacion, 0)
            return self._estimacion_de(operacion, indice)

    def _iniciar_llamada(self, operacion: str) -> int:
        with self._lock:
            indice = self._indices_operacion.get(operacion, 0)
            self._indices_operacion[operacion] = indice + 1
            return indice

    def _uso_con_indice(
        self, *, operacion: str, indice: int, modelo: str, version_prompt: str
    ) -> UsoProveedor:
        costo = self._costo_de(operacion, indice)
        return UsoProveedor(
            proveedor=self.nombre,
            modelo=modelo,
            version_prompt=version_prompt,
            tokens_entrada=0,
            tokens_salida=0,
            costo_estimado_usd=costo,
            latencia_ms=0,
            version_precio="sintetico@1" if self._costos_sinteticos else None,
            costo_origen="sintetico" if self._costos_sinteticos else None,
        )

    def _registrar_llamada_y_fallar(self, sha256: str, operacion: str) -> None:
        with self._lock:
            self._llamadas[sha256] = self._llamadas.get(sha256, 0) + 1
            clave_operacion = (operacion, sha256)
            clave_generica = (None, sha256)
            error_siempre = self._errores_siempre.get(clave_operacion)
            if error_siempre is None:
                error_siempre = self._errores_siempre.get(clave_generica)
            error_secuencia: ErrorProveedor | None = None
            secuencia = self._errores_secuencia.get(clave_operacion)
            if not secuencia:
                secuencia = self._errores_secuencia.get(clave_generica)
            if secuencia:
                error_secuencia = secuencia.pop(0)
            falla_siempre = sha256 in self._fallar_siempre
            falla_una = sha256 in self._fallar_en
            if falla_una:
                self._fallar_en.discard(sha256)
        if error_siempre is not None:
            raise error_siempre
        if error_secuencia is not None:
            raise error_secuencia
        if falla_siempre:
            raise ErrorFalloSimulado()
        if falla_una:
            raise ErrorFalloSimulado()

    def _fixture(self, sha256: str) -> FixtureDocumento:
        fixture = self._fuente.obtener(sha256)
        if fixture is None:
            raise ErrorFixtureAusente()
        return fixture

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        indice = self._iniciar_llamada("clasificar")
        self._registrar_llamada_y_fallar(documento.sha256, "clasificar")
        fixture = self._fixture(documento.sha256)
        return Resultado[PropuestaClasificacion](
            propuesta=fixture.clasificacion,
            uso=self._uso_con_indice(
                operacion="clasificar",
                indice=indice,
                modelo=self._modelo_clasificacion,
                version_prompt=VERSION_PROMPT_CLASIFICACION,
            ),
        )

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        indice = self._iniciar_llamada("extraer")
        self._registrar_llamada_y_fallar(documento.sha256, "extraer")
        fixture = self._fixture(documento.sha256)
        if fixture.extraccion is None:
            raise ErrorExtraccionNoDisponible()
        return Resultado[PropuestaExtraccion](
            propuesta=fixture.extraccion,
            uso=self._uso_con_indice(
                operacion="extraer",
                indice=indice,
                modelo=self._modelo_extraccion,
                version_prompt=VERSION_PROMPT_EXTRACCION,
            ),
        )
