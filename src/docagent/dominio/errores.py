"""Errores de dominio con códigos estables y mensajes en español.

La API traduce cualquier ``ErrorDominio`` a su ``estado_http`` con el cuerpo
``{"codigo", "mensaje", "detalles"?}``. Los tickets siguientes reutilizan estas
clases (o pasan ``codigo``/``estado_http`` explícitos) para sus 409, 422, 404.
"""

from __future__ import annotations

from typing import Any, ClassVar


class ErrorDominio(Exception):
    codigo_por_defecto: ClassVar[str] = "error_dominio"
    estado_http_por_defecto: ClassVar[int] = 400
    mensaje_por_defecto: ClassVar[str] = "Error de dominio."

    def __init__(
        self,
        mensaje: str | None = None,
        *,
        codigo: str | None = None,
        estado_http: int | None = None,
        detalles: Any = None,
    ) -> None:
        self.codigo = codigo or self.codigo_por_defecto
        self.estado_http = estado_http or self.estado_http_por_defecto
        self.mensaje = mensaje or self.mensaje_por_defecto
        self.detalles = detalles
        super().__init__(self.mensaje)

    def a_dict(self) -> dict[str, Any]:
        cuerpo: dict[str, Any] = {"codigo": self.codigo, "mensaje": self.mensaje}
        if self.detalles is not None:
            cuerpo["detalles"] = self.detalles
        return cuerpo


class ErrorValidacionDominio(ErrorDominio):
    codigo_por_defecto = "solicitud_invalida"
    estado_http_por_defecto = 422
    mensaje_por_defecto = "La solicitud no es válida."


class ErrorConflicto(ErrorDominio):
    codigo_por_defecto = "conflicto"
    estado_http_por_defecto = 409
    mensaje_por_defecto = "La operación no es válida en el estado actual."


class ErrorNoEncontrado(ErrorDominio):
    codigo_por_defecto = "no_encontrado"
    estado_http_por_defecto = 404
    mensaje_por_defecto = "El recurso solicitado no existe."


class ErrorNoDisponible(ErrorDominio):
    codigo_por_defecto = "servicio_no_disponible"
    estado_http_por_defecto = 503
    mensaje_por_defecto = "El servicio no está disponible."
