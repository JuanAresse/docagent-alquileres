"""Worker durable: reclama tareas, ejecuta Pasos y confirma con fencing.

Atiende tareas ``procesar_legajo`` (vía ``Procesador``) y ``generar_contrato``
(vía ``GeneradorContrato``). Los errores transitorios del Paso
(``ErrorProveedor``/``ErrorOcr`` con ``transitorio=True``) con intentos
disponibles se reprograman con backoff exponencial Full Jitter persistido en
``disponible_desde``: el intento de tarea queda ``error_transitorio``, la tarea
vuelve a ``en_cola``, el Paso sigue ``en_curso`` y el Legajo
``en_procesamiento``. El worker no duerme ni retiene la tarea. Los errores
permanentes o el agotamiento de intentos dejan Paso ``fallido``, Legajo
``error_procesamiento`` y tarea ``fallida``; el presupuesto excedido deja la
tarea terminal ``presupuesto_agotado``. En Generación, un fallo deja Paso
``generacion`` fallido y tarea ``fallida`` con el Legajo aún ``aprobado``.
Todo se confirma en una transacción con fencing: un worker vencido recibe
``ErrorArriendoVencido`` y no deja escrituras.

El CLI ``docagent worker`` construye un worker con ambos ejecutores y, por
defecto (``tipo=None``), reclama tareas de los dos tipos; también se puede
configurar ``Worker(..., tipo=TipoTarea.PROCESAR_LEGAJO)`` o
``TipoTarea.GENERAR_CONTRATO`` para dedicarlo a un solo tipo.
"""

from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from opentelemetry.trace import Span

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

from docagent.contrato import ContratoGenerado, GeneradorContrato
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.dominio import ErrorDominio, EstadoPaso, NombrePaso
from docagent.durable.errores import (
    ErrorArriendoVencido,
    ErrorIntentosAgotados,
    sanear_detalles_error,
)
from docagent.durable.modelos import (
    ErrorTareaDurable,
    EstadoTarea,
    TareaReclamada,
    TipoTarea,
)
from docagent.durable.presupuesto import ProveedorPresupuestado
from docagent.durable.reintentos import PoliticaReintentos
from docagent.durable.repositorio import (
    actualizar_avance_tarea,
    arriendo_vigente,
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
from docagent.observabilidad import (
    SPAN_PASO_PREFIJO,
    ContextoDocAgent,
    TrazadorOTel,
    con_contexto_docagent,
    con_trace_id,
    contexto_docagent_actual,
    crear_trazador_por_defecto,
    trazador_desde_provider,
)
from docagent.pipeline import Procesador
from docagent.pipeline.modelos import ErrorPaso
from docagent.proveedores import ErrorPresupuestoDenegado
from docagent.proveedores.instrumentacion import instrumentar_con_trazador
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
        generador_trace_id: Callable[[], str] | None = None,
        politica_reintentos: PoliticaReintentos | None = None,
        trazador: TrazadorOTel | None = None,
        tracer_provider: TracerProvider | None = None,
    ) -> None:
        if arriendo_segundos <= 0:
            raise ValueError("arriendo_segundos debe ser mayor que cero.")
        if heartbeat_segundos <= 0:
            raise ValueError("heartbeat_segundos debe ser mayor que cero.")
        if not (heartbeat_segundos < arriendo_segundos):
            raise ValueError(
                "heartbeat_segundos debe ser estrictamente menor que arriendo_segundos "
                "para no perder el arriendo antes del primer latido."
            )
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
        # ``generador_trace_id`` explícito es un override legacy para tests sin OTel;
        # en el camino normal el worker usa el trazador OTel inyectable.
        if generador_trace_id is not None:
            self._trazador: TrazadorOTel | None = None
        elif trazador is not None:
            self._trazador = trazador
        elif tracer_provider is not None:
            self._trazador = trazador_desde_provider(
                tracer_provider, servicio="docagent-worker"
            )
        else:
            self._trazador = crear_trazador_por_defecto("worker")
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
            trazador=self._trazador,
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
        self, reclamada: TareaReclamada, arriendo_perdido: threading.Event
    ) -> Procesador:
        procesador = self._requerir_procesador()
        base = procesador.proveedor
        while isinstance(base, ProveedorPresupuestado):
            base = base.proveedor_base
        # El worker aplica la instrumentación GenAI con su trazador efectivo,
        # reemplazando cualquier capa previa (p. ej. la API) antes del wrapper
        # de presupuesto, para no duplicar spans ni mezclar providers.
        if self._trazador is not None:
            base = instrumentar_con_trazador(base, self._trazador)
        envuelto = ProveedorPresupuestado(
            proveedor=base,
            db=self._db,
            reloj=self._reloj,
            legajo_id=reclamada.tarea.legajo_id,
            tarea_id=reclamada.tarea.id,
            intento_id=reclamada.intento_id,
            auditoria=procesador.auditoria,
            verificar_arriendo=lambda: self._exigir_arriendo(
                reclamada, arriendo_perdido
            ),
        )
        return procesador.con_proveedor(envuelto)

    def _arriendo_activo(
        self, reclamada: TareaReclamada, arriendo_perdido: threading.Event
    ) -> bool:
        """False si el heartbeat perdió el arriendo o ya no está vigente en la base."""
        if arriendo_perdido.is_set():
            return False
        vigente = arriendo_vigente(
            self._db,
            tarea_id=reclamada.tarea.id,
            dueno=self._dueno,
            epoca=reclamada.tarea.epoca,
            ahora=asegurar_utc(self._reloj()),
        )
        if not vigente:
            arriendo_perdido.set()
        return vigente

    def _exigir_arriendo(
        self, reclamada: TareaReclamada, arriendo_perdido: threading.Event
    ) -> None:
        if not self._arriendo_activo(reclamada, arriendo_perdido):
            raise ErrorArriendoVencido()

    def _ejecutar_reclamada(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        parar = threading.Event()
        arriendo_perdido = threading.Event()
        hilo = self._iniciar_heartbeat(reclamada, parar, arriendo_perdido)
        contexto = ContextoDocAgent(
            legajo_id=reclamada.tarea.legajo_id,
            tarea_id=reclamada.tarea.id,
            tipo_tarea=reclamada.tarea.tipo.value,
            intento_numero=reclamada.intento_numero,
            arriendo_epoca=reclamada.tarea.epoca,
            arriendo_dueno=self._dueno,
            presupuesto_limite_usd=reclamada.tarea.limite_presupuesto_usd,
        )

        def _ejecutar() -> ResultadoTrabajo:
            if reclamada.tarea.tipo is TipoTarea.GENERAR_CONTRATO:
                return self._ejecutar_intento_generacion(reclamada, arriendo_perdido)
            procesador_previo = self._procesador
            self._procesador = self._procesador_con_presupuesto(
                reclamada, arriendo_perdido
            )
            try:
                return self._ejecutar_intento(reclamada, arriendo_perdido)
            finally:
                self._procesador = procesador_previo

        span = reclamada.span
        trazador = self._trazador
        try:
            with con_trace_id(reclamada.trace_id), con_contexto_docagent(contexto):
                if span is not None and trazador is not None:
                    with trazador.usar_span(span):
                        resultado = _ejecutar()
                        trazador.anotar_span(
                            span,
                            {
                                "docagent.resultado": (
                                    "fencing_rechazado"
                                    if resultado.fencing_rechazado
                                    else (
                                        resultado.estado.value
                                        if resultado.estado is not None
                                        else "sin_estado"
                                    )
                                ),
                                "docagent.reintento_programado": (
                                    resultado.reintento_programado
                                ),
                            },
                        )
                        return resultado
                return _ejecutar()
        except BaseException as exc:
            if span is not None and trazador is not None:
                trazador.marcar_error_span(span, type(exc).__name__)
            raise
        finally:
            if span is not None and trazador is not None:
                trazador.cerrar_span(span)
            parar.set()
            if hilo is not None:
                hilo.join(timeout=max(self._heartbeat_segundos, 1.0) + 1.0)

    def _iniciar_heartbeat(
        self,
        reclamada: TareaReclamada,
        parar: threading.Event,
        arriendo_perdido: threading.Event,
    ) -> threading.Thread | None:
        if not self._heartbeat_automatico:
            return None

        def _bucle() -> None:
            while not parar.wait(self._heartbeat_segundos):
                if arriendo_perdido.is_set():
                    return
                try:
                    if not self.latir(reclamada):
                        arriendo_perdido.set()
                        logger.warning(
                            "arriendo_perdido",
                            extra={"datos": {"tarea_id": reclamada.tarea.id}},
                        )
                        return
                except Exception:
                    arriendo_perdido.set()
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

    def _requerir_procesador(self) -> Procesador:
        if self._procesador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene Procesador configurado.")
        return self._procesador

    @staticmethod
    def _codigo_error(exc: BaseException) -> str:
        codigo = getattr(exc, "codigo", None)
        if isinstance(codigo, str) and codigo:
            return codigo
        return type(exc).__name__

    def _datos_paso(self, legajo_id: str, paso: NombrePaso) -> dict[str, Any] | None:
        try:
            with self._db.lectura() as con:
                fila = con.execute(
                    "SELECT intento, version_paso, hash_entradas FROM pasos "
                    "WHERE legajo_id = ? AND paso = ?",
                    (legajo_id, paso.value),
                ).fetchone()
        except Exception:
            return None
        if fila is None:
            return None
        return {
            "intento": int(fila["intento"]),
            "version_paso": str(fila["version_paso"]),
            "hash_entradas": str(fila["hash_entradas"]),
        }

    def _anotar_error_span(self, span: Span | None, codigo: str) -> None:
        if self._trazador is not None:
            self._trazador.marcar_error_span(span, codigo)

    @contextmanager
    def _span_paso(
        self, reclamada: TareaReclamada, paso: NombrePaso
    ) -> Iterator[Span | None]:
        """Span hijo ``docagent.paso.<paso>`` del intento activo, sin PII."""
        trazador = self._trazador
        if trazador is None or reclamada.span is None:
            yield None
            return
        base = contexto_docagent_actual() or ContextoDocAgent(
            legajo_id=reclamada.tarea.legajo_id,
            tarea_id=reclamada.tarea.id,
            tipo_tarea=reclamada.tarea.tipo.value,
            intento_numero=reclamada.intento_numero,
            arriendo_epoca=reclamada.tarea.epoca,
            arriendo_dueno=self._dueno,
            presupuesto_limite_usd=reclamada.tarea.limite_presupuesto_usd,
        )
        datos = self._datos_paso(reclamada.tarea.legajo_id, paso)
        intento_previo = 0 if datos is None else max(0, int(datos["intento"]))
        intento_efectivo = intento_previo + 1
        contexto = replace(
            base,
            paso=paso.value,
            paso_intento=intento_efectivo,
            checkpoint_version=(
                base.checkpoint_version
                if datos is None
                else str(datos["version_paso"])
            ),
            checkpoint_hash=(
                base.checkpoint_hash if datos is None else str(datos["hash_entradas"])
            ),
        )
        span = trazador.iniciar_span(
            f"{SPAN_PASO_PREFIJO}{paso.value}",
            atributos=contexto.atributos(),
        )
        if span is None:
            yield None
            return
        try:
            with trazador.usar_span(span), con_contexto_docagent(contexto):
                yield span
        finally:
            datos_final = self._datos_paso(reclamada.tarea.legajo_id, paso)
            if datos_final is not None:
                atributos: dict[str, str | int | float | bool] = {
                    "docagent.checkpoint_version": str(datos_final["version_paso"]),
                    "docagent.checkpoint_hash": str(datos_final["hash_entradas"]),
                }
                trazador.anotar_span(span, atributos)
            trazador.cerrar_span(span)

    def _ejecutar_intento(
        self, reclamada: TareaReclamada, arriendo_perdido: threading.Event
    ) -> ResultadoTrabajo:
        procesador = self._requerir_procesador()
        legajo_id = reclamada.tarea.legajo_id
        try:
            with self._db.con_guardia(self._guardia(reclamada)):
                if not self._arriendo_activo(reclamada, arriendo_perdido):
                    return self._resultado(reclamada, None, fencing=True)
                try:
                    procesador.preparar_procesamiento(legajo_id)
                except ErrorArriendoVencido:
                    return self._resultado(reclamada, None, fencing=True)
                except Exception as exc:
                    return self._fallar_sin_paso(reclamada, exc)

                while True:
                    if not self._arriendo_activo(reclamada, arriendo_perdido):
                        return self._resultado(reclamada, None, fencing=True)
                    paso = procesador.siguiente_paso(legajo_id)
                    if paso is None:
                        return self._finalizar_sin_pasos(reclamada)
                    if not self._arriendo_activo(reclamada, arriendo_perdido):
                        return self._resultado(reclamada, None, fencing=True)
                    if self._paso_agotado(legajo_id, paso):
                        return self._fallar_paso_agotado(reclamada, paso)
                    resultado = self._ejecutar_paso_fenced(
                        reclamada, paso, arriendo_perdido
                    )
                    if resultado is not None:
                        return resultado
        except ErrorArriendoVencido:
            return self._resultado(reclamada, None, fencing=True)

    def _paso_agotado(self, legajo_id: str, paso: NombrePaso) -> bool:
        procesador = self._requerir_procesador()
        actual = next(
            (item for item in procesador.pasos(legajo_id) if item.paso is paso),
            None,
        )
        return (
            actual is not None
            and actual.estado in {EstadoPaso.PENDIENTE, EstadoPaso.EN_CURSO}
            and actual.intento >= self._politica.max_intentos
        )

    def _intento_paso(self, legajo_id: str, paso: NombrePaso) -> int:
        procesador = self._requerir_procesador()
        actual = next(
            (item for item in procesador.pasos(legajo_id) if item.paso is paso),
            None,
        )
        return actual.intento if actual is not None else 1

    def _finalizar_sin_pasos(self, reclamada: TareaReclamada) -> ResultadoTrabajo:
        procesador = self._requerir_procesador()
        try:
            with self._db.transaccion() as con:
                procesador.sincronizar_estado_final(reclamada.tarea.legajo_id)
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
        self,
        reclamada: TareaReclamada,
        paso: NombrePaso,
        arriendo_perdido: threading.Event,
    ) -> ResultadoTrabajo | None:
        procesador = self._requerir_procesador()
        es_ultimo = paso is NombrePaso.VERIFICACION
        legajo_id = reclamada.tarea.legajo_id

        if not self._arriendo_activo(reclamada, arriendo_perdido):
            return self._resultado(reclamada, None, fencing=True)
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

        with self._span_paso(reclamada, paso) as span:
            try:
                procesador.ejecutar_paso(
                    legajo_id,
                    paso,
                    al_confirmar=al_confirmar,
                    al_iniciar=al_iniciar,
                )
            except ErrorArriendoVencido as exc:
                self._anotar_error_span(span, self._codigo_error(exc))
                return self._resultado(reclamada, None, fencing=True)
            except Exception as exc:
                self._anotar_error_span(span, self._codigo_error(exc))
                return self._resolver_error_paso(reclamada, paso, exc)
            if self._trazador is not None:
                self._trazador.anotar_span(span, {"docagent.resultado": "completado"})
        if es_ultimo:
            return self._resultado(reclamada, EstadoTarea.COMPLETADA)
        return None

    def _serializar_error(
        self, error: ErrorPaso, *, detalles: Any = None
    ) -> str:
        return ErrorTareaDurable.desde_error_paso(
            error, detalles=detalles
        ).a_json_canonico()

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
        error = self._requerir_procesador().error_saneado(exc)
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
                self._requerir_procesador().registrar_reintento_programado(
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
        error = self._requerir_procesador().error_saneado(exc)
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
                    self._requerir_procesador().registrar_presupuesto_denegado(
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
            self._requerir_procesador().registrar_fallo_paso(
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
        error = self._requerir_procesador().error_saneado(exc)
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

    def _ejecutar_intento_generacion(
        self, reclamada: TareaReclamada, arriendo_perdido: threading.Event
    ) -> ResultadoTrabajo:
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

        def al_iniciar(con: Conexion) -> None:
            marcar_paso_intento(
                con, intento_id=reclamada.intento_id, paso=NombrePaso.GENERACION
            )
            marcar_paso_iniciado_intento(
                con, intento_id=reclamada.intento_id, paso=NombrePaso.GENERACION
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

        with self._span_paso(reclamada, NombrePaso.GENERACION) as span:
            try:
                if not self._arriendo_activo(reclamada, arriendo_perdido):
                    self._anotar_error_span(span, "arriendo_vencido")
                    return self._resultado(reclamada, None, fencing=True)
                with self._db.con_guardia(self._guardia(reclamada)):
                    try:
                        generador.preparar_generacion(
                            legajo_id,
                            fecha_emision=reclamada.tarea.fecha_emision,
                            al_iniciar=al_iniciar,
                        )
                    except ErrorArriendoVencido as exc:
                        self._anotar_error_span(span, self._codigo_error(exc))
                        return self._resultado(reclamada, None, fencing=True)
                    except Exception as exc:
                        self._anotar_error_span(span, self._codigo_error(exc))
                        return self._fallar_generacion(reclamada, exc)
                    if not self._arriendo_activo(reclamada, arriendo_perdido):
                        self._anotar_error_span(span, "arriendo_vencido")
                        return self._resultado(reclamada, None, fencing=True)
                    try:
                        generador.generar(
                            legajo_id,
                            fecha_emision=reclamada.tarea.fecha_emision,
                            al_confirmar=al_confirmar,
                        )
                    except ErrorArriendoVencido as exc:
                        self._anotar_error_span(span, self._codigo_error(exc))
                        return self._resultado(reclamada, None, fencing=True)
                    except Exception as exc:
                        self._anotar_error_span(span, self._codigo_error(exc))
                        return self._fallar_generacion(reclamada, exc)
                    if not confirmado:
                        try:
                            _confirmar_si_falta()
                        except ErrorArriendoVencido as exc:
                            self._anotar_error_span(span, self._codigo_error(exc))
                            return self._resultado(reclamada, None, fencing=True)
            except ErrorArriendoVencido as exc:
                self._anotar_error_span(span, self._codigo_error(exc))
                return self._resultado(reclamada, None, fencing=True)
            if self._trazador is not None:
                self._trazador.anotar_span(span, {"docagent.resultado": "completado"})
        return self._resultado(reclamada, EstadoTarea.COMPLETADA)

    def _fallar_generacion(
        self, reclamada: TareaReclamada, exc: Exception
    ) -> ResultadoTrabajo:
        if self._generador is None:  # pragma: no cover - validado en el constructor
            raise RuntimeError("El worker no tiene GeneradorContrato configurado.")
        error = self._error_saneado_generacion(exc)
        detalles = (
            sanear_detalles_error(exc.detalles)
            if isinstance(exc, ErrorDominio)
            else None
        )
        error_json = self._serializar_error(error, detalles=detalles)

        def al_confirmar(con: Conexion) -> None:
            marcar_tarea_fallida(
                con,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                momento=asegurar_utc(self._reloj()),
                error_json=error_json,
                causa=error.codigo,
                resultado_intento="error_permanente",
                codigo_error=error.codigo,
                paso=NombrePaso.GENERACION.value,
            )

        registrado = self._generador.registrar_fallo_generacion(
            reclamada.tarea.legajo_id,
            error,
            fecha_emision=reclamada.tarea.fecha_emision,
            al_confirmar=al_confirmar,
        )
        if not registrado:
            return self._resultado(reclamada, None, fencing=True)
        return self._resultado(reclamada, EstadoTarea.FALLIDA)
