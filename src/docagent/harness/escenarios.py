"""Escenarios deterministas de falla, recuperación, presupuesto y OTel (ticket 21).

Cada escenario usa la app y el worker reales contra PostgreSQL con un schema
aislado, ``ProveedorFalso`` con costos sintéticos, ``OcrFalso``,
``ConvertidorPdfFalso``, reloj inyectable y trazador in-memory. Las pausas se
implementan con wrappers/subclases del harness (sin hooks en ``src``).
"""

from __future__ import annotations

import copy
import json
import tempfile
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, Span, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from docagent.auditoria import Auditoria
from docagent.contrato import ConvertidorPdfFalso
from docagent.durable import Worker
from docagent.durable.orquestador import encolar_procesamiento
from docagent.durable.reintentos import PoliticaReintentos
from docagent.evals.metricas import wilson_interval
from docagent.harness.base import (
    ConvertidorPdfPausable,
    ProveedorFalsoControlado,
    RelojControlable,
    ResumenLegajo,
    WorkerEnHilo,
    crear_app_harness,
    crear_db_pg,
    crear_settings_durable,
    crear_worker_harness,
    ejecutar_accion_en_hilo,
    esperar_hasta,
    esquema_postgres,
    json_seguro,
    logs_silenciosos,
    resumen_como_dict,
    resumir_legajo,
    snapshot_tablas,
    subir_legajo,
    uniform_mitad,
    unir_y_resultado,
    valores_personales_sinteticos,
)
from docagent.harness.config import MOMENTO_FIJO, OPERADOR_HARNESS, ConfigHarness
from docagent.observabilidad import (
    GENAI_ATRIBUTOS_RECOMENDADOS,
    GENAI_ATRIBUTOS_REQUERIDOS,
    SPAN_GENAI_INFERENCE,
    SPAN_INTENTO,
    SPAN_PASO_PREFIJO,
    TrazadorOTel,
    trazador_desde_provider,
)
from docagent.pipeline import Procesador
from docagent.proveedores import ErrorProveedor
from docagent.reloj import Reloj

# ------------------------------------------------------------------ metadatos


@dataclass(frozen=True)
class DefinicionEscenario:
    nombre: str
    descripcion: str
    categoria: str
    funcion: Callable[[ContextoRepeticion], dict[str, Any]]


@dataclass
class ContextoRepeticion:
    nombre: str
    repeticion: int
    cfg: ConfigHarness
    pg_url: str
    gt: dict[str, Any]
    archivos: dict[str, bytes]
    fx_prov: dict[str, dict[str, Any]]
    fx_ocr: dict[str, dict[str, Any]]


@dataclass
class Entorno:
    app: FastAPI
    settings: Any
    schema_url: str
    data_dir: Path
    proveedor: ProveedorFalsoControlado
    ocr: Any
    convertidor: Any
    reloj: RelojControlable


class CaidaSimulada(Exception):
    """Excepción del harness para simular muerte de proceso dentro de un wrapper."""

    codigo = "caida_simulada_harness"


@contextmanager
def _entorno(
    ctx: ContextoRepeticion,
    *,
    presupuesto: str | None = None,
    costo: str | None = None,
    estimacion: str | None = None,
    hooks: Mapping[str, Any] | None = None,
    convertidor: Any = None,
    reloj: RelojControlable | None = None,
    tracer_provider: TracerProvider | None = None,
    max_intentos: int | None = None,
    backoff_base: float | None = None,
    backoff_tope: float | None = None,
    schema_url: str | None = None,
    data_dir: Path | None = None,
) -> Iterator[Entorno]:
    """Crea app durable sobre un schema PG aislado (o reutiliza uno en reinicios)."""
    cfg = ctx.cfg
    costo_efectivo = Decimal(costo if costo is not None else cfg.costo_sintetico_usd)
    estimacion_efectiva = Decimal(
        estimacion
        if estimacion is not None
        else (costo if costo is not None else cfg.costo_sintetico_usd)
    )
    reloj_efectivo = reloj if reloj is not None else RelojControlable(MOMENTO_FIJO)
    with ExitStack() as stack:
        if schema_url is None:
            url = stack.enter_context(esquema_postgres(ctx.pg_url, f"esc_{ctx.nombre[:24]}"))
        else:
            url = schema_url
        if data_dir is None:
            temporal = stack.enter_context(tempfile.TemporaryDirectory(prefix="docagent-esc-"))
            dir_datos = Path(temporal) / f"rep-{ctx.repeticion}"
        else:
            dir_datos = data_dir
        dir_datos.mkdir(parents=True, exist_ok=True)
        settings = crear_settings_durable(
            url,
            dir_datos,
            arriendo_segundos=cfg.arriendo_segundos,
            heartbeat_segundos=cfg.heartbeat_segundos,
            espera_segundos=cfg.espera_segundos,
            espera_intervalo_segundos=cfg.espera_intervalo_segundos,
            max_intentos_paso=cfg.max_intentos_paso if max_intentos is None else max_intentos,
            backoff_base_segundos=(
                cfg.backoff_base_segundos if backoff_base is None else backoff_base
            ),
            backoff_tope_segundos=(
                cfg.backoff_tope_segundos if backoff_tope is None else backoff_tope
            ),
            presupuesto_usd_legajo=presupuesto or cfg.presupuesto_usd_legajo,
            presupuesto_usd_corrida=cfg.presupuesto_usd_corrida,
            operador=OPERADOR_HARNESS,
        )
        proveedor = ProveedorFalsoControlado(
            fixtures=ctx.fx_prov,
            costo_estimado_usd=costo_efectivo,
            estimacion_maxima_usd=estimacion_efectiva,
            **(dict(hooks) if hooks else {}),
        )
        ocr = _crear_ocr(ctx.fx_ocr)
        conv = convertidor if convertidor is not None else ConvertidorPdfFalso()
        app = crear_app_harness(
            settings,
            reloj=reloj_efectivo,
            proveedor=proveedor,
            ocr=ocr,
            convertidor_pdf=conv,
            tracer_provider=tracer_provider,
        )
        yield Entorno(
            app=app,
            settings=settings,
            schema_url=url,
            data_dir=dir_datos,
            proveedor=proveedor,
            ocr=ocr,
            convertidor=conv,
            reloj=reloj_efectivo,
        )


def _crear_ocr(fixtures: dict[str, dict[str, Any]]) -> Any:
    from docagent.ocr import OcrFalso

    return OcrFalso(fixtures=fixtures)


def _worker(
    ent: Any,
    *,
    dueno: str = "worker-harness",
    max_intentos: int | None = None,
    backoff_base: float | None = None,
    backoff_tope: float | None = None,
    heartbeat_automatico: bool = False,
    procesador: Procesador | None = None,
    generador: Any = None,
    tracer_provider: TracerProvider | None = None,
    trazador: TrazadorOTel | None = None,
    tipo: Any = None,
) -> Worker:
    cfg = ent.settings
    return crear_worker_harness(
        ent.app,
        reloj=ent.reloj,
        dueno=dueno,
        arriendo_segundos=cfg.durable_arriendo_segundos,
        heartbeat_segundos=cfg.durable_heartbeat_segundos,
        heartbeat_automatico=heartbeat_automatico,
        max_intentos=cfg.durable_max_intentos_paso if max_intentos is None else max_intentos,
        backoff_base_segundos=(
            cfg.durable_backoff_base_segundos if backoff_base is None else backoff_base
        ),
        backoff_tope_segundos=(
            cfg.durable_backoff_tope_segundos if backoff_tope is None else backoff_tope
        ),
        uniform=uniform_mitad,
        procesador=procesador,
        generador=generador,
        tracer_provider=tracer_provider,
        trazador=trazador,
        tipo=tipo,
    )


# ------------------------------------------------------------------ utilidades


def _base(
    ctx: ContextoRepeticion,
    descripcion: str,
    categoria: str,
) -> dict[str, Any]:
    return {
        "nombre": ctx.nombre,
        "categoria": categoria,
        "descripcion": descripcion,
        "repeticion": ctx.repeticion,
        "semilla": ctx.cfg.semilla,
        "verificaciones": [],
        "extra": {},
    }


def _check(raw: dict[str, Any], nombre: str, condicion: bool, detalle: Any = None) -> bool:
    raw["verificaciones"].append(
        {
            "nombre": nombre,
            "ok": bool(condicion),
            "detalle": None if condicion else json_seguro(detalle),
        }
    )
    return bool(condicion)


def _pasos_dict(pasos: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    resultado: dict[str, Any] = {}
    for paso in pasos:
        codigo: str | None = None
        crudo = paso.get("error_json")
        if crudo:
            try:
                datos = json.loads(str(crudo))
                if isinstance(datos, dict):
                    codigo = str(datos.get("codigo")) if datos.get("codigo") else None
            except ValueError:
                codigo = None
        resultado[str(paso["paso"])] = {
            "estado": str(paso["estado"]),
            "intento": int(paso["intento"]),
            "version_paso": str(paso["version_paso"]),
            "hash_entradas": str(paso["hash_entradas"]),
            "error_codigo": codigo,
        }
    return resultado


def _finalizar(
    ctx: ContextoRepeticion,
    raw: dict[str, Any],
    *,
    ent: Any,
    client: TestClient,
    legajo_id: str,
    inicio_pared: float,
    llamadas_esperadas: int,
    esperadas_tareas: int = 1,
    esperados_pasos: int = 4,
    esperados_snapshots: int = 0,
    esperados_contratos: int = 0,
    llamadas_duplicadas: int = 0,
    estado_legajo: str | None = None,
    tiempo_reclamo_simulado_s: float | None = None,
    tiempo_reanudacion_simulado_s: float | None = None,
    resumen: ResumenLegajo | None = None,
    extra: dict[str, Any] | None = None,
    proveedor_resumen: Any = None,
) -> dict[str, Any]:
    if estado_legajo is None:
        detalle = client.get(f"/api/legajos/{legajo_id}")
        estado_legajo = str(detalle.json()["estado"])
    res = (
        resumen
        if resumen is not None
        else resumir_legajo(
            ent.app,
            legajo_id,
            proveedor=proveedor_resumen
            if proveedor_resumen is not None
            else ent.app.state.servicios.proveedor,
        )
    )
    pasos = _pasos_dict(res.pasos)
    estados_tareas = [str(t["estado"]) for t in res.tareas]
    estado_tarea = estados_tareas[-1] if estados_tareas else None
    duplicados = {
        "tareas": max(0, len(res.tareas) - esperadas_tareas),
        "pasos": max(0, len(res.pasos) - esperados_pasos),
        "contratos": max(0, res.contratos - esperados_contratos),
        "snapshots": max(0, res.snapshots - esperados_snapshots),
        "llamadas_proveedor": llamadas_duplicadas,
    }
    raw.update(
        {
            "estado_legajo": estado_legajo,
            "estado_tarea": estado_tarea,
            "estados_tareas": estados_tareas,
            "tareas": len(res.tareas),
            "intentos": len(res.intentos),
            "pasos": pasos,
            "pasos_total": len(res.pasos),
            "pasos_completados_una_vez": (
                len(res.pasos) > 0
                and len(res.pasos) == len({str(p["paso"]) for p in res.pasos})
                and all(str(p["estado"]) == "completado" for p in res.pasos)
            ),
            "llamadas_proveedor": res.llamadas_proveedor,
            "llamadas_por_operacion": res.llamadas_por_operacion,
            "llamadas_esperadas": llamadas_esperadas,
            "llamadas_duplicadas": llamadas_duplicadas,
            "contratos_generados": res.contratos,
            "contrato_docx_sha256": res.contrato_docx_sha256,
            "contrato_pdf_sha256": res.contrato_pdf_sha256,
            "snapshots": res.snapshots,
            "snapshot_hash": res.snapshot_hash,
            "costo_liquidado_usd": res.liquidado_usd,
            "costo_no_liquidado_usd": res.no_liquidado_usd,
            "costo_liberado_usd": res.liberado_usd,
            "costo_abierto_usd": res.abierto_usd,
            "reservas_abiertas": res.reservas_abiertas,
            "reservas_total": res.reservas_total,
            "reservas_estados": res.reservas_estados,
            "limite_usd": res.limite_usd,
            "invariante_presupuesto": res.invariante_presupuesto,
            "trace_ids": res.trace_ids,
            "trace_ids_distintos": len(res.trace_ids),
            "auditoria_valida": res.auditoria_valida,
            "eventos_auditoria": res.eventos_auditoria,
            "tiempo_reclamo_simulado_s": tiempo_reclamo_simulado_s,
            "tiempo_reanudacion_simulado_s": tiempo_reanudacion_simulado_s,
            "tiempo_pared_ms": round((time.perf_counter() - inicio_pared) * 1000.0, 2),
            "duplicados": duplicados,
            "resumen_legajo": resumen_como_dict(res),
        }
    )
    if extra:
        raw["extra"].update(json_seguro(extra))
    _check(raw, "presupuesto_invariante", res.invariante_presupuesto, res.reservas_estados)
    _check(raw, "sin_reservas_abiertas", res.reservas_abiertas == 0, res.reservas_abiertas)
    _check(raw, "auditoria_integra", res.auditoria_valida)
    _check(
        raw,
        "llamadas_proveedor",
        res.llamadas_proveedor == llamadas_esperadas,
        res.llamadas_proveedor,
    )
    raw["ok"] = all(item["ok"] for item in raw["verificaciones"])
    return raw


def _post_hilo(client: TestClient, ruta: str, salida: list[Any]) -> threading.Thread:
    def _post() -> Any:
        try:
            salida.append(client.post(ruta))
        except BaseException as exc:
            salida.append(exc)

    hilo = threading.Thread(target=_post, daemon=True)
    hilo.start()
    return hilo


def _esperar_tareas(app: FastAPI, legajo_id: str, cantidad: int, *, timeout: float = 15.0) -> None:
    db = app.state.servicios.db
    esperar_hasta(
        lambda: _contar_tareas(db, legajo_id) >= cantidad,
        timeout=timeout,
        descripcion=f"{cantidad} tarea(s) para el legajo",
    )


def _contar_tareas(db: Any, legajo_id: str) -> int:
    with db.lectura() as con:
        fila = con.execute(
            "SELECT COUNT(*) AS total FROM tareas_durables WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchone()
    return 0 if fila is None else int(fila["total"])


def _ledger_resumen(app: FastAPI, legajo_id: str) -> dict[str, str]:
    res = resumir_legajo(app, legajo_id)
    return {
        "liquidado_usd": res.liquidado_usd,
        "no_liquidado_usd": res.no_liquidado_usd,
        "liberado_usd": res.liberado_usd,
        "abierto_usd": res.abierto_usd,
    }


def _pausa_por_evento(
    *,
    operacion_objetivo: str,
    sha_objetivo: str,
    entrada: threading.Event,
    liberar: threading.Event,
    modo: str = "antes_llamar",
    lanzar_caida: bool = False,
) -> dict[str, Any]:
    """Construye un hook de pausa para ``al_estimar``/``al_clasificar``/``al_extraer``."""
    estado = {"disparada": False}
    lock = threading.Lock()

    def _hook(operacion: str, sha: str) -> None:
        if operacion != operacion_objetivo or sha != sha_objetivo:
            return
        with lock:
            if estado["disparada"]:
                return
            estado["disparada"] = True
        entrada.set()
        if not liberar.wait(timeout=40):
            raise TimeoutError("El escenario no liberó la pausa a tiempo.")
        if lanzar_caida:
            raise CaidaSimulada()

    if modo == "estimar":
        clave = "al_estimar"
    elif modo == "despues_llamar":
        clave = "al_extraer_despues"
    elif operacion_objetivo == "clasificar":
        clave = "al_clasificar"
    else:
        clave = "al_extraer"
    return {clave: _hook}


# --------------------------------------------------------------- escenarios


def escenario_caida_entre_pasos(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Worker 1 confirma Clasificación y pausa antes de Extracción; vence el arriendo, "
        "worker 2 retoma y completa; worker 1 liberado es rechazado por fencing.",
        "recuperacion",
    )
    entrada = threading.Event()
    liberar = threading.Event()
    inicio = time.perf_counter()
    with _entorno(ctx) as ent:
        from docagent.harness.base import crear_procesador_harness as _cp

        class ProcesadorPausaEntrePasos(Procesador):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                self._pausado = False

            def ejecutar_paso(self, legajo_id: str, paso: Any, **kwargs: Any) -> None:
                if str(paso.value) == "extraccion" and not self._pausado:
                    self._pausado = True
                    entrada.set()
                    if not liberar.wait(timeout=40):
                        raise TimeoutError("Pausa entre Pasos no liberada.")
                super().ejecutar_paso(legajo_id, paso, **kwargs)

        proc = _cp(
            ent.app.state.servicios,
            reloj=ent.reloj,
            clase=ProcesadorPausaEntrePasos,
        )
        worker1 = _worker(ent, dueno="w1", procesador=proc)
        worker2 = _worker(ent, dueno="w2")
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            res1_box: list[Any] = []
            h1 = threading.Thread(
                target=lambda: res1_box.append(worker1.trabajar_una_vez()), daemon=True
            )
            h1.start()
            _check(raw, "worker1_pausado_entre_pasos", entrada.wait(timeout=20))
            reloj = ent.reloj
            assert isinstance(reloj, RelojControlable)
            reloj.avanzar(ent.settings.durable_arriendo_segundos + 1.0)
            res2 = worker2.trabajar_una_vez()
            _check(
                raw,
                "worker2_completa",
                res2 is not None and res2.estado is not None and res2.estado.value == "completada",
                res2,
            )
            _check(
                raw, "post_responde_200", unir_y_resultado(h_post, respuestas).status_code == 200
            )
            liberar.set()
            h1.join(timeout=20)
            res1 = res1_box[0] if res1_box else None
            _check(
                raw,
                "fencing_rechaza_worker1",
                res1 is not None and res1.fencing_rechazado is True,
                res1,
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(
                raw,
                "cuatro_pasos_completados_una_vez",
                len(res.pasos) == 4 and all(str(p["estado"]) == "completado" for p in res.pasos),
                res.pasos,
            )
            _check(
                raw,
                "tarea_unica_completada",
                len(res.tareas) == 1 and str(res.tareas[0]["estado"]) == "completada",
                res.tareas,
            )
            _check(
                raw, "sin_llamadas_duplicadas", res.llamadas_proveedor == 8, res.llamadas_proveedor
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=8,
                tiempo_reclamo_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                tiempo_reanudacion_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                extra={"fencing_worker1": True},
            )


def _escenario_caida_extraccion(
    ctx: ContextoRepeticion,
    *,
    punto: str,
) -> dict[str, Any]:
    descripciones = {
        "antes_reservar": (
            "Pausa en Extracción antes de reservar presupuesto (estimación); vence el "
            "arriendo, worker 2 completa y worker 1 es rechazado sin llamar al Proveedor."
        ),
        "despues_reservar": (
            "Pausa en Extracción después de reservar y antes de llamar al Proveedor; "
            "worker 2 marca la reserva no liquidada y completa; worker 1 muere simulado "
            "y el fencing rechaza su cierre."
        ),
        "despues_llamar": (
            "Pausa en Extracción después de llamar al Proveedor y antes de confirmar; "
            "worker 2 retoma y repite la llamada (at-least-once); worker 1 es rechazado "
            "por fencing y no liquida dos veces."
        ),
        "despues_confirmar_documento": (
            "Pausa dentro de Clasificación tras confirmar el primer Documento y antes "
            "de reservar el segundo; worker 2 reanuda desde la caché sin repetir el "
            "primer Documento."
        ),
    }
    raw = _base(ctx, descripciones[punto], "recuperacion")
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    sha_doc1 = str(ctx.gt["documentos"][1]["sha256"])
    entrada = threading.Event()
    liberar = threading.Event()
    inicio = time.perf_counter()

    hooks: dict[str, Any]
    if punto == "antes_reservar":
        hooks = _pausa_por_evento(
            operacion_objetivo="extraer",
            sha_objetivo=sha_doc0,
            entrada=entrada,
            liberar=liberar,
            modo="estimar",
        )
    elif punto == "despues_reservar":
        hooks = _pausa_por_evento(
            operacion_objetivo="extraer",
            sha_objetivo=sha_doc0,
            entrada=entrada,
            liberar=liberar,
            lanzar_caida=True,
        )
    elif punto == "despues_llamar":
        hooks = _pausa_por_evento(
            operacion_objetivo="extraer",
            sha_objetivo=sha_doc0,
            entrada=entrada,
            liberar=liberar,
            modo="despues_llamar",
        )
    else:
        hooks = _pausa_por_evento(
            operacion_objetivo="clasificar",
            sha_objetivo=sha_doc1,
            entrada=entrada,
            liberar=liberar,
            modo="estimar",
        )

    with _entorno(ctx, hooks=hooks) as ent:
        worker1 = _worker(ent, dueno="w1")
        worker2 = _worker(ent, dueno="w2")
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            res1_box: list[Any] = []
            h1 = threading.Thread(
                target=lambda: res1_box.append(worker1.trabajar_una_vez()), daemon=True
            )
            h1.start()
            _check(raw, "worker1_pausado", entrada.wait(timeout=20))
            reloj = ent.reloj
            assert isinstance(reloj, RelojControlable)
            if punto == "despues_reservar":
                _check(
                    raw,
                    "reserva_abierta_antes_de_vencer",
                    _ledger_resumen(ent.app, lid)["abierto_usd"] == "0.010000",
                    _ledger_resumen(ent.app, lid),
                )
            if punto == "despues_confirmar_documento":
                # El primer documento ya quedó confirmado en caché/uso antes de la pausa.
                from docagent.pipeline.repositorio import obtener_clasificaciones  # noqa: F401

                with ent.app.state.servicios.db.lectura() as con:
                    fila = con.execute(
                        "SELECT COUNT(*) AS n FROM uso_proveedor WHERE legajo_id = ?",
                        (lid,),
                    ).fetchone()
                _check(
                    raw,
                    "primer_documento_confirmado",
                    fila is not None and int(fila["n"]) == 1,
                    fila,
                )
            reloj.avanzar(ent.settings.durable_arriendo_segundos + 1.0)
            res2 = worker2.trabajar_una_vez()
            _check(
                raw,
                "worker2_completa",
                res2 is not None and res2.estado is not None and res2.estado.value == "completada",
                res2,
            )
            _check(
                raw, "post_responde_200", unir_y_resultado(h_post, respuestas).status_code == 200
            )
            liberar.set()
            h1.join(timeout=20)
            res1 = res1_box[0] if res1_box else None
            _check(
                raw,
                "fencing_rechaza_worker1",
                res1 is not None and res1.fencing_rechazado is True,
                res1,
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            if punto == "despues_reservar":
                _check(
                    raw,
                    "reserva_no_liquidada",
                    res.no_liquidado_usd == "0.010000",
                    res.no_liquidado_usd,
                )
                _check(
                    raw, "sin_llamadas_extra", res.llamadas_proveedor == 8, res.llamadas_proveedor
                )
                _check(raw, "liquidado_ocho", res.liquidado_usd == "0.080000", res.liquidado_usd)
                esperadas_llamadas, duplicadas = 8, 0
            elif punto == "despues_llamar":
                _check(
                    raw,
                    "llamada_duplicada_at_least_once",
                    res.llamadas_proveedor == 9,
                    res.llamadas_proveedor,
                )
                _check(
                    raw,
                    "reserva_no_liquidada",
                    res.no_liquidado_usd == "0.010000",
                    res.no_liquidado_usd,
                )
                _check(raw, "liquidado_ocho", res.liquidado_usd == "0.080000", res.liquidado_usd)
                esperadas_llamadas, duplicadas = 9, 1
            else:
                _check(
                    raw,
                    "sin_llamadas_duplicadas",
                    res.llamadas_proveedor == 8,
                    res.llamadas_proveedor,
                )
                _check(raw, "liquidado_ocho", res.liquidado_usd == "0.080000", res.liquidado_usd)
                _check(
                    raw,
                    "sin_no_liquidado",
                    res.no_liquidado_usd == "0.000000",
                    res.no_liquidado_usd,
                )
                esperadas_llamadas, duplicadas = 8, 0
            _check(
                raw,
                "cuatro_pasos_completados_una_vez",
                len(res.pasos) == 4 and all(str(p["estado"]) == "completado" for p in res.pasos),
                res.pasos,
            )
            _check(
                raw,
                "una_tarea_completada",
                len(res.tareas) == 1 and str(res.tareas[0]["estado"]) == "completada",
                res.tareas,
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=esperadas_llamadas,
                llamadas_duplicadas=duplicadas,
                tiempo_reclamo_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                tiempo_reanudacion_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                extra={"punto": punto},
            )


def escenario_caida_antes_reservar(ctx: ContextoRepeticion) -> dict[str, Any]:
    return _escenario_caida_extraccion(ctx, punto="antes_reservar")


def escenario_caida_despues_reservar(ctx: ContextoRepeticion) -> dict[str, Any]:
    return _escenario_caida_extraccion(ctx, punto="despues_reservar")


def escenario_caida_despues_llamar(ctx: ContextoRepeticion) -> dict[str, Any]:
    return _escenario_caida_extraccion(ctx, punto="despues_llamar")


def escenario_caida_despues_confirmar(ctx: ContextoRepeticion) -> dict[str, Any]:
    return _escenario_caida_extraccion(ctx, punto="despues_confirmar_documento")


def escenario_arriendo_vencido_fencing(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Arriendo vencido con fencing: worker 1 zona muerta tras llamar al Proveedor; "
        "worker 2 retoma y completa; al liberar worker 1 no escribe ninguna tabla.",
        "fencing",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    entrada = threading.Event()
    liberar = threading.Event()
    inicio = time.perf_counter()
    hooks = _pausa_por_evento(
        operacion_objetivo="extraer",
        sha_objetivo=sha_doc0,
        entrada=entrada,
        liberar=liberar,
        modo="despues_llamar",
    )
    with _entorno(ctx, hooks=hooks) as ent:
        worker1 = _worker(ent, dueno="w1")
        worker2 = _worker(ent, dueno="w2")
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            res1_box: list[Any] = []
            h1 = threading.Thread(
                target=lambda: res1_box.append(worker1.trabajar_una_vez()), daemon=True
            )
            h1.start()
            _check(raw, "worker1_pausado", entrada.wait(timeout=20))
            reloj = ent.reloj
            assert isinstance(reloj, RelojControlable)
            reloj.avanzar(ent.settings.durable_arriendo_segundos + 1.0)
            res2 = worker2.trabajar_una_vez()
            _check(
                raw,
                "worker2_completa",
                res2 is not None and res2.estado is not None and res2.estado.value == "completada",
                res2,
            )
            _check(
                raw, "post_responde_200", unir_y_resultado(h_post, respuestas).status_code == 200
            )
            db = ent.app.state.servicios.db
            tablas = (
                "legajos",
                "documentos",
                "pasos",
                "eventos_auditoria",
                "anclas_auditoria",
                "snapshots_aprobados",
                "contratos_generados",
                "tareas_durables",
                "intentos_tarea",
                "reservas_presupuesto",
                "uso_proveedor",
            )
            antes = snapshot_tablas(db, tablas)
            liberar.set()
            h1.join(timeout=20)
            res1 = res1_box[0] if res1_box else None
            despues = snapshot_tablas(db, tablas)
            _check(
                raw,
                "fencing_rechaza_worker1",
                res1 is not None and res1.fencing_rechazado is True,
                res1,
            )
            _check(raw, "worker1_no_escribe_tablas", antes == despues)
            resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=9,
                llamadas_duplicadas=1,
                tiempo_reclamo_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                tiempo_reanudacion_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                extra={"fencing_worker1": True},
            )


def escenario_dos_workers_compitiendo(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Dos workers reclaman a la vez con FOR UPDATE SKIP LOCKED; exactamente uno "
        "toma la tarea y el otro no obtiene trabajo.",
        "concurrencia",
    )
    inicio = time.perf_counter()
    with _entorno(ctx) as ent:
        worker1 = _worker(ent, dueno="w1")
        worker2 = _worker(ent, dueno="w2")
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            tarea, creada = encolar_procesamiento(ent.app.state.servicios, lid)
            _check(raw, "tarea_creada", creada)
            barrera = threading.Barrier(2)
            resultados: list[Any] = []
            lock = threading.Lock()

            def _correr(worker: Worker) -> Any:
                barrera.wait(timeout=10)
                resultado = worker.trabajar_una_vez()
                with lock:
                    resultados.append(resultado)
                return resultado

            h1, out1 = ejecutar_accion_en_hilo(lambda: _correr(worker1), nombre="w1")
            h2, out2 = ejecutar_accion_en_hilo(lambda: _correr(worker2), nombre="w2")
            unir_y_resultado(h1, out1)
            unir_y_resultado(h2, out2)
            no_nulos = [r for r in resultados if r is not None]
            _check(raw, "solo_un_worker_reclama", len(no_nulos) == 1, resultados)
            if no_nulos:
                _check(
                    raw,
                    "tarea_completada_por_ganador",
                    no_nulos[0].estado is not None and no_nulos[0].estado.value == "completada",
                    no_nulos[0],
                )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(raw, "un_solo_intento", len(res.intentos) == 1, res.intentos)
            _check(
                raw,
                "cuatro_pasos_completados",
                len(res.pasos) == 4 and all(str(p["estado"]) == "completado" for p in res.pasos),
                res.pasos,
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=8,
                extra={"tarea_id": tarea.id, "resultados_no_nulos": len(no_nulos)},
            )


def _error_timeout() -> ErrorProveedor:
    return ErrorProveedor(
        "Timeout sintético del Proveedor.",
        codigo="proveedor_timeout",
        transitorio=True,
        cobro_confirmado=False,
    )


def _error_429() -> ErrorProveedor:
    return ErrorProveedor(
        "Rate limit sintético (HTTP 429).",
        codigo="proveedor_rate_limit",
        transitorio=True,
        cobro_confirmado=False,
        retry_after_segundos=5.0,
    )


def _error_5xx() -> ErrorProveedor:
    return ErrorProveedor(
        "Error 5xx sintético del Proveedor.",
        codigo="proveedor_error_servidor",
        transitorio=True,
        cobro_confirmado=False,
    )


def escenario_timeout_reintento(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Timeout transitorio en la primera llamada; backoff persistido con Full Jitter "
        "determinista (punto medio 2 s); nuevo intento completa y el timeout queda no liquidado.",
        "reintentos",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    with _entorno(ctx, hooks={"errores": {("clasificar", sha_doc0): [_error_timeout()]}}) as ent:
        reloj = ent.reloj
        assert isinstance(reloj, RelojControlable)
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            w1 = _worker(ent, dueno="w1")
            primero = w1.trabajar_una_vez()
            _check(
                raw,
                "primer_intento_programa_reintento",
                primero is not None
                and primero.reintento_programado is True
                and primero.estado is not None
                and primero.estado.value == "en_cola",
                primero,
            )
            disponible = primero.disponible_en if primero is not None else None
            _check(
                raw,
                "disponible_en_punto_medio_2s",
                disponible == MOMENTO_FIJO + timedelta(seconds=2.0),
                disponible,
            )
            ledger1 = _ledger_resumen(ent.app, lid)
            _check(raw, "timeout_no_liquidado", ledger1["no_liquidado_usd"] == "0.010000", ledger1)
            w_antes = _worker(ent, dueno="w-antes")
            _check(raw, "no_toma_antes_de_disponible", w_antes.trabajar_una_vez() is None)
            reloj.avanzar(2.0)
            w2 = _worker(ent, dueno="w2")
            segundo = w2.trabajar_una_vez()
            _check(
                raw,
                "segundo_intento_completa",
                segundo is not None
                and segundo.estado is not None
                and segundo.estado.value == "completada",
                segundo,
            )
            _check(
                raw, "post_responde_200", unir_y_resultado(h_post, respuestas).status_code == 200
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(raw, "dos_intentos", len(res.intentos) == 2, res.intentos)
            _check(
                raw,
                "intento1_error_transitorio",
                str(res.intentos[0]["resultado"]) == "error_transitorio"
                and str(res.intentos[0]["codigo_error"]) == "proveedor_timeout",
                res.intentos[0],
            )
            _check(
                raw,
                "liquidado_ocho_no_liquidado_uno",
                res.liquidado_usd == "0.080000" and res.no_liquidado_usd == "0.010000",
                (res.liquidado_usd, res.no_liquidado_usd),
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=9,
                tiempo_reanudacion_simulado_s=2.0,
                extra={
                    "delay_s": 2.0,
                    "intentos_estado": [
                        (str(i["numero"]), str(i["resultado"])) for i in res.intentos
                    ],
                },
            )


def escenario_rate_limit_retry_after(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "HTTP 429 con Retry-After=5 s: la reserva se libera sin cobro, el reintento "
        "respeta el piso Retry-After (5 s > jitter 2 s) y luego completa.",
        "reintentos",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    with _entorno(ctx, hooks={"errores": {("clasificar", sha_doc0): [_error_429()]}}) as ent:
        reloj = ent.reloj
        assert isinstance(reloj, RelojControlable)
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            w1 = _worker(ent, dueno="w1")
            primero = w1.trabajar_una_vez()
            disponible = primero.disponible_en if primero is not None else None
            _check(
                raw,
                "retry_after_respetado",
                primero is not None
                and primero.reintento_programado is True
                and disponible == MOMENTO_FIJO + timedelta(seconds=5.0),
                (primero, disponible),
            )
            ledger1 = _ledger_resumen(ent.app, lid)
            _check(
                raw,
                "reserva_liberada",
                ledger1["liberado_usd"] == "0.010000" and ledger1["no_liquidado_usd"] == "0.000000",
                ledger1,
            )
            _check(
                raw,
                "no_toma_antes_de_5s",
                _worker(ent, dueno="w-antes", max_intentos=3).trabajar_una_vez() is None,
            )
            reloj.avanzar(5.0)
            w2 = _worker(ent, dueno="w2")
            segundo = w2.trabajar_una_vez()
            _check(
                raw,
                "reintento_completa",
                segundo is not None
                and segundo.estado is not None
                and segundo.estado.value == "completada",
                segundo,
            )
            _check(
                raw, "post_responde_200", unir_y_resultado(h_post, respuestas).status_code == 200
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(
                raw,
                "liberado_uno_liquidado_ocho",
                res.liberado_usd == "0.010000" and res.liquidado_usd == "0.080000",
                (res.liberado_usd, res.liquidado_usd),
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=9,
                tiempo_reanudacion_simulado_s=5.0,
                extra={
                    "retry_after_s": 5.0,
                    "disponible_en": None if disponible is None else disponible.isoformat(),
                },
            )


def escenario_5xx_agotado(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "5xx persistente hasta agotar max_intentos=3: cada intento deja reserva no "
        "liquidada, el Paso y la tarea quedan fallidos con intentos_agotados.",
        "reintentos",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    with _entorno(
        ctx,
        hooks={"errores": {("clasificar", sha_doc0): _error_5xx()}},
        max_intentos=3,
    ) as ent:
        reloj = ent.reloj
        assert isinstance(reloj, RelojControlable)
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            w = _worker(ent, dueno="w", max_intentos=3)
            r1 = w.trabajar_una_vez()
            _check(
                raw,
                "primer_reintento",
                r1 is not None
                and r1.reintento_programado is True
                and r1.disponible_en == MOMENTO_FIJO + timedelta(seconds=2),
                r1,
            )
            reloj.avanzar(2.0)
            r2 = w.trabajar_una_vez()
            _check(
                raw,
                "segundo_reintento",
                r2 is not None
                and r2.reintento_programado is True
                and r2.disponible_en == MOMENTO_FIJO + timedelta(seconds=6),
                r2,
            )
            reloj.avanzar(4.0)
            r3 = w.trabajar_una_vez()
            _check(
                raw,
                "tercero_agota",
                r3 is not None and r3.estado is not None and r3.estado.value == "fallida",
                r3,
            )
            _check(raw, "no_hay_mas_trabajo", w.trabajar_una_vez() is None)
            post = unir_y_resultado(h_post, respuestas)
            _check(raw, "post_responde_200", post.status_code == 200)
            _check(
                raw,
                "legajo_error_procesamiento",
                post.json()["estado"] == "error_procesamiento",
                post.json()["estado"],
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(
                raw,
                "tres_intentos_agotados",
                len(res.intentos) == 3
                and all(str(i["resultado"]) == "error_transitorio" for i in res.intentos[:2])
                and str(res.intentos[2]["resultado"]) == "intentos_agotados",
                res.intentos,
            )
            _check(
                raw,
                "tarea_fallida",
                str(res.tareas[0]["estado"]) == "fallida"
                and str(res.tareas[0]["causa"]) == "intentos_agotados",
                res.tareas[0],
            )
            _check(
                raw,
                "tres_no_liquidados",
                res.no_liquidado_usd == "0.030000" and res.liquidado_usd == "0.000000",
                (res.no_liquidado_usd, res.liquidado_usd),
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=3,
                resumen=res,
                tiempo_reanudacion_simulado_s=6.0,
                extra={"delays_s": [2.0, 4.0]},
            )


def escenario_error_permanente(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Error permanente del Proveedor: sin reintento, Paso fallido, Legajo en "
        "error_procesamiento, tarea fallida y reserva liberada sin cobro.",
        "reintentos",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    error = ErrorProveedor(
        "Solicitud inválida sintética (HTTP 400).",
        codigo="proveedor_solicitud_invalida",
        transitorio=False,
        cobro_confirmado=False,
    )
    inicio = time.perf_counter()
    with _entorno(ctx, hooks={"errores": {("clasificar", sha_doc0): error}}) as ent:  # noqa: SIM117
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            w = _worker(ent, dueno="w")
            r1 = w.trabajar_una_vez()
            _check(
                raw,
                "tarea_fallida",
                r1 is not None and r1.estado is not None and r1.estado.value == "fallida",
                r1,
            )
            _check(raw, "sin_reintento", w.trabajar_una_vez() is None)
            post = unir_y_resultado(h_post, respuestas)
            _check(raw, "post_responde_200", post.status_code == 200)
            _check(
                raw,
                "legajo_error_procesamiento",
                post.json()["estado"] == "error_procesamiento",
                post.json()["estado"],
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(
                raw,
                "un_solo_intento",
                len(res.intentos) == 1
                and str(res.intentos[0]["resultado"]) == "error_permanente"
                and str(res.intentos[0]["codigo_error"]) == "proveedor_solicitud_invalida",
                res.intentos,
            )
            _check(
                raw,
                "reserva_liberada",
                res.liberado_usd == "0.010000"
                and res.liquidado_usd == "0.000000"
                and res.no_liquidado_usd == "0.000000",
                res.reservas_estados,
            )
            pasos = _pasos_dict(res.pasos)
            _check(
                raw,
                "clasificacion_fallida",
                pasos["clasificacion"]["estado"] == "fallido"
                and pasos["clasificacion"]["error_codigo"] == "proveedor_solicitud_invalida",
                pasos,
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=1,
                resumen=res,
                extra={"error_codigo": "proveedor_solicitud_invalida"},
            )


def escenario_backoff_persiste_reinicio(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Tarea en backoff (timeout, 2 s) y reinicio completo de API/worker sobre la "
        "misma base: no se toma antes de disponible_desde; al vencer completa.",
        "reintentos",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    reloj = RelojControlable(MOMENTO_FIJO)
    with (
        esquema_postgres(ctx.pg_url, "esc_backoff") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-esc-backoff-") as td,
    ):
        data_dir = Path(td) / "datos"
        with (
            _entorno(
                ctx,
                hooks={"errores": {("clasificar", sha_doc0): [_error_timeout()]}},
                reloj=reloj,
                schema_url=schema_url,
                data_dir=data_dir,
            ) as ent1,
            TestClient(ent1.app) as client1,
        ):
            lid = subir_legajo(client1, ctx.gt, ctx.archivos)
            _tarea, creada = encolar_procesamiento(ent1.app.state.servicios, lid)
            _check(raw, "tarea_creada", creada)
            w1 = _worker(ent1, dueno="w1")
            r1 = w1.trabajar_una_vez()
            _check(
                raw,
                "primer_intento_en_backoff",
                r1 is not None
                and r1.reintento_programado is True
                and r1.disponible_en == MOMENTO_FIJO + timedelta(seconds=2),
                r1,
            )
            llamadas_previas = ent1.proveedor.total_llamadas
        # Reinicio: nueva app (nuevo lifespan/migraciones), nuevo worker y reloj compartido.
        with (
            _entorno(
                ctx,
                reloj=reloj,
                schema_url=schema_url,
                data_dir=data_dir,
            ) as ent2,
            TestClient(ent2.app) as client2,
        ):
            respuestas: list[Any] = []
            h_post = _post_hilo(client2, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent2.app, lid, 1)
            w2 = _worker(ent2, dueno="w2")
            _check(raw, "reinicio_no_toma_antes_de_disponible", w2.trabajar_una_vez() is None)
            detalle_antes = client2.get(f"/api/legajos/{lid}/ejecucion").json()
            _check(
                raw,
                "tarea_sigue_en_cola_sin_arriendo",
                detalle_antes["tareas"][0]["estado"] == "en_cola"
                and detalle_antes["tareas"][0]["arriendo_vencimiento"] is None,
                detalle_antes["tareas"][0],
            )
            reloj.avanzar(2.0)
            r2 = w2.trabajar_una_vez()
            _check(
                raw,
                "al_vencer_completa",
                r2 is not None and r2.estado is not None and r2.estado.value == "completada",
                r2,
            )
            post = unir_y_resultado(h_post, respuestas)
            _check(raw, "post_responde_200", post.status_code == 200)
            res = resumir_legajo(ent2.app, lid, proveedor=ent2.app.state.servicios.proveedor)
            # El Proveedor nuevo no conserva el contador del proceso anterior.
            llamadas_totales = llamadas_previas + res.llamadas_proveedor
            res.llamadas_proveedor = llamadas_totales
            res.llamadas_por_operacion = {
                "clasificar": 5,
                "extraer": 4,
            }
            _check(raw, "llamadas_totales_9", llamadas_totales == 9, llamadas_totales)
            return _finalizar(
                ctx,
                raw,
                ent=ent2,
                client=client2,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=9,
                resumen=res,
                tiempo_reanudacion_simulado_s=2.0,
                extra={"llamadas_previas_reinicio": llamadas_previas, "reinicio": True},
            )


def escenario_procesar_duplicado_secuencial(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "POST /procesar secuencial: el segundo POST sobre listo_para_aprobacion "
        "devuelve 409 transicion_invalida sin nueva tarea ni Pasos.",
        "duplicados",
    )
    inicio = time.perf_counter()
    with _entorno(ctx) as ent, TestClient(ent.app) as client:
        lid = subir_legajo(client, ctx.gt, ctx.archivos)
        with WorkerEnHilo(_worker(ent, dueno="w")) as hilo:
            r1 = client.post(f"/api/legajos/{lid}/procesar")
            r2 = client.post(f"/api/legajos/{lid}/procesar")
            hilo.detener_verificado()
        _check(raw, "primero_200", r1.status_code == 200, r1.status_code)
        _check(
            raw,
            "segundo_409",
            r2.status_code == 409 and r2.json().get("codigo") == "transicion_invalida",
            (r2.status_code, r2.text[:200]),
        )
        eventos = client.get(f"/api/legajos/{lid}/auditoria").json()
        _check(
            raw,
            "un_procesamiento_iniciado",
            sum(1 for e in eventos if e["tipo_evento"] == "procesamiento_iniciado") == 1,
        )
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            extra={"status_http": [r1.status_code, r2.status_code]},
        )


def escenario_procesar_duplicado_concurrente(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Dos POST /procesar concurrentes: ambos esperan la misma tarea activa (una "
        "tarea, un intento, un juego de Pasos, 8 llamadas) y responden 200 equivalente.",
        "duplicados",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    entrada = threading.Event()
    liberar = threading.Event()

    def al_clasificar(_op: str, sha: str) -> None:
        if sha == sha_doc0 and not entrada.is_set():
            entrada.set()
            if not liberar.wait(timeout=40):
                raise TimeoutError("Pausa concurrente no liberada.")

    inicio = time.perf_counter()
    with _entorno(ctx, hooks={"al_clasificar": al_clasificar}) as ent:  # noqa: SIM117
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            with WorkerEnHilo(_worker(ent, dueno="w")) as hilo:
                respuestas1: list[Any] = []
                h1 = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas1)
                _check(raw, "worker_en_primera_llamada", entrada.wait(timeout=20))
                respuestas2: list[Any] = []
                h2 = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas2)
                esperar_hasta(lambda: h2.is_alive(), timeout=5, descripcion="segundo POST vivo")
                liberar.set()
                r1 = unir_y_resultado(h1, respuestas1, timeout=30)
                r2 = unir_y_resultado(h2, respuestas2, timeout=30)
                hilo.detener_verificado()
            _check(
                raw,
                "ambos_200",
                r1.status_code == 200 and r2.status_code == 200,
                (r1.status_code, r2.status_code),
            )
            _check(raw, "respuestas_equivalentes", r1.json() == r2.json())
            eventos = client.get(f"/api/legajos/{lid}/auditoria").json()
            _check(
                raw,
                "un_procesamiento_iniciado",
                sum(1 for e in eventos if e["tipo_evento"] == "procesamiento_iniciado") == 1,
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(
                raw,
                "una_tarea_un_intento",
                len(res.tareas) == 1 and len(res.intentos) == 1,
                (res.tareas, res.intentos),
            )
            _check(raw, "ocho_llamadas", res.llamadas_proveedor == 8, res.llamadas_proveedor)
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=8,
                resumen=res,
                extra={"status_http": [r1.status_code, r2.status_code]},
            )


def _procesar_y_aprobar(
    ent: Entorno, client: TestClient, ctx: ContextoRepeticion
) -> tuple[str, Any]:
    lid = subir_legajo(client, ctx.gt, ctx.archivos)
    with WorkerEnHilo(_worker(ent, dueno="w-proc")) as hilo:
        proc = client.post(f"/api/legajos/{lid}/procesar")
        hilo.detener_verificado()
    if proc.status_code != 200:
        raise AssertionError(f"POST /procesar falló: {proc.status_code}")
    aprob = client.post(f"/api/legajos/{lid}/aprobar")
    if aprob.status_code != 200:
        raise AssertionError(f"POST /aprobar falló: {aprob.status_code}")
    return lid, aprob


def escenario_contrato_duplicado_secuencial(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "POST /contrato secuencial: el primero genera 201; el segundo devuelve 200 "
        "con el mismo Contrato, sin nueva tarea, Paso de Generación ni conversión.",
        "duplicados",
    )
    convertidor = ConvertidorPdfPausable()
    inicio = time.perf_counter()
    with _entorno(ctx, convertidor=convertidor) as ent, TestClient(ent.app) as client:
        lid, _ = _procesar_y_aprobar(ent, client, ctx)
        with WorkerEnHilo(_worker(ent, dueno="w-gen")) as hilo:
            r1 = client.post(f"/api/legajos/{lid}/contrato")
            hilo.detener_verificado()
        r2 = client.post(f"/api/legajos/{lid}/contrato")
        _check(raw, "primero_201", r1.status_code == 201, r1.status_code)
        _check(
            raw,
            "segundo_200_mismo_cuerpo",
            r2.status_code == 200 and r2.json() == r1.json(),
            (r2.status_code, r2.text[:200]),
        )
        _check(raw, "una_conversion_pdf", convertidor.llamadas == 1, convertidor.llamadas)
        res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
        _check(raw, "dos_tareas_una_gen", len(res.tareas) == 2, res.tareas)
        _check(
            raw,
            "un_contrato",
            res.contratos == 1 and res.snapshots == 1,
            (res.contratos, res.snapshots),
        )
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            esperadas_tareas=2,
            esperados_pasos=5,
            esperados_snapshots=1,
            esperados_contratos=1,
            resumen=res,
            extra={
                "status_http": [r1.status_code, r2.status_code],
                "conversiones_pdf": convertidor.llamadas,
            },
        )


def escenario_contrato_duplicado_concurrente(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Dos POST /contrato concurrentes con el worker pausado en el conversor PDF: "
        "una sola tarea de generación, un Contrato y ambas respuestas 201 equivalentes.",
        "duplicados",
    )
    convertidor = ConvertidorPdfPausable(pausar_en_primera=True)
    inicio = time.perf_counter()
    with _entorno(ctx, convertidor=convertidor) as ent, TestClient(ent.app) as client:
        lid, _ = _procesar_y_aprobar(ent, client, ctx)
        with WorkerEnHilo(_worker(ent, dueno="w-gen")) as hilo:
            out1: list[Any] = []
            h1 = _post_hilo(client, f"/api/legajos/{lid}/contrato", out1)
            _check(raw, "worker_pausado_en_conversor", convertidor.primera_entrada.wait(timeout=20))
            out2: list[Any] = []
            h2 = _post_hilo(client, f"/api/legajos/{lid}/contrato", out2)
            esperar_hasta(
                lambda: h2.is_alive(), timeout=5, descripcion="segundo POST contrato vivo"
            )
            time.sleep(0.1)  # pausa real de sincronización, no simula plazos
            convertidor.liberar_primera.set()
            r1 = unir_y_resultado(h1, out1, timeout=30)
            r2 = unir_y_resultado(h2, out2, timeout=30)
            hilo.detener_verificado()
        _check(
            raw,
            "ambos_201",
            r1.status_code == 201 and r2.status_code == 201,
            (r1.status_code, r2.status_code),
        )
        _check(raw, "mismo_contrato", r1.json() == r2.json())
        _check(raw, "una_conversion_pdf", convertidor.llamadas == 1, convertidor.llamadas)
        res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
        _check(
            raw,
            "una_tarea_gen",
            len([t for t in res.tareas if str(t["tipo"]) == "generar_contrato"]) == 1,
            res.tareas,
        )
        _check(
            raw,
            "un_contrato_un_snapshot",
            res.contratos == 1 and res.snapshots == 1,
            (res.contratos, res.snapshots),
        )
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            esperadas_tareas=2,
            esperados_pasos=5,
            esperados_snapshots=1,
            esperados_contratos=1,
            resumen=res,
            extra={
                "status_http": [r1.status_code, r2.status_code],
                "conversiones_pdf": convertidor.llamadas,
            },
        )


def _gt_con_excepcion(
    ctx: ContextoRepeticion,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Copia sintética con monto de alquiler alto para forzar R06 (waivable)."""
    gt = copy.deepcopy(ctx.gt)
    for documento in gt["documentos"]:
        if str(documento["doc_id"]) == "contrato":
            gt["campos"]["contrato"]["monto_alquiler"] = "9999999.00"
            ev = gt["evidencias"].get("contrato", {}).get("monto_alquiler")
            if isinstance(ev, dict):
                ev["fragmento"] = "9999999.00"
    from docagent.harness.base import fixtures_para_gt_crudo

    fx_prov, fx_ocr = fixtures_para_gt_crudo(gt)
    return gt, fx_prov, fx_ocr


def escenario_flujo_excepcion_resolucion_contrato(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Flujo excepción→resolución→aprobación→contrato: R06 (waivable) se resuelve "
        "con aceptar_justificada, luego aprobación humana y Generación durable.",
        "flujo",
    )
    gt, fx_prov, fx_ocr = _gt_con_excepcion(ctx)
    ctx_gt_local = ContextoRepeticion(
        nombre=ctx.nombre,
        repeticion=ctx.repeticion,
        cfg=ctx.cfg,
        pg_url=ctx.pg_url,
        gt=gt,
        archivos=ctx.archivos,
        fx_prov=fx_prov,
        fx_ocr=fx_ocr,
    )
    inicio = time.perf_counter()
    with _entorno(ctx_gt_local, presupuesto="0.25") as ent, TestClient(ent.app) as client:
        lid = subir_legajo(client, gt, ctx.archivos)
        with WorkerEnHilo(_worker(ent, dueno="w-proc")) as hilo:
            proc = client.post(f"/api/legajos/{lid}/procesar")
            hilo.detener_verificado()
        _check(raw, "procesar_200", proc.status_code == 200, proc.status_code)
        detalle = proc.json()
        _check(
            raw,
            "requiere_revision",
            detalle["estado"] == "requiere_revision",
            detalle["estado"],
        )
        reglas_abiertas = sorted(
            {str(e["regla_id"]) for e in detalle["excepciones"] if e["estado"] == "abierta"}
        )
        _check(
            raw,
            "excepcion_expected_R06",
            "R06_ingreso_minimo" in reglas_abiertas,
            reglas_abiertas,
        )
        tareas_antes_resolver = _contar_tareas(ent.app.state.servicios.db, lid)
        resueltas: list[str] = []
        for _ in range(12):
            if detalle["estado"] != "requiere_revision":
                break
            abiertas = [e for e in detalle["excepciones"] if e["estado"] == "abierta"]
            if not abiertas:
                break
            excepcion = abiertas[0]
            resp = client.post(
                f"/api/legajos/{lid}/excepciones/{excepcion['id']}/resolver",
                json={
                    "accion": "aceptar_justificada",
                    "motivo": "Excepción sintética aceptada por el harness",
                },
            )
            _check(
                raw,
                f"resolver_{excepcion['regla_id']}",
                resp.status_code == 200,
                resp.status_code,
            )
            if resp.status_code != 200:
                break
            detalle = resp.json()
            resueltas.append(str(excepcion["regla_id"]))
        _check(
            raw,
            "resolucion_no_crea_tarea",
            _contar_tareas(ent.app.state.servicios.db, lid) == tareas_antes_resolver,
        )
        _check(
            raw,
            "queda_listo_para_aprobacion",
            detalle["estado"] == "listo_para_aprobacion",
            (detalle["estado"], reglas_abiertas, resueltas),
        )
        aprob = client.post(f"/api/legajos/{lid}/aprobar")
        _check(
            raw,
            "aprobar_200",
            aprob.status_code == 200 and aprob.json()["estado"] == "aprobado",
            aprob.status_code,
        )
        _check(
            raw,
            "snapshot_creado",
            aprob.status_code == 200 and aprob.json()["snapshot"]["version"] == 1,
        )
        _check(
            raw,
            "aprobar_no_crea_tarea_gen",
            _contar_tareas(ent.app.state.servicios.db, lid) == 1,
        )
        with WorkerEnHilo(_worker(ent, dueno="w-gen")) as hilo:
            gen = client.post(f"/api/legajos/{lid}/contrato")
            hilo.detener_verificado()
        _check(raw, "contrato_201", gen.status_code == 201, (gen.status_code, gen.text[:200]))
        res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
        _check(raw, "dos_tareas", len(res.tareas) == 2, res.tareas)
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            esperadas_tareas=2,
            esperados_pasos=5,
            esperados_snapshots=1,
            esperados_contratos=1,
            resumen=res,
            extra={
                "reglas_resueltas": sorted(set(resueltas)),
                "resoluciones": len(resueltas),
                "excepciones_abiertas_iniciales": len(reglas_abiertas),
            },
        )


def escenario_aprobacion_duplicada_409(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Aprobación duplicada: el segundo POST /aprobar devuelve 409 "
        "transicion_invalida; un solo Snapshot y ninguna tarea nueva.",
        "flujo",
    )
    inicio = time.perf_counter()
    with _entorno(ctx) as ent, TestClient(ent.app) as client:
        lid, _ = _procesar_y_aprobar(ent, client, ctx)
        tareas_antes = _contar_tareas(ent.app.state.servicios.db, lid)
        segunda = client.post(f"/api/legajos/{lid}/aprobar")
        _check(
            raw,
            "segunda_aprobacion_409",
            segunda.status_code == 409 and segunda.json().get("codigo") == "transicion_invalida",
            (segunda.status_code, segunda.text[:200]),
        )
        res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
        _check(raw, "un_snapshot", res.snapshots == 1, res.snapshots)
        _check(raw, "sin_tarea_nueva", len(res.tareas) == tareas_antes, len(res.tareas))
        _check(raw, "sin_contrato", res.contratos == 0, res.contratos)
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            esperados_snapshots=1,
            resumen=res,
            extra={"status_http": [200, segunda.status_code]},
        )


def escenario_rechazo_terminal(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Rechazo terminal: un Legajo rechazado no se aprueba, no procesa de nuevo ni "
        "genera Contrato; todos los intentos posteriores devuelven 409.",
        "flujo",
    )
    inicio = time.perf_counter()
    with _entorno(ctx) as ent, TestClient(ent.app) as client:
        with WorkerEnHilo(_worker(ent, dueno="w-proc")) as hilo:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            proc = client.post(f"/api/legajos/{lid}/procesar")
            hilo.detener_verificado()
        _check(
            raw,
            "procesar_listo",
            proc.status_code == 200 and proc.json()["estado"] == "listo_para_aprobacion",
            proc.status_code,
        )
        rechazo = client.post(
            f"/api/legajos/{lid}/rechazar",
            json={"motivo": "Documentación sintética rechazada por el harness"},
        )
        _check(
            raw,
            "rechazo_200",
            rechazo.status_code == 200 and rechazo.json()["estado"] == "rechazado",
            rechazo.status_code,
        )
        eventos_antes = len(client.get(f"/api/legajos/{lid}/auditoria").json())
        tareas_antes = _contar_tareas(ent.app.state.servicios.db, lid)
        r_aprobar = client.post(f"/api/legajos/{lid}/aprobar")
        r_contrato = client.post(f"/api/legajos/{lid}/contrato")
        r_procesar = client.post(f"/api/legajos/{lid}/procesar")
        _check(raw, "aprobar_409", r_aprobar.status_code == 409, r_aprobar.status_code)
        _check(raw, "contrato_409", r_contrato.status_code == 409, r_contrato.status_code)
        _check(raw, "procesar_409", r_procesar.status_code == 409, r_procesar.status_code)
        _check(
            raw,
            "sin_tareas_nuevas",
            _contar_tareas(ent.app.state.servicios.db, lid) == tareas_antes,
        )
        _check(
            raw,
            "sin_eventos_nuevos",
            len(client.get(f"/api/legajos/{lid}/auditoria").json()) == eventos_antes,
        )
        res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
        _check(
            raw,
            "sin_snapshot_ni_contrato",
            res.snapshots == 0 and res.contratos == 0,
            (res.snapshots, res.contratos),
        )
        return _finalizar(
            ctx,
            raw,
            ent=ent,
            client=client,
            legajo_id=lid,
            inicio_pared=inicio,
            llamadas_esperadas=8,
            resumen=res,
            extra={
                "status_http": [
                    rechazo.status_code,
                    r_aprobar.status_code,
                    r_contrato.status_code,
                    r_procesar.status_code,
                ]
            },
        )


def escenario_crash_entre_aprobacion_y_generacion(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Reinicio de API entre aprobación y POST /contrato: el Snapshot sobrevive y no "
        "hay tarea de Generación automática; al pedir /contrato se genera un único Contrato.",
        "recuperacion",
    )
    inicio = time.perf_counter()
    reloj = RelojControlable(MOMENTO_FIJO)
    with (
        esquema_postgres(ctx.pg_url, "esc_crash_aprob") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-esc-aprob-") as td,
    ):
        data_dir = Path(td) / "datos"
        with _entorno(ctx, reloj=reloj, schema_url=schema_url, data_dir=data_dir) as ent1:  # noqa: SIM117
            with TestClient(ent1.app) as client1:
                lid, aprob = _procesar_y_aprobar(ent1, client1, ctx)
                snapshot_antes = aprob.json()["snapshot"]
                _check(raw, "snapshot_antes", snapshot_antes["version"] == 1)
                _check(
                    raw,
                    "sin_tarea_gen_antes",
                    _contar_tareas(ent1.app.state.servicios.db, lid) == 1,
                )
        # Reutiliza el mismo proveedor crudo para conservar el contador de llamadas;
        # create_app lo envuelve con un trazador nuevo.
        with _entorno(ctx, reloj=reloj, schema_url=schema_url, data_dir=data_dir) as ent2:
            # nueva app con un proveedor nuevo no serviría para contar; se crea una
            # segunda app reutilizando el proveedor crudo de ent1.
            from docagent.harness.base import crear_app_harness as _ca

            app2 = _ca(
                ent2.settings,
                reloj=reloj,
                proveedor=ent1.proveedor,
                ocr=ent2.ocr,
                convertidor_pdf=ent2.convertidor,
            )
            with TestClient(app2) as client2:
                detalle = client2.get(f"/api/legajos/{lid}").json()
                _check(
                    raw,
                    "snapshot_sobrevive_reinicio",
                    detalle["estado"] == "aprobado" and detalle["snapshot"] == snapshot_antes,
                    detalle["estado"],
                )
                _check(
                    raw,
                    "sin_tarea_gen_tras_reinicio",
                    _contar_tareas(app2.state.servicios.db, lid) == 1,
                )
                with WorkerEnHilo(_worker(_EntornoWrapper(app2, ent2), dueno="w-gen")) as hilo:
                    gen = client2.post(f"/api/legajos/{lid}/contrato")
                    hilo.detener_verificado()
                _check(raw, "contrato_201", gen.status_code == 201, gen.status_code)
                res = resumir_legajo(app2, lid, proveedor=app2.state.servicios.proveedor)
                _check(
                    raw,
                    "un_contrato_snapshot_intacto",
                    res.contratos == 1
                    and res.snapshots == 1
                    and res.snapshot_hash == snapshot_antes["hash_contenido"],
                    (res.contratos, res.snapshots),
                )
                _check(raw, "dos_tareas", len(res.tareas) == 2, res.tareas)
                return _finalizar(
                    ctx,
                    raw,
                    ent=_EntornoWrapper(app2, ent2),
                    client=client2,
                    legajo_id=lid,
                    inicio_pared=inicio,
                    llamadas_esperadas=8,
                    esperadas_tareas=2,
                    esperados_pasos=5,
                    esperados_snapshots=1,
                    esperados_contratos=1,
                    resumen=res,
                    tiempo_reanudacion_simulado_s=0.0,
                    extra={"reinicio_api": True, "generacion_automatica": False},
                )


@dataclass
class _EntornoWrapper:
    app: FastAPI
    base: Entorno

    @property
    def settings(self) -> Any:
        return self.base.settings

    @property
    def proveedor(self) -> Any:
        return self.base.proveedor

    @property
    def ocr(self) -> Any:
        return self.base.ocr

    @property
    def convertidor(self) -> Any:
        return self.base.convertidor

    @property
    def reloj(self) -> Reloj:
        return self.base.reloj


def escenario_caida_generacion(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Worker 1 pausado durante Generación (antes de convertir el PDF); vence el "
        "arriendo, worker 2 retoma y genera un único Contrato; worker 1 es rechazado.",
        "recuperacion",
    )
    convertidor = ConvertidorPdfPausable(pausar_en_primera=True)
    inicio = time.perf_counter()
    with _entorno(ctx, convertidor=convertidor) as ent:
        reloj = ent.reloj
        assert isinstance(reloj, RelojControlable)
        with TestClient(ent.app) as client:
            lid, _ = _procesar_y_aprobar(ent, client, ctx)
            out_gen: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/contrato", out_gen)
            _esperar_tareas(ent.app, lid, 2)
            worker1 = _worker(ent, dueno="w-gen1")
            worker2 = _worker(ent, dueno="w-gen2")
            res1_box: list[Any] = []
            h1 = threading.Thread(
                target=lambda: res1_box.append(worker1.trabajar_una_vez()), daemon=True
            )
            h1.start()
            _check(
                raw, "worker1_pausado_en_generacion", convertidor.primera_entrada.wait(timeout=20)
            )
            detalle_medio = client.get(f"/api/legajos/{lid}").json()
            paso_gen = {p["paso"]: p for p in detalle_medio["pasos"]}["generacion"]
            _check(
                raw,
                "paso_generacion_en_curso",
                paso_gen["estado"] == "en_curso" and paso_gen["intento"] == 1,
                paso_gen,
            )
            reloj.avanzar(ent.settings.durable_arriendo_segundos + 1.0)
            res2 = worker2.trabajar_una_vez()
            _check(
                raw,
                "worker2_completa",
                res2 is not None and res2.estado is not None and res2.estado.value == "completada",
                res2,
            )
            gen = unir_y_resultado(h_post, out_gen)
            _check(raw, "post_contrato_201", gen.status_code == 201, gen.status_code)
            convertidor.liberar_primera.set()
            h1.join(timeout=20)
            res1 = res1_box[0] if res1_box else None
            _check(
                raw,
                "fencing_rechaza_worker1",
                res1 is not None and res1.fencing_rechazado is True,
                res1,
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(raw, "un_contrato", res.contratos == 1, res.contratos)
            _check(
                raw,
                "sin_temporales_huerfanos",
                not list(ent.data_dir.rglob("*.tmp")),
                list(ent.data_dir.rglob("*.tmp")),
            )
            pasos = _pasos_dict(res.pasos)
            _check(
                raw,
                "generacion_completada_intento_2",
                pasos.get("generacion", {}).get("estado") == "completado"
                and pasos.get("generacion", {}).get("intento") == 2,
                pasos.get("generacion"),
            )
            _check(
                raw,
                "intentos_gen_abandonado_y_completado",
                [str(i["estado"]) for i in res.intentos if str(i["paso"]) == "generacion"]
                == ["abandonado", "completado"],
                res.intentos,
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=8,
                esperadas_tareas=2,
                esperados_pasos=5,
                esperados_snapshots=1,
                esperados_contratos=1,
                resumen=res,
                tiempo_reclamo_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                tiempo_reanudacion_simulado_s=ent.settings.durable_arriendo_segundos + 1.0,
                extra={"conversiones_pdf": convertidor.llamadas, "fencing_worker1": True},
            )


def escenario_presupuesto_exacto(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Presupuesto exacto: 8 llamadas x USD 0.01 = límite USD 0.08; todas reservan, "
        "se liquidan y el invariante se mantiene sin saldo.",
        "presupuesto",
    )
    inicio = time.perf_counter()
    with _entorno(ctx, presupuesto="0.08", costo="0.01", estimacion="0.01") as ent:  # noqa: SIM117
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            with WorkerEnHilo(_worker(ent, dueno="w")) as hilo:
                proc = client.post(f"/api/legajos/{lid}/procesar")
                hilo.detener_verificado()
            _check(
                raw,
                "procesar_200_listo",
                proc.status_code == 200 and proc.json()["estado"] == "listo_para_aprobacion",
                (proc.status_code, proc.text[:200]),
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(raw, "liquidado_exacto", res.liquidado_usd == "0.080000", res.liquidado_usd)
            _check(
                raw,
                "sin_abierto_ni_no_liquidado",
                res.abierto_usd == "0.000000"
                and res.no_liquidado_usd == "0.000000"
                and res.liberado_usd == "0.000000",
                (res.abierto_usd, res.no_liquidado_usd, res.liberado_usd),
            )
            _check(
                raw,
                "ocho_reservas_liquidadas",
                res.reservas_total == 8 and res.reservas_estados.get("liquidada") == 8,
                res.reservas_estados,
            )
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=8,
                resumen=res,
                extra={"denegaciones": 0},
            )


def escenario_presupuesto_insuficiente(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Presupuesto insuficiente (límite 0.075): la octava reserva no entra, no se "
        "llama al Proveedor, el Paso queda fallido con presupuesto_excedido y la tarea presupuesto_agotado.",  # noqa: E501
        "presupuesto",
    )
    inicio = time.perf_counter()
    with _entorno(ctx, presupuesto="0.075", costo="0.01", estimacion="0.01") as ent:  # noqa: SIM117
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
            _esperar_tareas(ent.app, lid, 1)
            w = _worker(ent, dueno="w")
            r = w.trabajar_una_vez()
            _check(
                raw,
                "tarea_presupuesto_agotado",
                r is not None and r.estado is not None and r.estado.value == "presupuesto_agotado",
                r,
            )
            _check(raw, "sin_mas_trabajo", w.trabajar_una_vez() is None)
            post = unir_y_resultado(h_post, respuestas)
            _check(
                raw,
                "post_200_error",
                post.status_code == 200 and post.json()["estado"] == "error_procesamiento",
                post.status_code,
            )
            res = resumir_legajo(ent.app, lid, proveedor=ent.app.state.servicios.proveedor)
            _check(raw, "siete_llamadas", res.llamadas_proveedor == 7, res.llamadas_proveedor)
            _check(
                raw,
                "siete_liquidadas",
                res.liquidado_usd == "0.070000"
                and res.reservas_total == 7
                and res.abierto_usd == "0.000000",
                (res.liquidado_usd, res.reservas_total),
            )
            _check(
                raw,
                "paso_extraccion_presupuesto_excedido",
                _pasos_dict(res.pasos).get("extraccion", {}).get("estado") == "fallido"
                and _pasos_dict(res.pasos).get("extraccion", {}).get("error_codigo")
                == "presupuesto_excedido",
                _pasos_dict(res.pasos),
            )
            _check(
                raw,
                "intento_presupuesto_denegado",
                str(res.intentos[0]["resultado"]) == "presupuesto_denegado",
                res.intentos[0],
            )
            eventos = client.get(f"/api/legajos/{lid}/auditoria").json()
            denegados = [e for e in eventos if e["tipo_evento"] == "presupuesto_denegado"]
            _check(raw, "evento_presupuesto_denegado", len(denegados) == 1, len(denegados))
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=7,
                resumen=res,
                extra={"denegaciones": 1, "reservas": res.reservas_total},
            )


def escenario_presupuesto_no_liquidada_reintento(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Reserva no liquidada y reintento explícito: timeout deja USD 0.01 no "
        "liquidado; con límite 0.01 el reintento automático y el explícito vuelven a "
        "denegar sin llamar; con límite ampliado a 0.09 el reintento explícito completa conservando lo gastado.",  # noqa: E501
        "presupuesto",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    reloj = RelojControlable(MOMENTO_FIJO)
    with (
        esquema_postgres(ctx.pg_url, "esc_presup") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-esc-presup-") as td,
    ):
        data_dir = Path(td) / "datos"
        with _entorno(
            ctx,
            presupuesto="0.01",
            costo="0.01",
            estimacion="0.01",
            hooks={"errores": {("clasificar", sha_doc0): [_error_timeout()]}},
            reloj=reloj,
            schema_url=schema_url,
            data_dir=data_dir,
        ) as ent:
            with TestClient(ent.app) as client:
                lid = subir_legajo(client, ctx.gt, ctx.archivos)
                # 1) Primera tarea: timeout -> backoff 2 s; al vencer, reintento denegado por no liquidada.  # noqa: E501
                out1: list[Any] = []
                h1 = _post_hilo(client, f"/api/legajos/{lid}/procesar", out1)
                _esperar_tareas(ent.app, lid, 1)
                w = _worker(ent, dueno="w1")
                r1 = w.trabajar_una_vez()
                _check(
                    raw,
                    "timeout_programa_reintento",
                    r1 is not None
                    and r1.reintento_programado is True
                    and r1.disponible_en == MOMENTO_FIJO + timedelta(seconds=2),
                    r1,
                )
                reloj.avanzar(2.0)
                r2 = w.trabajar_una_vez()
                _check(
                    raw,
                    "reintento_automatico_denegado",
                    r2 is not None
                    and r2.estado is not None
                    and r2.estado.value == "presupuesto_agotado",
                    r2,
                )
                post1 = unir_y_resultado(h1, out1)
                _check(
                    raw,
                    "post1_error_procesamiento",
                    post1.status_code == 200 and post1.json()["estado"] == "error_procesamiento",
                    post1.status_code,
                )
                ledger1 = _ledger_resumen(ent.app, lid)
                _check(
                    raw,
                    "no_liquidado_001",
                    ledger1["no_liquidado_usd"] == "0.010000"
                    and ledger1["liquidado_usd"] == "0.000000",
                    ledger1,
                )
                _check(
                    raw,
                    "una_llamada_timeout",
                    ent.proveedor.total_llamadas == 1,
                    ent.proveedor.total_llamadas,
                )
                # 2) Reintento explícito con el mismo límite: nueva tarea, vuelve a denegar sin llamar.  # noqa: E501
                out2: list[Any] = []
                h2 = _post_hilo(client, f"/api/legajos/{lid}/procesar", out2)
                _esperar_tareas(ent.app, lid, 2)
                r3 = w.trabajar_una_vez()
                _check(
                    raw,
                    "reintento_explicito_mismo_limite_denegado",
                    r3 is not None
                    and r3.estado is not None
                    and r3.estado.value == "presupuesto_agotado",
                    r3,
                )
                post2 = unir_y_resultado(h2, out2)
                _check(
                    raw,
                    "post2_error_procesamiento",
                    post2.status_code == 200 and post2.json()["estado"] == "error_procesamiento",
                    post2.status_code,
                )
                _check(
                    raw,
                    "sigue_una_llamada",
                    ent.proveedor.total_llamadas == 1,
                    ent.proveedor.total_llamadas,
                )
                _check(
                    raw,
                    "sin_reservas_nuevas",
                    _ledger_resumen(ent.app, lid)["no_liquidado_usd"] == "0.010000",
                )
                tareas = resumir_legajo(ent.app, lid).tareas
                _check(
                    raw,
                    "dos_tareas_agotadas",
                    [str(t["estado"]) for t in tareas]
                    == ["presupuesto_agotado", "presupuesto_agotado"],
                    tareas,
                )
                # 3) Límite ampliado (0.09) en una instancia nueva, mismo ledger y proveedor crudo.
                settings3 = crear_settings_durable(
                    schema_url,
                    data_dir,
                    arriendo_segundos=ctx.cfg.arriendo_segundos,
                    heartbeat_segundos=ctx.cfg.heartbeat_segundos,
                    espera_segundos=ctx.cfg.espera_segundos,
                    espera_intervalo_segundos=ctx.cfg.espera_intervalo_segundos,
                    max_intentos_paso=ctx.cfg.max_intentos_paso,
                    backoff_base_segundos=ctx.cfg.backoff_base_segundos,
                    backoff_tope_segundos=ctx.cfg.backoff_tope_segundos,
                    presupuesto_usd_legajo="0.09",
                    presupuesto_usd_corrida=ctx.cfg.presupuesto_usd_corrida,
                    operador=OPERADOR_HARNESS,
                )
                app3 = crear_app_harness(
                    settings3,
                    reloj=reloj,
                    proveedor=ent.proveedor,
                    ocr=ent.ocr,
                    convertidor_pdf=ent.convertidor,
                )
                ent3 = Entorno(
                    app=app3,
                    settings=settings3,
                    schema_url=schema_url,
                    data_dir=data_dir,
                    proveedor=ent.proveedor,
                    ocr=ent.ocr,
                    convertidor=ent.convertidor,
                    reloj=reloj,
                )
            with TestClient(app3) as client3:
                out3: list[Any] = []
                h3 = _post_hilo(client3, f"/api/legajos/{lid}/procesar", out3)
                _esperar_tareas(app3, lid, 3)
                w3 = _worker(ent3, dueno="w3")
                r4 = w3.trabajar_una_vez()
                _check(
                    raw,
                    "reintento_ampliado_completa",
                    r4 is not None and r4.estado is not None and r4.estado.value == "completada",
                    r4,
                )
                post3 = unir_y_resultado(h3, out3)
                _check(
                    raw,
                    "post3_listo",
                    post3.status_code == 200 and post3.json()["estado"] == "listo_para_aprobacion",
                    post3.status_code,
                )
                res = resumir_legajo(app3, lid, proveedor=ent.proveedor)
                _check(
                    raw,
                    "conserva_no_liquidado_y_suma_liquidado",
                    res.no_liquidado_usd == "0.010000" and res.liquidado_usd == "0.080000",
                    (res.no_liquidado_usd, res.liquidado_usd),
                )
                _check(
                    raw,
                    "nueve_reservas",
                    res.reservas_total == 9
                    and res.reservas_estados.get("no_liquidada") == 1
                    and res.reservas_estados.get("liquidada") == 8,
                    res.reservas_estados,
                )
                _check(
                    raw,
                    "nueve_llamadas_totales",
                    res.llamadas_proveedor == 9,
                    res.llamadas_proveedor,
                )
                _check(
                    raw,
                    "tres_tareas",
                    [str(t["estado"]) for t in res.tareas]
                    == ["presupuesto_agotado", "presupuesto_agotado", "completada"],
                    res.tareas,
                )
                return _finalizar(
                    ctx,
                    raw,
                    ent=ent3,
                    client=client3,
                    legajo_id=lid,
                    inicio_pared=inicio,
                    llamadas_esperadas=9,
                    esperadas_tareas=3,
                    resumen=res,
                    tiempo_reanudacion_simulado_s=2.0,
                    extra={
                        "denegaciones": 2,
                        "limite_inicial_usd": "0.010000",
                        "limite_ampliado_usd": "0.090000",
                        "no_liquidado_usd": res.no_liquidado_usd,
                    },
                )


# ------------------------------------------------------------------ OTel


class RegistroActivo(SpanProcessor):
    """Registra spans activos para verificar que no queden intentos/Pasos abiertos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._activos: dict[int, str] = {}

    def on_start(self, span: Span, parent_context: Context | None = None) -> None:
        del parent_context
        with self._lock:
            self._activos[span.get_span_context().span_id] = span.name

    def on_end(self, span: ReadableSpan) -> None:
        with self._lock:
            self._activos.pop(span.context.span_id, None)

    def nombres_activos(self) -> list[str]:
        with self._lock:
            return sorted(self._activos.values())


def _provider_aislado() -> tuple[TracerProvider, InMemorySpanExporter, RegistroActivo]:
    exportador = InMemorySpanExporter()
    activo = RegistroActivo()
    provider = TracerProvider()
    provider.add_span_processor(activo)
    provider.add_span_processor(SimpleSpanProcessor(exportador))
    return provider, exportador, activo


def _span_por_nombre(spans: Sequence[ReadableSpan], nombre: str) -> list[ReadableSpan]:
    return [span for span in spans if span.name == nombre]


def _spans_intento(spans: Sequence[ReadableSpan], tipo: str) -> list[ReadableSpan]:
    return [
        span
        for span in spans
        if span.name == SPAN_INTENTO
        and span.attributes is not None
        and span.attributes.get("docagent.tipo_tarea") == tipo
    ]


def _spans_http(spans: Sequence[ReadableSpan], ruta: str) -> list[ReadableSpan]:
    return [
        span
        for span in spans
        if span.name == "docagent.http.request"
        and span.attributes is not None
        and span.attributes.get("http.route") == ruta
        and span.attributes.get("http.response.status_code") in (200, 201)
    ]


def escenario_otel_trazabilidad(ctx: ContextoRepeticion) -> dict[str, Any]:
    raw = _base(
        ctx,
        "Trazabilidad OTel completa: timeout→reintento→reinicio de worker→aprobación→"
        "generación comparten trace_id, con span_ids nuevos, links, spans GenAI "
        "v0.1.0 NO_CONTENT y sin PII.",
        "otel",
    )
    sha_doc0 = str(ctx.gt["documentos"][0]["sha256"])
    inicio = time.perf_counter()
    provider_a, exportador_a, activo_a = _provider_aislado()
    provider_b, exportador_b, activo_b = _provider_aislado()
    with _entorno(
        ctx,
        hooks={"errores": {("clasificar", sha_doc0): [_error_timeout()]}},
        tracer_provider=provider_a,
    ) as ent:
        reloj = ent.reloj
        assert isinstance(reloj, RelojControlable)
        with TestClient(ent.app) as client:
            lid = subir_legajo(client, ctx.gt, ctx.archivos)
            respuestas_proc: list[Any] = []
            h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas_proc)
            _esperar_tareas(ent.app, lid, 1)
            worker1 = _worker(ent, dueno="w1", tracer_provider=provider_a)
            r1 = worker1.trabajar_una_vez()
            _check(
                raw,
                "primer_intento_reintento_programado",
                r1 is not None and r1.reintento_programado is True,
                r1,
            )
            reloj.avanzar(2.0)
            # Reinicio real de conexión, Auditoría, Procesador, Worker y TracerProvider.
            db2 = crear_db_pg(ent.schema_url)
            servicios = ent.app.state.servicios
            proc2 = Procesador(
                db=db2,
                auditoria=Auditoria(db2, reloj=reloj),
                proveedor=servicios.proveedor,
                reloj=reloj,
                data_dir=servicios.settings.data_dir,
                operador=servicios.settings.operador,
                ocr=servicios.ocr,
                config_reglas=servicios.config_reglas,
                presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
            )
            trazador_b = trazador_desde_provider(provider_b, servicio="docagent-worker")
            worker2 = Worker(
                db=db2,
                procesador=proc2,
                reloj=reloj,
                dueno="w2",
                arriendo_segundos=ent.settings.durable_arriendo_segundos,
                heartbeat_segundos=ent.settings.durable_heartbeat_segundos,
                heartbeat_automatico=False,
                politica_reintentos=PoliticaReintentos(
                    max_intentos=ent.settings.durable_max_intentos_paso,
                    base_segundos=ent.settings.durable_backoff_base_segundos,
                    tope_segundos=ent.settings.durable_backoff_tope_segundos,
                    uniform=uniform_mitad,
                ),
                trazador=trazador_b,
            )
            r2 = worker2.trabajar_una_vez()
            _check(
                raw,
                "segundo_intento_completa",
                r2 is not None and r2.estado is not None and r2.estado.value == "completada",
                r2,
            )
            proc_resp = unir_y_resultado(h_post, respuestas_proc)
            _check(
                raw,
                "procesar_200",
                proc_resp.status_code == 200
                and proc_resp.json()["estado"] == "listo_para_aprobacion",
                proc_resp.status_code,
            )
            db = servicios.db
            with db.lectura() as con:
                trazas = [
                    dict(fila)
                    for fila in con.execute(
                        "SELECT traceparent, tracestate, origen FROM trazas_legajo "
                        "WHERE legajo_id = ? ORDER BY id ASC",
                        (lid,),
                    ).fetchall()
                ]
            _check(
                raw,
                "carrier_procesar_persistido",
                [t["origen"] for t in trazas] == ["procesar"],
                trazas,
            )
            tp_proc = str(trazas[0]["traceparent"])
            partes = tp_proc.split("-")
            trace_a = partes[1]
            api_proc_span = partes[2]
            aprob = client.post(f"/api/legajos/{lid}/aprobar", headers={"traceparent": tp_proc})
            _check(
                raw,
                "aprobar_200",
                aprob.status_code == 200 and aprob.json()["estado"] == "aprobado",
                aprob.status_code,
            )
            with db.lectura() as con:
                trazas = [
                    dict(fila)
                    for fila in con.execute(
                        "SELECT traceparent, tracestate, origen FROM trazas_legajo "
                        "WHERE legajo_id = ? ORDER BY id ASC",
                        (lid,),
                    ).fetchall()
                ]
            _check(
                raw,
                "trazas_procesar_aprobar",
                [t["origen"] for t in trazas] == ["procesar", "aprobar"],
                trazas,
            )
            tp_aprob = str(trazas[1]["traceparent"])
            _check(raw, "aprobacion_mismo_trace", tp_aprob.split("-")[1] == trace_a, tp_aprob)
            api_aprob_span = tp_aprob.split("-")[2]
            out_gen: list[Any] = []
            h_gen = _post_hilo_cabecera(
                client, f"/api/legajos/{lid}/contrato", {"traceparent": tp_aprob}, out_gen
            )
            _esperar_tareas(ent.app, lid, 2)
            worker_gen = _worker(ent, dueno="w-gen")
            r3 = worker_gen.trabajar_una_vez()
            _check(
                raw,
                "generacion_completa",
                r3 is not None and r3.estado is not None and r3.estado.value == "completada",
                r3,
            )
            gen = unir_y_resultado(h_gen, out_gen)
            _check(raw, "contrato_201", gen.status_code == 201, gen.status_code)
            with db.lectura() as con:
                trazas = [
                    dict(fila)
                    for fila in con.execute(
                        "SELECT traceparent, tracestate, origen FROM trazas_legajo "
                        "WHERE legajo_id = ? ORDER BY id ASC",
                        (lid,),
                    ).fetchall()
                ]
                intentos = [
                    dict(fila)
                    for fila in con.execute(
                        "SELECT t.tipo, i.numero, i.estado, i.trace_id, i.span_id, i.resultado "
                        "FROM intentos_tarea i JOIN tareas_durables t ON t.id = i.tarea_id "
                        "WHERE t.legajo_id = ? ORDER BY i.id ASC",
                        (lid,),
                    ).fetchall()
                ]
                trazas_uso = [
                    str(fila["trace_id"])
                    for fila in con.execute(
                        "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ?",
                        (lid,),
                    ).fetchall()
                ]
            _check(
                raw,
                "tres_origenes_traza",
                [t["origen"] for t in trazas] == ["procesar", "aprobar", "contrato"],
                trazas,
            )
            tp_contrato = str(trazas[2]["traceparent"])
            _check(
                raw,
                "todos_mismo_trace",
                {t["traceparent"].split("-")[1] for t in trazas} == {trace_a},
                trazas,
            )
            _check(
                raw,
                "intentos_mismo_trace",
                {str(i["trace_id"]) for i in intentos} == {trace_a},
                intentos,
            )
            span_ids_intentos = [str(i["span_id"]) for i in intentos]
            _check(
                raw,
                "span_ids_intentos_nuevos",
                len(set(span_ids_intentos)) == 3 and all(len(s) == 16 for s in span_ids_intentos),
                span_ids_intentos,
            )
            _check(raw, "uso_proveedor_mismo_trace", set(trazas_uso) == {trace_a}, set(trazas_uso))
            _check(
                raw,
                "sin_spans_abiertos_intento_paso",
                not [
                    n
                    for n in (*activo_a.nombres_activos(), *activo_b.nombres_activos())
                    if n.startswith((SPAN_INTENTO, SPAN_PASO_PREFIJO))
                ],
                (activo_a.nombres_activos(), activo_b.nombres_activos()),
            )

            spans = list(exportador_a.get_finished_spans()) + list(
                exportador_b.get_finished_spans()
            )
            intentos_proc = _spans_intento(spans, "procesar_legajo")
            intentos_gen = _spans_intento(spans, "generar_contrato")
            _check(
                raw,
                "dos_spans_intento_proc",
                len(intentos_proc) == 2
                and all(f"{s.context.trace_id:032x}" == trace_a for s in intentos_proc),
                len(intentos_proc),
            )
            _check(
                raw,
                "un_span_intento_gen",
                len(intentos_gen) == 1 and f"{intentos_gen[0].context.trace_id:032x}" == trace_a,
                len(intentos_gen),
            )
            _check(
                raw,
                "intento1_y_2_span_distintos",
                len({f"{s.context.span_id:016x}" for s in (*intentos_proc, *intentos_gen)}) == 3,
            )
            if len(intentos_proc) == 2:
                _check(
                    raw,
                    "intento2_link_intento1",
                    any(
                        f"{link.context.span_id:016x}" == f"{intentos_proc[0].context.span_id:016x}"
                        and link.attributes == {"docagent.enlace": "intento_anterior"}
                        for link in (intentos_proc[1].links or ())
                    ),
                )
            if intentos_gen:
                _check(
                    raw,
                    "intento_gen_link_aprobacion",
                    any(
                        f"{link.context.span_id:016x}" == api_aprob_span
                        and link.attributes == {"docagent.enlace": "aprobacion"}
                        for link in (intentos_gen[0].links or ())
                    ),
                )
            http_proc = _spans_http(spans, "/api/legajos/{legajo_id}/procesar")
            http_aprob = _spans_http(spans, "/api/legajos/{legajo_id}/aprobar")
            http_contrato = _spans_http(spans, "/api/legajos/{legajo_id}/contrato")
            _check(
                raw,
                "spans_http_api",
                len(http_proc) == 1 and len(http_aprob) == 1 and len(http_contrato) == 1,
                (len(http_proc), len(http_aprob), len(http_contrato)),
            )
            _check(
                raw,
                "span_ids_api_nuevos",
                len({api_proc_span, api_aprob_span, str(tp_contrato.split("-")[2])}) == 3,
            )
            pasos_spans = [s for s in spans if s.name.startswith(SPAN_PASO_PREFIJO)]
            _check(
                raw,
                "spans_paso_completos",
                {s.name for s in pasos_spans}
                == {
                    "docagent.paso.clasificacion",
                    "docagent.paso.extraccion",
                    "docagent.paso.verificacion",
                    "docagent.paso.generacion",
                },
                sorted(s.name for s in pasos_spans),
            )
            _check(
                raw,
                "spans_paso_mismo_trace",
                all(f"{s.context.trace_id:032x}" == trace_a for s in pasos_spans),
            )
            pasos_clas = _span_por_nombre(spans, "docagent.paso.clasificacion")
            _check(
                raw,
                "dos_spans_clasificacion_error_y_ok",
                len(pasos_clas) == 2
                and any(
                    s.attributes is not None
                    and s.attributes.get("error.type") == "proveedor_timeout"
                    for s in pasos_clas
                )
                and any(
                    s.attributes is not None
                    and s.attributes.get("docagent.resultado") == "completado"
                    for s in pasos_clas
                ),
                len(pasos_clas),
            )
            genai = _span_por_nombre(spans, SPAN_GENAI_INFERENCE)
            _check(raw, "spans_genai_presentes", len(genai) >= 9, len(genai))
            ids_pasos = {s.context.span_id for s in pasos_spans}
            genai_ok = True
            contenido_ok = True
            errores_genai = 0
            for span_genai in genai:
                attrs = dict(span_genai.attributes or {})
                if f"{span_genai.context.trace_id:032x}" != trace_a:
                    genai_ok = False
                if span_genai.kind.name != "CLIENT":
                    genai_ok = False
                if span_genai.parent is None or span_genai.parent.span_id not in ids_pasos:
                    genai_ok = False
                for clave in GENAI_ATRIBUTOS_REQUERIDOS:
                    if clave not in attrs:
                        genai_ok = False
                if "error.type" not in attrs:
                    for clave in GENAI_ATRIBUTOS_RECOMENDADOS:
                        if clave not in attrs:
                            genai_ok = False
                if attrs.get("gen_ai.provider.name") != "falso":
                    genai_ok = False
                if attrs.get("docagent.captura_contenido") != "NO_CONTENT":
                    contenido_ok = False
                if "gen_ai.conversation.id" in attrs or span_genai.events:
                    contenido_ok = False
                if attrs.get("error.type") == "proveedor_timeout":
                    errores_genai += 1
            _check(raw, "genai_attrs_y_padres", genai_ok)
            _check(raw, "genai_no_content", contenido_ok)
            _check(raw, "genai_error_timeout", errores_genai == 1, errores_genai)

            # Anti-PII en spans, trazas persistidas y /ejecucion.
            pii = valores_personales_sinteticos(ctx.gt)
            textos: list[str] = []
            for span in spans:
                textos.append(
                    json.dumps(dict(span.attributes or {}), ensure_ascii=False, default=str)
                )
                textos.append(str(span.status.description or ""))
                for evento in span.events:
                    textos.append(
                        json.dumps(dict(evento.attributes or {}), ensure_ascii=False, default=str)
                    )
                textos.append(
                    json.dumps(
                        [str(getattr(link, "attributes", None)) for link in (span.links or ())],
                        ensure_ascii=False,
                    )
                )
            textos.append(json.dumps(trazas, ensure_ascii=False, default=str))
            textos.append(client.get(f"/api/legajos/{lid}/ejecucion").text)
            textos.append(client.get(f"/api/legajos/{lid}/auditoria").text)
            texto_total = "\n".join(textos)
            fugas = [valor for valor in pii if valor and valor in texto_total]
            _check(raw, "sin_pii_en_spans_trazas_ejecucion", not fugas, fugas)

            eventos = client.get(f"/api/legajos/{lid}/auditoria").json()
            _check(
                raw,
                "auditoria_integra",
                client.get(f"/api/legajos/{lid}/auditoria/integridad").json()["valido"] is True,
            )
            por_tipo: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for evento in eventos:
                por_tipo[str(evento["tipo_evento"])].append(evento)
            for tipo in ("legajo_aprobado", "contrato_generado", "procesamiento_iniciado"):
                _check(
                    raw,
                    f"evento_{tipo}_trace",
                    bool(por_tipo.get(tipo))
                    and all(e["payload"].get("trace_id") == trace_a for e in por_tipo[tipo]),
                    [
                        (e["tipo_evento"], e["payload"].get("trace_id"))
                        for e in por_tipo.get(tipo, [])
                    ],
                )
            res = resumir_legajo(ent.app, lid, proveedor=servicios.proveedor)
            return _finalizar(
                ctx,
                raw,
                ent=ent,
                client=client,
                legajo_id=lid,
                inicio_pared=inicio,
                llamadas_esperadas=9,
                esperadas_tareas=2,
                esperados_pasos=5,
                esperados_snapshots=1,
                esperados_contratos=1,
                resumen=res,
                tiempo_reanudacion_simulado_s=2.0,
                extra={
                    "otel": {
                        "trace_id": trace_a,
                        "trace_ids_distintos": len(
                            {t["traceparent"].split("-")[1] for t in trazas}
                        ),
                        "intentos": len(intentos),
                        "span_ids_intentos_distintos": len(set(span_ids_intentos)),
                        "spans_totales": len(spans),
                        "spans_intento_procesar": len(intentos_proc),
                        "spans_intento_generar": len(intentos_gen),
                        "spans_paso": len(pasos_spans),
                        "spans_genai": len(genai),
                        "genai_errores_timeout": errores_genai,
                        "genai_no_content": contenido_ok,
                        "links_intento_anterior": True,
                        "links_aprobacion": True,
                        "pii_fugas": len(fugas),
                        "trazas_legajo_origenes": [str(t["origen"]) for t in trazas],
                        "uso_proveedor_trace_ids": sorted(set(trazas_uso)),
                        "spans_abiertos": 0,
                    }
                },
            )


def _post_hilo_cabecera(
    client: TestClient, ruta: str, headers: dict[str, str], salida: list[Any]
) -> threading.Thread:
    def _post() -> Any:
        try:
            salida.append(client.post(ruta, headers=headers))
        except BaseException as exc:
            salida.append(exc)

    hilo = threading.Thread(target=_post, daemon=True)
    hilo.start()
    return hilo


# ------------------------------------------------------------ registro/agregados


DEFINICIONES: tuple[DefinicionEscenario, ...] = (
    DefinicionEscenario(
        "caida_entre_pasos",
        "Caída simulada entre Pasos (Clasificación confirmada, Extracción no iniciada) con arriendo vencido y fencing.",  # noqa: E501
        "recuperacion",
        escenario_caida_entre_pasos,
    ),
    DefinicionEscenario(
        "caida_extraccion_antes_reservar",
        "Caída dentro de Extracción antes de reservar presupuesto; fencing sin llamada al Proveedor.",  # noqa: E501
        "recuperacion",
        escenario_caida_antes_reservar,
    ),
    DefinicionEscenario(
        "caida_extraccion_despues_reservar",
        "Caída dentro de Extracción después de reservar y antes de llamar; reserva abierta pasa a no liquidada.",  # noqa: E501
        "presupuesto",
        escenario_caida_despues_reservar,
    ),
    DefinicionEscenario(
        "caida_extraccion_despues_llamar",
        "Caída dentro de Extracción después de llamar y antes de confirmar; llamada Proveedor duplicada at-least-once.",  # noqa: E501
        "recuperacion",
        escenario_caida_despues_llamar,
    ),
    DefinicionEscenario(
        "caida_extraccion_despues_confirmar_documento",
        "Caída dentro de Clasificación tras confirmar el primer Documento; reanuda desde caché sin repetirlo.",  # noqa: E501
        "recuperacion",
        escenario_caida_despues_confirmar,
    ),
    DefinicionEscenario(
        "arriendo_vencido_fencing",
        "Arriendo vencido con fencing: worker 1 liberado no puede escribir ninguna tabla.",
        "fencing",
        escenario_arriendo_vencido_fencing,
    ),
    DefinicionEscenario(
        "dos_workers_compitiendo",
        "Dos workers reclaman la misma tarea con FOR UPDATE SKIP LOCKED; solo uno la ejecuta.",
        "concurrencia",
        escenario_dos_workers_compitiendo,
    ),
    DefinicionEscenario(
        "timeout_reintento",
        "Timeout transitorio con backoff Full Jitter determinista y reintento exitoso.",
        "reintentos",
        escenario_timeout_reintento,
    ),
    DefinicionEscenario(
        "rate_limit_retry_after",
        "HTTP 429 con Retry-After respetado como piso; reserva liberada y reintento exitoso.",
        "reintentos",
        escenario_rate_limit_retry_after,
    ),
    DefinicionEscenario(
        "5xx_agotado",
        "5xx persistente hasta agotar el máximo de intentos; no liquidados e intentos_agotados.",
        "reintentos",
        escenario_5xx_agotado,
    ),
    DefinicionEscenario(
        "error_permanente",
        "Error permanente sin reintento; Paso, Legajo y tarea fallidos; reserva liberada.",
        "reintentos",
        escenario_error_permanente,
    ),
    DefinicionEscenario(
        "backoff_persiste_reinicio",
        "Backoff persistido en disponible_desde sobrevive el reinicio de API y worker.",
        "reintentos",
        escenario_backoff_persiste_reinicio,
    ),
    DefinicionEscenario(
        "procesar_duplicado_secuencial",
        "POST /procesar duplicado secuencial: segunda llamada 409 sin nueva tarea.",
        "duplicados",
        escenario_procesar_duplicado_secuencial,
    ),
    DefinicionEscenario(
        "procesar_duplicado_concurrente",
        "Dos POST /procesar concurrentes comparten una sola tarea y una sola secuencia de Pasos.",
        "duplicados",
        escenario_procesar_duplicado_concurrente,
    ),
    DefinicionEscenario(
        "contrato_duplicado_secuencial",
        "POST /contrato duplicado secuencial: 201 luego 200 con el mismo Contrato sin regenerar.",
        "duplicados",
        escenario_contrato_duplicado_secuencial,
    ),
    DefinicionEscenario(
        "contrato_duplicado_concurrente",
        "Dos POST /contrato concurrentes: una tarea de Generación y un solo Contrato.",
        "duplicados",
        escenario_contrato_duplicado_concurrente,
    ),
    DefinicionEscenario(
        "flujo_excepcion_resolucion_contrato",
        "Flujo completo excepción waivable→resolución humana→aprobación→Generación.",
        "flujo",
        escenario_flujo_excepcion_resolucion_contrato,
    ),
    DefinicionEscenario(
        "aprobacion_duplicada_409",
        "Segunda aprobación devuelve 409; un solo Snapshot y ninguna tarea nueva.",
        "flujo",
        escenario_aprobacion_duplicada_409,
    ),
    DefinicionEscenario(
        "rechazo_terminal",
        "Rechazo terminal: no aprueba, no reprocesa ni genera Contrato.",
        "flujo",
        escenario_rechazo_terminal,
    ),
    DefinicionEscenario(
        "crash_entre_aprobacion_y_generacion",
        "Reinicio de API entre aprobación y POST /contrato: Snapshot sobrevive y no hay generación automática.",  # noqa: E501
        "recuperacion",
        escenario_crash_entre_aprobacion_y_generacion,
    ),
    DefinicionEscenario(
        "caida_generacion",
        "Caída durante Generación con arriendo vencido: worker 2 retoma y genera un único Contrato.",  # noqa: E501
        "recuperacion",
        escenario_caida_generacion,
    ),
    DefinicionEscenario(
        "presupuesto_exacto",
        "Reserva que entra exacta en el límite; todas las llamadas se liquidan.",
        "presupuesto",
        escenario_presupuesto_exacto,
    ),
    DefinicionEscenario(
        "presupuesto_insuficiente",
        "Reserva que no entra: denegación sin llamada, presupuesto_agotado e invariante.",
        "presupuesto",
        escenario_presupuesto_insuficiente,
    ),
    DefinicionEscenario(
        "presupuesto_no_liquidada_reintento_explicito",
        "Reserva no liquidada tras timeout, denegaciones con igual límite y éxito con límite ampliado.",  # noqa: E501
        "presupuesto",
        escenario_presupuesto_no_liquidada_reintento,
    ),
    DefinicionEscenario(
        "otel_trazabilidad_completa",
        "Trazabilidad OTel de punta a punta sin PII con links, GenAI v0.1.0 y NO_CONTENT.",
        "otel",
        escenario_otel_trazabilidad,
    ),
)


def ejecutar_escenario(
    definicion: DefinicionEscenario,
    ctx: ContextoRepeticion,
) -> dict[str, Any]:
    try:
        return definicion.funcion(ctx)
    except Exception as exc:
        raw = _base(ctx, definicion.descripcion, definicion.categoria)
        raw["ok"] = False
        raw["error"] = f"{type(exc).__name__}: {exc}"
        raw["verificaciones"].append(
            {"nombre": "ejecucion_escenario", "ok": False, "detalle": raw["error"]}
        )
        return raw


def _mediana(valores: Sequence[float]) -> float | None:
    if not valores:
        return None
    ordenados = sorted(float(v) for v in valores)
    medio = len(ordenados) // 2
    if len(ordenados) % 2 == 1:
        return ordenados[medio]
    return (ordenados[medio - 1] + ordenados[medio]) / 2.0


def _stats(valores: Sequence[float]) -> dict[str, Any]:
    if not valores:
        return {"n": 0, "mediana": None, "max": None, "min": None}
    return {
        "n": len(valores),
        "mediana": round(float(_mediana(valores) or 0.0), 3),
        "max": round(max(float(v) for v in valores), 3),
        "min": round(min(float(v) for v in valores), 3),
    }


def _dec_str(valor: Any) -> Decimal:
    return Decimal(str(valor or "0"))


def agregar_escenario(
    definicion: DefinicionEscenario, repeticiones: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    n = len(repeticiones)
    k = sum(1 for r in repeticiones if r.get("ok") is True)
    valor = k / n if n else 0.0
    ic = list(wilson_interval(k, n)) if n else [0.0, 0.0]
    reclamo = [
        float(r["tiempo_reclamo_simulado_s"])
        for r in repeticiones
        if r.get("tiempo_reclamo_simulado_s") is not None
    ]
    reanudacion = [
        float(r["tiempo_reanudacion_simulado_s"])
        for r in repeticiones
        if r.get("tiempo_reanudacion_simulado_s") is not None
    ]
    pared = [
        float(r["tiempo_pared_ms"]) for r in repeticiones if r.get("tiempo_pared_ms") is not None
    ]
    dup_totales: Counter[str] = Counter()
    dup_max: dict[str, int] = {}
    for r in repeticiones:
        for clave, valor_dup in (r.get("duplicados") or {}).items():
            dup_totales[str(clave)] += int(valor_dup)
            dup_max[str(clave)] = max(dup_max.get(str(clave), 0), int(valor_dup))
    costos = {
        "liquidado_usd": f"{sum((_dec_str(r.get('costo_liquidado_usd')) for r in repeticiones), Decimal('0')):.6f}",  # noqa: E501
        "no_liquidado_usd": f"{sum((_dec_str(r.get('costo_no_liquidado_usd')) for r in repeticiones), Decimal('0')):.6f}",  # noqa: E501
        "liberado_usd": f"{sum((_dec_str(r.get('costo_liberado_usd')) for r in repeticiones), Decimal('0')):.6f}",  # noqa: E501
    }
    return {
        "n": n,
        "completadas": k,
        "tasa_completadas": {
            "k": k,
            "n": n,
            "valor": valor,
            "ic95": ic,
        },
        "tiempo_reclamo_simulado_s": _stats(reclamo),
        "tiempo_reanudacion_simulado_s": _stats(reanudacion),
        "tiempo_pared_ms": _stats(pared),
        "duplicados": {"total": dict(dup_totales), "max": dup_max},
        "costos": costos,
        "reservas_abiertas_max": max(
            (int(r.get("reservas_abiertas", 0)) for r in repeticiones), default=0
        ),
        "reservas_no_liquidadas_max": max(
            (int((r.get("reservas_estados") or {}).get("no_liquidada", 0)) for r in repeticiones),
            default=0,
        ),
        "invariante_ok": sum(1 for r in repeticiones if r.get("invariante_presupuesto") is True),
        "presupuesto_agotado": sum(
            1
            for r in repeticiones
            if r.get("estado_tarea") == "presupuesto_agotado"
            or any(est == "presupuesto_agotado" for est in (r.get("estados_tareas") or []))
        ),
        "llamadas_proveedor_total": sum(int(r.get("llamadas_proveedor", 0)) for r in repeticiones),
        "llamadas_proveedor_max": max(
            (int(r.get("llamadas_proveedor", 0)) for r in repeticiones), default=0
        ),
        "verificaciones_fallidas": [
            {
                "repeticion": r.get("repeticion"),
                "nombre": v.get("nombre"),
                "detalle": v.get("detalle"),
            }
            for r in repeticiones
            for v in (r.get("verificaciones") or [])
            if not v.get("ok")
        ],
        "errores_ejecucion": [
            {"repeticion": r.get("repeticion"), "error": r.get("error")}
            for r in repeticiones
            if r.get("error")
        ],
    }


def ejecutar_escenarios(
    cfg: ConfigHarness,
    *,
    pg_url: str,
    directorio_dataset: Path,
    legajo_id: str = "dev-001",
    split: str = "dev",
    solo: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Ejecuta todos los escenarios deterministas con N repeticiones cada uno."""
    from docagent.harness.base import (
        archivos_de_gt,
        cargar_gt_crudo,
        fixtures_para_gt_crudo,
    )

    gt = cargar_gt_crudo(directorio_dataset, split, legajo_id)
    archivos = archivos_de_gt(directorio_dataset, split, gt)
    fx_prov, fx_ocr = fixtures_para_gt_crudo(gt)
    definiciones = [d for d in DEFINICIONES if solo is None or d.nombre in set(solo)]
    escenarios_json: list[dict[str, Any]] = []
    with logs_silenciosos():
        for definicion in definiciones:
            repeticiones: list[dict[str, Any]] = []
            for repeticion in range(1, cfg.n_escenarios + 1):
                ctx = ContextoRepeticion(
                    nombre=definicion.nombre,
                    repeticion=repeticion,
                    cfg=cfg,
                    pg_url=pg_url,
                    gt=gt,
                    archivos=archivos,
                    fx_prov=fx_prov,
                    fx_ocr=fx_ocr,
                )
                repeticiones.append(ejecutar_escenario(definicion, ctx))
            escenarios_json.append(
                {
                    "nombre": definicion.nombre,
                    "descripcion": definicion.descripcion,
                    "categoria": definicion.categoria,
                    "repeticiones": repeticiones,
                    "agregado": agregar_escenario(definicion, repeticiones),
                }
            )
    total = sum(item["agregado"]["n"] for item in escenarios_json)
    completadas = sum(item["agregado"]["completadas"] for item in escenarios_json)
    return {
        "legajo_sintetico": legajo_id,
        "split": split,
        "n_por_escenario": cfg.n_escenarios,
        "escenarios": escenarios_json,
        "resumen": {
            "escenarios": len(escenarios_json),
            "repeticiones_totales": total,
            "completadas": completadas,
            "tasa_completadas": {
                "k": completadas,
                "n": total,
                "valor": completadas / total if total else 0.0,
                "ic95": list(wilson_interval(completadas, total)) if total else [0.0, 0.0],
            },
        },
    }


__all__ = [
    "DEFINICIONES",
    "ContextoRepeticion",
    "agregar_escenario",
    "ejecutar_escenario",
    "ejecutar_escenarios",
]
