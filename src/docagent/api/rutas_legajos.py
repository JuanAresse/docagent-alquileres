"""Endpoints HTTP de Legajos: Recepción, procesamiento, detalle, bandeja y revisión."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile

from docagent.api.carga import leer_archivos_subidos
from docagent.api.consultas import listar_legajos as consultar_legajos
from docagent.api.consultas import obtener_detalle
from docagent.api.dependencias import (
    Servicios,
    crear_procesador,
    crear_revisor,
    obtener_servicios,
)
from docagent.api.modelos import (
    DetalleLegajo,
    RechazarLegajoSolicitud,
    ResolverExcepcionSolicitud,
    ResumenLegajo,
)
from docagent.dominio import EstadoLegajo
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


@router.get("/api/legajos", response_model=list[ResumenLegajo])
def listar_legajos(
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    estado: EstadoLegajo | None = None,
) -> list[ResumenLegajo]:
    """Lista resumida de Legajos (bandeja); filtro opcional por Estado del legajo."""
    return consultar_legajos(servicios.db, estado)


@router.get("/api/legajos/{legajo_id}", response_model=DetalleLegajo)
def obtener_legajo_detalle(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Detalle del Legajo: Documentos, Campos, Hallazgos, Excepciones y uso del Proveedor."""
    return obtener_detalle(servicios.db, legajo_id)


@router.post("/api/legajos/{legajo_id}/procesar", response_model=DetalleLegajo)
def procesar_legajo(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Ejecuta o reanuda el pipeline del Legajo y devuelve su detalle resultante."""
    crear_procesador(servicios).procesar(legajo_id)
    return obtener_detalle(servicios.db, legajo_id)


@router.post(
    "/api/legajos/{legajo_id}/excepciones/{excepcion_id}/resolver",
    response_model=DetalleLegajo,
)
def resolver_excepcion(
    legajo_id: str,
    excepcion_id: int,
    solicitud: ResolverExcepcionSolicitud,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Resuelve una Excepción abierta (asignar valor o aceptar justificada) con motivo."""
    crear_revisor(servicios).resolver_excepcion(
        legajo_id,
        excepcion_id,
        solicitud.accion,
        solicitud.motivo,
        valor=solicitud.valor,
        documento_id=solicitud.documento_id,
        campo=solicitud.campo,
    )
    return obtener_detalle(servicios.db, legajo_id)


@router.post("/api/legajos/{legajo_id}/rechazar", response_model=DetalleLegajo)
def rechazar_legajo(
    legajo_id: str,
    solicitud: RechazarLegajoSolicitud,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Rechaza el Legajo (terminal) desde ``requiere_revision`` o ``listo_para_aprobacion``."""
    crear_revisor(servicios).rechazar_legajo(legajo_id, solicitud.motivo)
    return obtener_detalle(servicios.db, legajo_id)


@router.post("/api/legajos/{legajo_id}/aprobar", response_model=DetalleLegajo)
def aprobar_legajo(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> DetalleLegajo:
    """Aprueba el Legajo en ``listo_para_aprobacion`` y crea el Snapshot v1 inmutable."""
    crear_revisor(servicios).aprobar_legajo(legajo_id)
    return obtener_detalle(servicios.db, legajo_id)
