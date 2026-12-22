"""Errores del modo durable (fencing y espera de la API)."""

from __future__ import annotations

from typing import Any

from docagent.dominio import ErrorDominio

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


class ErrorArriendoVencido(RuntimeError):
    """El worker ya no posee el arriendo vigente (dueño/época/vencimiento)."""

    codigo = "arriendo_vencido"

    def __init__(self, mensaje: str = "El arriendo de la tarea ya no está vigente.") -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje


class ErrorEsperaDurable(ErrorDominio):
    """La API agotó la espera de la tarea durable; el worker sigue trabajando."""

    codigo_por_defecto = "procesamiento_en_curso"
    estado_http_por_defecto = 504
    mensaje_por_defecto = "El procesamiento durable sigue en curso."


class ErrorIntentosAgotados(ErrorDominio):
    """El Paso en curso ya consumió el máximo de intentos (p. ej. arriendo vencido)."""

    codigo_por_defecto = "intentos_agotados"
    mensaje_por_defecto = (
        "El Paso agotó el máximo de intentos configurado; no se reejecutó."
    )
