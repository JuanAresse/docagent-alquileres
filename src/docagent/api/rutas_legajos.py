"""Endpoints HTTP de Legajos: Recepción, procesamiento y detalle."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile

from docagent.api.carga import leer_archivos_subidos
from docagent.api.consultas import obtener_detalle
from docagent.api.dependencias import Servicios, obtener_servicios
from docagent.api.modelos import DetalleLegajo
from docagent.ingreso import (
    LegajoRecepcion,
    parsear_fecha_referencia,
    recibir_legajo,
)
from docagent.pipeline import Procesador

router = APIRouter(tags=["legajos"])


@router.post("/api/legajos", status_code=201, response_model=LegajoRecepcion)
async def crear_legajo(
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    archivos: Annotated[list[UploadFile | str] | None, File()] = None,
    fecha_referencia: Annotated[str | None, Form()] = None,
) -> LegajoRecepcion:
    """Recibe archivos sueltos o un ZIP y crea un Legajo en estado ``ingresado``."""
    fecha = parsear_fecha_referencia(fecha_referencia)
    entrantes = await leer_archivos_subidos(
        archivos, max_tamano_archivo_mb=servicios.settings.max_tamano_archivo_mb
    )
    return recibir_legajo(
        entrantes,
        fecha_referencia=fecha,
        operador=servicios.settings.operador,
        db=servicios.db,
        auditoria=servicios.auditoria,
        reloj=servicios.reloj,
        data_dir=servicios.settings.data_dir,
        max_tamano_archivo_mb=servicios.settings.max_tamano_archivo_mb,
    )


@router.get("/api/legajos/{legajo_id}", response_model=DetalleLegajo)
def obtener_legajo_detalle(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Detalle del Legajo: Documentos con Clasificación, Pasos y uso del Proveedor."""
    return obtener_detalle(servicios.db, legajo_id)


@router.post("/api/legajos/{legajo_id}/procesar", response_model=DetalleLegajo)
def procesar_legajo(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Ejecuta o reanuda el pipeline del Legajo y devuelve su detalle resultante."""
    procesador = Procesador(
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
    procesador.procesar(legajo_id)
    return obtener_detalle(servicios.db, legajo_id)
