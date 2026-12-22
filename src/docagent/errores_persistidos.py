"""Errores saneados persistidos (tareas durables y respuestas de error).

``ErrorTareaDurable`` es el modelo Pydantic ``frozen`` y validado que cruza las
fronteras de persistencia/API del modo durable: ``obtener_error_tarea`` lo
devuelve con ``model_validate_json`` (JSON corrupto o inválido se trata como
``None`` con log controlado), el worker serializa con ``a_json_canonico`` y el
orquestador lo consume sin diccionarios sueltos. ``detalles`` se sanea con
``sanear_detalles_error`` (solo nombres de campos/códigos estructurados, sin
valores personales ni mensajes libres; ADR 0005).

Este módulo es deliberadamente neutral (no importa ``docagent.durable``) para
poder usarse desde ``contrato`` sin ciclos de importación; ``durable.errores``
reexporta ``sanear_detalles_error``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, JsonValue, field_validator

from docagent.canonico import serializar_canonico

if TYPE_CHECKING:
    from docagent.pipeline.modelos import ErrorPaso

_CLAVES_DETALLE_SEGURAS = frozenset({"campo", "codigo", "tipo", "motivo"})


def sanear_detalles_error(detalles: Any) -> Any | None:
    """Conserva solo nombres de campos/códigos estructurados de ``detalles``.

    Descarta cualquier valor libre (posibles datos personales) y devuelve
    ``None`` si no queda ningún detalle seguro. Acepta listas o diccionarios
    como los usa ``ErrorDominio.detalles``.
    """
    if detalles is None:
        return None
    if isinstance(detalles, list):
        limpios = [
            item
            for item in (sanear_detalles_error(elemento) for elemento in detalles)
            if item is not None
        ]
        return limpios or None
    if isinstance(detalles, dict):
        limpio: dict[str, Any] = {}
        for clave, valor in detalles.items():
            if not isinstance(clave, str) or clave not in _CLAVES_DETALLE_SEGURAS:
                continue
            if valor is None or isinstance(valor, (str, int, bool)):
                limpio[clave] = valor
            elif isinstance(valor, list) and all(isinstance(item, str) for item in valor):
                limpio[clave] = list(valor)
        return limpio or None
    return None


class ErrorTareaDurable(BaseModel):
    """Error saneado persistido en ``intentos_tarea.error_json``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    codigo: str
    mensaje: str
    transitorio: bool | None = None
    cobro_confirmado: bool | None = None
    detalles: list[JsonValue] | dict[str, JsonValue] | None = None

    @field_validator("detalles", mode="before")
    @classmethod
    def _sanear_detalles(cls, valor: Any) -> Any:
        return sanear_detalles_error(valor)

    def a_dict(self) -> dict[str, object]:
        """JSON-compatible dict conservando las claves históricas (sin ``detalles`` nulo)."""
        datos: dict[str, object] = self.model_dump(mode="json")
        if self.detalles is None:
            datos.pop("detalles", None)
        return datos

    def a_json_canonico(self) -> str:
        """Serialización canónica persistida (claves ordenadas, sin espacios)."""
        return serializar_canonico(self.a_dict())

    @classmethod
    def desde_error_paso(
        cls, error: ErrorPaso, *, detalles: Any = None
    ) -> ErrorTareaDurable:
        """Construye el error persistido desde el ``ErrorPaso`` saneado del pipeline."""
        return cls(
            codigo=error.codigo,
            mensaje=error.mensaje,
            transitorio=error.transitorio,
            cobro_confirmado=error.cobro_confirmado,
            detalles=detalles,
        )


__all__ = ["ErrorTareaDurable", "sanear_detalles_error"]
