"""Errores tipados del Proveedor (contrato P3-D3, base para los tickets 04 y 10).

Cada error lleva un ``codigo`` estable, si es ``transitorio`` y si hubo
``cobro_confirmado``; el mensaje es legible y nunca incluye contenido del
documento ni claves (ADR 0005). Los adaptadores concretos (OpenCode Go, ticket
10) extienden ``ErrorProveedor`` o lanzan instancias con su propio código.

Ticket 19 agrega metadatos opcionales para el ledger de presupuesto:
``cobro_incierto`` (timeout, conexión cortada, 5xx: pudo cobrarse aunque no se
sepa), ``costo_real_usd``, ``uso`` y ``costo_conocido`` (costo real informado
por el adaptador, p. ej. tras reintentos internos de JSON inválido o acumulado
de intentos previos vía ``con_uso``). ``costo_conocido_usd`` transporta siempre
el subtotal de cargos conocidos aunque el total agregado sea desconocido (p. ej.
un intento sin usage seguido de otro con ``list_cost``), para que el wrapper
detecte anomalías de contrato sin liquidar el total. ``a_dict`` conserva las
cuatro claves del contrato P3.
"""

from __future__ import annotations

import copy
from decimal import Decimal

from docagent.proveedores.modelos import UsoProveedor


class ErrorProveedor(Exception):
    """Error base del Proveedor; el Paso que lo recibe queda ``fallido``."""

    codigo_por_defecto: str = "error_proveedor"
    mensaje_por_defecto: str = "El Proveedor no pudo completar la solicitud."
    transitorio_por_defecto: bool = False
    cobro_confirmado_por_defecto: bool = False
    cobro_incierto_por_defecto: bool = False

    def __init__(
        self,
        mensaje: str | None = None,
        *,
        codigo: str | None = None,
        transitorio: bool | None = None,
        cobro_confirmado: bool | None = None,
        retry_after_segundos: float | None = None,
        cobro_incierto: bool | None = None,
        costo_real_usd: Decimal | None = None,
        uso: UsoProveedor | None = None,
        costo_conocido: bool | None = None,
        costo_conocido_usd: Decimal | None = None,
    ) -> None:
        self.codigo = codigo or self.codigo_por_defecto
        self.mensaje = mensaje or self.mensaje_por_defecto
        self.transitorio = (
            self.transitorio_por_defecto if transitorio is None else transitorio
        )
        self.cobro_confirmado = (
            self.cobro_confirmado_por_defecto if cobro_confirmado is None else cobro_confirmado
        )
        self.cobro_incierto = (
            self.cobro_incierto_por_defecto if cobro_incierto is None else cobro_incierto
        )
        self.retry_after_segundos = retry_after_segundos
        self.uso = uso
        if costo_real_usd is None and uso is not None:
            costo_real_usd = uso.costo_estimado_usd
        self.costo_real_usd = costo_real_usd
        if costo_conocido is None:
            costo_conocido = uso.costo_conocido if uso is not None else True
        self.costo_conocido = costo_conocido
        if costo_conocido_usd is None:
            if uso is not None:
                costo_conocido_usd = uso.costo_conocido_usd
            elif self.costo_conocido and costo_real_usd is not None:
                costo_conocido_usd = costo_real_usd
        self.costo_conocido_usd = costo_conocido_usd
        super().__init__(self.mensaje)

    def con_uso(self, uso: UsoProveedor) -> ErrorProveedor:
        """Copia el error adjuntando el uso acumulado de intentos previos.

        Conserva la subclase, código, transitoriedad, cobro confirmado/incierto
        y ``Retry-After``. El costo total solo se marca conocido si el uso
        agregado lo es; el subtotal de cargos conocidos se conserva siempre en
        ``costo_conocido_usd`` para detectar anomalías aunque el total sea
        desconocido.
        """
        copia: ErrorProveedor = copy.copy(self)
        copia.uso = uso
        copia.costo_conocido = uso.costo_conocido
        copia.costo_real_usd = uso.costo_estimado_usd if uso.costo_conocido else None
        copia.costo_conocido_usd = uso.costo_conocido_usd
        return copia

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


class ErrorPresupuestoDenegado(ErrorPresupuestoExcedido):
    """La reserva de presupuesto del Legajo no entra en el límite vigente.

    Se lanza antes de invocar al Proveedor; no crea reserva ni datos parciales.
    El worker registra el intento como ``presupuesto_denegado`` (ticket 19).
    """

    denegado_por_reserva: bool = True

    def __init__(
        self,
        mensaje: str | None = None,
        *,
        limite_usd: Decimal | None = None,
        comprometido_usd: Decimal | None = None,
        estimado_usd: Decimal | None = None,
    ) -> None:
        self.limite_usd = limite_usd
        self.comprometido_usd = comprometido_usd
        self.estimado_usd = estimado_usd
        if mensaje is None:
            mensaje = (
                "Presupuesto del legajo insuficiente para reservar la llamada al Proveedor "
                f"(estimado {estimado_usd} USD; comprometido {comprometido_usd} USD; "
                f"límite {limite_usd} USD)."
            )
        super().__init__(mensaje, codigo="presupuesto_excedido", costo_conocido=True)
