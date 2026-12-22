"""Fábrica del Proveedor según ``DOCAGENT_PROVEEDOR`` (ADR 0009)."""

from __future__ import annotations

from docagent.config import Settings
from docagent.dominio import ErrorNoDisponible
from docagent.proveedores.falso import ProveedorFalso
from docagent.proveedores.interfaz import Proveedor
from docagent.proveedores.opencode import ProveedorOpenCodeGo


def crear_proveedor(
    settings: Settings, *, aplicar_presupuesto_corrida: bool = True
) -> Proveedor:
    """Devuelve el Proveedor configurado (``falso`` u ``opencode-go``).

    Con ``opencode-go`` sin ``OPENCODE_API_KEY`` (ni en entorno ni en
    ``.env.local``/``../.env.local``) lanza ``ErrorNoDisponible`` con código
    ``proveedor_sin_clave`` al construir, sin exponer secretos.
    ``aplicar_presupuesto_corrida=False`` desactiva el tope de corrida del
    adaptador (lo usa el worker durable, cuyo presupuesto autoritativo es el
    ledger P6); el valor por defecto conserva el comportamiento P3/Eval.
    """
    if settings.proveedor == "falso":
        return ProveedorFalso(
            fixtures=settings.fixtures_falso,
            modelo_clasificacion=settings.modelo_clasificacion,
            modelo_extraccion=settings.modelo_extraccion,
        )
    if settings.proveedor == "opencode-go":
        return ProveedorOpenCodeGo(
            api_key=settings.opencode_api_key,
            base_url=settings.opencode_go_base_url,
            modelo_clasificacion=settings.modelo_clasificacion,
            modelo_extraccion=settings.modelo_extraccion,
            sesion_id=settings.opencode_session_id,
            max_paginas_envio=settings.max_paginas_envio,
            max_tokens=settings.max_tokens_respuesta,
            precios_usd_por_millon=settings.precios_usd_por_millon,
            presupuesto_usd_corrida=settings.presupuesto_usd_corrida,
            aplicar_presupuesto_corrida=aplicar_presupuesto_corrida,
        )
    raise ErrorNoDisponible(
        f"El Proveedor '{settings.proveedor}' no está disponible.",
        codigo="proveedor_no_disponible",
    )
