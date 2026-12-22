"""Persistencia y selección de carriers W3C por Legajo (ticket 20).

La tabla ``trazas_legajo`` guarda solo ``traceparent`` y, si existe,
``tracestate`` con su ``origen`` (``procesar``, ``aprobar`` o ``contrato``).
Nunca se persisten otros headers (``baggage``) ni datos personales.

Reglas de selección para el worker, que arranca sin contexto OTel en memoria:

- El padre del intento es el contexto remoto extraído del carrier válido de la
  primera traza ``procesar`` del Legajo (la del primer ``POST /procesar``), de
  modo que todos los intentos y la Generación conservan el mismo ``trace_id``.
- Si no hay carrier ``procesar`` válido se prueba con las demás trazas de la
  más reciente a la más antigua (p. ej. un Legajo aprobado fuera de este modo).
- Si no existe carrier o es inválido, el worker abre una traza nueva válida
  (fallback documentado en ``repositorio.reclamar_tarea``).
- Los intentos de Generación agregan además un Link al span de la última
  decisión de aprobación válida, aunque esté en otra traza.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from opentelemetry.context import Context
from opentelemetry.trace import Link

from docagent.db.base_datos import Conexion
from docagent.db.dialecto import fila_insertada_id
from docagent.observabilidad import CarrierW3C, ContextoDocAgent, TrazadorOTel
from docagent.reloj import asegurar_utc, parsear_utc

ORIGENES_TRAZA: frozenset[str] = frozenset({"procesar", "aprobar", "contrato"})


@dataclass(frozen=True)
class TrazaLegajo:
    """Fila de ``trazas_legajo`` (solo claves de traza W3C y origen)."""

    id: int
    legajo_id: str
    traceparent: str
    tracestate: str | None
    origen: str
    creado_en: datetime


def _como_utc(valor: Any) -> datetime:
    if isinstance(valor, datetime):
        return valor if valor.tzinfo is not None else asegurar_utc(valor)
    return parsear_utc(str(valor))


def _traza_desde_fila(fila: Any) -> TrazaLegajo:
    tracestate = fila["tracestate"]
    return TrazaLegajo(
        id=int(fila["id"]),
        legajo_id=str(fila["legajo_id"]),
        traceparent=str(fila["traceparent"]),
        tracestate=None if tracestate is None else str(tracestate),
        origen=str(fila["origen"]),
        creado_en=_como_utc(fila["creado_en"]),
    )


def _validar_origen(origen: str) -> None:
    if origen not in ORIGENES_TRAZA:
        raise ValueError(f"Origen de traza inválido: {origen!r}.")


def listar_trazas_legajo(con: Conexion, legajo_id: str) -> list[TrazaLegajo]:
    """Trazas persistidas del Legajo en orden de inserción ascendente."""
    filas = con.execute(
        "SELECT id, legajo_id, traceparent, tracestate, origen, creado_en "
        "FROM trazas_legajo WHERE legajo_id = ? ORDER BY id ASC",
        (legajo_id,),
    ).fetchall()
    return [_traza_desde_fila(fila) for fila in filas]


def existe_traza_origen(con: Conexion, legajo_id: str, origen: str) -> bool:
    _validar_origen(origen)
    fila = con.execute(
        "SELECT 1 FROM trazas_legajo WHERE legajo_id = ? AND origen = ? LIMIT 1",
        (legajo_id, origen),
    ).fetchone()
    return fila is not None


def guardar_carrier_actual(
    con: Conexion,
    *,
    legajo_id: str,
    origen: str,
    trazador: TrazadorOTel | None,
    momento: datetime,
) -> int | None:
    """Persiste el carrier W3C del span activo si existe una traza activa válida."""
    _validar_origen(origen)
    if trazador is None:
        return None
    carrier: CarrierW3C | None = trazador.inyectar_actual()
    if carrier is None:
        return None
    return guardar_carrier(
        con,
        legajo_id=legajo_id,
        carrier=carrier,
        origen=origen,
        momento=momento,
    )


def guardar_carrier(
    con: Conexion,
    *,
    legajo_id: str,
    carrier: CarrierW3C,
    origen: str,
    momento: datetime,
) -> int:
    """Inserta una fila con solo ``traceparent``/``tracestate`` (sin baggage)."""
    _validar_origen(origen)
    return fila_insertada_id(
        con.execute(
            "INSERT INTO trazas_legajo (legajo_id, traceparent, tracestate, origen, "
            "creado_en) VALUES (?, ?, ?, ?, ?) RETURNING id",
            (
                legajo_id,
                carrier.traceparent,
                carrier.tracestate,
                origen,
                asegurar_utc(momento),
            ),
        )
    )


def guardar_carrier_actual_si_falta_origen(
    con: Conexion,
    *,
    legajo_id: str,
    origen: str,
    trazador: TrazadorOTel | None,
    momento: datetime,
) -> int | None:
    """Persiste el carrier activo solo si todavía no hay traza de ese origen."""
    _validar_origen(origen)
    if existe_traza_origen(con, legajo_id, origen):
        return None
    return guardar_carrier_actual(
        con,
        legajo_id=legajo_id,
        origen=origen,
        trazador=trazador,
        momento=momento,
    )


def elegir_contexto_padre(
    trazas: Sequence[TrazaLegajo], trazador: TrazadorOTel
) -> tuple[Context | None, str | None]:
    """Elige el carrier canónico del Legajo: solo trazas ``procesar`` válidas.

    Las trazas ``aprobar``/``contrato`` no se usan como padre del intento: la
    aprobación se enlaza con un Link y la solicitud de contrato no reemplaza la
    traza del Legajo. Si no hay ninguna traza ``procesar`` válida devuelve
    ``(None, None)``; el worker abre y persiste un fallback válido con ese
    origen para que todos los intentos posteriores compartan el ``trace_id``.
    """
    for traza in trazas:
        if traza.origen != "procesar":
            continue
        contexto = trazador.extraer_contexto(traza.traceparent, traza.tracestate)
        if contexto is not None:
            return contexto, traza.origen
    return None, None


def enlace_aprobacion(
    trazas: Sequence[TrazaLegajo], trazador: TrazadorOTel
) -> Link | None:
    """Link al span de la última decisión de aprobación válida, si existe.

    La aprobación puede estar en otra traza: un Link no fusiona trazas.
    """
    for traza in reversed([t for t in trazas if t.origen == "aprobar"]):
        enlace = trazador.enlace_desde_traceparent(
            traza.traceparent,
            atributos={"docagent.enlace": "aprobacion"},
        )
        if enlace is not None:
            return enlace
    return None


def contexto_intento(
    *,
    legajo_id: str,
    tarea_id: int,
    tipo_tarea: str,
    intento_numero: int,
    arriendo_epoca: int,
    arriendo_dueno: str,
    presupuesto_limite_usd: Decimal | None,
) -> ContextoDocAgent:
    """Arma el ``ContextoDocAgent`` de un intento (sin PII)."""
    return ContextoDocAgent(
        legajo_id=legajo_id,
        tarea_id=tarea_id,
        tipo_tarea=tipo_tarea,
        intento_numero=intento_numero,
        arriendo_epoca=arriendo_epoca,
        arriendo_dueno=arriendo_dueno,
        presupuesto_limite_usd=presupuesto_limite_usd,
    )


__all__ = [
    "ORIGENES_TRAZA",
    "TrazaLegajo",
    "contexto_intento",
    "elegir_contexto_padre",
    "enlace_aprobacion",
    "existe_traza_origen",
    "guardar_carrier",
    "guardar_carrier_actual",
    "guardar_carrier_actual_si_falta_origen",
    "listar_trazas_legajo",
]
