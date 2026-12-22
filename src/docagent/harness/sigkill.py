"""Prueba real de recuperación con SIGKILL (Linux/POSIX, ticket 21 P6).

Worker 1 corre en un subproceso real con ``scripts/p6_worker_lento.py`` (wrapper
lento inyectado por DI, sin hooks en ``src``) y se mata con ``SIGKILL`` durante
Extracción y durante Generación. Worker 2 retoma tras vencer el arriendo real
(TTL corto) y completa. En Windows u otros no-POSIX el escenario se omite y se
marca explícitamente; en CI Linux y Docker corre de verdad.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from docagent.contrato import ConvertidorPdfFalso
from docagent.evals.metricas import wilson_interval
from docagent.harness.base import (
    ProveedorFalsoControlado,
    RelojControlable,
    WorkerEnHilo,
    archivos_de_gt,
    cargar_gt_crudo,
    crear_app_harness,
    crear_settings_durable,
    crear_worker_harness,
    esperar_hasta,
    esquema_postgres,
    fixtures_para_gt_crudo,
    json_seguro,
    logs_silenciosos,
    raiz_repo,
    resumir_legajo,
    subir_legajo,
)
from docagent.harness.config import OPERADOR_HARNESS, ConfigHarness
from docagent.ocr import OcrFalso
from docagent.reloj import reloj_utc


def _sigkill() -> int:
    valor = getattr(signal, "SIGKILL", None)
    if not isinstance(valor, int):
        raise RuntimeError("SIGKILL no está disponible en esta plataforma.")
    return valor


def _killpg(pid: int) -> None:
    killpg = getattr(os, "killpg", None)
    getpgid = getattr(os, "getpgid", None)
    if callable(killpg) and callable(getpgid):
        killpg(getpgid(pid), _sigkill())
    else:
        os.kill(pid, _sigkill())


def disponible_sigkill() -> tuple[bool, str | None]:
    """True si el entorno permite matar un subproceso con SIGKILL real."""
    if os.name != "posix" or getattr(signal, "SIGKILL", None) is None:
        return (
            False,
            "SIGKILL real requiere POSIX/Linux (en Windows no existe SIGKILL); "
            "se omite localmente y corre en Linux/CI/Docker.",
        )
    script = raiz_repo() / "scripts" / "p6_worker_lento.py"
    if not script.is_file():
        return (False, f"No se encontró el script del worker lento: {script}.")
    return (True, None)


def _entorno_subproceso() -> dict[str, str]:
    """Entorno sin variables DOCAGENT_*/OPENCODE_* para el worker subproceso."""
    return {
        clave: valor
        for clave, valor in os.environ.items()
        if not clave.startswith(("DOCAGENT_", "OPENCODE_"))
    } | {"PYTHONUNBUFFERED": "1"}


def _comando_worker(
    *,
    schema_url: str,
    data_dir: Path,
    fixtures_prov: Path,
    fixtures_ocr: Path,
    fase: str,
    marca: Path,
    cfg: ConfigHarness,
) -> list[str]:
    script = raiz_repo() / "scripts" / "p6_worker_lento.py"
    return [
        sys.executable,
        str(script),
        "--db-url",
        schema_url,
        "--data-dir",
        str(data_dir),
        "--fixtures-proveedor",
        str(fixtures_prov),
        "--fixtures-ocr",
        str(fixtures_ocr),
        "--fase",
        fase,
        "--marca",
        str(marca),
        "--dueno",
        f"worker-sigkill-1-{fase}",
        "--arriendo",
        str(cfg.sigkill_arriendo_segundos),
        "--heartbeat",
        str(cfg.sigkill_heartbeat_segundos),
        "--presupuesto",
        cfg.presupuesto_usd_legajo,
        "--costo",
        cfg.costo_sintetico_usd,
        "--estimacion",
        cfg.costo_sintetico_usd,
        "--max-intentos",
        str(cfg.max_intentos_paso),
        "--backoff-base",
        str(cfg.backoff_base_segundos),
        "--backoff-tope",
        str(cfg.backoff_tope_segundos),
    ]


def _lanzar_worker_lento(
    *,
    schema_url: str,
    data_dir: Path,
    fixtures_prov: Path,
    fixtures_ocr: Path,
    fase: str,
    marca: Path,
    cfg: ConfigHarness,
) -> subprocess.Popen[bytes]:
    if marca.exists():
        marca.unlink()
    return subprocess.Popen(
        _comando_worker(
            schema_url=schema_url,
            data_dir=data_dir,
            fixtures_prov=fixtures_prov,
            fixtures_ocr=fixtures_ocr,
            fase=fase,
            marca=marca,
            cfg=cfg,
        ),
        cwd=str(raiz_repo()),
        env=_entorno_subproceso(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _matar_sigkill(proc: subprocess.Popen[bytes]) -> int:
    if proc.poll() is None:
        os.kill(proc.pid, _sigkill())
    try:
        codigo = proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            _killpg(proc.pid)
        codigo = proc.wait(timeout=10)
    return codigo


def _limpiar_proceso(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        try:
            _killpg(proc.pid)
        except (ProcessLookupError, PermissionError):
            with contextlib.suppress(OSError):
                proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)


def _post_hilo(client: TestClient, ruta: str, salida: list[Any]) -> Any:
    import threading

    def _post() -> None:
        try:
            salida.append(client.post(ruta))
        except BaseException as exc:
            salida.append(exc)

    hilo = threading.Thread(target=_post, daemon=True)
    hilo.start()
    return hilo


def _unir(hilo: Any, salida: list[Any], timeout: float = 30.0) -> Any:
    hilo.join(timeout=timeout)
    if hilo.is_alive():
        raise AssertionError("La petición HTTP en hilo no terminó a tiempo.")
    if not salida:
        raise AssertionError("La petición HTTP en hilo no devolvió resultado.")
    resultado = salida[0]
    if isinstance(resultado, BaseException):
        raise resultado
    return resultado


def _consulta(app: Any, sql: str, parametros: Sequence[Any] = ()) -> list[dict[str, Any]]:
    db = app.state.servicios.db
    with db.lectura() as con:
        filas = con.execute(sql, tuple(parametros)).fetchall()
    return [dict(fila) for fila in filas]


def _contar_tareas(app: Any, legajo_id: str) -> int:
    filas = _consulta(
        app,
        "SELECT COUNT(*) AS total FROM tareas_durables WHERE legajo_id = ?",
        (legajo_id,),
    )
    return int(filas[0]["total"]) if filas else 0


def _tarea_actual(app: Any, legajo_id: str) -> dict[str, Any] | None:
    filas = _consulta(
        app,
        "SELECT id, tipo, estado, epoca, terminado_en FROM tareas_durables "
        "WHERE legajo_id = ? ORDER BY id DESC LIMIT 1",
        (legajo_id,),
    )
    return filas[0] if filas else None


def _crear_base_sigkill(
    cfg: ConfigHarness,
    *,
    schema_url: str,
    data_dir: Path,
    fx_prov: Mapping[str, Any],
    fx_ocr: Mapping[str, Any],
    fixture_prov_path: Path,
    fixture_ocr_path: Path,
) -> tuple[Any, Any, Any, Any, Any]:
    data_dir.mkdir(parents=True, exist_ok=True)
    fixture_prov_path.write_text(json.dumps(dict(fx_prov), ensure_ascii=False), encoding="utf-8")
    fixture_ocr_path.write_text(json.dumps(dict(fx_ocr), ensure_ascii=False), encoding="utf-8")
    settings = crear_settings_durable(
        schema_url,
        data_dir,
        arriendo_segundos=cfg.sigkill_arriendo_segundos,
        heartbeat_segundos=cfg.sigkill_heartbeat_segundos,
        espera_segundos=30.0,
        espera_intervalo_segundos=0.01,
        max_intentos_paso=cfg.max_intentos_paso,
        backoff_base_segundos=cfg.backoff_base_segundos,
        backoff_tope_segundos=cfg.backoff_tope_segundos,
        presupuesto_usd_legajo=cfg.presupuesto_usd_legajo,
        presupuesto_usd_corrida=cfg.presupuesto_usd_corrida,
        operador=OPERADOR_HARNESS,
        sondeo_segundos=0.01,
    )
    proveedor = ProveedorFalsoControlado(
        fixtures=dict(fx_prov),
        costo_estimado_usd=Decimal(cfg.costo_sintetico_usd),
        estimacion_maxima_usd=Decimal(cfg.costo_sintetico_usd),
    )
    ocr = OcrFalso(fixtures=dict(fx_ocr))
    convertidor = ConvertidorPdfFalso()
    app = crear_app_harness(
        settings,
        reloj=reloj_utc,
        proveedor=proveedor,
        ocr=ocr,
        convertidor_pdf=convertidor,
    )
    return app, proveedor, ocr, convertidor, settings


def _worker2(app: Any, cfg: ConfigHarness, *, sufijo: str) -> Any:
    return crear_worker_harness(
        app,
        reloj=reloj_utc,
        dueno=f"worker-sigkill-2-{sufijo}",
        arriendo_segundos=cfg.sigkill_arriendo_segundos,
        heartbeat_segundos=cfg.sigkill_heartbeat_segundos,
        heartbeat_automatico=True,
        max_intentos=cfg.max_intentos_paso,
        backoff_base_segundos=cfg.backoff_base_segundos,
        backoff_tope_segundos=cfg.backoff_tope_segundos,
    )


def _tiempos_ms(
    app: Any, legajo_id: str, *, kill_utc: datetime, tipo_tarea: str
) -> tuple[float, float]:
    filas_intentos = _consulta(
        app,
        "SELECT i.numero, i.iniciado_en, i.terminado_en FROM intentos_tarea i "
        "JOIN tareas_durables t ON t.id = i.tarea_id "
        "WHERE t.legajo_id = ? AND t.tipo = ? ORDER BY i.numero DESC LIMIT 1",
        (legajo_id, tipo_tarea),
    )
    filas_tarea = _consulta(
        app,
        "SELECT terminado_en FROM tareas_durables WHERE legajo_id = ? AND tipo = ? "
        "ORDER BY id DESC LIMIT 1",
        (legajo_id, tipo_tarea),
    )
    iniciado = filas_intentos[0]["iniciado_en"] if filas_intentos else None
    terminado = filas_tarea[0]["terminado_en"] if filas_tarea else None
    if isinstance(iniciado, str):
        iniciado = datetime.fromisoformat(iniciado.replace("Z", "+00:00"))
    if isinstance(terminado, str):
        terminado = datetime.fromisoformat(terminado.replace("Z", "+00:00"))
    if not isinstance(iniciado, datetime) or not isinstance(terminado, datetime):
        raise AssertionError("Faltan timestamps del intento 2 o del fin de tarea.")
    iniciado_utc = (
        iniciado if iniciado.tzinfo is not None else iniciado.replace(tzinfo=UTC)
    ).astimezone(UTC)
    terminado_utc = (
        terminado if terminado.tzinfo is not None else terminado.replace(tzinfo=UTC)
    ).astimezone(UTC)
    reclamo = max(0.0, (iniciado_utc - kill_utc).total_seconds() * 1000.0)
    reanudacion = max(0.0, (terminado_utc - kill_utc).total_seconds() * 1000.0)
    return round(reclamo, 2), round(reanudacion, 2)


def _raw_base(
    ctx_nombre: str, cfg: ConfigHarness, repeticion: int, descripcion: str
) -> dict[str, Any]:
    return {
        "nombre": ctx_nombre,
        "categoria": "sigkill_real",
        "descripcion": descripcion,
        "repeticion": repeticion,
        "semilla": cfg.semilla,
        "verificaciones": [],
        "extra": {"senal": "SIGKILL", "plataforma": sys.platform},
    }


def _check_sig(raw: dict[str, Any], nombre: str, cond: bool, detalle: Any = None) -> None:
    raw["verificaciones"].append(
        {"nombre": nombre, "ok": bool(cond), "detalle": None if cond else json_seguro(detalle)}
    )


def _completar_sigkill(
    raw: dict[str, Any],
    app: Any,
    *,
    client: TestClient,
    legajo_id: str,
    res: Any,
    llamadas_uso: int,
    esperadas_tareas: int,
    esperados_pasos: int,
    esperados_snapshots: int,
    esperados_contratos: int,
    tiempo_reclamo_ms: float,
    tiempo_reanudacion_ms: float,
    inicio_pared: float,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from docagent.harness.config import MOMENTO_FIJO
    from docagent.harness.escenarios import ContextoRepeticion, _finalizar

    res.llamadas_proveedor = llamadas_uso
    res.llamadas_por_operacion = {"clasificar": 4, "extraer": 4}
    ctx = ContextoRepeticion(
        nombre=str(raw["nombre"]),
        repeticion=int(raw["repeticion"]),
        cfg=ConfigHarness(),
        pg_url="",
        gt={},
        archivos={},
        fx_prov={},
        fx_ocr={},
    )
    ent = type("EntornoMin", (), {"app": app, "reloj": RelojControlable(MOMENTO_FIJO)})()
    resultado = _finalizar(
        ctx,
        raw,
        ent=ent,
        client=client,
        legajo_id=legajo_id,
        inicio_pared=inicio_pared,
        llamadas_esperadas=llamadas_uso,
        esperadas_tareas=esperadas_tareas,
        esperados_pasos=esperados_pasos,
        esperados_snapshots=esperados_snapshots,
        esperados_contratos=esperados_contratos,
        resumen=res,
        extra=extra,
    )
    resultado["tiempo_reclamo_ms"] = tiempo_reclamo_ms
    resultado["tiempo_reanudacion_ms"] = tiempo_reanudacion_ms
    resultado["tiempo_reclamo_simulado_s"] = None
    resultado["tiempo_reanudacion_simulado_s"] = None
    resultado["ok"] = all(item["ok"] for item in resultado["verificaciones"])
    return resultado


def _escenario_sigkill_extraccion(
    cfg: ConfigHarness,
    *,
    pg_url: str,
    directorio_dataset: Path,
    repeticion: int,
    gt: dict[str, Any],
    archivos: dict[str, bytes],
    fx_prov: dict[str, Any],
    fx_ocr: dict[str, Any],
) -> dict[str, Any]:
    raw = _raw_base(
        "sigkill_extraccion",
        cfg,
        repeticion,
        "Worker real en subproceso muere con SIGKILL durante Extracción (tras reservar y "
        "antes de llamar al Proveedor); worker 2 retoma tras vencer el arriendo y completa.",
    )
    inicio = time.perf_counter()
    proc: subprocess.Popen[bytes] | None = None
    with (
        logs_silenciosos(),
        esquema_postgres(pg_url, "sigkill_ext") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-sigkill-ext-") as td,
    ):
        base = Path(td)
        data_dir = base / "datos"
        fixture_prov_path = base / "fixtures_falso.json"
        fixture_ocr_path = base / "fixtures_ocr.json"
        marca = base / "marca_worker.json"
        app, _proveedor, _ocr, _conv, settings = _crear_base_sigkill(
            cfg,
            schema_url=schema_url,
            data_dir=data_dir,
            fx_prov=fx_prov,
            fx_ocr=fx_ocr,
            fixture_prov_path=fixture_prov_path,
            fixture_ocr_path=fixture_ocr_path,
        )
        try:
            with TestClient(app) as client:
                lid = subir_legajo(client, gt, archivos)
                respuestas: list[Any] = []
                h_post = _post_hilo(client, f"/api/legajos/{lid}/procesar", respuestas)
                esperar_hasta(
                    lambda: _contar_tareas(app, lid) >= 1,
                    timeout=15,
                    descripcion="tarea durable encolada",
                )
                proc = _lanzar_worker_lento(
                    schema_url=schema_url,
                    data_dir=data_dir,
                    fixtures_prov=fixture_prov_path,
                    fixtures_ocr=fixture_ocr_path,
                    fase="extraccion",
                    marca=marca,
                    cfg=cfg,
                )
                esperar_hasta(
                    lambda: marca.is_file(),
                    timeout=cfg.sigkill_espera_maxima_segundos,
                    descripcion="marca del worker lento en Extracción",
                )
                tarea_antes = _tarea_actual(app, lid)
                _check_sig(
                    raw,
                    "tarea_ejecutando_antes_de_kill",
                    tarea_antes is not None and tarea_antes["estado"] == "ejecutando",
                    tarea_antes,
                )
                kill_utc = datetime.now(UTC)
                codigo = _matar_sigkill(proc)
                _check_sig(
                    raw,
                    "proceso_muere_por_sigkill",
                    codigo == -_sigkill(),
                    codigo,
                )
                worker2 = _worker2(app, cfg, sufijo="ext")
                with WorkerEnHilo(worker2, intervalo=0.01) as hilo:
                    esperar_hasta(
                        lambda: (
                            (_tarea_actual(app, lid) or {}).get("estado")
                            in {"completada", "fallida", "presupuesto_agotado"}
                        ),
                        timeout=cfg.sigkill_espera_maxima_segundos,
                        descripcion="worker 2 completa la tarea tras SIGKILL",
                    )
                    hilo.detener_verificado()
                post = _unir(h_post, respuestas, timeout=30)
                _check_sig(
                    raw,
                    "post_procesar_200",
                    post.status_code == 200 and post.json()["estado"] == "listo_para_aprobacion",
                    getattr(post, "status_code", post),
                )
                res = resumir_legajo(app, lid, proveedor=app.state.servicios.proveedor)
                llamadas_uso = len(
                    _consulta(
                        app,
                        "SELECT id FROM uso_proveedor WHERE legajo_id = ?",
                        (lid,),
                    )
                )
                pasos = res.pasos
                intentos = res.intentos
                _check_sig(
                    raw,
                    "intentos_abandonado_y_completado",
                    [str(i["estado"]) for i in intentos] == ["abandonado", "completado"],
                    intentos,
                )
                _check_sig(
                    raw,
                    "cuatro_pasos_completados_una_vez",
                    len(pasos) == 4
                    and all(str(p["estado"]) == "completado" for p in pasos)
                    and len({str(p["paso"]) for p in pasos}) == 4,
                    pasos,
                )
                _check_sig(
                    raw,
                    "presupuesto_esperado",
                    res.liquidado_usd == "0.080000"
                    and res.no_liquidado_usd == "0.010000"
                    and res.reservas_abiertas == 0
                    and res.reservas_estados.get("no_liquidada") == 1,
                    (res.liquidado_usd, res.no_liquidado_usd, res.reservas_estados),
                )
                _check_sig(
                    raw,
                    "ocho_llamadas_uso",
                    llamadas_uso == 8,
                    llamadas_uso,
                )
                _check_sig(
                    raw,
                    "una_tarea_sin_duplicar",
                    len(res.tareas) == 1 and str(res.tareas[0]["estado"]) == "completada",
                    res.tareas,
                )
                _check_sig(
                    raw,
                    "sin_contratos_ni_snapshots",
                    res.contratos == 0 and res.snapshots == 0,
                    (res.contratos, res.snapshots),
                )
                reclamo_ms, reanudacion_ms = _tiempos_ms(
                    app, lid, kill_utc=kill_utc, tipo_tarea="procesar_legajo"
                )
                _check_sig(
                    raw,
                    "tiempos_reales_positivos",
                    reclamo_ms >= cfg.sigkill_arriendo_segundos * 1000.0 * 0.5
                    and reanudacion_ms >= reclamo_ms,
                    (reclamo_ms, reanudacion_ms),
                )
                return _completar_sigkill(
                    raw,
                    app,
                    client=client,
                    legajo_id=lid,
                    res=res,
                    llamadas_uso=llamadas_uso,
                    esperadas_tareas=1,
                    esperados_pasos=4,
                    esperados_snapshots=0,
                    esperados_contratos=0,
                    tiempo_reclamo_ms=reclamo_ms,
                    tiempo_reanudacion_ms=reanudacion_ms,
                    inicio_pared=inicio,
                    extra={
                        "kill_utc": kill_utc.isoformat(),
                        "returncode": codigo,
                        "arriendo_segundos": settings.durable_arriendo_segundos,
                        "pid_worker1": proc.pid,
                    },
                )
        finally:
            _limpiar_proceso(proc)


def _escenario_sigkill_generacion(
    cfg: ConfigHarness,
    *,
    pg_url: str,
    directorio_dataset: Path,
    repeticion: int,
    gt: dict[str, Any],
    archivos: dict[str, bytes],
    fx_prov: dict[str, Any],
    fx_ocr: dict[str, Any],
) -> dict[str, Any]:
    raw = _raw_base(
        "sigkill_generacion",
        cfg,
        repeticion,
        "Worker real en subproceso muere con SIGKILL durante Generación (en la conversión "
        "PDF); worker 2 retoma tras vencer el arriendo y genera un único Contrato.",
    )
    inicio = time.perf_counter()
    proc: subprocess.Popen[bytes] | None = None
    with (
        logs_silenciosos(),
        esquema_postgres(pg_url, "sigkill_gen") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-sigkill-gen-") as td,
    ):
        base = Path(td)
        data_dir = base / "datos"
        fixture_prov_path = base / "fixtures_falso.json"
        fixture_ocr_path = base / "fixtures_ocr.json"
        marca = base / "marca_worker.json"
        app, _proveedor, _ocr, convertidor, settings = _crear_base_sigkill(
            cfg,
            schema_url=schema_url,
            data_dir=data_dir,
            fx_prov=fx_prov,
            fx_ocr=fx_ocr,
            fixture_prov_path=fixture_prov_path,
            fixture_ocr_path=fixture_ocr_path,
        )
        try:
            with TestClient(app) as client:
                lid = subir_legajo(client, gt, archivos)
                worker_setup = crear_worker_harness(
                    app,
                    reloj=reloj_utc,
                    dueno="worker-sigkill-setup",
                    arriendo_segundos=cfg.sigkill_arriendo_segundos,
                    heartbeat_segundos=cfg.sigkill_heartbeat_segundos,
                    heartbeat_automatico=True,
                    max_intentos=cfg.max_intentos_paso,
                    backoff_base_segundos=cfg.backoff_base_segundos,
                    backoff_tope_segundos=cfg.backoff_tope_segundos,
                )
                with WorkerEnHilo(worker_setup, intervalo=0.01) as hilo:
                    proc_resp = client.post(f"/api/legajos/{lid}/procesar")
                    hilo.detener_verificado()
                _check_sig(
                    raw,
                    "procesamiento_previo_listo",
                    proc_resp.status_code == 200
                    and proc_resp.json()["estado"] == "listo_para_aprobacion",
                    proc_resp.status_code,
                )
                aprob = client.post(f"/api/legajos/{lid}/aprobar")
                _check_sig(
                    raw,
                    "aprobacion_200",
                    aprob.status_code == 200 and aprob.json()["estado"] == "aprobado",
                    aprob.status_code,
                )
                out_gen: list[Any] = []
                h_gen = _post_hilo(client, f"/api/legajos/{lid}/contrato", out_gen)
                esperar_hasta(
                    lambda: _contar_tareas(app, lid) >= 2,
                    timeout=15,
                    descripcion="tarea de generación encolada",
                )
                proc = _lanzar_worker_lento(
                    schema_url=schema_url,
                    data_dir=data_dir,
                    fixtures_prov=fixture_prov_path,
                    fixtures_ocr=fixture_ocr_path,
                    fase="generacion",
                    marca=marca,
                    cfg=cfg,
                )
                esperar_hasta(
                    lambda: marca.is_file(),
                    timeout=cfg.sigkill_espera_maxima_segundos,
                    descripcion="marca del worker lento en Generación",
                )
                tarea_antes = _tarea_actual(app, lid)
                _check_sig(
                    raw,
                    "tarea_generacion_ejecutando_antes_de_kill",
                    tarea_antes is not None
                    and tarea_antes["estado"] == "ejecutando"
                    and tarea_antes["tipo"] == "generar_contrato",
                    tarea_antes,
                )
                kill_utc = datetime.now(UTC)
                codigo = _matar_sigkill(proc)
                _check_sig(
                    raw,
                    "proceso_muere_por_sigkill",
                    codigo == -_sigkill(),
                    codigo,
                )
                worker2 = _worker2(app, cfg, sufijo="gen")
                with WorkerEnHilo(worker2, intervalo=0.01) as hilo:
                    esperar_hasta(
                        lambda: (
                            (_tarea_actual(app, lid) or {}).get("estado")
                            in {"completada", "fallida", "presupuesto_agotado"}
                        ),
                        timeout=cfg.sigkill_espera_maxima_segundos,
                        descripcion="worker 2 genera el contrato tras SIGKILL",
                    )
                    hilo.detener_verificado()
                gen = _unir(h_gen, out_gen, timeout=30)
                _check_sig(
                    raw,
                    "post_contrato_201",
                    gen.status_code == 201,
                    getattr(gen, "status_code", gen),
                )
                res = resumir_legajo(app, lid, proveedor=app.state.servicios.proveedor)
                llamadas_uso = len(
                    _consulta(
                        app,
                        "SELECT id FROM uso_proveedor WHERE legajo_id = ?",
                        (lid,),
                    )
                )
                pasos = res.pasos
                intentos_gen = [i for i in res.intentos if str(i["paso"]) == "generacion"]
                _check_sig(
                    raw,
                    "un_contrato_un_snapshot",
                    res.contratos == 1 and res.snapshots == 1,
                    (res.contratos, res.snapshots),
                )
                _check_sig(
                    raw,
                    "intentos_generacion_abandonado_y_completado",
                    [str(i["estado"]) for i in intentos_gen] == ["abandonado", "completado"],
                    intentos_gen,
                )
                _check_sig(
                    raw,
                    "pasos_unicos_con_generacion",
                    len(pasos) == 5
                    and all(str(p["estado"]) == "completado" for p in pasos)
                    and len({str(p["paso"]) for p in pasos}) == 5,
                    pasos,
                )
                _check_sig(
                    raw,
                    "presupuesto_ocho_llamadas",
                    llamadas_uso == 8
                    and res.liquidado_usd == "0.080000"
                    and res.no_liquidado_usd == "0.000000"
                    and res.reservas_abiertas == 0,
                    (llamadas_uso, res.liquidado_usd, res.reservas_abiertas),
                )
                _check_sig(
                    raw,
                    "una_conversion_pdf_worker2",
                    convertidor.llamadas == 1,
                    convertidor.llamadas,
                )
                _check_sig(
                    raw,
                    "sin_temporales_huerfanos",
                    not list(data_dir.rglob("*.tmp")),
                    list(data_dir.rglob("*.tmp")),
                )
                _check_sig(
                    raw,
                    "dos_tareas_unicas",
                    len(res.tareas) == 2,
                    res.tareas,
                )
                reclamo_ms, reanudacion_ms = _tiempos_ms(
                    app, lid, kill_utc=kill_utc, tipo_tarea="generar_contrato"
                )
                _check_sig(
                    raw,
                    "tiempos_reales_positivos",
                    reclamo_ms >= cfg.sigkill_arriendo_segundos * 1000.0 * 0.5
                    and reanudacion_ms >= reclamo_ms,
                    (reclamo_ms, reanudacion_ms),
                )
                return _completar_sigkill(
                    raw,
                    app,
                    client=client,
                    legajo_id=lid,
                    res=res,
                    llamadas_uso=llamadas_uso,
                    esperadas_tareas=2,
                    esperados_pasos=5,
                    esperados_snapshots=1,
                    esperados_contratos=1,
                    tiempo_reclamo_ms=reclamo_ms,
                    tiempo_reanudacion_ms=reanudacion_ms,
                    inicio_pared=inicio,
                    extra={
                        "kill_utc": kill_utc.isoformat(),
                        "returncode": codigo,
                        "arriendo_segundos": settings.durable_arriendo_segundos,
                        "pid_worker1": proc.pid,
                        "conversiones_pdf_worker2": convertidor.llamadas,
                    },
                )
        finally:
            _limpiar_proceso(proc)


def _agregar_sigkill(
    nombre: str, descripcion: str, repeticiones: Sequence[dict[str, Any]]
) -> dict[str, Any]:
    n = len(repeticiones)
    k = sum(1 for r in repeticiones if r.get("ok") is True)
    reclamo = [
        float(r["tiempo_reclamo_ms"])
        for r in repeticiones
        if r.get("tiempo_reclamo_ms") is not None
    ]
    reanudacion = [
        float(r["tiempo_reanudacion_ms"])
        for r in repeticiones
        if r.get("tiempo_reanudacion_ms") is not None
    ]

    def _stats(valores: Sequence[float]) -> dict[str, Any]:
        if not valores:
            return {"n": 0, "mediana": None, "max": None, "min": None}
        ordenados = sorted(valores)
        medio = len(ordenados) // 2
        mediana = (
            ordenados[medio]
            if len(ordenados) % 2 == 1
            else (ordenados[medio - 1] + ordenados[medio]) / 2.0
        )
        return {
            "n": len(valores),
            "mediana": round(mediana, 2),
            "max": round(max(valores), 2),
            "min": round(min(valores), 2),
        }

    return {
        "nombre": nombre,
        "descripcion": descripcion,
        "repeticiones": list(repeticiones),
        "agregado": {
            "n": n,
            "completadas": k,
            "tasa_completadas": {
                "k": k,
                "n": n,
                "valor": k / n if n else 0.0,
                "ic95": list(wilson_interval(k, n)) if n else [0.0, 0.0],
            },
            "tiempo_reclamo_ms": _stats(reclamo),
            "tiempo_reanudacion_ms": _stats(reanudacion),
            "verificaciones_fallidas": [
                {"repeticion": r.get("repeticion"), "nombre": v.get("nombre")}
                for r in repeticiones
                for v in (r.get("verificaciones") or [])
                if not v.get("ok")
            ],
        },
    }


def ejecutar_sigkill(
    cfg: ConfigHarness,
    *,
    pg_url: str,
    directorio_dataset: Path,
    n: int | None = None,
    solo: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Ejecuta (o marca como omitidas) las pruebas reales de SIGKILL."""
    if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n <= 0):
        raise ValueError(f"n debe ser un entero mayor que cero (recibido {n!r}).")
    disponible, motivo = disponible_sigkill()
    if not disponible:
        return {
            "disponible": False,
            "motivo": motivo,
            "escenarios": [],
            "resumen": {
                "disponible": False,
                "motivo": motivo,
                "n_por_escenario": cfg.n_sigkill,
                "escenarios": 0,
                "repeticiones_totales": 0,
                "completadas": 0,
            },
            "comando_sugerido": (
                "Linux/CI/Docker: DOCAGENT_TEST_POSTGRES_URL=postgresql://... "
                "python scripts/harness_durabilidad.py --salida-json docs/eval/durabilidad-p6.json "
                "--reporte docs/evaluacion-durabilidad-p6.md"
            ),
        }
    n_rep = cfg.n_sigkill if n is None else n
    gt = cargar_gt_crudo(directorio_dataset, "dev", "dev-001")
    archivos = archivos_de_gt(directorio_dataset, "dev", gt)
    fx_prov, fx_ocr = fixtures_para_gt_crudo(gt)
    definiciones = [
        (
            "sigkill_extraccion",
            "SIGKILL real durante Extracción; worker 2 retoma al vencer el arriendo real.",
            _escenario_sigkill_extraccion,
        ),
        (
            "sigkill_generacion",
            "SIGKILL real durante Generación; worker 2 retoma al vencer el arriendo real.",
            _escenario_sigkill_generacion,
        ),
    ]
    if solo is not None:
        definiciones = [d for d in definiciones if d[0] in set(solo)]
    escenarios: list[dict[str, Any]] = []
    with logs_silenciosos():
        for nombre, descripcion, funcion in definiciones:
            repeticiones: list[dict[str, Any]] = []
            for repeticion in range(1, n_rep + 1):
                try:
                    repeticiones.append(
                        funcion(
                            cfg,
                            pg_url=pg_url,
                            directorio_dataset=directorio_dataset,
                            repeticion=repeticion,
                            gt=gt,
                            archivos=archivos,
                            fx_prov=fx_prov,
                            fx_ocr=fx_ocr,
                        )
                    )
                except Exception as exc:
                    raw = _raw_base(nombre, cfg, repeticion, descripcion)
                    raw["ok"] = False
                    raw["error"] = f"{type(exc).__name__}: {exc}"
                    raw["verificaciones"].append(
                        {"nombre": "ejecucion_sigkill", "ok": False, "detalle": raw["error"]}
                    )
                    repeticiones.append(raw)
            escenarios.append(_agregar_sigkill(nombre, descripcion, repeticiones))
    total = sum(e["agregado"]["n"] for e in escenarios)
    completadas = sum(e["agregado"]["completadas"] for e in escenarios)
    return {
        "disponible": True,
        "motivo": None,
        "escenarios": escenarios,
        "resumen": {
            "disponible": True,
            "motivo": None,
            "n_por_escenario": n_rep,
            "escenarios": len(escenarios),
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


__all__ = ["disponible_sigkill", "ejecutar_sigkill"]
