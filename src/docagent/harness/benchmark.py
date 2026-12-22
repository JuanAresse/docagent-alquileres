"""Benchmark de overhead del modo durable vs P3 en proceso (ticket 21 P6).

Tres brazos con el mismo conjunto eval (30 legajos, ProveedorFalso/OcrFalso y
ConvertidorPdfFalso, tasas del simulador en 0):
  A) P3 en proceso sobre SQLite.
  B) P3 en proceso sobre PostgreSQL directo (BaseDatosPostgreSQL inyectada).
  C) Modo durable PostgreSQL + worker real.

Mide latencias por fase y total por legajo con ``perf_counter``, tiempos por
Paso con reloj real (timestamps persistidos), llamadas al Proveedor,
tareas/intentos/reservas y delta de ``pg_stat_database`` / sentencias SQLite.
Warm-up descartado y repeticiones configurables. Es una medición local, no SLA.
"""

from __future__ import annotations

import os
import platform
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from fastapi.testclient import TestClient

from docagent import __version__
from docagent.contrato import ConvertidorPdfFalso
from docagent.db.base_datos import BaseDatosSQLite
from docagent.evals.simulador import Simulador
from docagent.harness.base import (
    TIPOS_CONTENIDO,
    WorkerEnHilo,
    contar_tabla,
    crear_app_harness,
    crear_db_pg,
    crear_settings_durable,
    crear_settings_en_proceso,
    crear_worker_harness,
    esquema_postgres,
    logs_silenciosos,
    uniform_mitad,
)
from docagent.harness.config import OPERADOR_HARNESS, ConfigHarness
from docagent.harness.observacion import (
    SIN_PERTURBACIONES,
    cargar_split,
)
from docagent.reloj import reloj_utc

FASES: tuple[str, ...] = ("recepcion", "procesamiento", "aprobacion", "generacion", "total")
PASOS: tuple[str, ...] = (
    "recepcion",
    "clasificacion",
    "extraccion",
    "verificacion",
    "generacion",
)


class BaseDatosSQLiteInstrumentada(BaseDatosSQLite):
    """SQLite con callback de sentencias SQL contadas para el benchmark."""

    def __init__(self, ruta: Path) -> None:
        super().__init__(ruta)
        self.contadores: dict[str, int] = {
            "sentencias": 0,
            "select": 0,
            "escritura": 0,
            "begin": 0,
            "commit_rollback": 0,
        }

    def reiniciar_contadores(self) -> None:
        for clave in self.contadores:
            self.contadores[clave] = 0

    def _abrir(self) -> Any:
        con = super()._abrir()
        contadores = self.contadores

        def _traza(sql: str) -> None:
            limpia = sql.lstrip().upper()
            contadores["sentencias"] += 1
            if limpia.startswith(("SELECT", "WITH", "PRAGMA")):
                contadores["select"] += 1
            elif limpia.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE")):
                contadores["escritura"] += 1
            if limpia.startswith("BEGIN"):
                contadores["begin"] += 1
            if limpia.startswith(("COMMIT", "ROLLBACK")):
                contadores["commit_rollback"] += 1

        con.set_trace_callback(_traza)
        return con


class _ClienteInstrumentado:
    pass


def _content_type(nombre: str) -> str:
    return TIPOS_CONTENIDO.get(Path(nombre).suffix.lower(), "application/octet-stream")


def _subir(client: TestClient, gt: Any, archivos: Mapping[str, bytes]) -> tuple[str, float]:
    inicio = time.perf_counter()
    multipart = [
        (
            "archivos",
            (documento.archivo, archivos[documento.doc_id], _content_type(documento.archivo)),
        )
        for documento in gt.documentos
    ]
    respuesta = client.post(
        "/api/legajos",
        files=multipart,
        data={"fecha_referencia": gt.fecha_referencia},
    )
    latencia = (time.perf_counter() - inicio) * 1000.0
    if respuesta.status_code != 201:
        raise AssertionError(f"Recepción falló para {gt.legajo_id}: HTTP {respuesta.status_code}")
    return str(respuesta.json()["id"]), latencia


def _medir_legajos(
    client: TestClient,
    legajos: Sequence[Any],
    archivos: Mapping[str, Mapping[str, bytes]],
) -> tuple[
    dict[str, dict[str, float | None]],
    dict[str, str],
    dict[str, str],
]:
    """Ejecuta las fases por legajo y devuelve latencias, IDs y estados."""
    latencias: dict[str, dict[str, float | None]] = {}
    ids: dict[str, str] = {}
    estados: dict[str, str] = {}
    for gt in legajos:
        lat: dict[str, float | None] = {
            "recepcion": None,
            "procesamiento": None,
            "aprobacion": None,
            "generacion": None,
            "total": None,
        }
        inicio_total = time.perf_counter()
        legajo_id, lat_recepcion = _subir(client, gt, archivos[gt.legajo_id])
        lat["recepcion"] = lat_recepcion
        ids[gt.legajo_id] = legajo_id
        inicio = time.perf_counter()
        procesar = client.post(f"/api/legajos/{legajo_id}/procesar")
        lat["procesamiento"] = (time.perf_counter() - inicio) * 1000.0
        if procesar.status_code != 200:
            raise AssertionError(
                f"POST /procesar falló para {gt.legajo_id}: HTTP {procesar.status_code}"
            )
        estado = str(procesar.json()["estado"])
        estados[gt.legajo_id] = estado
        if estado == "listo_para_aprobacion":
            inicio = time.perf_counter()
            aprobar = client.post(f"/api/legajos/{legajo_id}/aprobar")
            lat["aprobacion"] = (time.perf_counter() - inicio) * 1000.0
            if aprobar.status_code != 200:
                raise AssertionError(
                    f"POST /aprobar falló para {gt.legajo_id}: HTTP {aprobar.status_code}"
                )
            inicio = time.perf_counter()
            contrato = client.post(f"/api/legajos/{legajo_id}/contrato")
            if contrato.status_code != 201:
                raise AssertionError(
                    f"POST /contrato falló para {gt.legajo_id}: HTTP {contrato.status_code}"
                )
            version = int(contrato.json()["version"])
            docx = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/docx")
            pdf = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/pdf")
            if docx.status_code != 200 or pdf.status_code != 200:
                raise AssertionError(f"Descarga de contrato falló para {gt.legajo_id}")
            lat["generacion"] = (time.perf_counter() - inicio) * 1000.0
            estados[gt.legajo_id] = "contrato_generado"
        lat["total"] = (time.perf_counter() - inicio_total) * 1000.0
        latencias[gt.legajo_id] = lat
    return latencias, ids, estados


def _parsear_ts(valor: Any) -> datetime | None:
    if not isinstance(valor, str) or not valor:
        return None
    try:
        momento = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=UTC)
    return momento.astimezone(UTC)


def _pasos_por_legajo(client: TestClient, ids: Mapping[str, str]) -> dict[str, dict[str, float]]:
    """Lee timestamps persistidos de cada Paso (reloj real) y calcula ms."""
    resultado: dict[str, dict[str, float]] = {}
    for gt_id, legajo_id in ids.items():
        respuesta = client.get(f"/api/legajos/{legajo_id}")
        if respuesta.status_code != 200:
            raise AssertionError(f"No se pudo leer detalle de {gt_id}: {respuesta.status_code}")
        pasos_ms: dict[str, float] = {}
        for paso in respuesta.json().get("pasos", []):
            inicio = _parsear_ts(paso.get("iniciado_en"))
            fin = _parsear_ts(paso.get("terminado_en"))
            if inicio is None or fin is None:
                continue
            pasos_ms[str(paso["paso"])] = max(0.0, (fin - inicio).total_seconds() * 1000.0)
        resultado[gt_id] = pasos_ms
    return resultado


def _pg_stats(pg_url: str) -> dict[str, Any]:
    base = pg_url.split("?", 1)[0]
    try:
        with psycopg.connect(base, autocommit=True) as con:
            flush = True
            try:
                con.execute("SELECT pg_stat_force_next_flush()")
            except Exception:
                flush = False
            fila = con.execute(
                "SELECT xact_commit, xact_rollback, tup_returned, tup_fetched, "
                "tup_inserted, tup_updated, tup_deleted, blks_read, blks_hit "
                "FROM pg_stat_database WHERE datname = current_database()"
            ).fetchone()
        if fila is None:
            return {"disponible": False, "pg_stat_force_next_flush": flush}
        claves = (
            "xact_commit",
            "xact_rollback",
            "tup_returned",
            "tup_fetched",
            "tup_inserted",
            "tup_updated",
            "tup_deleted",
            "blks_read",
            "blks_hit",
        )
        datos: dict[str, Any] = {
            "disponible": True,
            "pg_stat_force_next_flush": flush,
            "leido_en": datetime.now(UTC).isoformat(),
        }
        for indice, clave in enumerate(claves):
            valor = fila[indice]
            datos[clave] = None if valor is None else int(valor)
        return datos
    except Exception as exc:
        return {"disponible": False, "error": type(exc).__name__}


def _delta_pg(antes: Mapping[str, Any], despues: Mapping[str, Any]) -> dict[str, Any]:
    claves = (
        "xact_commit",
        "xact_rollback",
        "tup_returned",
        "tup_fetched",
        "tup_inserted",
        "tup_updated",
        "tup_deleted",
        "blks_read",
        "blks_hit",
    )
    delta: dict[str, Any] = {
        "pg_stat_force_next_flush": bool(despues.get("pg_stat_force_next_flush")),
    }
    for clave in claves:
        a = antes.get(clave)
        b = despues.get(clave)
        if isinstance(a, int) and isinstance(b, int):
            delta[clave] = b - a
        else:
            delta[clave] = None
    return delta


def _armar_repeticion(
    arm: str,
    *,
    repeticion: int,
    legajos: Sequence[Any],
    latencias: dict[str, dict[str, float | None]],
    pasos_ms: dict[str, dict[str, float]],
    estados: dict[str, str],
    llamadas_proveedor: int,
    tareas: int,
    intentos: int,
    reservas: int,
    db_delta: dict[str, Any],
    duracion_total_s: float,
) -> dict[str, Any]:
    return {
        "brazo": arm,
        "repeticion": repeticion,
        "legajos": len(legajos),
        "latencias_por_legajo_ms": {
            gt: {
                fase: round(float(valor), 4) if valor is not None else None
                for fase, valor in lat.items()
            }
            for gt, lat in latencias.items()
        },
        "pasos_por_legajo_ms": {
            gt: {paso: round(float(ms), 4) for paso, ms in pasos.items()}
            for gt, pasos in pasos_ms.items()
        },
        "estados": dict(sorted(Counter(estados.values()).items())),
        "llamadas_proveedor": llamadas_proveedor,
        "tareas": tareas,
        "intentos": intentos,
        "reservas": reservas,
        "db": dict(db_delta),
        "duracion_total_s": round(duracion_total_s, 3),
    }


def correr_brazo(
    arm: str,
    legajos: Sequence[Any],
    archivos: Mapping[str, Mapping[str, bytes]],
    *,
    pg_url: str,
    cfg: ConfigHarness,
    repeticion: int,
) -> dict[str, Any]:
    """Ejecuta una pasada completa del brazo indicado y devuelve la medición cruda."""
    simuladas = Simulador(SIN_PERTURBACIONES).construir(legajos)
    inicio_pared = time.perf_counter()
    latencias: dict[str, dict[str, float | None]] = {}
    pasos_ms: dict[str, dict[str, float]] = {}
    estados: dict[str, str] = {}
    db_delta: dict[str, Any] = {}
    llamadas_proveedor = 0
    tareas = intentos = reservas = 0

    with logs_silenciosos(), ExitStack() as stack:
        temporal = stack.enter_context(tempfile.TemporaryDirectory(prefix="docagent-bench-"))
        base = Path(temporal)
        data_dir = base / "datos"
        if arm == "A_en_proceso_sqlite":
            db_sqlite = BaseDatosSQLiteInstrumentada(base / "bench.db")
            settings = crear_settings_en_proceso(
                f"sqlite:///{(base / 'bench.db').as_posix()}",
                data_dir,
                operador=OPERADOR_HARNESS,
                presupuesto_usd_legajo="0.25",
                presupuesto_usd_corrida="3.00",
            )
            app = crear_app_harness(
                settings,
                reloj=reloj_utc,
                db=db_sqlite,
                proveedor=simuladas.crear_proveedor(),
                ocr=simuladas.crear_ocr(),
                convertidor_pdf=ConvertidorPdfFalso(),
            )
            with TestClient(app) as client:
                db_sqlite.reiniciar_contadores()
                latencias, ids, estados = _medir_legajos(client, legajos, archivos)
                db_delta = {
                    "motor": "sqlite",
                    **dict(db_sqlite.contadores),
                }
                pasos_ms = _pasos_por_legajo(client, ids)
            llamadas_proveedor = int(getattr(app.state.servicios.proveedor, "total_llamadas", 0))
        elif arm == "B_en_proceso_postgresql":
            schema_url = stack.enter_context(esquema_postgres(pg_url, "bench_b"))
            settings = crear_settings_en_proceso(
                f"sqlite:///{(base / 'no-usada.db').as_posix()}",
                data_dir,
                operador=OPERADOR_HARNESS,
                presupuesto_usd_legajo="0.25",
                presupuesto_usd_corrida="3.00",
            )
            db_pg = crear_db_pg(schema_url)
            app = crear_app_harness(
                settings,
                reloj=reloj_utc,
                db=db_pg,
                proveedor=simuladas.crear_proveedor(),
                ocr=simuladas.crear_ocr(),
                convertidor_pdf=ConvertidorPdfFalso(),
            )
            with TestClient(app) as client:
                stats_antes = _pg_stats(pg_url)
                latencias, ids, estados = _medir_legajos(client, legajos, archivos)
                stats_despues = _pg_stats(pg_url)
                db_delta = {
                    "motor": "postgresql",
                    **_delta_pg(stats_antes, stats_despues),
                }
                pasos_ms = _pasos_por_legajo(client, ids)
            llamadas_proveedor = int(getattr(app.state.servicios.proveedor, "total_llamadas", 0))
            tareas = contar_tabla(db_pg, "tareas_durables")
            intentos = contar_tabla(db_pg, "intentos_tarea")
            reservas = contar_tabla(db_pg, "reservas_presupuesto")
        elif arm == "C_durable_postgresql_worker":
            schema_url = stack.enter_context(esquema_postgres(pg_url, "bench_c"))
            settings = crear_settings_durable(
                schema_url,
                data_dir,
                arriendo_segundos=cfg.arriendo_segundos,
                heartbeat_segundos=cfg.heartbeat_segundos,
                espera_segundos=cfg.espera_segundos,
                espera_intervalo_segundos=cfg.benchmark_espera_intervalo_segundos,
                max_intentos_paso=cfg.max_intentos_paso,
                backoff_base_segundos=cfg.backoff_base_segundos,
                backoff_tope_segundos=cfg.backoff_tope_segundos,
                presupuesto_usd_legajo=cfg.presupuesto_usd_legajo,
                presupuesto_usd_corrida=cfg.presupuesto_usd_corrida,
                operador=OPERADOR_HARNESS,
                sondeo_segundos=cfg.benchmark_sondeo_segundos,
            )
            app = crear_app_harness(
                settings,
                reloj=reloj_utc,
                proveedor=simuladas.crear_proveedor(),
                ocr=simuladas.crear_ocr(),
                convertidor_pdf=ConvertidorPdfFalso(),
            )
            worker = crear_worker_harness(
                app,
                reloj=reloj_utc,
                dueno="worker-benchmark",
                arriendo_segundos=cfg.arriendo_segundos,
                heartbeat_segundos=cfg.heartbeat_segundos,
                heartbeat_automatico=True,
                max_intentos=cfg.max_intentos_paso,
                backoff_base_segundos=cfg.backoff_base_segundos,
                backoff_tope_segundos=cfg.backoff_tope_segundos,
                uniform=uniform_mitad,
            )
            with (
                TestClient(app) as client,
                WorkerEnHilo(worker, intervalo=cfg.benchmark_sondeo_segundos) as hilo,
            ):
                stats_antes = _pg_stats(pg_url)
                latencias, ids, estados = _medir_legajos(client, legajos, archivos)
                stats_despues = _pg_stats(pg_url)
                db_delta = {
                    "motor": "postgresql",
                    **_delta_pg(stats_antes, stats_despues),
                }
                hilo.detener_verificado()
                pasos_ms = _pasos_por_legajo(client, ids)
            db = app.state.servicios.db
            llamadas_proveedor = int(getattr(app.state.servicios.proveedor, "total_llamadas", 0))
            tareas = contar_tabla(db, "tareas_durables")
            intentos = contar_tabla(db, "intentos_tarea")
            reservas = contar_tabla(db, "reservas_presupuesto")
        else:
            raise ValueError(f"Brazo de benchmark desconocido: {arm!r}")

    duracion = time.perf_counter() - inicio_pared
    return _armar_repeticion(
        arm,
        repeticion=repeticion,
        legajos=legajos,
        latencias=latencias,
        pasos_ms=pasos_ms,
        estados=estados,
        llamadas_proveedor=llamadas_proveedor,
        tareas=tareas,
        intentos=intentos,
        reservas=reservas,
        db_delta=db_delta,
        duracion_total_s=duracion,
    )


def _stats_muestras(valores: Sequence[float]) -> dict[str, Any]:
    if not valores:
        return {"n": 0, "mediana_ms": None, "max_ms": None, "min_ms": None}
    ordenados = sorted(float(v) for v in valores)
    return {
        "n": len(ordenados),
        "mediana_ms": round(statistics.median(ordenados), 3),
        "max_ms": round(max(ordenados), 3),
        "min_ms": round(min(ordenados), 3),
    }


def _stats_repeticiones(valores: Sequence[float]) -> dict[str, Any]:
    if not valores:
        return {"n": 0, "mediana": None, "max": None, "min": None}
    ordenados = sorted(float(v) for v in valores)
    return {
        "n": len(ordenados),
        "mediana": round(statistics.median(ordenados), 3),
        "max": round(max(ordenados), 3),
        "min": round(min(ordenados), 3),
    }


def agregar_brazo(arm: str, repeticiones: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Agrega medianas/máximos por fase, por Paso y por transacciones."""
    por_fase: dict[str, list[float]] = {fase: [] for fase in FASES}
    por_paso: dict[str, list[float]] = {paso: [] for paso in PASOS}
    for rep in repeticiones:
        for lat in rep["latencias_por_legajo_ms"].values():
            for fase in FASES:
                valor = lat.get(fase)
                if valor is not None:
                    por_fase[fase].append(float(valor))
        for pasos in rep["pasos_por_legajo_ms"].values():
            for paso, ms in pasos.items():
                por_paso.setdefault(paso, []).append(float(ms))
    db_rep = [rep["db"] for rep in repeticiones]
    claves_db = ["actualizaciones"]
    del claves_db
    metricas_rep: dict[str, list[float]] = {
        "llamadas_proveedor": [float(rep["llamadas_proveedor"]) for rep in repeticiones],
        "tareas": [float(rep["tareas"]) for rep in repeticiones],
        "intentos": [float(rep["intentos"]) for rep in repeticiones],
        "reservas": [float(rep["reservas"]) for rep in repeticiones],
        "duracion_total_s": [float(rep["duracion_total_s"]) for rep in repeticiones],
    }
    claves_stats_pg = (
        "xact_commit",
        "xact_rollback",
        "tup_returned",
        "tup_fetched",
        "tup_inserted",
        "tup_updated",
        "tup_deleted",
        "blks_read",
        "blks_hit",
    )
    for clave in claves_stats_pg:
        valores = [float(db[clave]) for db in db_rep if isinstance(db.get(clave), int)]
        if valores:
            metricas_rep[f"db_{clave}"] = valores
    for clave in ("sentencias", "select", "escritura", "begin", "commit_rollback"):
        valores = [float(db[clave]) for db in db_rep if isinstance(db.get(clave), int)]
        if valores:
            metricas_rep[f"db_sqlite_{clave}"] = valores
    estados: Counter[str] = Counter()
    for rep in repeticiones:
        estados.update(rep.get("estados", {}))
    return {
        "brazo": arm,
        "repeticiones": len(repeticiones),
        "por_fase": {fase: _stats_muestras(por_fase.get(fase, [])) for fase in FASES},
        "por_paso": {paso: _stats_muestras(por_paso.get(paso, [])) for paso in sorted(por_paso)},
        "por_repeticion": {
            clave: _stats_repeticiones(valores) for clave, valores in metricas_rep.items()
        },
        "estados": dict(sorted(estados.items())),
    }


def entorno_medicion(pg_url: str) -> dict[str, Any]:
    """Entorno real de la corrida (OS, CPU, Python, PostgreSQL, fsync, tmp)."""
    cpu_modelo = platform.processor()
    try:
        cpuinfo = Path("/proc/cpuinfo")
        if cpuinfo.is_file():
            for linea in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if linea.lower().startswith("model name"):
                    cpu_modelo = linea.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    pg_info: dict[str, Any] = {}
    base = pg_url.split("?", 1)[0]
    try:
        with psycopg.connect(base, autocommit=True) as con:
            version = con.execute("SELECT version()").fetchone()
            pg_info["version"] = str(version[0]) if version else None
            for ajuste in ("fsync", "synchronous_commit", "shared_buffers"):
                try:
                    fila = con.execute(f"SHOW {ajuste}").fetchone()
                    pg_info[ajuste] = str(fila[0]) if fila else None
                except Exception:
                    pg_info[ajuste] = None
    except Exception as exc:
        pg_info["error"] = type(exc).__name__
    reloj_info = time.get_clock_info("perf_counter")
    return {
        "fecha_utc": datetime.now(UTC).isoformat(),
        "os": platform.platform(),
        "sistema": platform.system(),
        "release": platform.release(),
        "maquina": platform.machine(),
        "python": platform.python_version(),
        "docagent": __version__,
        "cpu": cpu_modelo,
        "cpu_count": os.cpu_count(),
        "docker": Path("/.dockerenv").exists() or os.environ.get("DOCAGENT_EN_DOCKER") == "1",
        "ci": bool(os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS")),
        "tempdir": tempfile.gettempdir(),
        "perf_counter": {
            "resolucion": reloj_info.resolution,
            "implementacion": reloj_info.implementation,
            "monotonic": reloj_info.monotonic,
        },
        "postgresql": pg_info,
        "nota": "Medición local; no es un SLA ni una comparación entre proveedores.",
    }


def ejecutar_benchmark(
    cfg: ConfigHarness,
    *,
    pg_url: str,
    directorio_dataset: str | Path,
    split: str = "eval",
    legajos_limite: Sequence[str] | None = None,
    repeticiones: int | None = None,
    pases_warmup: int | None = None,
) -> dict[str, Any]:
    """Corre los tres brazos con warm-up descartado y repeticiones medidas."""
    if repeticiones is not None and (
        isinstance(repeticiones, bool) or not isinstance(repeticiones, int) or repeticiones <= 0
    ):
        raise ValueError(
            f"repeticiones debe ser un entero mayor que cero (recibido {repeticiones!r})."
        )
    if pases_warmup is not None and (
        isinstance(pases_warmup, bool) or not isinstance(pases_warmup, int) or pases_warmup < 0
    ):
        raise ValueError(
            f"pases_warmup debe ser un entero mayor o igual a cero (recibido {pases_warmup!r})."
        )
    _, legajos, archivos = cargar_split(directorio_dataset, split)
    if legajos_limite is not None:
        permitidos = set(legajos_limite)
        legajos = [gt for gt in legajos if gt.legajo_id in permitidos]
    n_rep = cfg.repeticiones_benchmark if repeticiones is None else repeticiones
    n_warmup = cfg.pases_warmup_benchmark if pases_warmup is None else pases_warmup
    brazos_def = (
        (
            "A_en_proceso_sqlite",
            "P3 en proceso sobre SQLite (stack P3, sin worker ni cola).",
        ),
        (
            "B_en_proceso_postgresql",
            "P3 en proceso sobre PostgreSQL directo (BaseDatosPostgreSQL inyectada, "
            "sin worker, cola ni arriendo).",
        ),
        (
            "C_durable_postgresql_worker",
            "Modo durable PostgreSQL + worker real (API espera la tarea; worker con heartbeat).",
        ),
    )
    brazos: list[dict[str, Any]] = []
    with logs_silenciosos():
        for arm, descripcion in brazos_def:
            for warm in range(1, n_warmup + 1):
                correr_brazo(
                    arm,
                    legajos,
                    archivos,
                    pg_url=pg_url,
                    cfg=cfg,
                    repeticion=-warm,
                )
            repeticiones_raw: list[dict[str, Any]] = []
            for rep in range(1, n_rep + 1):
                repeticiones_raw.append(
                    correr_brazo(
                        arm,
                        legajos,
                        archivos,
                        pg_url=pg_url,
                        cfg=cfg,
                        repeticion=rep,
                    )
                )
            brazos.append(
                {
                    "nombre": arm,
                    "descripcion": descripcion,
                    "repeticiones": repeticiones_raw,
                    "agregado": agregar_brazo(arm, repeticiones_raw),
                }
            )
    return {
        "brazos": brazos,
        "entorno": entorno_medicion(pg_url),
        "config": {
            "legajos": len(legajos),
            "repeticiones": n_rep,
            "pases_warmup_descartados": n_warmup,
            "fases_medidas": list(FASES),
            "pasos_medidos": list(PASOS),
            "reloj": "reloj_utc real para timestamps de Pasos; perf_counter para pared",
            "simulador": SIN_PERTURBACIONES.model_dump(mode="json"),
            "arriendo_segundos": cfg.arriendo_segundos,
            "heartbeat_segundos": cfg.heartbeat_segundos,
            "sondeo_worker_segundos": cfg.benchmark_sondeo_segundos,
            "espera_intervalo_api_segundos": cfg.benchmark_espera_intervalo_segundos,
            "max_intentos_paso": cfg.max_intentos_paso,
            "backoff_base_segundos": cfg.backoff_base_segundos,
            "backoff_tope_segundos": cfg.backoff_tope_segundos,
            "presupuesto_usd_legajo": cfg.presupuesto_usd_legajo,
            "proveedor_falso_costo_usd": "0",
        },
        "metodo": {
            "transacciones_pg": (
                "Delta de pg_stat_database sobre la base actual con "
                "pg_stat_force_next_flush() antes/después de la pasada medida; incluye "
                "las lecturas de estadísticas y la actividad de API/worker."
            ),
            "sqlite": (
                "sqlite3 set_trace_callback sobre BaseDatosSQLite instrumentada: "
                "sentencias totales, SELECT, escrituras y BEGIN/COMMIT/ROLLBACK."
            ),
            "agregados": (
                "Mediana y máximo por legajo/fase sobre todas las muestras (legajos x "
                "repeticiones). Con N chico no se reporta p95 concluyente."
            ),
        },
    }


__all__ = [
    "BaseDatosSQLiteInstrumentada",
    "agregar_brazo",
    "correr_brazo",
    "ejecutar_benchmark",
]
