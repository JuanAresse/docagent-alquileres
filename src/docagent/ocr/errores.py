"""Error tipado del Motor OCR (código estable, mensaje sin contenido, ADR 0005)."""

from __future__ import annotations


class ErrorOcr(Exception):
    """Falla controlada del motor OCR; el Paso Extracción queda ``fallido``."""

    codigo_por_defecto: str = "error_ocr"
    mensaje_por_defecto: str = "El motor OCR no pudo procesar el documento."
    transitorio_por_defecto: bool = False

    def __init__(
        self,
        mensaje: str | None = None,
        *,
        codigo: str | None = None,
        transitorio: bool | None = None,
    ) -> None:
        self.codigo = codigo or self.codigo_por_defecto
        self.mensaje = mensaje or self.mensaje_por_defecto
        self.transitorio = (
            self.transitorio_por_defecto if transitorio is None else transitorio
        )
        super().__init__(self.mensaje)

    def a_dict(self) -> dict[str, object]:
        return {
            "codigo": self.codigo,
            "mensaje": self.mensaje,
            "transitorio": self.transitorio,
            "cobro_confirmado": False,
        }


__all__ = ["ErrorOcr"]
