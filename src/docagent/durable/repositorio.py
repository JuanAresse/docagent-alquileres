"""Repositorio PostgreSQL de tareas durables, intentos y fencing.

Solo se usa en modo durable (PostgreSQL). Las operaciones de reclamo usan
``FOR UPDATE SKIP LOCKED``; la verificación de arriendo bloquea la fila de la
tarea y exige dueño/época/vencimiento vigentes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link, Span
from pydantic import ValidationError

from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion, Fila
from docagent.db.dialecto import fila_insertada_id, sql_for_update
from docagent.dominio import NombrePaso
from docagent.durable.errores import ErrorArriendoVencido
from docagent.durable.modelos import (
    EjecucionLegajo,
    ErrorTareaDurable,
    EstadoIntento,
    EstadoReserva,
    EstadoTarea,
    IntentoEjecucion,
    PresupuestoEjecucion,
    ReservaEjecucion,
    TareaDurable,
    TareaEjecucion,
    TareaReclamada,
    TipoTarea,
)
from docagent.durable.presupuesto import cerrar_reservas_abiertas_intento
from docagent.durable.trazas import (
    contexto_intento,
    elegir_contexto_padre,
    enlace_aprobacion,
    guardar_carrier,
    listar_trazas_legajo,
)
from docagent.observabilidad import (
    SPAN_INTENTO,
    TrazadorOTel,
    nuevo_trace_id,
)
from docagent.reloj import Reloj, asegurar_utc, parsear_utc

logger = logging.getLogger("docagent.durable.repositorio")

_SELECT_TAREA = (
    "SELECT id, tipo, legajo_id, estado, epoca, dueno, arriendo_vencimiento, "
    "disponible_desde, limite_presupuesto_usd, creado_en, actualizado_en, terminado_en, "
    "causa, fecha_emision FROM tareas_durables"
)

_SELECT_INTENTO = (
    "SELECT id, tarea_id, numero, dueno, epoca, estado, trace_id, iniciado_en, "
    "terminado_en, ultimo_latido_en, error_json, resultado, paso, disponible_en, "
    "codigo_error FROM intentos_tarea"
)


def _como_utc(valor: Any) -> datetime:
    if isinstance(valor, datetime):
        if valor.tzinfo is None:
            return valor.replace(tzinfo=UTC)
        return valor.astimezone(UTC)
    return parsear_utc(str(valor))


def _como_utc_opcional(valor: Any) -> datetime | None:
    return None if valor is None else _como_utc(valor)


def _como_fecha(valor: Any) -> date | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    return date.fromisoformat(str(valor))


def _tarea_desde_fila(fila: Fila) -> TareaDurable:
    limite = fila["limite_presupuesto_usd"]
    causa = fila["causa"]
    return TareaDurable(
        id=int(fila["id"]),
        tipo=TipoTarea(str(fila["tipo"])),
        legajo_id=str(fila["legajo_id"]),
        estado=EstadoTarea(str(fila["estado"])),
        epoca=int(fila["epoca"]),
        dueno=None if fila["dueno"] is None else str(fila["dueno"]),
        arriendo_vencimiento=_como_utc_opcional(fila["arriendo_vencimiento"]),
        disponible_desde=_como_utc(fila["disponible_desde"]),
        limite_presupuesto_usd=(
            None if limite is None else Decimal(str(limite))
        ),
        creado_en=_como_utc(fila["creado_en"]),
        actualizado_en=_como_utc(fila["actualizado_en"]),
        terminado_en=_como_utc_opcional(fila["terminado_en"]),
        causa=None if causa is None else str(causa),
        fecha_emision=_como_fecha(fila["fecha_emision"]),
    )


def crear_o_unir_tarea(
    con: Conexion,
    *,
    tipo: TipoTarea,
    legajo_id: str,
    ahora: datetime,
    limite_presupuesto_usd: Decimal | None = None,
    fecha_emision: date | None = None,
) -> tuple[TareaDurable, bool]:
    """Crea una tarea activa o devuelve la activa existente (idempotente por índice parcial).

    ``fecha_emision`` solo se usa en tareas ``generar_contrato`` (la fija el
    encolado y se conserva aunque lleguen nuevos POST que se unan a la activa).
    """
    momento = asegurar_utc(ahora)
    cursor = con.execute(
        "INSERT INTO tareas_durables (tipo, legajo_id, estado, epoca, disponible_desde, "
        "limite_presupuesto_usd, creado_en, actualizado_en, fecha_emision) "
        "VALUES (?, ?, 'en_cola', 0, ?, ?, ?, ?, ?) "
        "ON CONFLICT (tipo, legajo_id) WHERE estado IN ('en_cola', 'ejecutando') "
        "DO NOTHING RETURNING id",
        (
            tipo.value,
            legajo_id,
            momento,
            limite_presupuesto_usd,
            momento,
            momento,
            fecha_emision,
        ),
    )
    fila_id = cursor.fetchone()
    if fila_id is not None:
        tarea_id = int(fila_id[0])
        fila = con.execute(f"{_SELECT_TAREA} WHERE id = ?", (tarea_id,)).fetchone()
        if fila is None:  # pragma: no cover - recién insertada
            raise RuntimeError("La tarea durable recién creada no se encontró.")
        return _tarea_desde_fila(fila), True
    existente = con.execute(
        f"{_SELECT_TAREA} WHERE tipo = ? AND legajo_id = ? "
        "AND estado IN ('en_cola', 'ejecutando') LIMIT 1",
        (tipo.value, legajo_id),
    ).fetchone()
    if existente is None:  # pragma: no cover - el índice activo lo garantiza
        raise RuntimeError("No se pudo crear ni encontrar una tarea durable activa.")
    return _tarea_desde_fila(existente), False


def obtener_tarea(db: BaseDatos, tarea_id: int) -> TareaDurable | None:
    with db.lectura() as con:
        fila = con.execute(f"{_SELECT_TAREA} WHERE id = ?", (tarea_id,)).fetchone()
    return None if fila is None else _tarea_desde_fila(fila)


def _preparar_traza_intento(
    con: Conexion,
    *,
    tarea: TareaDurable,
    numero: int,
    dueno: str,
    nueva_epoca: int,
    trazador: TrazadorOTel | None,
    generador_trace_id: Callable[[], str] | None,
    momento: datetime,
) -> tuple[str, str | None, Span | None]:
    """Resuelve trace_id/span_id reales del intento y abre su span OTel.

    Compatibilidad: si se inyecta ``generador_trace_id`` (tests 16-18 sin OTel),
    se conserva el trace_id determinista sin abrir span. En el camino normal se
    extrae el carrier W3C persistido del Legajo (solo origen ``procesar``) como
    padre remoto, se agregan links al intento anterior y a la aprobación
    (Generación). Si falta o es inválido el carrier canónico, se abre una traza
    nueva válida y se persiste su carrier como origen ``procesar`` para que
    reintentos, reinicios y la Generación posterior compartan esa traza.
    """
    if generador_trace_id is not None:
        trace_id = generador_trace_id()
        if len(trace_id) != 32:
            raise ValueError("trace_id debe tener 32 caracteres hexadecimales.")
        return trace_id, None, None
    if trazador is None:
        trace_id = nuevo_trace_id()
        return trace_id, None, None

    trazas = listar_trazas_legajo(con, tarea.legajo_id)
    padre, origen_padre = elegir_contexto_padre(trazas, trazador)
    if padre is None and trazas:
        logger.warning(
            "otel_carrier_invalido_fallback",
            extra={
                "datos": {
                    "legajo_id": tarea.legajo_id,
                    "tarea_id": tarea.id,
                    "cantidad_trazas": len(trazas),
                }
            },
        )
    elif padre is None:
        logger.debug(
            "otel_sin_carrier_nueva_traza",
            extra={"datos": {"legajo_id": tarea.legajo_id, "tarea_id": tarea.id}},
        )

    enlaces: list[Link] = []
    previa = con.execute(
        "SELECT i.trace_id, i.span_id FROM intentos_tarea i "
        "JOIN tareas_durables t ON t.id = i.tarea_id "
        "WHERE t.legajo_id = ? AND t.tipo = ? "
        "AND (i.tarea_id <> ? OR i.numero < ?) "
        "AND i.estado IN ('fallido', 'abandonado', 'completado') "
        "ORDER BY i.id DESC LIMIT 1",
        (tarea.legajo_id, tarea.tipo.value, tarea.id, numero),
    ).fetchone()
    if previa is not None:
        span_previo = previa["span_id"]
        enlace_previo = trazador.enlace(
            str(previa["trace_id"]),
            None if span_previo is None else str(span_previo),
            atributos={"docagent.enlace": "intento_anterior"},
        )
        if enlace_previo is not None:
            enlaces.append(enlace_previo)
    if tarea.tipo is TipoTarea.GENERAR_CONTRATO:
        enlace_aprob = enlace_aprobacion(trazas, trazador)
        if enlace_aprob is not None:
            enlaces.append(enlace_aprob)

    atributos = contexto_intento(
        legajo_id=tarea.legajo_id,
        tarea_id=tarea.id,
        tipo_tarea=tarea.tipo.value,
        intento_numero=numero,
        arriendo_epoca=nueva_epoca,
        arriendo_dueno=dueno,
        presupuesto_limite_usd=tarea.limite_presupuesto_usd,
    ).atributos()
    atributos["docagent.traza_origen"] = "carrier" if padre is not None else "nueva"
    if origen_padre is not None:
        atributos["docagent.contexto_padre_origen"] = origen_padre
    span = trazador.iniciar_span(
        SPAN_INTENTO,
        padre=padre if padre is not None else Context(),
        enlaces=enlaces or None,
        atributos=atributos,
    )
    if span is not None:
        span_contexto = span.get_span_context()
        if span_contexto.is_valid and span_contexto.trace_id and span_contexto.span_id:
            if padre is None:
                carrier = trazador.carrier_de_span(span)
                if carrier is not None:
                    guardar_carrier(
                        con,
                        legajo_id=tarea.legajo_id,
                        carrier=carrier,
                        origen="procesar",
                        momento=momento,
                    )
            return (
                f"{span_contexto.trace_id:032x}",
                f"{span_contexto.span_id:016x}",
                span,
            )
        trazador.cerrar_span(span)
    if padre is not None:
        contexto_padre = trace.get_current_span(padre).get_span_context()
        if contexto_padre.is_valid and contexto_padre.trace_id:
            return f"{contexto_padre.trace_id:032x}", None, None
    return nuevo_trace_id(), None, None


def reclamar_tarea(
    db: BaseDatos,
    *,
    dueno: str,
    ahora: datetime,
    arriendo_segundos: float,
    tipo: TipoTarea | None = None,
    generador_trace_id: Callable[[], str] | None = None,
    trazador: TrazadorOTel | None = None,
) -> TareaReclamada | None:
    """Reclama una tarea elegible (``FOR UPDATE SKIP LOCKED``) y crea un intento.

    Una tarea ``ejecutando`` con arriendo vencido se retoma: su intento vigente
    queda ``abandonado`` y sus reservas abiertas pasan a ``no_liquidada``.
    """
    momento = asegurar_utc(ahora)
    vencimiento = momento + timedelta(seconds=arriendo_segundos)
    consulta = (
        f"{_SELECT_TAREA} WHERE disponible_desde <= ? "
        "AND (estado = 'en_cola' OR (estado = 'ejecutando' AND arriendo_vencimiento <= ?))"
    )
    parametros: list[Any] = [momento, momento]
    if tipo is not None:
        consulta += " AND tipo = ?"
        parametros.append(tipo.value)
    consulta += " ORDER BY disponible_desde ASC, id ASC LIMIT 1 FOR UPDATE SKIP LOCKED"

    span_creado: Span | None = None
    try:
        with db.transaccion() as con:
            fila = con.execute(consulta, parametros).fetchone()
            if fila is None:
                return None
            tarea = _tarea_desde_fila(fila)

            if tarea.estado is EstadoTarea.EJECUTANDO:
                abandonados = con.execute(
                    "SELECT id, paso, paso_iniciado FROM intentos_tarea "
                    "WHERE tarea_id = ? AND estado = 'ejecutando' FOR UPDATE",
                    (tarea.id,),
                ).fetchall()
                for abandonado in abandonados:
                    intento_id = int(abandonado["id"])
                    paso_abandonado = (
                        None if abandonado["paso"] is None else str(abandonado["paso"])
                    )
                    if paso_abandonado is not None and not bool(
                        abandonado["paso_iniciado"]
                    ):
                        # El worker murió después de asociar el Paso al intento y
                        # antes de que ejecutar_paso() incrementara pasos.intento:
                        # el intento abandonado consume el cupo igualmente.
                        con.execute(
                            "UPDATE pasos SET intento = intento + 1, actualizado_en = ? "
                            "WHERE legajo_id = ? AND paso = ?",
                            (momento, tarea.legajo_id, paso_abandonado),
                        )
                    con.execute(
                        "UPDATE intentos_tarea SET estado = 'abandonado', "
                        "resultado = COALESCE(resultado, 'abandonado'), terminado_en = ? "
                        "WHERE id = ?",
                        (momento, intento_id),
                    )
                    cerrar_reservas_abiertas_intento(
                        con, intento_id=intento_id, momento=momento
                    )

            nueva_epoca = tarea.epoca + 1
            con.execute(
                "UPDATE tareas_durables SET estado = 'ejecutando', epoca = ?, dueno = ?, "
                "arriendo_vencimiento = ?, actualizado_en = ? WHERE id = ?",
                (nueva_epoca, dueno, vencimiento, momento, tarea.id),
            )
            fila_numero = con.execute(
                "SELECT COALESCE(MAX(numero), 0) + 1 AS siguiente FROM intentos_tarea "
                "WHERE tarea_id = ?",
                (tarea.id,),
            ).fetchone()
            numero = int(fila_numero["siguiente"]) if fila_numero is not None else 1
            trace_id, span_id, span_creado = _preparar_traza_intento(
                con,
                tarea=tarea,
                numero=numero,
                dueno=dueno,
                nueva_epoca=nueva_epoca,
                trazador=trazador,
                generador_trace_id=generador_trace_id,
                momento=momento,
            )
            intento_id = fila_insertada_id(
                con.execute(
                    "INSERT INTO intentos_tarea (tarea_id, numero, dueno, epoca, estado, "
                    "trace_id, span_id, iniciado_en, ultimo_latido_en) "
                    "VALUES (?, ?, ?, ?, 'ejecutando', ?, ?, ?, ?) RETURNING id",
                    (
                        tarea.id,
                        numero,
                        dueno,
                        nueva_epoca,
                        trace_id,
                        span_id,
                        momento,
                        momento,
                    ),
                )
            )
            if span_creado is not None and trazador is not None:
                trazador.anotar_span(span_creado, {"docagent.intento_id": intento_id})
            fila_actualizada = con.execute(
                f"{_SELECT_TAREA} WHERE id = ?", (tarea.id,)
            ).fetchone()
            if fila_actualizada is None:  # pragma: no cover
                raise RuntimeError("La tarea reclamada no se encontró.")
            return TareaReclamada(
                tarea=_tarea_desde_fila(fila_actualizada),
                intento_id=intento_id,
                intento_numero=numero,
                trace_id=trace_id,
                span_id=span_id,
                span=span_creado,
            )
    except BaseException as exc:
        if span_creado is not None and trazador is not None:
            trazador.marcar_error_span(span_creado, type(exc).__name__)
            trazador.cerrar_span(span_creado)
        raise


def latir_tarea(
    db: BaseDatos,
    *,
    tarea_id: int,
    intento_id: int,
    dueno: str,
    epoca: int,
    ahora: datetime | None = None,
    nuevo_vencimiento: datetime | None = None,
    reloj: Reloj | None = None,
    arriendo_segundos: float | None = None,
) -> bool:
    """Renueva el arriendo solo si dueño/época coinciden y no está vencido.

    Bloquea la fila de la tarea (``SELECT ... FOR UPDATE`` en PostgreSQL) antes
    de evaluar el vencimiento. Si se inyectan ``reloj`` y ``arriendo_segundos``,
    la hora efectiva y el nuevo vencimiento se calculan después de adquirir el
    lock, de modo que esperar por contención no renueva un arriendo ya vencido.
    ``ahora``/``nuevo_vencimiento`` se conservan para llamadores que fijan
    ambos instantes explícitamente.

    Si el arriendo ya venció (``arriendo_vencimiento <= ahora``) o la tarea ya
    no es del dueño/época, no actualiza nada y devuelve ``False``: el worker
    debe considerar perdido el arriendo y dejar de trabajar en la tarea.
    """
    momento_fijo: datetime | None = None
    vencimiento_fijo: datetime | None = None
    if reloj is None:
        if ahora is None or nuevo_vencimiento is None:
            raise ValueError(
                "latir_tarea requiere ahora y nuevo_vencimiento, o reloj y arriendo_segundos."
            )
        momento_fijo = asegurar_utc(ahora)
        vencimiento_fijo = asegurar_utc(nuevo_vencimiento)
    elif arriendo_segundos is None or arriendo_segundos <= 0:
        raise ValueError("latir_tarea con reloj requiere arriendo_segundos > 0.")

    with db.transaccion() as con:
        fila = con.execute(
            "SELECT estado, dueno, epoca, arriendo_vencimiento FROM tareas_durables "
            f"WHERE id = ?{sql_for_update(con)}",
            (tarea_id,),
        ).fetchone()
        if reloj is not None:
            momento = asegurar_utc(reloj())
            assert arriendo_segundos is not None
            vencimiento = momento + timedelta(seconds=arriendo_segundos)
        else:
            assert momento_fijo is not None and vencimiento_fijo is not None
            momento = momento_fijo
            vencimiento = vencimiento_fijo
        if fila is None:
            return False
        vencimiento_actual = _como_utc_opcional(fila["arriendo_vencimiento"])
        if (
            str(fila["estado"]) != EstadoTarea.EJECUTANDO.value
            or fila["dueno"] is None
            or str(fila["dueno"]) != dueno
            or int(fila["epoca"]) != epoca
            or vencimiento_actual is None
            or vencimiento_actual <= momento
        ):
            return False
        cursor = con.execute(
            "UPDATE tareas_durables SET arriendo_vencimiento = ?, actualizado_en = ? "
            "WHERE id = ? AND estado = ? AND dueno = ? AND epoca = ? "
            "AND arriendo_vencimiento IS NOT NULL AND arriendo_vencimiento > ?",
            (
                vencimiento,
                momento,
                tarea_id,
                EstadoTarea.EJECUTANDO.value,
                dueno,
                epoca,
                momento,
            ),
        )
        if cursor.rowcount != 1:
            return False
        con.execute(
            "UPDATE intentos_tarea SET ultimo_latido_en = ? "
            "WHERE id = ? AND estado = 'ejecutando'",
            (momento, intento_id),
        )
    return True


def arriendo_vigente(
    db: BaseDatos,
    *,
    tarea_id: int,
    dueno: str,
    epoca: int,
    ahora: datetime,
) -> bool:
    """Chequeo de solo lectura: dueño/época coinciden y arriendo no vencido."""
    momento = asegurar_utc(ahora)
    with db.lectura() as con:
        fila = con.execute(
            "SELECT estado, dueno, epoca, arriendo_vencimiento FROM tareas_durables "
            "WHERE id = ?",
            (tarea_id,),
        ).fetchone()
    if fila is None:
        return False
    vencimiento = _como_utc_opcional(fila["arriendo_vencimiento"])
    return (
        str(fila["estado"]) == EstadoTarea.EJECUTANDO.value
        and fila["dueno"] is not None
        and str(fila["dueno"]) == dueno
        and int(fila["epoca"]) == epoca
        and vencimiento is not None
        and vencimiento > momento
    )


def verificar_arriendo(
    con: Conexion,
    *,
    tarea_id: int,
    dueno: str,
    epoca: int,
    ahora: datetime | None = None,
    reloj: Reloj | None = None,
) -> None:
    """Bloquea la fila de la tarea y exige dueño/época/arriendo vigentes.

    Lanza ``ErrorArriendoVencido`` si algo no coincide; como corre dentro de la
    transacción, cualquier excepción revierte todas las escrituras del bloque.
    Si se pasa ``reloj``, la hora se lee después de adquirir el lock de fila.
    """
    if reloj is None and ahora is None:
        raise ValueError("verificar_arriendo requiere ahora o reloj.")
    fila = con.execute(
        "SELECT id, estado, dueno, epoca, arriendo_vencimiento FROM tareas_durables "
        "WHERE id = ? FOR UPDATE",
        (tarea_id,),
    ).fetchone()
    if reloj is not None:
        momento = asegurar_utc(reloj())
    else:
        assert ahora is not None
        momento = asegurar_utc(ahora)
    if fila is None:
        raise ErrorArriendoVencido("La tarea durable ya no existe.")
    vencimiento = _como_utc_opcional(fila["arriendo_vencimiento"])
    if (
        str(fila["estado"]) != EstadoTarea.EJECUTANDO.value
        or fila["dueno"] is None
        or str(fila["dueno"]) != dueno
        or int(fila["epoca"]) != epoca
        or vencimiento is None
        or vencimiento <= momento
    ):
        raise ErrorArriendoVencido()


def actualizar_avance_tarea(con: Conexion, *, tarea_id: int, momento: datetime) -> None:
    con.execute(
        "UPDATE tareas_durables SET actualizado_en = ? WHERE id = ?",
        (asegurar_utc(momento), tarea_id),
    )


def _cerrar_reservas_de_intento(
    con: Conexion, *, tarea_id: int, intento_id: int, momento: datetime
) -> None:
    """Cierra reservas abiertas del intento al terminar/fallar (sin cambiar el comprometido)."""
    del tarea_id
    cerrar_reservas_abiertas_intento(con, intento_id=intento_id, momento=momento)


def marcar_tarea_completada(
    con: Conexion, *, tarea_id: int, intento_id: int, momento: datetime
) -> None:
    ahora = asegurar_utc(momento)
    con.execute(
        "UPDATE tareas_durables SET estado = 'completada', dueno = NULL, "
        "arriendo_vencimiento = NULL, actualizado_en = ?, terminado_en = ? WHERE id = ?",
        (ahora, ahora, tarea_id),
    )
    con.execute(
        "UPDATE intentos_tarea SET estado = 'completado', resultado = 'completado', "
        "terminado_en = ? WHERE id = ?",
        (ahora, intento_id),
    )
    _cerrar_reservas_de_intento(
        con, tarea_id=tarea_id, intento_id=intento_id, momento=ahora
    )


def _error_codigo(error_json: str | None) -> str | None:
    if not error_json:
        return None
    try:
        return ErrorTareaDurable.model_validate_json(error_json).codigo
    except ValidationError:
        return None


def obtener_error_tarea(db: BaseDatos, tarea_id: int) -> ErrorTareaDurable | None:
    """Último ``error_json`` persistido validado como ``ErrorTareaDurable``.

    Un JSON corrupto o que no cumple el modelo se considera ausente (``None``)
    con un warning estructurado sin volcar el contenido (puede contener PII).
    """
    with db.lectura() as con:
        fila = con.execute(
            "SELECT error_json FROM intentos_tarea WHERE tarea_id = ? "
            "AND error_json IS NOT NULL ORDER BY numero DESC LIMIT 1",
            (tarea_id,),
        ).fetchone()
    if fila is None or fila["error_json"] is None:
        return None
    try:
        return ErrorTareaDurable.model_validate_json(str(fila["error_json"]))
    except ValidationError:
        logger.warning(
            "error_tarea_corrupto",
            extra={"datos": {"tarea_id": tarea_id}},
        )
        return None


def marcar_paso_intento(
    con: Conexion, *, intento_id: int, paso: NombrePaso
) -> None:
    """Asocia el intento de tarea con el Paso que está por ejecutar."""
    con.execute(
        "UPDATE intentos_tarea SET paso = ?, paso_iniciado = FALSE WHERE id = ?",
        (paso.value, intento_id),
    )


def marcar_paso_iniciado_intento(
    con: Conexion, *, intento_id: int, paso: NombrePaso
) -> None:
    """Confirma dentro de la transacción de ``_marcar_en_curso`` que el Paso inició."""
    con.execute(
        "UPDATE intentos_tarea SET paso = ?, paso_iniciado = TRUE WHERE id = ?",
        (paso.value, intento_id),
    )


def registrar_intento_transitorio(
    con: Conexion,
    *,
    tarea_id: int,
    intento_id: int,
    momento: datetime,
    disponible_en: datetime,
    error_json: str | None,
    codigo_error: str | None,
    paso: NombrePaso,
) -> None:
    """Cierra el intento como ``error_transitorio`` y deja la tarea ``en_cola``."""
    ahora = asegurar_utc(momento)
    disponible = asegurar_utc(disponible_en)
    con.execute(
        "UPDATE intentos_tarea SET estado = 'fallido', resultado = 'error_transitorio', "
        "terminado_en = ?, disponible_en = ?, error_json = ?, codigo_error = ?, paso = ? "
        "WHERE id = ?",
        (ahora, disponible, error_json, codigo_error, paso.value, intento_id),
    )
    con.execute(
        "UPDATE tareas_durables SET estado = 'en_cola', dueno = NULL, "
        "arriendo_vencimiento = NULL, disponible_desde = ?, actualizado_en = ? "
        "WHERE id = ?",
        (disponible, ahora, tarea_id),
    )
    _cerrar_reservas_de_intento(
        con, tarea_id=tarea_id, intento_id=intento_id, momento=ahora
    )


def _cerrar_intento_fallido(
    con: Conexion,
    *,
    intento_id: int,
    momento: datetime,
    resultado: str,
    error_json: str | None,
    codigo_error: str | None,
    paso: str | None,
) -> None:
    con.execute(
        "UPDATE intentos_tarea SET estado = 'fallido', resultado = ?, terminado_en = ?, "
        "disponible_en = NULL, error_json = ?, codigo_error = ?, "
        "paso = COALESCE(?, paso) WHERE id = ?",
        (resultado, asegurar_utc(momento), error_json, codigo_error, paso, intento_id),
    )


def marcar_tarea_fallida(
    con: Conexion,
    *,
    tarea_id: int,
    intento_id: int,
    momento: datetime,
    error_json: str | None = None,
    causa: str | None = None,
    resultado_intento: str = "error_permanente",
    codigo_error: str | None = None,
    paso: str | None = None,
) -> None:
    ahora = asegurar_utc(momento)
    con.execute(
        "UPDATE tareas_durables SET estado = 'fallida', causa = ?, dueno = NULL, "
        "arriendo_vencimiento = NULL, actualizado_en = ?, terminado_en = ? WHERE id = ?",
        (causa, ahora, ahora, tarea_id),
    )
    _cerrar_intento_fallido(
        con,
        intento_id=intento_id,
        momento=ahora,
        resultado=resultado_intento,
        error_json=error_json,
        codigo_error=codigo_error if codigo_error is not None else _error_codigo(error_json),
        paso=paso,
    )
    _cerrar_reservas_de_intento(
        con, tarea_id=tarea_id, intento_id=intento_id, momento=ahora
    )


def marcar_tarea_presupuesto_agotado(
    con: Conexion,
    *,
    tarea_id: int,
    intento_id: int,
    momento: datetime,
    error_json: str | None = None,
    causa: str = "presupuesto_excedido",
    codigo_error: str | None = None,
    paso: str | None = None,
    resultado_intento: str = "presupuesto_agotado",
) -> None:
    ahora = asegurar_utc(momento)
    con.execute(
        "UPDATE tareas_durables SET estado = 'presupuesto_agotado', causa = ?, "
        "dueno = NULL, arriendo_vencimiento = NULL, actualizado_en = ?, terminado_en = ? "
        "WHERE id = ?",
        (causa, ahora, ahora, tarea_id),
    )
    _cerrar_intento_fallido(
        con,
        intento_id=intento_id,
        momento=ahora,
        resultado=resultado_intento,
        error_json=error_json,
        codigo_error=codigo_error if codigo_error is not None else _error_codigo(error_json),
        paso=paso,
    )
    _cerrar_reservas_de_intento(
        con, tarea_id=tarea_id, intento_id=intento_id, momento=ahora
    )


def obtener_ejecucion(
    db: BaseDatos, legajo_id: str, *, modo: Literal["en_proceso", "durable"]
) -> EjecucionLegajo:
    """Lee tareas, intentos y ledger de presupuesto para ``GET .../ejecucion``."""
    if modo != "durable":
        return EjecucionLegajo(
            legajo_id=legajo_id, modo="en_proceso", tareas=[], presupuesto=None
        )
    with db.lectura() as con:
        filas_tareas = con.execute(
            f"{_SELECT_TAREA} WHERE legajo_id = ? ORDER BY id ASC", (legajo_id,)
        ).fetchall()
        tareas: list[TareaEjecucion] = []
        limite_vigente: Decimal | None = None
        for fila in filas_tareas:
            tarea = _tarea_desde_fila(fila)
            if tarea.limite_presupuesto_usd is not None:
                limite_vigente = tarea.limite_presupuesto_usd
            filas_intentos = con.execute(
                f"{_SELECT_INTENTO} WHERE tarea_id = ? ORDER BY numero ASC", (tarea.id,)
            ).fetchall()
            intentos: list[IntentoEjecucion] = []
            for intento in filas_intentos:
                iniciado_en = _como_utc(intento["iniciado_en"])
                terminado_en = _como_utc_opcional(intento["terminado_en"])
                duracion = (
                    None
                    if terminado_en is None
                    else max(0.0, (terminado_en - iniciado_en).total_seconds())
                )
                error_json = (
                    None if intento["error_json"] is None else str(intento["error_json"])
                )
                codigo_columna = (
                    None
                    if intento["codigo_error"] is None
                    else str(intento["codigo_error"])
                )
                paso_crudo = intento["paso"]
                resultado_crudo = intento["resultado"]
                intentos.append(
                    IntentoEjecucion(
                        id=int(intento["id"]),
                        numero=int(intento["numero"]),
                        estado=EstadoIntento(str(intento["estado"])),
                        resultado=(
                            None if resultado_crudo is None else str(resultado_crudo)
                        ),
                        epoca=int(intento["epoca"]),
                        trace_id=str(intento["trace_id"]),
                        iniciado_en=iniciado_en,
                        terminado_en=terminado_en,
                        duracion_segundos=duracion,
                        ultimo_latido_en=_como_utc(intento["ultimo_latido_en"]),
                        error_codigo=(
                            codigo_columna
                            if codigo_columna is not None
                            else _error_codigo(error_json)
                        ),
                        disponible_en=_como_utc_opcional(intento["disponible_en"]),
                        paso=(
                            None
                            if paso_crudo is None
                            else NombrePaso(str(paso_crudo))
                        ),
                    )
                )
            tareas.append(
                TareaEjecucion(
                    id=tarea.id,
                    tipo=tarea.tipo,
                    estado=tarea.estado,
                    epoca=tarea.epoca,
                    disponible_desde=tarea.disponible_desde,
                    arriendo_vencimiento=tarea.arriendo_vencimiento,
                    limite_presupuesto_usd=tarea.limite_presupuesto_usd,
                    creado_en=tarea.creado_en,
                    actualizado_en=tarea.actualizado_en,
                    terminado_en=tarea.terminado_en,
                    causa=tarea.causa,
                    intentos=intentos,
                )
            )
        filas_reservas = con.execute(
            "SELECT id, legajo_id, tarea_id, intento_id, llamada_clave, estado, "
            "estimado_usd, costo_real_usd, liberado_usd, paso, documento_id, operacion, "
            "proveedor, modelo, version_prompt, version_precio, anomalia_contrato, "
            "creado_en, actualizado_en FROM reservas_presupuesto "
            "WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
        reservas = [
            ReservaEjecucion(
                id=int(fila["id"]),
                tarea_id=int(fila["tarea_id"]),
                intento_id=int(fila["intento_id"]),
                llamada_clave=str(fila["llamada_clave"]),
                estado=EstadoReserva(str(fila["estado"])),
                estimado_usd=Decimal(str(fila["estimado_usd"])),
                costo_real_usd=(
                    None
                    if fila["costo_real_usd"] is None
                    else Decimal(str(fila["costo_real_usd"]))
                ),
                liberado_usd=(
                    Decimal("0")
                    if fila["liberado_usd"] is None
                    else Decimal(str(fila["liberado_usd"]))
                ),
                paso=(
                    None
                    if fila["paso"] is None
                    else NombrePaso(str(fila["paso"]))
                ),
                documento_id=(
                    None if fila["documento_id"] is None else int(fila["documento_id"])
                ),
                operacion=(
                    None if fila["operacion"] is None else str(fila["operacion"])
                ),
                proveedor=(
                    None if fila["proveedor"] is None else str(fila["proveedor"])
                ),
                modelo=None if fila["modelo"] is None else str(fila["modelo"]),
                version_prompt=(
                    None
                    if fila["version_prompt"] is None
                    else str(fila["version_prompt"])
                ),
                version_precio=(
                    None
                    if fila["version_precio"] is None
                    else str(fila["version_precio"])
                ),
                anomalia_contrato=bool(fila["anomalia_contrato"]),
                creado_en=_como_utc(fila["creado_en"]),
                actualizado_en=_como_utc(fila["actualizado_en"]),
            )
            for fila in filas_reservas
        ]
        filas_uso_historico = con.execute(
            "SELECT costo_estimado_usd FROM uso_proveedor "
            "WHERE legajo_id = ? AND reserva_id IS NULL",
            (legajo_id,),
        ).fetchall()
        historico = Decimal("0")
        for fila_uso in filas_uso_historico:
            valor_uso = fila_uso["costo_estimado_usd"]
            if valor_uso is not None:
                historico += Decimal(str(valor_uso))
        # Totales calculados desde las mismas filas de detalle leídas en esta
        # transacción de lectura (más el histórico sin reserva): siempre cuadran.
        liquidado_reservas = sum(
            (
                reserva.costo_real_usd or Decimal("0")
                for reserva in reservas
                if reserva.estado == EstadoReserva.LIQUIDADA
            ),
            Decimal("0"),
        )
        abierto = sum(
            (
                reserva.estimado_usd
                for reserva in reservas
                if reserva.estado == EstadoReserva.ABIERTA
            ),
            Decimal("0"),
        )
        no_liquidado = sum(
            (
                reserva.estimado_usd
                for reserva in reservas
                if reserva.estado == EstadoReserva.NO_LIQUIDADA
            ),
            Decimal("0"),
        )
        liberado = sum(
            (reserva.liberado_usd for reserva in reservas),
            Decimal("0"),
        )
        anomalias = sum(1 for reserva in reservas if reserva.anomalia_contrato)
        liquidado = liquidado_reservas + historico
        comprometido = liquidado + abierto + no_liquidado
        disponible = (
            None
            if limite_vigente is None
            else max(Decimal("0"), limite_vigente - comprometido)
        )
        presupuesto = PresupuestoEjecucion(
            limite_usd=limite_vigente,
            liquidado_usd=liquidado,
            historico_usd=historico,
            reservado_abierto_usd=abierto,
            no_liquidado_usd=no_liquidado,
            liberado_usd=liberado,
            costo_real_total_usd=liquidado,
            comprometido_usd=comprometido,
            disponible_usd=disponible,
            anomalias_contrato=anomalias,
            reservas=reservas,
        )
    return EjecucionLegajo(
        legajo_id=legajo_id, modo="durable", tareas=tareas, presupuesto=presupuesto
    )
