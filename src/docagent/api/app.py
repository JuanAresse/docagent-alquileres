"""Factory de la aplicación FastAPI con inyección de dependencias.

``create_app(settings, reloj=..., db=..., proveedor=..., ocr=..., config_reglas=...)``
construye los servicios (settings, base, reloj, auditoría, Proveedor, Motor OCR
y configuración de reglas ``reglas@1``),
configura el logging JSON con redacción de secretos y registra el arranque
(crea ``data_dir`` y aplica migraciones). Por defecto el Proveedor se elige
según ``DOCAGENT_PROVEEDOR`` (``ProveedorFalso``). Si la base no está
disponible al arrancar, la app sigue arriba: ``/api/health`` responde 200 y
``/api/ready`` responde 503 con el código ``base_no_disponible``.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from docagent import __version__
from docagent.api.dependencias import Servicios
from docagent.api.errores import registrar_manejadores
from docagent.api.rutas_legajos import router as router_legajos
from docagent.api.rutas_salud import router as router_salud
from docagent.api.rutas_ui import router as router_ui
from docagent.auditoria import Auditoria
from docagent.config import Settings
from docagent.contrato import ConvertidorPdf, LibreOfficeConvertidor
from docagent.db import BaseDatos, crear_base_datos
from docagent.logging_json import configurar_logging
from docagent.ocr import MotorOcr, crear_ocr
from docagent.proveedores import Proveedor
from docagent.proveedores.fabrica import crear_proveedor
from docagent.reloj import Reloj, reloj_utc
from docagent.verificacion.config import ConfigReglas

logger = logging.getLogger("docagent.api")


def create_app(
    settings: Settings | None = None,
    *,
    reloj: Reloj | None = None,
    db: BaseDatos | None = None,
    proveedor: Proveedor | None = None,
    ocr: MotorOcr | None = None,
    config_reglas: ConfigReglas | None = None,
    convertidor_pdf: ConvertidorPdf | None = None,
) -> FastAPI:
    """Crea la app FastAPI; en producción se llama sin argumentos."""
    settings_efectivos = settings if settings is not None else Settings()
    reloj_efectivo: Reloj = reloj if reloj is not None else reloj_utc
    base = db if db is not None else crear_base_datos(settings_efectivos.db_url)
    proveedor_efectivo = proveedor if proveedor is not None else crear_proveedor(settings_efectivos)
    ocr_efectivo: MotorOcr = ocr if ocr is not None else crear_ocr(settings_efectivos)
    config_reglas_efectiva = (
        config_reglas if config_reglas is not None else settings_efectivos.config_reglas()
    )
    convertidor_efectivo: ConvertidorPdf = (
        convertidor_pdf if convertidor_pdf is not None else LibreOfficeConvertidor()
    )
    servicios = Servicios(
        settings=settings_efectivos,
        db=base,
        reloj=reloj_efectivo,
        auditoria=Auditoria(base, reloj=reloj_efectivo),
        proveedor=proveedor_efectivo,
        ocr=ocr_efectivo,
        config_reglas=config_reglas_efectiva,
        convertidor_pdf=convertidor_efectivo,
    )

    configurar_logging(secretos=settings_efectivos.secretos_conocidos())

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            settings_efectivos.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            logger.error(
                "no_se_pudo_crear_data_dir",
                extra={
                    "datos": {
                        "error": type(exc).__name__,
                        "codigo": "data_dir_no_creado",
                    }
                },
            )
        try:
            aplicadas = base.aplicar_migraciones(reloj=reloj_efectivo)
            logger.info("migraciones_aplicadas", extra={"datos": {"versiones": aplicadas}})
        except Exception as exc:
            logger.error(
                "migraciones_fallidas",
                extra={
                    "datos": {
                        "error": type(exc).__name__,
                        "codigo": "migraciones_fallidas",
                    }
                },
            )
        yield

    app = FastAPI(title="DocAgent", version=__version__, lifespan=lifespan)
    app.state.servicios = servicios
    registrar_manejadores(app)
    app.include_router(router_salud)
    app.include_router(router_legajos)
    app.include_router(router_ui)
    return app
