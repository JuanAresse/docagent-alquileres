"""UI Jinja2 de la Recepción: página inicial con formulario y resultado de carga."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from docagent.api.carga import leer_archivos_subidos
from docagent.api.dependencias import Servicios, obtener_servicios
from docagent.dominio import ErrorDominio
from docagent.ingreso import (
    MOTIVOS_TEXTO,
    LegajoRecepcion,
    mensaje_motivo,
    parsear_fecha_referencia,
    recibir_legajo,
)

DIRECTORIO_PLANTILLAS = Path(__file__).resolve().parents[1] / "templates"
plantillas = Jinja2Templates(directory=str(DIRECTORIO_PLANTILLAS))

router = APIRouter(tags=["ui"])


def _contexto_base(servicios: Servicios) -> dict[str, object]:
    return {
        "operador": servicios.settings.operador,
        "max_tamano_mb": servicios.settings.max_tamano_archivo_mb,
    }


def _errores_para_plantilla(exc: ErrorDominio) -> dict[str, object]:
    detalles: list[dict[str, str | None]] = []
    if isinstance(exc.detalles, list):
        for item in exc.detalles:
            if not isinstance(item, dict):
                continue
            nombre = item.get("nombre") or item.get("campo")
            motivo = str(item.get("motivo") or "")
            mensaje = str(item.get("mensaje") or mensaje_motivo(motivo))
            detalles.append(
                {
                    "nombre": str(nombre) if nombre is not None else None,
                    "motivo": motivo,
                    "mensaje": mensaje,
                }
            )
    return {"codigo": exc.codigo, "mensaje": exc.mensaje, "detalles": detalles}


@router.get("/", response_class=HTMLResponse)
def pagina_inicial(
    request: Request,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> HTMLResponse:
    """Página inicial con el formulario de carga de Legajo."""
    contexto: dict[str, object] = {
        **_contexto_base(servicios),
        "errores": None,
        "fecha_referencia": "",
    }
    return plantillas.TemplateResponse(request, "inicio.html", contexto)


@router.post("/ui/legajos", response_class=HTMLResponse)
async def cargar_legajo_ui(
    request: Request,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    archivos: Annotated[list[UploadFile | str] | None, File()] = None,
    fecha_referencia: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    """Carga un Legajo con el mismo servicio que la API y muestra el resultado o errores."""
    fecha_iso_valida = ""
    try:
        fecha = parsear_fecha_referencia(fecha_referencia)
        if fecha is not None:
            fecha_iso_valida = fecha.isoformat()
        entrantes = await leer_archivos_subidos(
            archivos, max_tamano_archivo_mb=servicios.settings.max_tamano_archivo_mb
        )
        legajo: LegajoRecepcion = recibir_legajo(
            entrantes,
            fecha_referencia=fecha,
            operador=servicios.settings.operador,
            db=servicios.db,
            auditoria=servicios.auditoria,
            reloj=servicios.reloj,
            data_dir=servicios.settings.data_dir,
            max_tamano_archivo_mb=servicios.settings.max_tamano_archivo_mb,
        )
    except ErrorDominio as exc:
        contexto_error: dict[str, object] = {
            **_contexto_base(servicios),
            "errores": _errores_para_plantilla(exc),
            "fecha_referencia": fecha_iso_valida,
        }
        return plantillas.TemplateResponse(
            request, "inicio.html", contexto_error, status_code=exc.estado_http
        )

    contexto_ok: dict[str, object] = {
        **_contexto_base(servicios),
        "legajo": legajo,
        "motivos": MOTIVOS_TEXTO,
    }
    return plantillas.TemplateResponse(request, "legajo_creado.html", contexto_ok)
