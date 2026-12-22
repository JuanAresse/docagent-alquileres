"""Worker durable: reclama tareas, ejecuta Pasos y confirma con fencing.

Atiende tareas ``procesar_legajo`` (vía ``Procesador``) y ``generar_contrato``
(vía ``GeneradorContrato``). Sin reintentos automáticos en este ticket: un fallo
deja el Paso ``fallido``, la tarea ``fallida`` e intento ``fallido`` en una sola
transacción con fencing (en procesamiento el Legajo pasa a
``error_procesamiento``; en Generación conserva ``aprobado``). Un worker vencido
recibe ``ErrorArriendoVencido`` y no deja escrituras de dominio ni de auditoría.

El CLI ``docagent worker`` construye un worker con ambos ejecutores y, por
defecto (``tipo=None``), reclama tareas de los dos tipos; también se puede
configurar ``Worker(..., tipo=TipoTarea.PROCESAR_LEGAJO)` o
``TipoTarea.GENERAR_CONTRATO`` para dedicarlo a un solo tipo.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from docagent.canonico import serializar_canonico
from docagent.contrato import ContratoGenerado, GeneradorContrato
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.dominio import ErrorDominio, NombrePaso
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
from docagent.pipeline.modelos import ErrorPaso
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
    """Ejecuta tareas durables de procesamiento y generación sobre PostgreSQL."""

    def __init__(
        self,
        *,
        db: BaseDatos,
        reloj: Reloj,
        dueno: str,
        procesador: Procesador | None = None,
        generador: GeneradorContrato | None = None,
        arriendo_segundos: float = 30.0,
        heartbeat_segundos: float = 10.0,
        heartbeat_automatico: bool = True,
        tipo: TipoTarea | None = None,
        generador_trace_id: Callable[[], str] = nuevo_trace_id,
    ) -> None:
        if arriendo_segundos <= 0:
            raise ValueError("arriendo_segundos debe ser mayor que cero.")
        if heartbeat_segundos <= 0:
            raise ValueError("heartbeat_segundos debe ser mayor que cero.")
        limpio = dueno.strip()
        if not limpio:
            raise ValueError("El dueño del worker no puede estar vacío.")
        if procesador is None and generador is None:
            raise ValueError("El worker durable requiere Procesador y/o GeneradorContrato.")
        if tipo is TipoTarea.PROCESAR_LEGAJO and procesador is None:
            raise ValueError("El tipo procesar_legajo requiere un Procesador.")
        if tipo is TipoTarea.GENERAR_CONTRATO and generador is None:
            raise ValueError("El tipo generar_contrato requiere un GeneradorContrato.")
        if tipo is None:
            if procesador is not None and generador is not None:
                tipo_efectivo: TipoTarea | None = None
            elif procesador is not None:
                tipo_efectivo = TipoTarea.PROCESAR_LEGAJO
            else:
                tipo_efectivo = TipoTarea.GENERAR_CONTRATO
        else:
            tipo_efectivo = tipo
        self._db = db
        self._procesador = procesador
        self._generador = generador
        self._reloj = reloj
        self._dueno = limpio
        self._arriendo_segundos = float(arriendo_segundos)
        self._heartbeat_segundos = float(heartbeat_segundos)
        self._heartbeat_automatico = heartbeat_automatico
        self._tipo = tipo_efectivo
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
                if reclamada.tarea.tipo is TipoTarea.GENERAR_CONTRATO:
                    return self._ejecutar_intento_generacion(reclamada)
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
        if self._procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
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
        if self._procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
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
        if self._procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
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
        if self._procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
        return serializar_canonico(self._procesador.error_saneado(exc).model_dump(mode="json"))

    @staticmethod
    def _error_saneado_generacion(exc: Exception) -> ErrorPaso:
        if isinstance(exc, ErrorDominio):
            return ErrorPaso(
                codigo=exc.codigo,
                mensaje=exc.mensaje,
                transitorio=False,
                cobro_confirmado=False,
            )
        logger.error(
            "error_inesperado_en_generacion",
            extra={"datos": {"tipo": type(exc).__name__}},
        )
        return ErrorPaso(
            codigo="error_interno_paso",
            mensaje="El Paso falló por un error interno.",
            transitorio=False,
            cobro_confirmado=False,
        )

    def _fallar_paso(
        self, reclamada: TareaReclamada, paso: NombrePaso, exc: Exception
    ) -> ResultadoTrabajo:
        procesador = self._procesador
        if procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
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
            procesador.registrar_fallo_paso(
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

    def _ejecutar_intento_generacion(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        if self._generador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene GeneradorContrato configurado.")
        generador = self._generador
        legajo_id = reclamada.tarea.legajo_id
        confirmado = False

        def al_confirmar(con: Conexion, _contrato: ContratoGenerado) -> None:
            nonlocal confirmado
            confirmado = True
            marcar_tarea_completada(
                con,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                momento=asegurar_utc(self._reloj()),
            )

        def _confirmar_si_falta() -> None:
            if confirmado:
                return
            with self._db.transaccion() as con:
                marcar_tarea_completada(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=asegurar_utc(self._reloj()),
                )

        try:
            with self._db.con_guardia(self._guardia(reclamada)):
                try:
                    generador.generar(
                        legajo_id,
                        fecha_emision=reclamada.tarea.fecha_emision,
                        al_confirmar=al_confirmar,
                    )
                except ErrorArriendoVencido:
                    return self._resultado(reclamada, None, fencing=True)
                except Exception as exc:
                    return self._fallar_generacion(reclamada, exc)
                if not confirmado:
                    try:
                        _confirmar_si_falta()
                    except ErrorArriendoVencido:
                        return self._resultado(reclamada, None, fencing=True)
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        return self._resultado(reclamada, EstadoTarea.COMPLETADA)

    def _fallar_generacion(
        self, reclamada: TareaReclamada, exc: Exception
    ) -> ResultadoTrabajo:
        if self._generador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene GeneradorContrato configurado.")
        error = self._error_saneado_generacion(exc)
        error_json = serializar_canonico(error.model_dump(mode="json"))

        def al_confirmar(con: Conexion) -> None:
            marcar_tarea_fallida(
                con,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                momento=asegurar_utc(self._reloj()),
                error_json=error_json,
            )

        self._generador.registrar_fallo_generacion(
            reclamada.tarea.legajo_id,
            error,
            fecha_emision=reclamada.tarea.fecha_emision,
            al_confirmar=al_confirmar,
        )
        return self._resultado(reclamada, EstadoTarea.FALLIDA)
