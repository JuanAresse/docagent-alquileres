"""Worker durable: reclama tareas, ejecuta Pasos y confirma con fencing.

Sin reintentos automáticos en este ticket: un fallo deja Paso ``fallido``,
Legajo ``error_procesamiento``, tarea ``fallida`` e intento ``fallido`` en una
sola transacción con fencing. Un worker vencido recibe ``ErrorArriendoVencido``
y no deja escrituras de dominio ni de auditoría.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.dominio import NombrePaso
from docagent.durable.errores import ErrorArriendoVencido
from docagent.durable.modelos import (
    EstadoTarea,
    TareaReclamada,
    TipoTarea,
)
from docagent.durable.repositorio import (
    actualizar_avance_tarea,
    latir_tarea,
    marcar_tarea_completada,
    marcar_tarea_fallida,
    reclamar_tarea,
    verificar_arriendo,
)
from docagent.observabilidad import con_trace_id, nuevo_trace_id
from docagent.pipeline import Procesador
from docagent.reloj import Reloj, asegurar_utc

logger = logging.getLogger("docagent.durable.worker")


@dataclass(frozen=True)
class ResultadoTrabajo:
    """Resultado de un intento del worker sobre una tarea reclamada."""

    tarea_id: int
    legajo_id: str
    trace_id: str
    estado: EstadoTarea | None
    fencing_rechazado: bool = False


class Worker:
    """Ejecuta tareas durables de procesamiento sobre PostgreSQL."""

    def __init__(
        self,
        *,
        db: BaseDatos,
        procesador: Procesador,
        reloj: Reloj,
        dueno: str,
        arriendo_segundos: float = 30.0,
        heartbeat_segundos: float = 10.0,
        heartbeat_automatico: bool = True,
        tipo: TipoTarea = TipoTarea.PROCESAR_LEGAJO,
        generador_trace_id: Callable[[], str] = nuevo_trace_id,
    ) -> None:
        if arriendo_segundos <= 0:
            raise ValueError("arriendo_segundos debe ser mayor que cero.")
        if heartbeat_segundos <= 0:
            raise ValueError("heartbeat_segundos debe ser mayor que cero.")
        limpio = dueno.strip()
        if not limpio:
            raise ValueError("El dueño del worker no puede estar vacío.")
        self._db = db
        self._procesador = procesador
        self._reloj = reloj
        self._dueno = limpio
        self._arriendo_segundos = float(arriendo_segundos)
        self._heartbeat_segundos = float(heartbeat_segundos)
        self._heartbeat_automatico = heartbeat_automatico
        self._tipo = tipo
        self._generador_trace_id = generador_trace_id

    @property
    def dueno(self) -> str:
        return self._dueno

    def trabajar_una_vez(self) -> ResultadoTrabajo | None:
        """Reclama y ejecuta una tarea elegible; ``None`` si no hay trabajo."""
        ahora = asegurar_utc(self._reloj())
        reclamada = reclamar_tarea(
            self._db,
            dueno=self._dueno,
            ahora=ahora,
            arriendo_segundos=self._arriendo_segundos,
            tipo=self._tipo,
            generador_trace_id=self._generador_trace_id,
        )
        if reclamada is None:
            return None
        return self._ejecutar_reclamada(reclamada)

    def latir(self, reclamada: TareaReclamada) -> bool:
        """Renueva manualmente el arriendo de una tarea reclamada."""
        ahora = asegurar_utc(self._reloj())
        return latir_tarea(
            self._db,
            tarea_id=reclamada.tarea.id,
            intento_id=reclamada.intento_id,
            dueno=self._dueno,
            epoca=reclamada.tarea.epoca,
            ahora=ahora,
            nuevo_vencimiento=ahora + timedelta(seconds=self._arriendo_segundos),
        )

    def _ejecutar_reclamada(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        parar = threading.Event()
        hilo = self._iniciar_heartbeat(reclamada, parar)
        try:
            with con_trace_id(reclamada.trace_id):
                return self._ejecutar_intento(reclamada)
        finally:
            parar.set()
            if hilo is not None:
                hilo.join(timeout=max(self._heartbeat_segundos, 1.0) + 1.0)

    def _iniciar_heartbeat(
        self, reclamada: TareaReclamada, parar: threading.Event
    ) -> threading.Thread | None:
        if not self._heartbeat_automatico:
            return None

        def _bucle() -> None:
            while not parar.wait(self._heartbeat_segundos):
                try:
                    if not self.latir(reclamada):
                        return
                except Exception:
                    logger.warning(
                        "heartbeat_fallido",
                        extra={"datos": {"tarea_id": reclamada.tarea.id}},
                    )
                    return

        hilo = threading.Thread(
            target=_bucle,
            name=f"docagent-heartbeat-{reclamada.tarea.id}",
            daemon=True,
        )
        hilo.start()
        return hilo

    def _resultado(
        self,
        reclamada: TareaReclamada,
        estado: EstadoTarea | None,
        *,
        fencing: bool = False,
    ) -> ResultadoTrabajo:
        return ResultadoTrabajo(
            tarea_id=reclamada.tarea.id,
            legajo_id=reclamada.tarea.legajo_id,
            trace_id=reclamada.trace_id,
            estado=estado,
            fencing_rechazado=fencing,
        )

    def _guardia(self, reclamada: TareaReclamada) -> Callable[[Conexion], None]:
        def _verificar(con: Conexion) -> None:
            verificar_arriendo(
                con,
                tarea_id=reclamada.tarea.id,
                dueno=self._dueno,
                epoca=reclamada.tarea.epoca,
                ahora=asegurar_utc(self._reloj()),
            )

        return _verificar

    def _ejecutar_intento(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        procesador = self._procesador
        legajo_id = reclamada.tarea.legajo_id
        try:
            with self._db.con_guardia(self._guardia(reclamada)):
                try:
                    procesador.preparar_procesamiento(legajo_id)
                except ErrorArriendoVencido:
                    return self._resultado(reclamada, None, fencing=True)
                except Exception as exc:
                    return self._fallar_sin_paso(reclamada, exc)

                while True:
                    paso = procesador.siguiente_paso(legajo_id)
                    if paso is None:
                        return self._finalizar_sin_pasos(reclamada)
                    resultado = self._ejecutar_paso_fenced(reclamada, paso)
                    if resultado is not None:
                        return resultado
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)

    def _finalizar_sin_pasos(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        try:
            with self._db.transaccion() as con:
                self._procesador.sincronizar_estado_final(reclamada.tarea.legajo_id)
                momento = asegurar_utc(self._reloj())
                actualizar_avance_tarea(con, tarea_id=reclamada.tarea.id, momento=momento)
                marcar_tarea_completada(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=momento,
                )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        return self._resultado(reclamada, EstadoTarea.COMPLETADA)

    def _ejecutar_paso_fenced(
        self, reclamada: TareaReclamada, paso: NombrePaso
    ) -> ResultadoTrabajo | None:
        es_ultimo = paso is NombrePaso.VERIFICACION
        legajo_id = reclamada.tarea.legajo_id

        def al_confirmar(con: Conexion) -> None:
            momento = asegurar_utc(self._reloj())
            if es_ultimo:
                marcar_tarea_completada(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=momento,
                )
            else:
                actualizar_avance_tarea(
                    con, tarea_id=reclamada.tarea.id, momento=momento
                )

        try:
            self._procesador.ejecutar_paso(
                legajo_id, paso, al_confirmar=al_confirmar
            )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        except Exception as exc:
            return self._fallar_paso(reclamada, paso, exc)
        if es_ultimo:
            return self._resultado(reclamada, EstadoTarea.COMPLETADA)
        return None

    def _error_json(self, exc: Exception) -> str:
        return serializar_canonico(self._procesador.error_saneado(exc).model_dump(mode="json"))

    def _fallar_paso(
        self, reclamada: TareaReclamada, paso: NombrePaso, exc: Exception
    ) -> ResultadoTrabajo:
        error_json = self._error_json(exc)

        def al_confirmar(con: Conexion) -> None:
            marcar_tarea_fallida(
                con,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                momento=asegurar_utc(self._reloj()),
                error_json=error_json,
            )

        try:
            self._procesador.registrar_fallo_paso(
                reclamada.tarea.legajo_id,
                paso,
                exc,
                al_confirmar=al_confirmar,
            )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        return self._resultado(reclamada, EstadoTarea.FALLIDA)

    def _fallar_sin_paso(
        self, reclamada: TareaReclamada, exc: Exception
    ) -> ResultadoTrabajo:
        error_json = self._error_json(exc)
        try:
            with self._db.transaccion() as con:
                marcar_tarea_fallida(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=asegurar_utc(self._reloj()),
                    error_json=error_json,
                )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        return self._resultado(reclamada, EstadoTarea.FALLIDA)
