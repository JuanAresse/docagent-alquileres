"""Endpoints HTTP de Legajos: Recepción, procesamiento, detalle, bandeja y revisión."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile

from docagent.api.carga import leer_archivos_subidos
from docagent.api.consultas import contrato_a_detalle, obtener_detalle
from docagent.api.consultas import listar_legajos as consultar_legajos
from docagent.api.dependencias import (
    Servicios,
    crear_generador,
    crear_procesador,
    crear_revisor,
    obtener_servicios,
)
from docagent.api.modelos import (
    ContratoGeneradoDetalle,
    DetalleLegajo,
    RechazarLegajoSolicitud,
    ResolverExcepcionSolicitud,
    ResumenLegajo,
)
from docagent.auditoria import EventoAuditoria, ResultadoIntegridad
from docagent.contrato import TIPO_CONTENIDO_DOCX, TIPO_CONTENIDO_PDF, FormatoContrato
from docagent.dominio import EstadoLegajo
from docagent.durable.modelos import EjecucionLegajo
from docagent.ingreso import (
    LegajoRecepcion,
    obtener_legajo,
    parsear_fecha_referencia,
    recibir_legajo,
)

_RE_NOMBRE_SEGURO = re.compile(r"[^A-Za-z0-9._-]")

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
    if servicios.settings.ejecucion == "durable":
        from docagent.durable.orquestador import ejecutar_procesamiento_durable

        return ejecutar_procesamiento_durable(servicios, legajo_id)
    crear_procesador(servicios).procesar(legajo_id)
    return obtener_detalle(servicios.db, legajo_id)


@router.get("/api/legajos/{legajo_id}/ejecucion", response_model=EjecucionLegajo)
def obtener_ejecucion(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> EjecucionLegajo:
    """Tareas durables, intentos y trace_id del Legajo (vista aditiva, sin PII)."""
    from docagent.durable.orquestador import obtener_ejecucion_legajo

    return obtener_ejecucion_legajo(servicios, legajo_id)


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


@router.post(
    "/api/legajos/{legajo_id}/contrato",
    response_model=ContratoGeneradoDetalle,
    status_code=201,
)
def generar_contrato(
    legajo_id: str,
    response: Response,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> ContratoGeneradoDetalle:
    """Genera el Contrato (DOCX/PDF) en ``aprobado``; idempotente en ``contrato_generado``."""
    if servicios.settings.ejecucion == "durable":
        from docagent.durable.orquestador import generar_contrato_durable

        contrato, ya_existia = generar_contrato_durable(servicios, legajo_id)
    else:
        legajo = obtener_legajo(servicios.db, legajo_id)
        ya_existia = legajo.estado is EstadoLegajo.CONTRATO_GENERADO
        contrato = crear_generador(servicios).generar(legajo_id)
    if ya_existia:
        response.status_code = 200
    return contrato_a_detalle(contrato)


def _nombre_descarga(legajo_id: str, version: int, formato: FormatoContrato) -> str:
    seguro = _RE_NOMBRE_SEGURO.sub("_", legajo_id)
    return f"contrato-{seguro}-v{version}.{formato}"


def _descargar_contrato(
    servicios: Servicios,
    legajo_id: str,
    version: int,
    formato: FormatoContrato,
) -> Response:
    datos = crear_generador(servicios).descargar(legajo_id, version, formato)
    media_type = TIPO_CONTENIDO_DOCX if formato == "docx" else TIPO_CONTENIDO_PDF
    nombre = _nombre_descarga(legajo_id, version, formato)
    return Response(
        content=datos,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{nombre}"'},
    )


@router.get("/api/legajos/{legajo_id}/auditoria", response_model=list[EventoAuditoria])
def listar_auditoria(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> list[EventoAuditoria]:
    """Línea de tiempo de Auditoría del Legajo ordenada por secuencia."""
    obtener_legajo(servicios.db, legajo_id)
    return servicios.auditoria.eventos(legajo_id)


@router.get(
    "/api/legajos/{legajo_id}/auditoria/integridad",
    response_model=ResultadoIntegridad,
)
def verificar_integridad_auditoria(
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> ResultadoIntegridad:
    """Verifica la cadena de hashes y el ancla de Auditoría del Legajo."""
    obtener_legajo(servicios.db, legajo_id)
    return servicios.auditoria.verificar_integridad(legajo_id)


@router.get("/api/legajos/{legajo_id}/contrato/{version}/docx")
def descargar_contrato_docx(
    legajo_id: str,
    version: int,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> Response:
    """Descarga el DOCX del Contrato generado con Content-Type y filename estables."""
    return _descargar_contrato(servicios, legajo_id, version, "docx")


@router.get("/api/legajos/{legajo_id}/contrato/{version}/pdf")
def descargar_contrato_pdf(
    legajo_id: str,
    version: int,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> Response:
    """Descarga el PDF del Contrato generado con Content-Type y filename estables."""
    return _descargar_contrato(servicios, legajo_id, version, "pdf")
