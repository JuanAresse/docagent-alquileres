"""Errores tipados del Proveedor (contrato P3-D3, base para los tickets 04 y 10).

Cada error lleva un ``codigo`` estable, si es ``transitorio`` y si hubo
``cobro_confirmado``; el mensaje es legible y nunca incluye contenido del
documento ni claves (ADR 0005). Los adaptadores concretos (OpenCode Go, ticket
10) extienden ``ErrorProveedor`` o lanzan instancias con su propio código.
"""

from __future__ import annotations


class ErrorProveedor(Exception):
    """Error base del Proveedor; el Paso que lo recibe queda ``fallido``."""

    codigo_por_defecto: str = "error_proveedor"
    mensaje_por_defecto: str = "El Proveedor no pudo completar la solicitud."
    transitorio_por_defecto: bool = False
    cobro_confirmado_por_defecto: bool = False

    def __init__(
        self,
        mensaje: str | None = None,
        *,
        codigo: str | None = None,
        transitorio: bool | None = None,
        cobro_confirmado: bool | None = None,
        retry_after_segundos: float | None = None,
    ) -> None:
        self.codigo = codigo or self.codigo_por_defecto
        self.mensaje = mensaje or self.mensaje_por_defecto
        self.transitorio = (
            self.transitorio_por_defecto if transitorio is None else transitorio
        )
        self.cobro_confirmado = (
            self.cobro_confirmado_por_defecto if cobro_confirmado is None else cobro_confirmado
        )
        self.retry_after_segundos = retry_after_segundos
        super().__init__(self.mensaje)

    def a_dict(self) -> dict[str, object]:
        """Representación saneada para persistir como error del Paso."""
        return {
            "codigo": self.codigo,
            "mensaje": self.mensaje,
            "transitorio": self.transitorio,
            "cobro_confirmado": self.cobro_confirmado,
        }


class ErrorFixtureAusente(ErrorProveedor):
    """El ProveedorFalso no tiene fixture para el documento solicitado."""

    codigo_por_defecto = "fixture_ausente"
    mensaje_por_defecto = "El Proveedor no tiene fixture para el documento."


class ErrorExtraccionNoDisponible(ErrorProveedor):
    """El fixture del documento no incluye una propuesta de Extracción."""

    codigo_por_defecto = "extraccion_no_disponible"
    mensaje_por_defecto = "El Proveedor no tiene extracción para el documento."


class ErrorFalloSimulado(ErrorProveedor):
    """Fallo inyectado por el ProveedorFalso para probar la reanudación."""

    codigo_por_defecto = "fallo_simulado"
    mensaje_por_defecto = "Fallo simulado del Proveedor para pruebas."
    transitorio_por_defecto = True


class ErrorPresupuestoExcedido(ErrorProveedor):
    """El costo acumulado ya alcanzó el tope por legajo o por corrida.

    La llamada no se hace; el Paso queda ``fallido`` con código
    ``presupuesto_excedido`` y el Legajo en ``error_procesamiento``. No es
    transitorio (reintentar sin cambiar el presupuesto vuelve a fallar) y no
    hay cobro en la llamada cortada.
    """

    codigo_por_defecto = "presupuesto_excedido"
    mensaje_por_defecto = (
        "El presupuesto configurado para el Proveedor está agotado; no se realizó la llamada."
    )
    transitorio_por_defecto = False
    cobro_confirmado_por_defecto = False
