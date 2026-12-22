"""Manejadores de errores de la API: códigos estables, mensajes en español.

Cualquier ``ErrorDominio`` se traduce a su ``estado_http`` con el cuerpo
``{"codigo", "mensaje", "detalles"?}``. Los errores de validación de Pydantic se
responden sin eco de los valores recibidos (privacidad, ADR 0005). Los errores
internos responden un cuerpo genérico y se registran en logs estructurados.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from docagent.dominio import ErrorDominio

logger = logging.getLogger("docagent.api.errores")

_CODIGOS_HTTP: dict[int, tuple[str, str]] = {
    404: ("no_encontrado", "El recurso solicitado no existe."),
    405: ("metodo_no_permitido", "El método HTTP no está permitido para este recurso."),
}


def _respuesta_json(estado_http: int, cuerpo: dict[str, Any]) -> JSONResponse:
    return JSONResponse(status_code=estado_http, content=cuerpo)


def _detalles_validacion(errores: list[Any]) -> list[dict[str, str]]:
    detalles: list[dict[str, str]] = []
    for error in errores:
        if not isinstance(error, dict):
            continue
        loc = error.get("loc", ())
        if isinstance(loc, (list, tuple)):
            campo = ".".join(str(parte) for parte in loc if parte != "body")
        else:
            campo = str(loc)
        detalles.append(
            {
                "campo": campo or "solicitud",
                "tipo": str(error.get("type", "valor_invalido")),
            }
        )
    return detalles


async def manejar_error_dominio(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, ErrorDominio):
        return await manejar_error_interno(request, exc)
    logger.warning(
        "error_dominio",
        extra={
            "datos": {
                "codigo": exc.codigo,
                "estado_http": exc.estado_http,
                "ruta": request.url.path,
            }
        },
    )
    return _respuesta_json(exc.estado_http, exc.a_dict())


async def manejar_validacion(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):
        return await manejar_error_interno(request, exc)
    detalles = _detalles_validacion(list(exc.errors()))
    logger.info(
        "solicitud_invalida",
        extra={"datos": {"ruta": request.url.path, "campos": [d["campo"] for d in detalles]}},
    )
    return _respuesta_json(
        422,
        {
            "codigo": "solicitud_invalida",
            "mensaje": "La solicitud no es válida.",
            "detalles": detalles,
        },
    )


async def manejar_http(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        return await manejar_error_interno(request, exc)
    codigo, mensaje = _CODIGOS_HTTP.get(
        exc.status_code, ("error_http", "La solicitud no pudo completarse.")
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={"codigo": codigo, "mensaje": mensaje},
        headers=exc.headers,
    )


async def manejar_error_interno(request: Request, exc: Exception) -> Response:
    # Nunca se loguean str(exc) ni exc_info de excepciones no controladas:
    # podrían contener valores personales o secretos no redactados (ADR 0005).
    logger.error(
        "error_interno",
        extra={
            "datos": {
                "ruta": request.url.path,
                "tipo": type(exc).__name__,
                "codigo": "error_interno",
            }
        },
    )
    return _respuesta_json(
        500,
        {"codigo": "error_interno", "mensaje": "Ocurrió un error interno."},
    )


def registrar_manejadores(app: FastAPI) -> None:
    """Registra los manejadores de error base para todos los routers."""
    app.add_exception_handler(ErrorDominio, manejar_error_dominio)
    app.add_exception_handler(RequestValidationError, manejar_validacion)
    app.add_exception_handler(StarletteHTTPException, manejar_http)
    app.add_exception_handler(Exception, manejar_error_interno)
