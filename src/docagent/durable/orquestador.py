"""Orquestación durable de la API: encolar/unir, esperar y consultar ejecución."""

from __future__ import annotations

import time
from typing import Any

from docagent.api.consultas import obtener_detalle
from docagent.api.dependencias import Servicios
from docagent.api.modelos import DetalleLegajo
from docagent.contrato import ContratoGenerado, obtener_ultimo_contrato
from docagent.db.dialecto import bloquear_legajo
from docagent.dominio import ErrorConflicto, ErrorDominio, ErrorNoEncontrado, EstadoLegajo
from docagent.durable.errores import ErrorEsperaDurable, sanear_detalles_error
from docagent.durable.modelos import (
    EjecucionLegajo,
    EstadoTarea,
    TareaDurable,
    TipoTarea,
)
from docagent.durable.repositorio import (
    crear_o_unir_tarea,
    obtener_ejecucion,
    obtener_error_tarea,
    obtener_tarea,
)
from docagent.durable.trazas import (
    guardar_carrier_actual,
    guardar_carrier_actual_si_falta_origen,
)
from docagent.ingreso import obtener_legajo
from docagent.pipeline.procesador import CODIGO_TRANSICION_INVALIDA, ESTADOS_PROCESABLES
from docagent.reloj import asegurar_utc, formatear_utc

__all__ = [
    "ejecutar_procesamiento_durable",
    "encolar_generacion_contrato",
    "encolar_procesamiento",
    "esperar_tarea",
    "generar_contrato_durable",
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
        if creada:
            guardar_carrier_actual_si_falta_origen(
                con,
                legajo_id=legajo_id,
                origen="procesar",
                trazador=servicios.trazador,
                momento=ahora,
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


def _contrato_existente_o_error(
    servicios: Servicios, legajo_id: str
) -> ContratoGenerado:
    contrato = obtener_ultimo_contrato(servicios.db, legajo_id)
    if contrato is None:
        raise ErrorConflicto(
            "El legajo está en contrato_generado pero no tiene Contrato generado "
            "registrado.",
            codigo="contrato_no_encontrado",
        )
    return contrato


def encolar_generacion_contrato(
    servicios: Servicios, legajo_id: str
) -> tuple[TareaDurable | None, bool]:
    """Valida el estado como P3 y encola/une a la tarea ``generar_contrato``.

    Devuelve ``(tarea, ya_existia)``. En ``contrato_generado`` no crea tarea y
    devuelve ``(None, True)``. En cualquier otro estado distinto de ``aprobado``
    lanza ``ErrorConflicto`` 409 ``transicion_invalida`` sin crear tarea; en
    ``aprobado`` sin Snapshot lanza 409 ``snapshot_no_encontrado``. Dos POST
    concurrentes se serializan con el lock de la fila del Legajo y el índice
    único parcial de tareas activas.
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
        if estado is EstadoLegajo.CONTRATO_GENERADO:
            return None, True
        if estado is not EstadoLegajo.APROBADO:
            raise ErrorConflicto(
                f"El legajo no puede generar contrato en estado '{estado.value}'.",
                codigo=CODIGO_TRANSICION_INVALIDA,
            )
        snapshot = con.execute(
            "SELECT 1 FROM snapshots_aprobados WHERE legajo_id = ? LIMIT 1",
            (legajo_id,),
        ).fetchone()
        if snapshot is None:
            raise ErrorConflicto(
                "El legajo no tiene Snapshot aprobado: no se puede generar el contrato.",
                codigo="snapshot_no_encontrado",
            )
        tarea, creada = crear_o_unir_tarea(
            con,
            tipo=TipoTarea.GENERAR_CONTRATO,
            legajo_id=legajo_id,
            ahora=ahora,
            limite_presupuesto_usd=None,
            fecha_emision=ahora.date(),
        )
        if creada:
            guardar_carrier_actual(
                con,
                legajo_id=legajo_id,
                origen="contrato",
                trazador=servicios.trazador,
                momento=ahora,
            )
    # Ya existía solo en contrato_generado; una tarea activa creada o unida se
    # generará en esta tarea y responde 201 como P3.
    return tarea, False


_ESTADO_HTTP_POR_CODIGO: dict[str, int] = {
    "dato_invalido": 422,
    "dato_requerido_faltante": 422,
    "valor_en_conflicto": 422,
    "marcador_residual": 422,
    "legajo_id_invalido": 422,
    "version_invalida": 422,
    "formato_invalido": 422,
    "snapshot_no_encontrado": 409,
    "transicion_invalida": 409,
    "contrato_no_encontrado": 409,
    "contrato_ya_existente": 409,
    "legajo_no_encontrado": 404,
    "archivo_contrato_no_encontrado": 404,
}


def _error_desde_tarea(error: dict[str, Any] | None) -> ErrorDominio:
    if not error:
        return ErrorDominio(
            "No se pudo generar el contrato.",
            codigo="generacion_fallida",
            estado_http=500,
        )
    codigo = str(error.get("codigo") or "generacion_fallida")
    mensaje = str(error.get("mensaje") or "No se pudo generar el contrato.")
    detalles = sanear_detalles_error(error.get("detalles"))
    if codigo == "error_interno_paso":
        codigo = "generacion_fallida"
        mensaje = "No se pudo generar el contrato."
        detalles = None
    estado_http = _ESTADO_HTTP_POR_CODIGO.get(codigo, 500)
    return ErrorDominio(
        mensaje, codigo=codigo, estado_http=estado_http, detalles=detalles
    )


def generar_contrato_durable(
    servicios: Servicios, legajo_id: str
) -> tuple[ContratoGenerado, bool]:
    """Camino durable de ``POST /contrato``: encola/une, espera y devuelve el Contrato.

    Devuelve ``(contrato, ya_existia)``; ``ya_existia=True`` solo cuando el
    Legajo ya estaba en ``contrato_generado`` (respuesta 200 de P3, sin tarea).
    """
    tarea, ya_existia = encolar_generacion_contrato(servicios, legajo_id)
    if tarea is None:
        return _contrato_existente_o_error(servicios, legajo_id), True
    terminada = esperar_tarea(servicios, tarea.id)
    if terminada.estado is EstadoTarea.FALLIDA:
        raise _error_desde_tarea(obtener_error_tarea(servicios.db, tarea.id))
    return _contrato_existente_o_error(servicios, legajo_id), ya_existia


def obtener_ejecucion_legajo(
    servicios: Servicios, legajo_id: str
) -> EjecucionLegajo:
    """Vista aditiva de tareas/intentos/trace_id del Legajo (sin PII)."""
    obtener_legajo(servicios.db, legajo_id)
    return obtener_ejecucion(servicios.db, legajo_id, modo=servicios.settings.ejecucion)
