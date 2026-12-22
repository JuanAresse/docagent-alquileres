"""Worker durable: reclama tareas, ejecuta Pasos y confirma con fencing.

Los errores transitorios del Paso (``ErrorProveedor``/``ErrorOcr`` con
``transitorio=True``) con intentos disponibles se reprograman con backoff
exponencial Full Jitter persistido en ``disponible_desde``: el intento de tarea
queda ``error_transitorio``, la tarea vuelve a ``en_cola``, el Paso sigue
``en_curso`` y el Legajo ``en_procesamiento``. El worker no duerme ni retiene la
tarea. Los errores permanentes o el agotamiento de intentos dejan Paso
``fallido``, Legajo ``error_procesamiento`` y tarea ``fallida``; el presupuesto
excedido deja la tarea terminal ``presupuesto_agotado``. Todo se confirma en una
transacción con fencing: un worker vencido recibe ``ErrorArriendoVencido`` y no
deja escrituras.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from docagent.canonico import serializar_canonico
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.dominio import EstadoPaso, NombrePaso
from docagent.durable.errores import ErrorArriendoVencido, ErrorIntentosAgotados
from docagent.durable.modelos import (
    EstadoTarea,
    TareaReclamada,
    TipoTarea,
)
from docagent.durable.presupuesto import ProveedorPresupuestado
from docagent.durable.reintentos import PoliticaReintentos
from docagent.durable.repositorio import (
    actualizar_avance_tarea,
    latir_tarea,
    marcar_paso_iniciado_intento,
    marcar_paso_intento,
    marcar_tarea_completada,
    marcar_tarea_fallida,
    marcar_tarea_presupuesto_agotado,
    reclamar_tarea,
    registrar_intento_transitorio,
    verificar_arriendo,
)
from docagent.observabilidad import con_trace_id, nuevo_trace_id
from docagent.pipeline import Procesador
from docagent.pipeline.modelos import ErrorPaso
from docagent.proveedores import ErrorPresupuestoDenegado
from docagent.reloj import Reloj, asegurar_utc, formatear_utc

logger = logging.getLogger("docagent.durable.worker")


@dataclass(frozen=True)
class ResultadoTrabajo:
    """Resultado de un intento del worker sobre una tarea reclamada."""

    tarea_id: int
    legajo_id: str
    trace_id: str
    estado: EstadoTarea | None
    fencing_rechazado: bool = False
    reintento_programado: bool = False
    disponible_en: datetime | None = None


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
        politica_reintentos: PoliticaReintentos | None = None,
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
        self._politica = (
            politica_reintentos if politica_reintentos is not None else PoliticaReintentos()
        )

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

    def _procesador_con_presupuesto(
        self, reclamada: TareaReclamada
    ) -> Procesador:
        base = self._procesador.proveedor
        if isinstance(base, ProveedorPresupuestado):
            base = base.proveedor_base
        envuelto = ProveedorPresupuestado(
            proveedor=base,
            db=self._db,
            reloj=self._reloj,
            legajo_id=reclamada.tarea.legajo_id,
            tarea_id=reclamada.tarea.id,
            intento_id=reclamada.intento_id,
            auditoria=self._procesador.auditoria,
        )
        return self._procesador.con_proveedor(envuelto)

    def _ejecutar_reclamada(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        parar = threading.Event()
        hilo = self._iniciar_heartbeat(reclamada, parar)
        procesador_previo = self._procesador
        self._procesador = self._procesador_con_presupuesto(reclamada)
        try:
            with con_trace_id(reclamada.trace_id):
                return self._ejecutar_intento(reclamada)
        finally:
            self._procesador = procesador_previo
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
        reintento_programado: bool = False,
        disponible_en: datetime | None = None,
    ) -> ResultadoTrabajo:
        return ResultadoTrabajo(
            tarea_id=reclamada.tarea.id,
            legajo_id=reclamada.tarea.legajo_id,
            trace_id=reclamada.trace_id,
            estado=estado,
            fencing_rechazado=fencing,
            reintento_programado=reintento_programado,
            disponible_en=disponible_en,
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
                    if self._paso_agotado(legajo_id, paso):
                        return self._fallar_paso_agotado(reclamada, paso)
                    resultado = self._ejecutar_paso_fenced(reclamada, paso)
                    if resultado is not None:
                        return resultado
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)

    def _paso_agotado(self, legajo_id: str, paso: NombrePaso) -> bool:
        actual = next(
            (item for item in self._procesador.pasos(legajo_id) if item.paso is paso),
            None,
        )
        return (
            actual is not None
            and actual.estado in {EstadoPaso.PENDIENTE, EstadoPaso.EN_CURSO}
            and actual.intento >= self._politica.max_intentos
        )

    def _intento_paso(self, legajo_id: str, paso: NombrePaso) -> int:
        actual = next(
            (item for item in self._procesador.pasos(legajo_id) if item.paso is paso),
            None,
        )
        return actual.intento if actual is not None else 1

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

    def _marcar_paso_en_intento(
        self, reclamada: TareaReclamada, paso: NombrePaso
    ) -> ResultadoTrabajo | None:
        try:
            with self._db.transaccion() as con:
                marcar_paso_intento(con, intento_id=reclamada.intento_id, paso=paso)
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        return None

    def _ejecutar_paso_fenced(
        self, reclamada: TareaReclamada, paso: NombrePaso
    ) -> ResultadoTrabajo | None:
        es_ultimo = paso is NombrePaso.VERIFICACION
        legajo_id = reclamada.tarea.legajo_id

        fencing = self._marcar_paso_en_intento(reclamada, paso)
        if fencing is not None:
            return fencing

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

        def al_iniciar(con: Conexion) -> None:
            marcar_paso_iniciado_intento(
                con, intento_id=reclamada.intento_id, paso=paso
            )

        try:
            self._procesador.ejecutar_paso(
                legajo_id,
                paso,
                al_confirmar=al_confirmar,
                al_iniciar=al_iniciar,
            )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        except Exception as exc:
            return self._resolver_error_paso(reclamada, paso, exc)
        if es_ultimo:
            return self._resultado(reclamada, EstadoTarea.COMPLETADA)
        return None

    def _serializar_error(self, error: ErrorPaso) -> str:
        return serializar_canonico(error.model_dump(mode="json"))

    @staticmethod
    def _retry_after_segundos(exc: Exception) -> float | None:
        valor = getattr(exc, "retry_after_segundos", None)
        if (
            isinstance(valor, (int, float))
            and not isinstance(valor, bool)
            and math.isfinite(float(valor))
        ):
            return float(valor)
        return None

    def _resolver_error_paso(
        self, reclamada: TareaReclamada, paso: NombrePaso, exc: Exception
    ) -> ResultadoTrabajo:
        error = self._procesador.error_saneado(exc)
        intento_paso = self._intento_paso(reclamada.tarea.legajo_id, paso)
        if error.codigo == "presupuesto_excedido":
            denegado = isinstance(exc, ErrorPresupuestoDenegado) or bool(
                getattr(exc, "denegado_por_reserva", False)
            )
            return self._fallar_definitivo(
                reclamada,
                paso,
                exc,
                estado_tarea=EstadoTarea.PRESUPUESTO_AGOTADO,
                resultado_intento=(
                    "presupuesto_denegado" if denegado else "presupuesto_agotado"
                ),
                causa="presupuesto_excedido",
            )
        es_transitorio = bool(error.transitorio)
        if es_transitorio and intento_paso < self._politica.max_intentos:
            return self._programar_reintento(reclamada, paso, exc, error, intento_paso)
        if es_transitorio:
            return self._fallar_definitivo(
                reclamada,
                paso,
                exc,
                estado_tarea=EstadoTarea.FALLIDA,
                resultado_intento="intentos_agotados",
                causa="intentos_agotados",
            )
        return self._fallar_definitivo(
            reclamada,
            paso,
            exc,
            estado_tarea=EstadoTarea.FALLIDA,
            resultado_intento="error_permanente",
            causa=error.codigo,
        )

    def _programar_reintento(
        self,
        reclamada: TareaReclamada,
        paso: NombrePaso,
        exc: Exception,
        error: ErrorPaso,
        intento_paso: int,
    ) -> ResultadoTrabajo:
        ahora = asegurar_utc(self._reloj())
        retry_after = self._retry_after_segundos(exc)
        delay, disponible_en = self._politica.disponible_en(
            ahora, intento_paso, retry_after_segundos=retry_after
        )
        error_json = self._serializar_error(error)
        legajo_id = reclamada.tarea.legajo_id
        try:
            with self._db.transaccion() as con:
                registrar_intento_transitorio(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=ahora,
                    disponible_en=disponible_en,
                    error_json=error_json,
                    codigo_error=error.codigo,
                    paso=paso,
                )
                self._procesador.registrar_reintento_programado(
                    legajo_id,
                    paso=paso,
                    intento_paso=intento_paso,
                    intento_tarea=reclamada.intento_numero,
                    tarea_id=reclamada.tarea.id,
                    codigo_error=error.codigo,
                    transitorio=bool(error.transitorio),
                    cobro_confirmado=bool(error.cobro_confirmado),
                    disponible_en=disponible_en,
                )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        logger.info(
            "reintento_programado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "paso": paso.value,
                    "intento": intento_paso,
                    "tarea_id": reclamada.tarea.id,
                    "codigo_error": error.codigo,
                    "demora_segundos": delay,
                    "disponible_en": formatear_utc(disponible_en),
                }
            },
        )
        return self._resultado(
            reclamada,
            EstadoTarea.EN_COLA,
            reintento_programado=True,
            disponible_en=disponible_en,
        )

    def _fallar_definitivo(
        self,
        reclamada: TareaReclamada,
        paso: NombrePaso,
        exc: Exception,
        *,
        estado_tarea: EstadoTarea,
        resultado_intento: str,
        causa: str,
    ) -> ResultadoTrabajo:
        error = self._procesador.error_saneado(exc)
        error_json = self._serializar_error(error)
        denegado = exc if isinstance(exc, ErrorPresupuestoDenegado) else None
        intento_paso = self._intento_paso(reclamada.tarea.legajo_id, paso)

        def al_confirmar(con: Conexion) -> None:
            momento = asegurar_utc(self._reloj())
            if estado_tarea is EstadoTarea.PRESUPUESTO_AGOTADO:
                marcar_tarea_presupuesto_agotado(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=momento,
                    error_json=error_json,
                    causa=causa,
                    codigo_error=error.codigo,
                    paso=paso.value,
                    resultado_intento=resultado_intento,
                )
                if resultado_intento == "presupuesto_denegado":
                    self._procesador.registrar_presupuesto_denegado(
                        reclamada.tarea.legajo_id,
                        paso=paso,
                        intento_paso=intento_paso,
                        intento_tarea=reclamada.intento_numero,
                        tarea_id=reclamada.tarea.id,
                        limite_usd=(
                            None
                            if denegado is None or denegado.limite_usd is None
                            else str(denegado.limite_usd)
                        ),
                        comprometido_usd=(
                            None
                            if denegado is None or denegado.comprometido_usd is None
                            else str(denegado.comprometido_usd)
                        ),
                        estimado_usd=(
                            None
                            if denegado is None or denegado.estimado_usd is None
                            else str(denegado.estimado_usd)
                        ),
                    )
            else:
                marcar_tarea_fallida(
                    con,
                    tarea_id=reclamada.tarea.id,
                    intento_id=reclamada.intento_id,
                    momento=momento,
                    error_json=error_json,
                    causa=causa,
                    resultado_intento=resultado_intento,
                    codigo_error=error.codigo,
                    paso=paso.value,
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
        return self._resultado(reclamada, estado_tarea)

    def _fallar_paso_agotado(
        self, reclamada: TareaReclamada, paso: NombrePaso
    ) -> ResultadoTrabajo:
        return self._fallar_definitivo(
            reclamada,
            paso,
            ErrorIntentosAgotados(),
            estado_tarea=EstadoTarea.FALLIDA,
            resultado_intento="intentos_agotados",
            causa="intentos_agotados",
        )

    def _fallar_sin_paso(
        self, reclamada: TareaReclamada, exc: Exception
    ) -> ResultadoTrabajo:
        error = self._procesador.error_saneado(exc)
        error_json = self._serializar_error(error)
        try:
            with self._db.transaccion() as con:
                momento = asegurar_utc(self._reloj())
                if error.codigo == "presupuesto_excedido":
                    marcar_tarea_presupuesto_agotado(
                        con,
                        tarea_id=reclamada.tarea.id,
                        intento_id=reclamada.intento_id,
                        momento=momento,
                        error_json=error_json,
                        causa="presupuesto_excedido",
                        codigo_error=error.codigo,
                    )
                else:
                    marcar_tarea_fallida(
                        con,
                        tarea_id=reclamada.tarea.id,
                        intento_id=reclamada.intento_id,
                        momento=momento,
                        error_json=error_json,
                        causa=error.codigo,
                        resultado_intento="error_permanente",
                        codigo_error=error.codigo,
                    )
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)
        estado = (
            EstadoTarea.PRESUPUESTO_AGOTADO
            if error.codigo == "presupuesto_excedido"
            else EstadoTarea.FALLIDA
        )
        return self._resultado(reclamada, estado)
