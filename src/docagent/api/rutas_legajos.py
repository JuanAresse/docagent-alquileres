"""Endpoints HTTP de Legajos: Recepción (``POST /api/legajos``)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile

from docagent.api.carga import leer_archivos_subidos
from docagent.api.dependencias import Servicios, obtener_servicios
from docagent.ingreso import (
    LegajoRecepcion,
    parsear_fecha_referencia,
    recibir_legajo,
)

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
