"""Servicios de la aplicación e inyección de dependencias para FastAPI."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from docagent.auditoria import Auditoria
from docagent.config import Settings
from docagent.contrato import ConvertidorPdf, GeneradorContrato
from docagent.db import BaseDatos
from docagent.observabilidad import TrazadorOTel
from docagent.ocr import MotorOcr
from docagent.pipeline import Procesador
from docagent.proveedores import Proveedor
from docagent.reloj import Reloj
from docagent.revision import Revisor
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
    convertidor_pdf: ConvertidorPdf
    trazador: TrazadorOTel | None = None


def obtener_servicios(request: Request) -> Servicios:
    """Dependencia FastAPI: recupera los servicios creados por ``create_app``."""
    servicios: object = getattr(request.app.state, "servicios", None)
    if not isinstance(servicios, Servicios):
        raise RuntimeError("La aplicación FastAPI no tiene servicios configurados.")
    return servicios


def crear_procesador(servicios: Servicios) -> Procesador:
    """Construye el ``Procesador`` de pipeline con los servicios de la app."""
    return Procesador(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=servicios.proveedor,
        reloj=servicios.reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
    )


def crear_revisor(servicios: Servicios) -> Revisor:
    """Construye el ``Revisor`` humano (resolución y rechazo) para API y UI."""
    return Revisor(
        db=servicios.db,
        auditoria=servicios.auditoria,
        reloj=servicios.reloj,
        operador=servicios.settings.operador,
        procesador=crear_procesador(servicios),
        trazador=servicios.trazador,
        modo_durable=servicios.settings.ejecucion == "durable",
    )


def crear_generador(servicios: Servicios) -> GeneradorContrato:
    """Construye el ``GeneradorContrato`` (DOCX/PDF desde el Snapshot) para API y UI."""
    return GeneradorContrato(
        db=servicios.db,
        auditoria=servicios.auditoria,
        reloj=servicios.reloj,
        operador=servicios.settings.operador,
        data_dir=servicios.settings.data_dir,
        convertidor_pdf=servicios.convertidor_pdf,
    )
