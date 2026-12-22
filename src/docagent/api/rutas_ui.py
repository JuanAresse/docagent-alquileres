"""UI Jinja2: bandeja de excepciones, detalle del Legajo y acciones de revisión humana."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from docagent.api.carga import leer_archivos_subidos
from docagent.api.consultas import listar_legajos, obtener_detalle
from docagent.api.dependencias import (
    Servicios,
    crear_generador,
    crear_revisor,
    obtener_servicios,
)
from docagent.dominio import (
    ErrorDominio,
    EstadoExcepcion,
    EstadoLegajo,
    TipoDocumento,
)
from docagent.extraccion.campos import REQUERIDOS_POR_TIPO
from docagent.ingreso import (
    MOTIVOS_TEXTO,
    LegajoRecepcion,
    mensaje_motivo,
    parsear_fecha_referencia,
    recibir_legajo,
)
from docagent.revision import REGLAS_ASIGNAR_VALOR
from docagent.verificacion import admiten_waiver
from docagent.verificacion.verificador import R01

DIRECTORIO_PLANTILLAS = Path(__file__).resolve().parents[1] / "templates"
plantillas = Jinja2Templates(directory=str(DIRECTORIO_PLANTILLAS))

router = APIRouter(tags=["ui"])

_ESTADOS_RECHAZO: frozenset[EstadoLegajo] = frozenset(
    {EstadoLegajo.REQUIERE_REVISION, EstadoLegajo.LISTO_PARA_APROBACION}
)


def _contexto_base(servicios: Servicios) -> dict[str, object]:
    return {
        "operador": servicios.settings.operador,
        "max_tamano_mb": servicios.settings.max_tamano_archivo_mb,
    }


def _contexto_inicio(
    servicios: Servicios,
    *,
    estado_filtro: EstadoLegajo | None = None,
    error_filtro: str | None = None,
) -> dict[str, object]:
    return {
        **_contexto_base(servicios),
        "legajos": listar_legajos(servicios.db, estado_filtro),
        "estados": [estado.value for estado in EstadoLegajo],
        "estado_filtro": "" if estado_filtro is None else estado_filtro.value,
        "error_filtro": error_filtro,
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


def _contexto_detalle(
    servicios: Servicios,
    legajo_id: str,
    *,
    error: dict[str, str] | None = None,
) -> dict[str, object]:
    detalle = obtener_detalle(servicios.db, legajo_id)
    documentos_por_id = {documento.id: documento for documento in detalle.documentos}
    campos_por_clave = {
        (campo.documento_id, campo.campo): campo for campo in detalle.campos
    }
    tipos_por_documento: dict[int, TipoDocumento] = {}
    for documento in detalle.documentos:
        if documento.clasificacion is not None:
            tipos_por_documento[documento.id] = documento.clasificacion.tipo
    puede_resolver = detalle.estado is EstadoLegajo.REQUIERE_REVISION
    puede_rechazar = detalle.estado in _ESTADOS_RECHAZO
    puede_aprobar = detalle.estado is EstadoLegajo.LISTO_PARA_APROBACION
    puede_generar_contrato = detalle.estado is EstadoLegajo.APROBADO
    estado_contrato_generado = detalle.estado is EstadoLegajo.CONTRATO_GENERADO
    acciones_excepciones: dict[int, dict[str, object]] = {}
    for excepcion in detalle.excepciones:
        if excepcion.estado is not EstadoExcepcion.ABIERTA:
            continue
        formularios: list[dict[str, object]] = []
        if puede_resolver and excepcion.regla_id in REGLAS_ASIGNAR_VALOR:
            for referencia in excepcion.referencias:
                if referencia.campo is None:
                    continue
                if referencia.documento_id is not None:
                    documentos_destino = [referencia.documento_id]
                else:
                    documentos_destino = []
                    for documento in detalle.documentos:
                        tipo_documento = tipos_por_documento.get(documento.id)
                        if tipo_documento is None:
                            continue
                        if referencia.campo in REQUERIDOS_POR_TIPO[tipo_documento]:
                            documentos_destino.append(documento.id)
                for documento_id in documentos_destino:
                    campo = campos_por_clave.get((documento_id, referencia.campo))
                    candidatos: list[dict[str, str]] = []
                    if campo is not None and campo.candidatos:
                        candidatos = [
                            {"fuente": fuente, "valor": valor}
                            for fuente, valor in sorted(campo.candidatos.items())
                        ]
                    documento_destino = documentos_por_id.get(documento_id)
                    formularios.append(
                        {
                            "documento_id": documento_id,
                            "documento_nombre": (
                                documento_destino.nombre_original
                                if documento_destino is not None
                                else str(documento_id)
                            ),
                            "campo": referencia.campo,
                            "candidatos": candidatos,
                        }
                    )
        acciones_excepciones[excepcion.id] = {
            "admite_asignar": bool(formularios) and puede_resolver,
            "formularios_asignar": formularios if puede_resolver else [],
            "admite_aceptar": puede_resolver and admiten_waiver(excepcion.regla_id),
            "solo_rechazar": puede_resolver and excepcion.regla_id == R01,
            "sin_acciones": not puede_resolver,
        }
    return {
        **_contexto_base(servicios),
        "detalle": detalle,
        "documentos_por_id": documentos_por_id,
        "acciones_excepciones": acciones_excepciones,
        "puede_resolver": puede_resolver,
        "puede_rechazar": puede_rechazar,
        "puede_aprobar": puede_aprobar,
        "puede_generar_contrato": puede_generar_contrato,
        "estado_contrato_generado": estado_contrato_generado,
        "estado_rechazado": detalle.estado is EstadoLegajo.RECHAZADO,
        "error": error,
    }


def _respuesta_error_ui(
    request: Request, servicios: Servicios, exc: ErrorDominio
) -> Response:
    contexto: dict[str, object] = {
        **_contexto_base(servicios),
        "mensaje": exc.mensaje,
    }
    return plantillas.TemplateResponse(
        request, "error.html", contexto, status_code=exc.estado_http
    )


def _respuesta_detalle_con_error(
    request: Request,
    servicios: Servicios,
    legajo_id: str,
    error: dict[str, str],
    *,
    status_code: int,
) -> Response:
    try:
        contexto = _contexto_detalle(servicios, legajo_id, error=error)
    except ErrorDominio as exc:
        return _respuesta_error_ui(request, servicios, exc)
    return plantillas.TemplateResponse(
        request, "legajo_detalle.html", contexto, status_code=status_code
    )


@router.get("/", response_class=HTMLResponse)
def pagina_inicial(
    request: Request,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    estado: str | None = None,
) -> HTMLResponse:
    """Página inicial con formulario de carga y Bandeja de excepciones filtrable."""
    estado_filtro: EstadoLegajo | None = None
    error_filtro: str | None = None
    status_code = 200
    if estado is not None and estado.strip():
        try:
            estado_filtro = EstadoLegajo(estado.strip())
        except ValueError:
            error_filtro = "El estado de filtro indicado no es válido."
            status_code = 422
    contexto: dict[str, object] = {
        **_contexto_inicio(servicios, estado_filtro=estado_filtro, error_filtro=error_filtro),
        "errores": None,
        "fecha_referencia": "",
    }
    return plantillas.TemplateResponse(
        request, "inicio.html", contexto, status_code=status_code
    )


@router.get("/legajos/{legajo_id}", response_class=HTMLResponse)
def detalle_legajo_ui(
    request: Request,
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> Response:
    """Detalle del Legajo con documentos, campos, Hallazgos y formularios de revisión."""
    try:
        contexto = _contexto_detalle(servicios, legajo_id)
    except ErrorDominio as exc:
        return _respuesta_error_ui(request, servicios, exc)
    return plantillas.TemplateResponse(request, "legajo_detalle.html", contexto)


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
            **_contexto_inicio(servicios),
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


@router.post(
    "/ui/legajos/{legajo_id}/excepciones/{excepcion_id}/resolver",
    response_class=HTMLResponse,
)
def resolver_excepcion_ui(
    request: Request,
    legajo_id: str,
    excepcion_id: int,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    accion: Annotated[str | None, Form()] = None,
    motivo: Annotated[str | None, Form()] = None,
    valor: Annotated[str | None, Form()] = None,
    valor_candidato: Annotated[str | None, Form()] = None,
    documento_id: Annotated[str | None, Form()] = None,
    campo: Annotated[str | None, Form()] = None,
) -> Response:
    """Resuelve una Excepción desde la UI; redirige al detalle o re-renderiza el error."""
    documento_parseado: int | None = None
    if documento_id is not None and documento_id.strip():
        try:
            documento_parseado = int(documento_id.strip())
        except ValueError:
            return _respuesta_detalle_con_error(
                request,
                servicios,
                legajo_id,
                {
                    "codigo": "solicitud_invalida",
                    "mensaje": "El documento indicado no es válido.",
                },
                status_code=422,
            )
    texto_corregido = valor.strip() if isinstance(valor, str) else ""
    candidato = valor_candidato.strip() if isinstance(valor_candidato, str) else ""
    valor_efectivo: str | None = texto_corregido or candidato or None
    campo_efectivo = campo.strip() if isinstance(campo, str) and campo.strip() else None
    try:
        crear_revisor(servicios).resolver_excepcion(
            legajo_id,
            excepcion_id,
            accion if accion is not None else "",
            motivo if motivo is not None else "",
            valor=valor_efectivo,
            documento_id=documento_parseado,
            campo=campo_efectivo,
        )
    except ErrorDominio as exc:
        return _respuesta_detalle_con_error(
            request,
            servicios,
            legajo_id,
            {"codigo": exc.codigo, "mensaje": exc.mensaje},
            status_code=exc.estado_http,
        )
    return RedirectResponse(url=f"/legajos/{legajo_id}", status_code=303)


@router.post("/ui/legajos/{legajo_id}/rechazar", response_class=HTMLResponse)
def rechazar_legajo_ui(
    request: Request,
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
    motivo: Annotated[str | None, Form()] = None,
) -> Response:
    """Rechaza el Legajo desde la UI; redirige al detalle o re-renderiza el error."""
    try:
        crear_revisor(servicios).rechazar_legajo(
            legajo_id, motivo if motivo is not None else ""
        )
    except ErrorDominio as exc:
        return _respuesta_detalle_con_error(
            request,
            servicios,
            legajo_id,
            {"codigo": exc.codigo, "mensaje": exc.mensaje},
            status_code=exc.estado_http,
        )
    return RedirectResponse(url=f"/legajos/{legajo_id}", status_code=303)


@router.post("/ui/legajos/{legajo_id}/aprobar", response_class=HTMLResponse)
def aprobar_legajo_ui(
    request: Request,
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> Response:
    """Aprueba el Legajo desde la UI; redirige al detalle o re-renderiza el error."""
    try:
        crear_revisor(servicios).aprobar_legajo(legajo_id)
    except ErrorDominio as exc:
        return _respuesta_detalle_con_error(
            request,
            servicios,
            legajo_id,
            {"codigo": exc.codigo, "mensaje": exc.mensaje},
            status_code=exc.estado_http,
        )
    return RedirectResponse(url=f"/legajos/{legajo_id}", status_code=303)


@router.post("/ui/legajos/{legajo_id}/contrato", response_class=HTMLResponse)
def generar_contrato_ui(
    request: Request,
    legajo_id: str,
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> Response:
    """Genera el Contrato desde la UI; redirige al detalle o re-renderiza el error."""
    try:
        if servicios.settings.ejecucion == "durable":
            from docagent.durable.orquestador import generar_contrato_durable

            generar_contrato_durable(servicios, legajo_id)
        else:
            crear_generador(servicios).generar(legajo_id)
    except ErrorDominio as exc:
        return _respuesta_detalle_con_error(
            request,
            servicios,
            legajo_id,
            {"codigo": exc.codigo, "mensaje": exc.mensaje},
            status_code=exc.estado_http,
        )
    return RedirectResponse(url=f"/legajos/{legajo_id}", status_code=303)
