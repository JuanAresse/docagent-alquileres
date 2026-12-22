"""Ledger de presupuesto por Legajo con reservas y liquidación (ticket 19).

El ledger vive en PostgreSQL (``reservas_presupuesto``) en USD exactos
(``Decimal`` / ``NUMERIC(12,6)``). El wrapper ``ProveedorPresupuestado`` reserva
una cota máxima antes de cada llamada paga, llama fuera de la transacción y
liquida/libera/marca no liquidada según el contrato del adaptador. Las
transiciones de ledger se serializan bloqueando la fila del Legajo y, cuando
corren dentro del worker, la guardia de arriendo (fencing) se aplica a la
transacción externa.

Invariante normal: ``liquidado + abierto + no_liquidado <= límite``. Una
anomalía de contrato (costo real > estimación) se liquida por el costo real, se
marca ``anomalia_contrato``, se audita y corta el Paso sin continuar con
sobregiro silencioso.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, ROUND_UP, Decimal
from typing import Any, TypeVar

from docagent.auditoria import Auditoria
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.db.dialecto import fila_insertada_id, sql_for_update
from docagent.dominio import ErrorDominio, NombrePaso, TipoDocumento
from docagent.durable.errores import ErrorArriendoVencido
from docagent.durable.modelos import EstadoReserva
from docagent.observabilidad import trace_id_actual
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorPresupuestoDenegado,
    ErrorProveedor,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Proveedor,
    Resultado,
    UsoProveedor,
    estimar_costo_maximo_de,
)
from docagent.proveedores.arriendo import con_verificador_arriendo
from docagent.reloj import Reloj, asegurar_utc, formatear_utc

logger = logging.getLogger("docagent.durable.presupuesto")

_SEIS_DECIMALES = Decimal("0.000001")
_CODIGOS_COBRO_INCIERTO = frozenset(
    {"proveedor_timeout", "proveedor_conexion", "proveedor_error_servidor"}
)
_T = TypeVar("_T")

_SELECT_RESERVA = (
    "SELECT id, legajo_id, tarea_id, intento_id, llamada_clave, estado, estimado_usd, "
    "costo_real_usd, liberado_usd, paso, documento_id, operacion, proveedor, modelo, "
    "version_prompt, version_precio, anomalia_contrato, creado_en, actualizado_en "
    "FROM reservas_presupuesto"
)


@dataclass(frozen=True)
class ReservaPresupuesto:
    """Fila de ``reservas_presupuesto`` relevante para el wrapper y la API."""

    id: int
    legajo_id: str
    tarea_id: int
    intento_id: int
    llamada_clave: str
    estado: EstadoReserva
    estimado_usd: Decimal
    costo_real_usd: Decimal | None
    liberado_usd: Decimal
    paso: str | None
    documento_id: int | None
    operacion: str | None
    proveedor: str | None
    modelo: str | None
    version_prompt: str | None
    version_precio: str | None
    anomalia_contrato: bool
    creado_en: datetime
    actualizado_en: datetime


@dataclass(frozen=True)
class ComprometidoLedger:
    """Sumas del ledger del Legajo para chequear la reserva y reportar.

    ``historico_usd`` son filas de ``uso_proveedor`` sin ``reserva_id`` (cargos
    pagados antes de la migración 0015); se suman a lo liquidado sin doble
    conteo porque las filas nuevas enlazan su reserva por ``reserva_id`` único.
    """

    liquidado_reservas_usd: Decimal
    historico_usd: Decimal
    reservado_abierto_usd: Decimal
    no_liquidado_usd: Decimal
    liberado_usd: Decimal
    anomalias_contrato: int

    @property
    def liquidado_usd(self) -> Decimal:
        return self.liquidado_reservas_usd + self.historico_usd

    @property
    def comprometido_usd(self) -> Decimal:
        return self.liquidado_usd + self.reservado_abierto_usd + self.no_liquidado_usd

    @property
    def costo_real_total_usd(self) -> Decimal:
        return self.liquidado_usd


def _decimal_fila(valor: Any) -> Decimal:
    if valor is None:
        return Decimal("0")
    if isinstance(valor, Decimal):
        return valor
    return Decimal(str(valor))


def _validar_usd(valor: Decimal, nombre: str) -> Decimal:
    if not isinstance(valor, Decimal):
        raise ValueError(f"{nombre} debe ser un Decimal en USD.")
    if not valor.is_finite() or valor < 0:
        raise ValueError(f"{nombre} debe ser un monto decimal finito no negativo.")
    return valor


def normalizar_estimacion(valor: Decimal) -> Decimal:
    """Normaliza la estimación a 6 decimales redondeando hacia arriba."""
    return _validar_usd(valor, "estimado_usd").quantize(_SEIS_DECIMALES, rounding=ROUND_UP)


def normalizar_costo(valor: Decimal) -> Decimal:
    """Normaliza un costo real a 6 decimales."""
    return _validar_usd(valor, "costo_real_usd").quantize(
        _SEIS_DECIMALES, rounding=ROUND_HALF_UP
    )


def _como_utc(valor: Any) -> datetime:
    if isinstance(valor, datetime):
        return valor if valor.tzinfo is not None else asegurar_utc(valor)
    from docagent.reloj import parsear_utc

    return parsear_utc(str(valor))


def _reserva_desde_fila(fila: Any) -> ReservaPresupuesto:
    costo = fila["costo_real_usd"]
    return ReservaPresupuesto(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        tarea_id=int(fila["tarea_id"]),
        intento_id=int(fila["intento_id"]),
        llamada_clave=str(fila["llamada_clave"]),
        estado=EstadoReserva(str(fila["estado"])),
        estimado_usd=_decimal_fila(fila["estimado_usd"]),
        costo_real_usd=None if costo is None else _decimal_fila(costo),
        liberado_usd=_decimal_fila(fila["liberado_usd"]),
        paso=None if fila["paso"] is None else str(fila["paso"]),
        documento_id=(
            None if fila["documento_id"] is None else int(fila["documento_id"])
        ),
        operacion=None if fila["operacion"] is None else str(fila["operacion"]),
        proveedor=None if fila["proveedor"] is None else str(fila["proveedor"]),
        modelo=None if fila["modelo"] is None else str(fila["modelo"]),
        version_prompt=(
            None if fila["version_prompt"] is None else str(fila["version_prompt"])
        ),
        version_precio=(
            None if fila["version_precio"] is None else str(fila["version_precio"])
        ),
        anomalia_contrato=bool(fila["anomalia_contrato"]),
        creado_en=_como_utc(fila["creado_en"]),
        actualizado_en=_como_utc(fila["actualizado_en"]),
    )


def calcular_comprometido(con: Conexion, legajo_id: str) -> ComprometidoLedger:
    """Suma reservas y cargos históricos sin reserva (sin doble conteo)."""
    filas = con.execute(
        "SELECT estado, estimado_usd, costo_real_usd, liberado_usd, anomalia_contrato "
        "FROM reservas_presupuesto WHERE legajo_id = ?",
        (legajo_id,),
    ).fetchall()
    liquidado_reservas = Decimal("0")
    abierto = Decimal("0")
    no_liquidado = Decimal("0")
    liberado = Decimal("0")
    anomalias = 0
    for fila in filas:
        estado = str(fila["estado"])
        estimado = _decimal_fila(fila["estimado_usd"])
        costo = (
            Decimal("0")
            if fila["costo_real_usd"] is None
            else _decimal_fila(fila["costo_real_usd"])
        )
        liberado += _decimal_fila(fila["liberado_usd"])
        if bool(fila["anomalia_contrato"]):
            anomalias += 1
        if estado == "liquidada":
            liquidado_reservas += costo
        elif estado == "abierta":
            abierto += estimado
        elif estado == "no_liquidada":
            no_liquidado += estimado
    filas_historicas = con.execute(
        "SELECT costo_estimado_usd FROM uso_proveedor "
        "WHERE legajo_id = ? AND reserva_id IS NULL",
        (legajo_id,),
    ).fetchall()
    historico = Decimal("0")
    for fila in filas_historicas:
        historico += _decimal_fila(fila["costo_estimado_usd"])
    return ComprometidoLedger(
        liquidado_reservas_usd=liquidado_reservas,
        historico_usd=historico,
        reservado_abierto_usd=abierto,
        no_liquidado_usd=no_liquidado,
        liberado_usd=liberado,
        anomalias_contrato=anomalias,
    )


def _bloquear_cuenta(con: Conexion, legajo_id: str, momento: datetime) -> None:
    """Bloquea la cuenta de presupuesto del Legajo (fila dedicada FOR UPDATE)."""
    ahora = asegurar_utc(momento)
    con.execute(
        "INSERT INTO cuentas_presupuesto (legajo_id, creado_en, actualizado_en) "
        "VALUES (?, ?, ?) ON CONFLICT (legajo_id) DO NOTHING",
        (legajo_id, ahora, ahora),
    )
    sufijo = sql_for_update(con)
    con.execute(
        f"SELECT legajo_id FROM cuentas_presupuesto WHERE legajo_id = ?{sufijo}",
        (legajo_id,),
    )


def _limite_de_tarea(con: Conexion, *, tarea_id: int, legajo_id: str) -> Decimal:
    fila = con.execute(
        "SELECT limite_presupuesto_usd FROM tareas_durables WHERE id = ? AND legajo_id = ?",
        (tarea_id, legajo_id),
    ).fetchone()
    if fila is None:
        raise RuntimeError("La tarea durable de la reserva no existe para el Legajo.")
    limite = fila["limite_presupuesto_usd"]
    if limite is None:
        return Decimal("0")
    return _decimal_fila(limite)


def reservar_presupuesto(
    db: BaseDatos,
    *,
    legajo_id: str,
    tarea_id: int,
    intento_id: int,
    llamada_clave: str,
    estimado_usd: Decimal,
    paso: NombrePaso,
    documento_id: int | None,
    operacion: str,
    proveedor: str,
    modelo: str,
    version_prompt: str,
    version_precio: str | None,
    momento: datetime,
) -> ReservaPresupuesto:
    """Reserva una llamada paga si entra en el límite vigente del Legajo.

    Bloquea la fila del Legajo en una transacción corta, verifica
    ``liquidado + abierto + no_liquidado + estimado <= límite`` e inserta una
    reserva ``abierta`` única por ``(intento_id, llamada_clave)``. Si no entra
    lanza ``ErrorPresupuestoDenegado`` sin crear reserva ni llamar al Proveedor.
    """
    ahora = asegurar_utc(momento)
    estimado = normalizar_estimacion(estimado_usd)
    with db.transaccion() as con:
        _bloquear_cuenta(con, legajo_id, ahora)
        limite = _limite_de_tarea(con, tarea_id=tarea_id, legajo_id=legajo_id)
        existente = con.execute(
            "SELECT id FROM reservas_presupuesto WHERE intento_id = ? AND llamada_clave = ?",
            (intento_id, llamada_clave),
        ).fetchone()
        if existente is not None:
            raise ErrorProveedor(
                "Ya existe una reserva de presupuesto para esta llamada del intento.",
                codigo="reserva_duplicada",
                transitorio=False,
                cobro_confirmado=False,
            )
        comprometido = calcular_comprometido(con, legajo_id)
        if comprometido.comprometido_usd + estimado > limite:
            raise ErrorPresupuestoDenegado(
                limite_usd=limite,
                comprometido_usd=comprometido.comprometido_usd,
                estimado_usd=estimado,
            )
        reserva_id = fila_insertada_id(
            con.execute(
                "INSERT INTO reservas_presupuesto (legajo_id, tarea_id, intento_id, "
                "llamada_clave, estado, estimado_usd, costo_real_usd, liberado_usd, paso, "
                "documento_id, operacion, proveedor, modelo, version_prompt, version_precio, "
                "anomalia_contrato, creado_en, actualizado_en) "
                "VALUES (?, ?, ?, ?, 'abierta', ?, NULL, 0, ?, ?, ?, ?, ?, ?, ?, FALSE, ?, ?) "
                "RETURNING id",
                (
                    legajo_id,
                    tarea_id,
                    intento_id,
                    llamada_clave,
                    estimado,
                    paso.value,
                    documento_id,
                    operacion,
                    proveedor,
                    modelo,
                    version_prompt,
                    version_precio,
                    ahora,
                    ahora,
                ),
            )
        )
        fila = con.execute(f"{_SELECT_RESERVA} WHERE id = ?", (reserva_id,)).fetchone()
        if fila is None:  # pragma: no cover - recién insertada
            raise RuntimeError("La reserva recién creada no se encontró.")
        return _reserva_desde_fila(fila)


def _bloquear_reserva(con: Conexion, reserva_id: int) -> Any:
    sufijo = sql_for_update(con)
    return con.execute(
        f"SELECT id, estimado_usd, estado FROM reservas_presupuesto WHERE id = ?{sufijo}",
        (reserva_id,),
    ).fetchone()


def cerrar_reservas_abiertas_intento(
    con: Conexion, *, intento_id: int, momento: datetime
) -> int:
    """Pasa a ``no_liquidada`` las reservas abiertas del intento (conservador)."""
    cursor = con.execute(
        "UPDATE reservas_presupuesto SET estado = 'no_liquidada', actualizado_en = ? "
        "WHERE intento_id = ? AND estado = 'abierta'",
        (asegurar_utc(momento), intento_id),
    )
    return int(cursor.rowcount)


def marcar_no_liquidada(con: Conexion, *, reserva_id: int, momento: datetime) -> bool:
    """Marca ``no_liquidada`` una reserva abierta; ``False`` si ya estaba cerrada."""
    cursor = con.execute(
        "UPDATE reservas_presupuesto SET estado = 'no_liquidada', actualizado_en = ? "
        "WHERE id = ? AND estado = 'abierta'",
        (asegurar_utc(momento), reserva_id),
    )
    return int(cursor.rowcount) == 1


def liberar_reserva(con: Conexion, *, reserva_id: int, momento: datetime) -> bool:
    """Libera una reserva abierta sin cobro confirmado; ``False`` si ya estaba cerrada."""
    cursor = con.execute(
        "UPDATE reservas_presupuesto SET estado = 'liberada', "
        "liberado_usd = estimado_usd, actualizado_en = ? "
        "WHERE id = ? AND estado = 'abierta'",
        (asegurar_utc(momento), reserva_id),
    )
    return int(cursor.rowcount) == 1


def liquidar_reserva(
    con: Conexion,
    *,
    reserva_id: int,
    costo_real_usd: Decimal,
    momento: datetime,
) -> tuple[bool, bool]:
    """Liquida una reserva abierta al costo real.

    Devuelve ``(liquidada, anomalia_contrato)``. Si la reserva ya no está
    ``abierta`` devuelve ``(False, False)`` y no la modifica: una reserva nunca
    se liquida dos veces. Si el costo real supera la estimación se registra la
    anomalía de contrato y no se libera diferencia.
    """
    ahora = asegurar_utc(momento)
    costo = normalizar_costo(costo_real_usd)
    fila = _bloquear_reserva(con, reserva_id)
    if fila is None or str(fila["estado"]) != "abierta":
        return False, False
    estimado = _decimal_fila(fila["estimado_usd"])
    anomalia = costo_real_usd > estimado
    liberado = Decimal("0") if anomalia else max(Decimal("0"), estimado - costo)
    cursor = con.execute(
        "UPDATE reservas_presupuesto SET estado = 'liquidada', costo_real_usd = ?, "
        "liberado_usd = ?, anomalia_contrato = ?, actualizado_en = ? "
        "WHERE id = ? AND estado = 'abierta'",
        (costo, liberado, anomalia, ahora, reserva_id),
    )
    if int(cursor.rowcount) != 1:
        return False, False
    return True, anomalia


def insertar_uso_proveedor(
    con: Conexion,
    *,
    legajo_id: str,
    paso: NombrePaso,
    documento_id: int | None,
    uso: UsoProveedor,
    momento_txt: str,
    reserva_id: int | None = None,
    trace_id: str | None = None,
) -> None:
    """Inserta una fila de ``uso_proveedor`` de P3 con precio/versión y reserva."""
    trace = trace_id if trace_id is not None else trace_id_actual()
    con.execute(
        "INSERT INTO uso_proveedor (legajo_id, paso, documento_id, proveedor, modelo, "
        "version_prompt, tokens_entrada, tokens_salida, costo_estimado_usd, latencia_ms, "
        "trace_id, creado_en, version_precio, costo_origen, reserva_id, costo_conocido) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            legajo_id,
            paso.value,
            documento_id,
            uso.proveedor,
            uso.modelo,
            uso.version_prompt,
            uso.tokens_entrada,
            uso.tokens_salida,
            str(uso.costo_estimado_usd),
            uso.latencia_ms,
            trace,
            momento_txt,
            uso.version_precio,
            uso.costo_origen,
            reserva_id,
            uso.costo_conocido,
        ),
    )


@dataclass(frozen=True)
class _Contexto:
    operacion: str
    paso: NombrePaso
    documento_id: int
    modelo: str
    version_prompt: str
    version_precio: str | None
    llamada_clave: str


class ProveedorPresupuestado:
    """Wrapper de presupuesto para el camino durable (no se usa en modo en_proceso).

    Implementa ``Proveedor`` y delega en el adaptador real/falso. Antes de cada
    llamada lógica paga reserva la estimación máxima; llama fuera de la
    transacción; ante éxito deja la reserva pendiente para que el ``Procesador``
    la liquide y registre ``UsoProveedor`` en la misma transacción con fencing
    del cacheo del Documento; ante fallo liquida/libera/marca no liquidada en
    una transacción con fencing. Una anomalía de contrato se liquida por el
    costo real, se audita y se corta el Paso.
    """

    def __init__(
        self,
        *,
        proveedor: Proveedor,
        db: BaseDatos,
        reloj: Reloj,
        legajo_id: str,
        tarea_id: int,
        intento_id: int,
        auditoria: Auditoria | None = None,
        verificar_arriendo: Callable[[], None] | None = None,
    ) -> None:
        self._proveedor = proveedor
        self._db = db
        self._reloj = reloj
        self._legajo_id = legajo_id
        self._tarea_id = tarea_id
        self._intento_id = intento_id
        self._auditoria = auditoria
        self._verificar_arriendo = verificar_arriendo
        self._pendiente: ReservaPresupuesto | None = None

    def _comprobar_arriendo(self) -> None:
        if self._verificar_arriendo is not None:
            self._verificar_arriendo()

    # ------------------------------------------------------- interfaz Proveedor

    @property
    def proveedor_base(self) -> Proveedor:
        return self._proveedor

    @property
    def nombre(self) -> str:
        return self._proveedor.nombre

    @property
    def modelo_clasificacion(self) -> str:
        return self._proveedor.modelo_clasificacion

    @property
    def modelo_extraccion(self) -> str:
        return self._proveedor.modelo_extraccion

    @property
    def version_prompt_clasificacion(self) -> str:
        return self._proveedor.version_prompt_clasificacion

    @property
    def version_prompt_extraccion(self) -> str:
        return self._proveedor.version_prompt_extraccion

    def estimar_costo_maximo(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None = None,
    ) -> Decimal:
        estimado = estimar_costo_maximo_de(self._proveedor, operacion, documento, tipo)
        if estimado is None:
            raise ErrorProveedor(
                "El Proveedor no expone una estimación máxima garantizada de costo.",
                codigo="proveedor_sin_estimacion",
                transitorio=False,
                cobro_confirmado=False,
            )
        return estimado

    def clasificar(
        self, documento: DocumentoEntrada
    ) -> Resultado[PropuestaClasificacion]:
        return self._llamar(
            "clasificar",
            documento,
            None,
            lambda: self._proveedor.clasificar(documento),
        )

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        return self._llamar(
            "extraer",
            documento,
            tipo,
            lambda: self._proveedor.extraer(documento, tipo),
        )

    # ------------------------------------------------------------- internos

    def _contexto(
        self, operacion: str, documento: DocumentoEntrada
    ) -> _Contexto:
        if operacion == "clasificar":
            paso = NombrePaso.CLASIFICACION
            modelo = self._proveedor.modelo_clasificacion
            version_prompt = self._proveedor.version_prompt_clasificacion
        else:
            paso = NombrePaso.EXTRACCION
            modelo = self._proveedor.modelo_extraccion
            version_prompt = self._proveedor.version_prompt_extraccion
        version_precio_crudo = getattr(self._proveedor, "version_precio", None)
        version_precio = (
            version_precio_crudo if isinstance(version_precio_crudo, str) else None
        )
        return _Contexto(
            operacion=operacion,
            paso=paso,
            documento_id=documento.id,
            modelo=modelo,
            version_prompt=version_prompt,
            version_precio=version_precio,
            llamada_clave=f"{paso.value}:documento:{documento.id}",
        )

    def _llamar(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None,
        invocar: Callable[[], Resultado[_T]],
    ) -> Resultado[_T]:
        self._comprobar_arriendo()
        contexto = self._contexto(operacion, documento)
        estimado_crudo = self.estimar_costo_maximo(operacion, documento, tipo)
        try:
            estimado = normalizar_estimacion(estimado_crudo)
        except ValueError as exc:
            raise ErrorProveedor(
                "El Proveedor devolvió una estimación de costo inválida.",
                codigo="proveedor_estimacion_invalida",
                transitorio=False,
                cobro_confirmado=False,
            ) from exc
        momento = asegurar_utc(self._reloj())
        reserva = reservar_presupuesto(
            self._db,
            legajo_id=self._legajo_id,
            tarea_id=self._tarea_id,
            intento_id=self._intento_id,
            llamada_clave=contexto.llamada_clave,
            estimado_usd=estimado,
            paso=contexto.paso,
            documento_id=contexto.documento_id,
            operacion=contexto.operacion,
            proveedor=self._proveedor.nombre,
            modelo=contexto.modelo,
            version_prompt=contexto.version_prompt,
            version_precio=contexto.version_precio,
            momento=momento,
        )
        try:
            self._comprobar_arriendo()
            with con_verificador_arriendo(self._verificar_arriendo):
                resultado = invocar()
        except ErrorArriendoVencido:
            raise
        except Exception as exc:
            self._resolver_fallo(reserva, contexto, exc)
            raise

        if not resultado.uso.costo_conocido:
            costo_conocido_acumulado = resultado.uso.costo_conocido_usd
            if costo_conocido_acumulado > reserva.estimado_usd:
                self._anomalia(
                    reserva,
                    contexto,
                    resultado.uso,
                    costo_conocido_acumulado,
                    remanente_incierto=True,
                )
                raise AssertionError("inalcanzable")  # pragma: no cover
            self._pendiente = reserva
            return resultado
        costo_real = resultado.uso.costo_estimado_usd
        if not costo_real.is_finite() or costo_real < 0:
            self._resolver_fallo(
                reserva,
                contexto,
                ErrorProveedor(
                    "El Proveedor devolvió un costo real inválido.",
                    codigo="proveedor_costo_invalido",
                    transitorio=False,
                    cobro_confirmado=False,
                    cobro_incierto=True,
                ),
            )
            raise AssertionError("inalcanzable")  # pragma: no cover
        if costo_real > reserva.estimado_usd:
            self._anomalia(reserva, contexto, resultado.uso, costo_real)
            raise AssertionError("inalcanzable")  # pragma: no cover
        self._pendiente = reserva
        return resultado

    def _uso_para_fallo(
        self, contexto: _Contexto, exc: ErrorProveedor
    ) -> UsoProveedor | None:
        if exc.uso is not None:
            return exc.uso
        monto = (
            exc.costo_real_usd
            if exc.costo_real_usd is not None
            else exc.costo_conocido_usd
        )
        if monto is None:
            return None
        return UsoProveedor(
            proveedor=self._proveedor.nombre,
            modelo=contexto.modelo,
            version_prompt=contexto.version_prompt,
            tokens_entrada=0,
            tokens_salida=0,
            costo_estimado_usd=monto,
            latencia_ms=0,
            version_precio=contexto.version_precio,
            costo_origen=None,
            costo_conocido=exc.costo_conocido,
        )

    @staticmethod
    def _subtotal_conocido_usd(
        exc: ErrorProveedor, uso: UsoProveedor | None
    ) -> Decimal | None:
        """Subtotal de cargos conocidos aunque el total agregado sea desconocido."""
        candidatos: list[Decimal] = []
        if uso is not None:
            candidatos.append(uso.costo_conocido_usd)
        if exc.costo_conocido_usd is not None:
            candidatos.append(exc.costo_conocido_usd)
        if exc.costo_conocido and exc.costo_real_usd is not None:
            candidatos.append(exc.costo_real_usd)
        if not candidatos:
            return None
        return max(candidatos)

    def _resolver_fallo(
        self, reserva: ReservaPresupuesto, contexto: _Contexto, exc: Exception
    ) -> None:
        """Decide liquidada / liberada / no_liquidada para una llamada fallida.

        - Si el subtotal de cargos conocidos (aunque el total agregado sea
          desconocido) supera la estimación máxima, liquida por ese conocido
          como anomalía de contrato y corta la tarea con
          ``anomalia_contrato_presupuesto`` (sin reintento).
        - Costo real conocido informado (p. ej. intentos JSON previos + 429 o
          5xx con usage): liquida por el costo conocido y libera la diferencia.
        - Cobro incierto (timeout/conexión/5xx sin usage) o costo desconocido:
          si el subtotal conocido no supera la estimación, marca
          ``no_liquidada`` conservando el estimado y registra el uso conocido
          previo enlazado sin doble conteo.
        - Sin cobro confirmado (429/4xx/validación): libera.
        """
        if isinstance(exc, ErrorProveedor):
            uso = self._uso_para_fallo(contexto, exc)
            costo_conocido = bool(exc.costo_conocido) and (
                uso is None or uso.costo_conocido
            )
            tiene_costo_conocido = (
                uso is not None
                and uso.costo_conocido
                and bool(exc.costo_conocido)
                and exc.costo_real_usd is not None
            )
            incierto = bool(exc.cobro_incierto) or (
                exc.codigo in _CODIGOS_COBRO_INCIERTO and not tiene_costo_conocido
            )
            subtotal_conocido = self._subtotal_conocido_usd(exc, uso)
            if (
                uso is not None
                and subtotal_conocido is not None
                and subtotal_conocido > reserva.estimado_usd
            ):
                self._liquidar_fallo_con_costo(
                    reserva,
                    contexto,
                    uso,
                    subtotal_conocido,
                    remanente_incierto=True,
                )
                return
            if incierto:
                self._cerrar_simple(reserva, contexto, "no_liquidada", uso=uso)
                return
            if not costo_conocido or (uso is not None and not uso.costo_conocido):
                self._cerrar_simple(reserva, contexto, "no_liquidada", uso=uso)
                return
            if uso is not None and exc.costo_real_usd is not None:
                self._liquidar_fallo_con_costo(reserva, contexto, uso, exc.costo_real_usd)
                return
            if exc.cobro_confirmado:
                self._cerrar_simple(reserva, contexto, "no_liquidada", uso=uso)
                return
            self._cerrar_simple(reserva, contexto, "liberada")
            return
        if isinstance(exc, ErrorDominio):
            self._cerrar_simple(reserva, contexto, "liberada")
            return
        self._cerrar_simple(reserva, contexto, "no_liquidada")

    def _cerrar_simple(
        self,
        reserva: ReservaPresupuesto,
        contexto: _Contexto,
        estado: str,
        *,
        uso: UsoProveedor | None = None,
    ) -> None:
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        with self._db.transaccion() as con:
            _bloquear_cuenta(con, self._legajo_id, momento)
            if estado == "liberada":
                liberar_reserva(con, reserva_id=reserva.id, momento=momento)
                return
            cerrada = marcar_no_liquidada(con, reserva_id=reserva.id, momento=momento)
            if cerrada and uso is not None:
                insertar_uso_proveedor(
                    con,
                    legajo_id=self._legajo_id,
                    paso=contexto.paso,
                    documento_id=contexto.documento_id,
                    uso=uso,
                    momento_txt=momento_txt,
                    reserva_id=reserva.id,
                )

    def _liquidar_fallo_con_costo(
        self,
        reserva: ReservaPresupuesto,
        contexto: _Contexto,
        uso: UsoProveedor,
        costo_real_usd: Decimal,
        *,
        remanente_incierto: bool = False,
    ) -> None:
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        anomalia = False
        with self._db.transaccion() as con:
            _bloquear_cuenta(con, self._legajo_id, momento)
            liquidada, anomalia = liquidar_reserva(
                con, reserva_id=reserva.id, costo_real_usd=costo_real_usd, momento=momento
            )
            if liquidada:
                insertar_uso_proveedor(
                    con,
                    legajo_id=self._legajo_id,
                    paso=contexto.paso,
                    documento_id=contexto.documento_id,
                    uso=uso,
                    momento_txt=momento_txt,
                    reserva_id=reserva.id,
                )
                if anomalia:
                    self._auditar_anomalia(
                        con,
                        contexto,
                        uso,
                        reserva.estimado_usd,
                        costo_real_usd,
                        remanente_incierto=remanente_incierto,
                    )
        if anomalia:
            self._log_anomalia(
                contexto,
                reserva.estimado_usd,
                costo_real_usd,
                remanente_incierto=remanente_incierto,
            )
            raise ErrorProveedor(
                "Anomalía de contrato del Proveedor: el costo real superó la estimación "
                "máxima garantizada; no se continúa.",
                codigo="anomalia_contrato_presupuesto",
                transitorio=False,
                cobro_confirmado=True,
                uso=uso,
                costo_real_usd=costo_real_usd,
            )

    def _anomalia(
        self,
        reserva: ReservaPresupuesto,
        contexto: _Contexto,
        uso: UsoProveedor,
        costo_real_usd: Decimal,
        *,
        remanente_incierto: bool = False,
    ) -> None:
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        with self._db.transaccion() as con:
            _bloquear_cuenta(con, self._legajo_id, momento)
            liquidada, _anomalia = liquidar_reserva(
                con, reserva_id=reserva.id, costo_real_usd=costo_real_usd, momento=momento
            )
            if liquidada:
                insertar_uso_proveedor(
                    con,
                    legajo_id=self._legajo_id,
                    paso=contexto.paso,
                    documento_id=contexto.documento_id,
                    uso=uso,
                    momento_txt=momento_txt,
                    reserva_id=reserva.id,
                )
                self._auditar_anomalia(
                    con,
                    contexto,
                    uso,
                    reserva.estimado_usd,
                    costo_real_usd,
                    remanente_incierto=remanente_incierto,
                )
        self._log_anomalia(
            contexto,
            reserva.estimado_usd,
            costo_real_usd,
            remanente_incierto=remanente_incierto,
        )
        raise ErrorProveedor(
            "Anomalía de contrato del Proveedor: el costo real superó la estimación "
            "máxima garantizada; no se continúa.",
            codigo="anomalia_contrato_presupuesto",
            transitorio=False,
            cobro_confirmado=True,
            uso=uso,
            costo_real_usd=costo_real_usd,
        )

    def _auditar_anomalia(
        self,
        con: Conexion,
        contexto: _Contexto,
        uso: UsoProveedor,
        estimado_usd: Decimal,
        costo_real_usd: Decimal,
        *,
        remanente_incierto: bool = False,
    ) -> None:
        del con
        if self._auditoria is None:
            return
        self._auditoria.registrar(
            self._legajo_id,
            "anomalia_contrato_presupuesto",
            "sistema",
            {
                "llamada_clave": contexto.llamada_clave,
                "paso": contexto.paso.value,
                "documento_id": contexto.documento_id,
                "operacion": contexto.operacion,
                "proveedor": uso.proveedor,
                "modelo": uso.modelo,
                "version_prompt": uso.version_prompt,
                "version_precio": uso.version_precio,
                "estimado_usd": str(estimado_usd),
                "costo_real_usd": str(costo_real_usd),
                "diferencia_usd": str(costo_real_usd - estimado_usd),
                "remanente_incierto": remanente_incierto,
                "trace_id": None,
            },
        )

    def _log_anomalia(
        self,
        contexto: _Contexto,
        estimado_usd: Decimal,
        costo_real_usd: Decimal,
        *,
        remanente_incierto: bool = False,
    ) -> None:
        logger.error(
            "presupuesto_anomalia_contrato",
            extra={
                "datos": {
                    "legajo_id": self._legajo_id,
                    "tarea_id": self._tarea_id,
                    "intento_id": self._intento_id,
                    "llamada_clave": contexto.llamada_clave,
                    "paso": contexto.paso.value,
                    "estimado_usd": str(estimado_usd),
                    "costo_real_usd": str(costo_real_usd),
                    "remanente_incierto": remanente_incierto,
                    "proveedor": self._proveedor.nombre,
                }
            },
        )

    def confirmar_uso_en_transaccion(
        self,
        con: Conexion,
        resultado: Resultado[Any],
        *,
        paso: NombrePaso,
        documento_id: int,
        momento_txt: str,
    ) -> None:
        """Liquida la reserva pendiente e inserta ``UsoProveedor`` en la tx del Paso.

        Se llama desde ``Procesador`` dentro de la transacción con fencing que
        persiste el cache y el uso del Documento. Si la reserva ya no está
        ``abierta`` no se vuelve a liquidar ni a insertar uso.
        """
        reserva = self._pendiente
        if reserva is None:
            raise RuntimeError("No hay reserva de presupuesto pendiente para confirmar.")
        self._pendiente = None
        momento = asegurar_utc(self._reloj())
        _bloquear_cuenta(con, self._legajo_id, momento)
        if not resultado.uso.costo_conocido:
            cerrada = marcar_no_liquidada(con, reserva_id=reserva.id, momento=momento)
            if cerrada:
                insertar_uso_proveedor(
                    con,
                    legajo_id=self._legajo_id,
                    paso=paso,
                    documento_id=documento_id,
                    uso=resultado.uso,
                    momento_txt=momento_txt,
                    reserva_id=reserva.id,
                )
                logger.warning(
                    "presupuesto_costo_desconocido",
                    extra={
                        "datos": {
                            "legajo_id": self._legajo_id,
                            "reserva_id": reserva.id,
                            "llamada_clave": reserva.llamada_clave,
                            "estimado_usd": str(reserva.estimado_usd),
                        }
                    },
                )
            else:
                logger.warning(
                    "reserva_ya_cerrada",
                    extra={
                        "datos": {
                            "legajo_id": self._legajo_id,
                            "reserva_id": reserva.id,
                            "llamada_clave": reserva.llamada_clave,
                        }
                    },
                )
            return
        liquidada, anomalia = liquidar_reserva(
            con,
            reserva_id=reserva.id,
            costo_real_usd=resultado.uso.costo_estimado_usd,
            momento=momento,
        )
        if not liquidada:
            logger.warning(
                "reserva_ya_cerrada",
                extra={
                    "datos": {
                        "legajo_id": self._legajo_id,
                        "reserva_id": reserva.id,
                        "llamada_clave": reserva.llamada_clave,
                    }
                },
            )
            return
        insertar_uso_proveedor(
            con,
            legajo_id=self._legajo_id,
            paso=paso,
            documento_id=documento_id,
            uso=resultado.uso,
            momento_txt=momento_txt,
            reserva_id=reserva.id,
        )
        if anomalia:
            contexto = _Contexto(
                operacion=reserva.operacion or "",
                paso=paso,
                documento_id=documento_id,
                modelo=resultado.uso.modelo,
                version_prompt=resultado.uso.version_prompt,
                version_precio=resultado.uso.version_precio,
                llamada_clave=reserva.llamada_clave,
            )
            self._auditar_anomalia(
                con,
                contexto,
                resultado.uso,
                reserva.estimado_usd,
                resultado.uso.costo_estimado_usd,
            )


__all__ = [
    "ComprometidoLedger",
    "ProveedorPresupuestado",
    "ReservaPresupuesto",
    "calcular_comprometido",
    "cerrar_reservas_abiertas_intento",
    "insertar_uso_proveedor",
    "liberar_reserva",
    "liquidar_reserva",
    "marcar_no_liquidada",
    "normalizar_costo",
    "normalizar_estimacion",
    "reservar_presupuesto",
]
