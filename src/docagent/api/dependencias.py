"""Servicios de la aplicación e inyección de dependencias para FastAPI."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from docagent.auditoria import Auditoria
from docagent.config import Settings
from docagent.db import BaseDatos
from docagent.ocr import MotorOcr
from docagent.proveedores import Proveedor
from docagent.reloj import Reloj
from docagent.verificacion.config import ConfigReglas


@dataclass(frozen=True)
class Servicios:
    """Dependencias compartidas por routers y módulos de dominio."""

    settings: Settings
    db: BaseDatos
    reloj: Reloj
    auditoria: Auditoria
    proveedor: Proveedor
    ocr: MotorOcr
    config_reglas: ConfigReglas


def obtener_servicios(request: Request) -> Servicios:
    """Dependencia FastAPI: recupera los servicios creados por ``create_app``."""
    servicios: object = getattr(request.app.state, "servicios", None)
    if not isinstance(servicios, Servicios):
        raise RuntimeError("La aplicación FastAPI no tiene servicios configurados.")
    return servicios
