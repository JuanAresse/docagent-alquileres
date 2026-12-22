"""Orquestación durable de la API: encolar/unir, esperar y consultar ejecución."""

from __future__ import annotations

import time

from docagent.api.consultas import obtener_detalle
from docagent.api.dependencias import Servicios
from docagent.api.modelos import DetalleLegajo
from docagent.db.dialecto import bloquear_legajo
from docagent.dominio import ErrorConflicto, ErrorNoEncontrado, EstadoLegajo
from docagent.durable.errores import ErrorEsperaDurable
from docagent.durable.modelos import (
    EjecucionLegajo,
    EstadoTarea,
    TareaDurable,
    TipoTarea,
)
from docagent.durable.repositorio import (
    crear_o_unir_tarea,
    obtener_ejecucion,
    obtener_tarea,
)
from docagent.ingreso import obtener_legajo
from docagent.pipeline.procesador import CODIGO_TRANSICION_INVALIDA, ESTADOS_PROCESABLES
from docagent.reloj import asegurar_utc, formatear_utc

__all__ = [
    "ejecutar_procesamiento_durable",
    "encolar_procesamiento",
    "esperar_tarea",
    "obtener_ejecucion_legajo",
]


def _validar_estado_procesable(estado: EstadoLegajo) -> None:
    if estado not in ESTADOS_PROCESABLES:
        raise ErrorConflicto(
            f"El legajo no se puede procesar en estado '{estado.value}'.",
            codigo=CODIGO_TRANSICION_INVALIDA,
        )


def encolar_procesamiento(
    servicios: Servicios, legajo_id: str
) -> tuple[TareaDurable, bool]:
    """Valida el estado como P3 y encola o se une a la tarea activa atómicamente.

    Pasa el Legajo a ``en_procesamiento`` y audita ``procesamiento_iniciado`` una
    sola vez (la primera vez que se encola). Dos POST concurrentes se serializan
    con el lock de la fila del Legajo y el índice único parcial de tareas.
    """
    ahora = asegurar_utc(servicios.reloj())
    with servicios.db.transaccion() as con:
        bloquear_legajo(con, legajo_id)
        fila = con.execute(
            "SELECT estado FROM legajos WHERE id = ?", (legajo_id,)
        ).fetchone()
        if fila is None:
            raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
        estado = EstadoLegajo(str(fila["estado"]))
        _validar_estado_procesable(estado)
        if estado is not EstadoLegajo.EN_PROCESAMIENTO:
            momento_txt = formatear_utc(ahora)
            con.execute(
                "UPDATE legajos SET estado = ?, actualizado_en = ? WHERE id = ?",
                (EstadoLegajo.EN_PROCESAMIENTO.value, momento_txt, legajo_id),
            )
            servicios.auditoria.registrar(
                legajo_id,
                "procesamiento_iniciado",
                servicios.settings.operador,
                {
                    "estado_anterior": estado.value,
                    "estado": EstadoLegajo.EN_PROCESAMIENTO.value,
                    "trace_id": None,
                },
            )
        tarea, creada = crear_o_unir_tarea(
            con,
            tipo=TipoTarea.PROCESAR_LEGAJO,
            legajo_id=legajo_id,
            ahora=ahora,
            limite_presupuesto_usd=servicios.settings.presupuesto_usd_legajo,
        )
    return tarea, creada


def esperar_tarea(
    servicios: Servicios,
    tarea_id: int,
    *,
    timeout_segundos: float | None = None,
    intervalo_segundos: float | None = None,
) -> TareaDurable:
    """Espera (sin bloquear el event loop: corre en el threadpool) hasta estado terminal."""
    limite = (
        servicios.settings.durable_espera_segundos
        if timeout_segundos is None
        else timeout_segundos
    )
    intervalo = (
        servicios.settings.durable_espera_intervalo_segundos
        if intervalo_segundos is None
        else intervalo_segundos
    )
    inicio = time.monotonic()
    while True:
        tarea = obtener_tarea(servicios.db, tarea_id)
        if tarea is None:
            raise ErrorNoEncontrado("La tarea durable no existe.", codigo="tarea_no_encontrada")
        if tarea.estado in {
            EstadoTarea.COMPLETADA,
            EstadoTarea.FALLIDA,
            EstadoTarea.PRESUPUESTO_AGOTADO,
        }:
            return tarea
        if time.monotonic() - inicio >= limite:
            raise ErrorEsperaDurable(
                "El procesamiento durable sigue en curso; consulte el estado del legajo."
            )
        time.sleep(intervalo)


def ejecutar_procesamiento_durable(
    servicios: Servicios, legajo_id: str
) -> DetalleLegajo:
    """Camino durable de ``POST /api/legajos/{id}/procesar``: encola/une y espera."""
    tarea, _creada = encolar_procesamiento(servicios, legajo_id)
    esperar_tarea(servicios, tarea.id)
    return obtener_detalle(servicios.db, legajo_id)


def obtener_ejecucion_legajo(
    servicios: Servicios, legajo_id: str
) -> EjecucionLegajo:
    """Vista aditiva de tareas/intentos/trace_id del Legajo (sin PII)."""
    obtener_legajo(servicios.db, legajo_id)
    return obtener_ejecucion(servicios.db, legajo_id, modo=servicios.settings.ejecucion)
