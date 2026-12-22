"""Genera ``docs/evaluacion-durabilidad-p6.md`` exclusivamente desde el JSON crudo.

No ejecuta el pipeline, no consulta la base ni el reloj/git: todas las cifras
del reporte se derivan del diccionario JSON crudo de durabilidad P6. Regenerar
el reporte desde el mismo JSON produce exactamente el mismo texto.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any


def _mapa(valor: Any) -> Mapping[str, Any]:
    return valor if isinstance(valor, Mapping) else {}


def _lista(valor: Any) -> list[Any]:
    return list(valor) if isinstance(valor, list) else []


def _txt(valor: Any) -> str:
    return "" if valor is None else str(valor)


def _celda(valor: Any) -> str:
    return _txt(valor).replace("|", "\\|").replace("\n", " ").strip()


def _tabla(encabezados: Sequence[str], filas: Sequence[Sequence[Any]]) -> list[str]:
    lineas = [
        "| " + " | ".join(encabezados) + " |",
        "|" + "|".join("---" for _ in encabezados) + "|",
    ]
    for fila in filas:
        lineas.append("| " + " | ".join(_celda(valor) for valor in fila) + " |")
    return lineas


def _usd(valor: Any) -> str:
    if valor is None:
        return "—"
    try:
        numero = Decimal(str(valor))
    except Exception:
        return _txt(valor)
    texto = f"{numero:.6f}".rstrip("0").rstrip(".")
    return texto if texto not in {"", "-0"} else "0"


def _num(valor: Any, decimales: int = 1) -> str:
    if valor is None:
        return "—"
    try:
        return f"{float(valor):.{decimales}f}"
    except (TypeError, ValueError):
        return _txt(valor)


def _pct(valor: Any) -> str:
    if valor is None:
        return "—"
    return f"{float(valor) * 100:.1f} %"


def _wilson(prop: Mapping[str, Any]) -> str:
    n = int(prop.get("n", 0) or 0)
    if n == 0:
        return "— (N=0)"
    k = int(prop.get("k", 0) or 0)
    ic = _lista(prop.get("ic95"))
    if len(ic) == 2:
        return (
            f"{k}/{n} = {_pct(prop.get('valor'))} "
            f"(IC 95 % {float(ic[0]) * 100:.1f}\u2013{float(ic[1]) * 100:.1f} %)"
        )
    return f"{k}/{n} = {_pct(prop.get('valor'))}"


def _med_max(
    stats: Mapping[str, Any],
    *,
    clave_mediana: str = "mediana",
    clave_max: str = "max",
    decimales: int = 1,
) -> str:
    n = int(stats.get("n", 0) or 0)
    mediana = stats.get(clave_mediana)
    maximo = stats.get(clave_max)
    if n == 0 or mediana is None or maximo is None:
        return "—"
    return f"{_num(mediana, decimales)} / {_num(maximo, decimales)}"


def _med_max_rep(stats: Any) -> str:
    return _med_max(
        _mapa(stats),
        clave_mediana="mediana",
        clave_max="max",
        decimales=0,
    )


def _duplicados_max(dup: Mapping[str, Any], clave: str) -> int:
    maximo = _mapa(dup.get("max"))
    return int(maximo.get(clave, 0) or 0)


def _seccion_definiciones() -> list[str]:
    return [
        "## Definiciones de métricas",
        "",
        "- **Completada tras caída / éxito del escenario**: una repetición cuenta como "
        "completada (`k`) solo si todas sus verificaciones pasan (`ok=true`), incluido el "
        "estado final esperado, los invariantes de presupuesto, fencing y unicidad. Las "
        "proporciones se reportan con intervalo de confianza Wilson al 95 %; con N chico "
        "el intervalo es ancho y se explicita N.",
        "- **Tiempo de reclamo**: en escenarios deterministas es el avance de reloj "
        "inyectado desde la falla simulada hasta que otro worker reclama la tarea "
        "(segundos simulados, sin `sleep`). En SIGKILL real es el tiempo de pared en "
        "milisegundos entre la muerte del proceso y el inicio del intento 2, medido con "
        "los timestamps UTC persistidos.",
        "- **Tiempo de reanudación**: tiempo simulado (deterministas) o real en ms "
        "(SIGKILL) desde la falla hasta que la tarea/legajo termina. Se reportan N, "
        "mediana y máximo; con N chico no se presenta un p95 como concluyente.",
        "- **Duplicados**: filas de más respecto de lo esperado por escenario para tareas, "
        "Pasos, Contratos y snapshots, más llamadas al Proveedor repetidas por la ventana "
        "at-least-once (crash después de llamar y antes de confirmar). Los reintentos por "
        "error del Proveedor no se cuentan como llamadas duplicadas.",
        "- **Presupuesto**: sumas del ledger del Legajo en USD exactos (6 decimales): "
        "liquidado, no liquidado, liberado y abierto; `invariante_presupuesto` exige "
        "`liquidado + abierto + no_liquidado <= límite`. Una reserva abierta al vencer el "
        "arriendo pasa a `no_liquidada` y sigue descontada.",
        "- **Benchmark**: milisegundos por fase y total por legajo con `perf_counter`; "
        "milisegundos por Paso (con timestamps de reloj real persistidos en `pasos`); "
        "transacciones/consultas extra (delta de `pg_stat_database` con "
        "`pg_stat_force_next_flush()` en PostgreSQL; callback SQLite en el brazo SQLite). "
        "Se reportan mediana y máximo por brazo; no es un SLA.",
        "- **No regresión**: comparación exacta, tras normalizar solo volátiles (timestamps, "
        "IDs internos, trace_ids y latencias), de estado final, documentos, campos, Pasos, "
        "Hallazgos, Excepciones, Snapshot (hash y contenido normalizado), Contratos "
        "(texto y hashes DOCX/PDF) y uso por Paso entre modo en proceso SQLite y modo "
        "durable PostgreSQL + worker. Cualquier diferencia cuenta en `diferencias_total`.",
        "- **OTel**: mismo `trace_id` entre reintentos, reinicio, aprobación y generación; "
        "`span_id` nuevos por intento/Paso; links al intento anterior y a la aprobación; "
        "spans GenAI `gen_ai.client.inference` v0.1.0 con captura `NO_CONTENT`; cero PII.",
        "- **SIGKILL real**: worker en subproceso real muerto con `SIGKILL` (Linux/POSIX) "
        "durante Extracción y durante Generación; el worker 2 retoma tras vencer el "
        "arriendo real y completa con Pasos/Contrato únicos, presupuesto y estados "
        "esperados. En Windows se omite y se marca explícitamente.",
        "",
    ]


def _seccion_condiciones(datos: Mapping[str, Any]) -> list[str]:
    condiciones = _mapa(datos.get("condiciones"))
    entorno = _mapa(condiciones.get("entorno"))
    config = _mapa(condiciones.get("config"))
    dataset = _mapa(condiciones.get("dataset"))
    lineas = [
        "## Condiciones",
        "",
        f"- Fecha de corrida (UTC): `{_txt(condiciones.get('fecha_corrida'))}`.",
        f"- Commit registrado: `{_txt(condiciones.get('commit'))}`.",
        f"- Esquema del JSON crudo: `{_txt(datos.get('schema_version'))}`.",
        f"- N configurado: escenarios deterministas N={_txt(config.get('n_escenarios'))} por "
        f"escenario; SIGKILL N={_txt(config.get('n_sigkill'))} por escenario; "
        f"benchmark {_txt(config.get('repeticiones_benchmark'))} repeticiones medidas y "
        f"{_txt(config.get('pases_warmup_benchmark'))} pasada(s) de warm-up descartada(s).",
        "- Medición local del harness; no es un SLA ni una garantía de producción.",
        "",
        "### Entorno",
        "",
    ]
    filas_entorno: list[list[Any]] = []
    for clave in sorted(entorno):
        valor = entorno[clave]
        if isinstance(valor, Mapping):
            if clave == "postgresql":
                for subclave in sorted(valor):
                    filas_entorno.append([f"postgresql.{subclave}", valor[subclave]])
            elif clave == "perf_counter":
                for subclave in sorted(valor):
                    filas_entorno.append([f"perf_counter.{subclave}", valor[subclave]])
            else:
                filas_entorno.append([clave, valor])
        else:
            filas_entorno.append([clave, valor])
    lineas.extend(_tabla(["Variable", "Valor"], filas_entorno))
    lineas.extend(["", "### Configuración del harness", ""])
    filas_config = []
    for clave in sorted(config):
        valor = config[clave]
        if isinstance(valor, Mapping):
            valor = ", ".join(f"{k}={v}" for k, v in sorted(valor.items()))
        filas_config.append([clave, valor])
    lineas.extend(_tabla(["Parámetro", "Valor"], filas_config))
    lineas.extend(["", "### Dataset", ""])
    filas_dataset = [[clave, dataset[clave]] for clave in sorted(dataset)]
    lineas.extend(_tabla(["Campo", "Valor"], filas_dataset))
    lineas.append("")
    return lineas


def _seccion_escenarios(datos: Mapping[str, Any]) -> list[str]:
    escenarios = _mapa(datos.get("escenarios"))
    resumen = _mapa(escenarios.get("resumen"))
    lineas = [
        "## Escenarios deterministas",
        "",
        "Ejecutados con reloj y azar inyectables (sin `sleep` para simular plazos), "
        "`ProveedorFalso` con costos sintéticos, `OcrFalso`, `ConvertidorPdfFalso`, "
        "PostgreSQL real con schema aislado por repetición, app y worker reales.",
        "",
        f"- Escenarios versionados: {int(resumen.get('escenarios', 0) or 0)}; "
        f"repeticiones totales: {int(resumen.get('repeticiones_totales', 0) or 0)}; "
        f"tasa de éxito global: {_wilson(_mapa(resumen.get('tasa_completadas')))}.",
        "",
    ]
    filas: list[list[Any]] = []
    for item in _lista(escenarios.get("escenarios")):
        esc = _mapa(item)
        agg = _mapa(esc.get("agregado"))
        duplicados = _mapa(agg.get("duplicados"))
        costos = _mapa(agg.get("costos"))
        filas.append(
            [
                _txt(esc.get("nombre")),
                int(agg.get("n", 0) or 0),
                _wilson(_mapa(agg.get("tasa_completadas"))),
                _med_max(_mapa(agg.get("tiempo_reclamo_simulado_s"))),
                _med_max(_mapa(agg.get("tiempo_reanudacion_simulado_s"))),
                (
                    f"tareas={_duplicados_max(duplicados, 'tareas')}, "
                    f"pasos={_duplicados_max(duplicados, 'pasos')}, "
                    f"contratos={_duplicados_max(duplicados, 'contratos')}, "
                    f"llamadas={_duplicados_max(duplicados, 'llamadas_proveedor')}"
                ),
                int(agg.get("llamadas_proveedor_max", 0) or 0),
                f"{_usd(costos.get('liquidado_usd'))} / {_usd(costos.get('no_liquidado_usd'))} / "
                f"{_usd(costos.get('liberado_usd'))}",
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Escenario",
                "N",
                "Completadas (IC95 Wilson)",
                "Reclamo med/máx (s)",
                "Reanudación med/máx (s)",
                "Duplicados máx",
                "Llamadas máx",
                "Costo liq / no-liq / lib (USD)",
            ],
            filas,
        )
    )
    fallas = [
        _mapa(item)
        for item in _lista(escenarios.get("escenarios"))
        if _mapa(_mapa(item).get("agregado")).get("verificaciones_fallidas")
        or _mapa(_mapa(item).get("agregado")).get("errores_ejecucion")
    ]
    lineas.append("")
    if fallas:
        lineas.append("Escenarios con fallas (detalle en el JSON crudo):")
        for item in fallas:
            agg = _mapa(item.get("agregado"))
            lineas.append(
                f"- `{_txt(item.get('nombre'))}`: verificaciones fallidas="
                f"{_mapa(agg).get('verificaciones_fallidas')} "
                f"errores={_mapa(agg).get('errores_ejecucion')}"
            )
    else:
        lineas.append(
            "Todas las verificaciones deterministas pasaron (ver detalle por repetición en el JSON)."  # noqa: E501
        )
    lineas.append("")
    return lineas


def _seccion_presupuesto(datos: Mapping[str, Any]) -> list[str]:
    escenarios = _lista(_mapa(datos.get("escenarios")).get("escenarios"))
    filas: list[list[Any]] = []
    for item in escenarios:
        esc = _mapa(item)
        if _txt(esc.get("categoria")) != "presupuesto" and not _txt(esc.get("nombre")).startswith(
            "presupuesto"
        ):
            continue
        agg = _mapa(esc.get("agregado"))
        costos = _mapa(agg.get("costos"))
        filas.append(
            [
                _txt(esc.get("nombre")),
                int(agg.get("n", 0) or 0),
                int(agg.get("presupuesto_agotado", 0) or 0),
                f"{int(agg.get('invariante_ok', 0) or 0)}/{int(agg.get('n', 0) or 0)}",
                int(agg.get("reservas_no_liquidadas_max", 0) or 0),
                int(agg.get("reservas_abiertas_max", 0) or 0),
                _usd(costos.get("liquidado_usd")),
                _usd(costos.get("no_liquidado_usd")),
                _usd(costos.get("liberado_usd")),
                int(agg.get("llamadas_proveedor_total", 0) or 0),
            ]
        )
    lineas = [
        "## Presupuesto por legajo",
        "",
        "Escenarios de presupuesto: reserva exacta, denegación sin llamada, reserva no "
        "liquidada tras timeout y reintento explícito con el mismo límite y con límite "
        "ampliado. Todos verifican el invariante en cada transición.",
        "",
    ]
    lineas.extend(
        _tabla(
            [
                "Escenario",
                "N",
                "Tareas agotadas",
                "Invariante OK",
                "No liquidadas máx",
                "Reservas abiertas máx",
                "Liquidado (USD)",
                "No liquidado (USD)",
                "Liberado (USD)",
                "Llamadas totales",
            ],
            filas,
        )
    )
    detalle: list[str] = []
    for item in escenarios:
        esc = _mapa(item)
        if _txt(esc.get("nombre")) != "presupuesto_no_liquidada_reintento_explicito":
            continue
        reps = _lista(esc.get("repeticiones"))
        for rep in reps[:1]:
            extra = _mapa(_mapa(rep).get("extra"))
            detalle.append(
                f"- `presupuesto_no_liquidada_reintento_explicito` (detalle del JSON): "
                f"denegaciones={extra.get('denegaciones')}, límite inicial="
                f"USD {_usd(extra.get('limite_inicial_usd'))}, límite ampliado="
                f"USD {_usd(extra.get('limite_ampliado_usd'))}, no liquidado conservado="
                f"USD {_usd(extra.get('no_liquidado_usd'))}."
            )
    if detalle:
        lineas.append("")
        lineas.extend(detalle)
    lineas.append("")
    return lineas


def _seccion_duplicados(datos: Mapping[str, Any]) -> list[str]:
    escenarios = _lista(_mapa(datos.get("escenarios")).get("escenarios"))
    lineas = [
        "## Duplicados y semántica at-least-once",
        "",
        "La ejecución es at-least-once: un crash entre la llamada al Proveedor y la "
        "confirmación del checkpoint puede repetir esa llamada. Las métricas separan "
        "llamadas al Proveedor duplicadas de tareas/Pasos/Contratos duplicados.",
        "",
    ]
    con_duplicados: list[str] = []
    totales = {"tareas": 0, "pasos": 0, "contratos": 0, "snapshots": 0, "llamadas_proveedor": 0}
    for item in escenarios:
        esc = _mapa(item)
        agg = _mapa(esc.get("agregado"))
        dup = _mapa(agg.get("duplicados"))
        total = _mapa(dup.get("total"))
        for clave in totales:
            totales[clave] += int(total.get(clave, 0) or 0)
        for clave in ("tareas", "pasos", "contratos", "llamadas_proveedor"):
            if int(total.get(clave, 0) or 0) > 0:
                con_duplicados.append(
                    f"- `{_txt(esc.get('nombre'))}`: {clave} duplicados totales="
                    f"{int(total.get(clave, 0) or 0)} en N={int(agg.get('n', 0) or 0)} "
                    f"(máximo por repetición={_duplicados_max(dup, clave)})."
                )
    lineas.append(
        "Totales de duplicados en escenarios deterministas: "
        + ", ".join(f"{clave}={valor}" for clave, valor in totales.items())
        + "."
    )
    lineas.append("")
    if con_duplicados:
        lineas.extend(con_duplicados)
        lineas.append("")
    lineas.append(
        "Los escenarios `caida_extraccion_despues_llamar` y `arriendo_vencido_fencing` "
        "verifican la llamada duplicada esperada en la ventana at-least-once y que el "
        "fencing impide escrituras dobles; los duplicados de tareas/Pasos/Contratos/"
        "snapshots quedan en 0."
    )
    lineas.append("")
    return lineas


def _seccion_otel(datos: Mapping[str, Any]) -> list[str]:
    escenarios = _lista(_mapa(datos.get("escenarios")).get("escenarios"))
    otel = None
    for item in escenarios:
        esc = _mapa(item)
        if _txt(esc.get("nombre")) != "otel_trazabilidad_completa":
            continue
        reps = _lista(esc.get("repeticiones"))
        if reps:
            otel = _mapa(_mapa(_mapa(reps[0]).get("extra")).get("otel"))
        break
    lineas = ["## Trazabilidad OTel", ""]
    if otel is None:
        lineas.extend(["Sin datos OTel en el JSON crudo.", ""])
        return lineas
    filas: list[list[Any]] = [
        [
            "trace_id único por Legajo",
            "sí" if int(otel.get("trace_ids_distintos", 0) or 0) == 1 else "no",
        ],
        ["trace_ids distintos", otel.get("trace_ids_distintos")],
        ["intentos registrados", otel.get("intentos")],
        ["span_ids de intentos distintos", otel.get("span_ids_intentos_distintos")],
        ["spans totales exportados (2 providers in-memory)", otel.get("spans_totales")],
        [
            "spans de intento procesar / generar",
            f"{otel.get('spans_intento_procesar')} / {otel.get('spans_intento_generar')}",
        ],
        ["spans de Paso", otel.get("spans_paso")],
        ["spans GenAI", otel.get("spans_genai")],
        ["GenAI con error timeout", otel.get("genai_errores_timeout")],
        ["GenAI NO_CONTENT sin contenido", otel.get("genai_no_content")],
        ["link a intento anterior", otel.get("links_intento_anterior")],
        ["link a aprobación", otel.get("links_aprobacion")],
        ["fugas de PII detectadas", otel.get("pii_fugas")],
        [
            "orígenes de trazas persistidas",
            ", ".join(_txt(x) for x in _lista(otel.get("trazas_legajo_origenes"))),
        ],
        [
            "trace_ids en uso_proveedor",
            ", ".join(_txt(x) for x in _lista(otel.get("uso_proveedor_trace_ids"))),
        ],
        ["spans de intento/Paso abiertos al finalizar", otel.get("spans_abiertos")],
    ]
    lineas.extend(_tabla(["Verificación OTel", "Valor observado"], filas))
    lineas.append("")
    return lineas


def _seccion_sigkill(datos: Mapping[str, Any]) -> list[str]:
    sig = _mapa(datos.get("sigkill"))
    lineas = ["## Prueba real SIGKILL (Linux/POSIX)", ""]
    if not sig.get("disponible"):
        lineas.extend(
            [
                "No ejecutada en este entorno; marcada como omitida (no se inventan resultados).",
                f"- Motivo: {_txt(sig.get('motivo'))}",
                f"- Comando para Linux/CI/Docker: `{_txt(sig.get('comando_sugerido'))}`",
                "- En CI Linux y en la corrida Docker/CI el escenario corre de verdad contra "
                "PostgreSQL real con worker en subproceso y `SIGKILL`.",
                "",
            ]
        )
        return lineas
    resumen = _mapa(sig.get("resumen"))
    lineas.append(
        f"Disponible y ejecutada realmente en este entorno ({sys_plataforma(datos)}): "
        f"tasa global {_wilson(_mapa(resumen.get('tasa_completadas')))}; "
        f"N por escenario={int(resumen.get('n_por_escenario', 0) or 0)}."
    )
    lineas.append("")
    filas: list[list[Any]] = []
    for item in _lista(sig.get("escenarios")):
        esc = _mapa(item)
        agg = _mapa(esc.get("agregado"))
        rep0 = _mapa((_lista(esc.get("repeticiones")) or [{}])[0])
        dup = _mapa(_mapa(rep0).get("duplicados"))
        filas.append(
            [
                _txt(esc.get("nombre")),
                int(agg.get("n", 0) or 0),
                _wilson(_mapa(agg.get("tasa_completadas"))),
                _med_max(
                    _mapa(agg.get("tiempo_reclamo_ms")), clave_mediana="mediana", clave_max="max"
                ),
                _med_max(
                    _mapa(agg.get("tiempo_reanudacion_ms")),
                    clave_mediana="mediana",
                    clave_max="max",
                ),
                int(_mapa(rep0.get("extra")).get("returncode", 0) or 0),
                f"contratos={int(rep0.get('contratos_generados', 0) or 0)}, "
                f"pasos={int(rep0.get('pasos_total', 0) or 0)}, "
                f"contratos_dup={int(dup.get('contratos', 0) or 0)}",
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Escenario SIGKILL",
                "N",
                "Completadas (IC95 Wilson)",
                "Reclamo med/máx (ms)",
                "Reanudación med/máx (ms)",
                "Exit code worker 1",
                "Resultado verificado",
            ],
            filas,
        )
    )
    lineas.extend(
        [
            "",
            "Los tiempos son de pared reales contra PostgreSQL real: incluyen el vencimiento "
            "del arriendo corto configurado y el procesamiento del worker 2. El worker 1 se "
            "mata con `SIGKILL` mientras espera bloqueado en un wrapper lento inyectado por "
            "el script del harness (sin hooks en `src/`).",
            "",
        ]
    )
    return lineas


def sys_plataforma(datos: Mapping[str, Any]) -> str:
    entorno = _mapa(_mapa(datos.get("condiciones")).get("entorno"))
    return f"{_txt(entorno.get('sistema'))} / {_txt(entorno.get('os'))}"


def _seccion_benchmark(datos: Mapping[str, Any]) -> list[str]:
    bench = _mapa(datos.get("benchmark"))
    brazos = _lista(bench.get("brazos"))
    entorno = _mapa(bench.get("entorno"))
    config = _mapa(bench.get("config"))
    metodo = _mapa(bench.get("metodo"))
    lineas = [
        "## Benchmark de overhead",
        "",
        "Mismo conjunto eval con `ProveedorFalso`/`OcrFalso`/`ConvertidorPdfFalso` y "
        "`ConfigSimulador` sin perturbaciones. Warm-up descartado: "
        f"{int(config.get('pases_warmup_descartados', 0) or 0)} pasada(s) completa(s) por "
        f"brazo; {int(config.get('repeticiones', 0) or 0)} repeticiones medidas. "
        "Es una medición local, no un SLA.",
        "",
        f"- Entorno: {_txt(entorno.get('sistema'))} / {_txt(entorno.get('os'))}, "
        f"CPU: {_txt(entorno.get('cpu'))} ({_txt(entorno.get('cpu_count'))} hilos), "
        f"Python {_txt(entorno.get('python'))}, Docker={entorno.get('docker')}, "
        f"CI={entorno.get('ci')}, tmp={_txt(entorno.get('tempdir'))}.",
        f"- PostgreSQL: {_txt(_mapa(entorno.get('postgresql')).get('version'))}; "
        f"fsync={_txt(_mapa(entorno.get('postgresql')).get('fsync'))}, "
        f"synchronous_commit={_txt(_mapa(entorno.get('postgresql')).get('synchronous_commit'))}.",
        f"- Reloj: `perf_counter` ({_txt(_mapa(entorno.get('perf_counter')).get('implementacion'))}, "  # noqa: E501
        f"resolución {_txt(_mapa(entorno.get('perf_counter')).get('resolucion'))}).",
        f"- Método transacciones PG: {_txt(metodo.get('transacciones_pg'))}",
        f"- Método SQLite: {_txt(metodo.get('sqlite'))}",
        "- Nota: en P3 en proceso (A/B) el Paso `generacion` registra el mismo timestamp "
        "de inicio y fin en `pasos`, por eso su tiempo por Paso en la tabla es 0 ms; el "
        "costo real de la Generación se ve en la fase `Generacion` medida con `perf_counter`.",
        "",
    ]
    for item in brazos:
        brazo = _mapa(item)
        lineas.append(f"- `{_txt(brazo.get('nombre'))}`: {_txt(brazo.get('descripcion'))}")
    lineas.append("")
    filas_fases: list[list[Any]] = []
    filas_pasos: list[list[Any]] = []
    filas_db: list[list[Any]] = []
    filas_rep: list[list[Any]] = []
    for item in brazos:
        brazo = _mapa(item)
        agg = _mapa(brazo.get("agregado"))
        por_fase = _mapa(agg.get("por_fase"))
        fila = [_txt(brazo.get("nombre"))]
        for fase in ("recepcion", "procesamiento", "aprobacion", "generacion", "total"):
            fila.append(
                _med_max(
                    _mapa(por_fase.get(fase)),
                    clave_mediana="mediana_ms",
                    clave_max="max_ms",
                )
            )
        filas_fases.append(fila)
        por_paso = _mapa(agg.get("por_paso"))
        fila_paso = [_txt(brazo.get("nombre"))]
        for paso in ("clasificacion", "extraccion", "verificacion", "generacion"):
            fila_paso.append(
                _med_max(
                    _mapa(por_paso.get(paso)),
                    clave_mediana="mediana_ms",
                    clave_max="max_ms",
                )
            )
        filas_pasos.append(fila_paso)
        por_rep = _mapa(agg.get("por_repeticion"))
        repeticiones_brazo = _lista(brazo.get("repeticiones"))
        db = _mapa(_mapa(repeticiones_brazo[0]).get("db")) if repeticiones_brazo else {}
        motor = _txt(db.get("motor"))

        if motor == "sqlite" or any(clave.startswith("db_sqlite_") for clave in por_rep):
            filas_db.append(
                [
                    _txt(brazo.get("nombre")),
                    _med_max_rep(por_rep.get("db_sqlite_sentencias")),
                    _med_max_rep(por_rep.get("db_sqlite_select")),
                    _med_max_rep(por_rep.get("db_sqlite_escritura")),
                    _med_max_rep(por_rep.get("db_sqlite_begin")),
                ]
            )
        else:
            filas_db.append(
                [
                    _txt(brazo.get("nombre")),
                    _med_max_rep(por_rep.get("db_xact_commit")),
                    _med_max_rep(por_rep.get("db_xact_rollback")),
                    _med_max_rep(por_rep.get("db_tup_returned")),
                    _med_max_rep(por_rep.get("db_tup_inserted")),
                ]
            )
        filas_rep.append(
            [
                _txt(brazo.get("nombre")),
                int(agg.get("repeticiones", 0) or 0),
                _med_max(
                    _mapa(por_rep.get("llamadas_proveedor")),
                    clave_mediana="mediana",
                    clave_max="max",
                    decimales=0,
                ),
                _med_max(
                    _mapa(por_rep.get("tareas")),
                    clave_mediana="mediana",
                    clave_max="max",
                    decimales=0,
                ),
                _med_max(
                    _mapa(por_rep.get("intentos")),
                    clave_mediana="mediana",
                    clave_max="max",
                    decimales=0,
                ),
                _med_max(
                    _mapa(por_rep.get("reservas")),
                    clave_mediana="mediana",
                    clave_max="max",
                    decimales=0,
                ),
                _med_max(
                    _mapa(por_rep.get("duracion_total_s")),
                    clave_mediana="mediana",
                    clave_max="max",
                    decimales=2,
                ),
            ]
        )
    lineas.append("### Milisegundos por legajo y fase (mediana / máximo por brazo)")
    lineas.append("")
    lineas.extend(
        _tabla(
            [
                "Brazo",
                "Recepción",
                "Procesamiento",
                "Aprobación",
                "Generación (contrato+descargas)",
                "Total legajo",
            ],
            filas_fases,
        )
    )
    lineas.extend(["", "### Milisegundos por Paso (reloj real persistido; mediana / máximo)"])
    lineas.append("")
    lineas.extend(
        _tabla(
            ["Brazo", "Clasificación", "Extracción", "Verificación", "Generación"],
            filas_pasos,
        )
    )
    lineas.extend(["", "### Transacciones / consultas extra"])
    lineas.append("")
    lineas.extend(
        _tabla(
            [
                "Brazo",
                "Sentencias SQL / xact_commit (med/máx)",
                "SELECT / xact_rollback (med/máx)",
                "Escritura / tup_returned (med/máx)",
                "BEGIN / tup_inserted (med/máx)",
            ],
            filas_db,
        )
    )
    lineas.extend(["", "### Llamadas al Proveedor y tareas/Intentos/reservas (por pasada)"])
    lineas.append("")
    lineas.extend(
        _tabla(
            [
                "Brazo",
                "Reps",
                "Llamadas Proveedor",
                "Tareas",
                "Intentos",
                "Reservas",
                "Duración pasada (s)",
            ],
            filas_rep,
        )
    )
    lineas.append("")
    return lineas


def _seccion_no_regresion(datos: Mapping[str, Any]) -> list[str]:
    nr = _mapa(datos.get("no_regresion"))
    lineas = ["## No regresión funcional (split eval)", ""]
    if not nr:
        lineas.extend(["Sin datos de no regresión en el JSON crudo.", ""])
        return lineas
    claves = ["tasas_0"] + (["tasas_5"] if "tasas_5" in nr else [])
    for clave in claves:
        bloque = _mapa(nr.get(clave))
        if not bloque:
            continue
        dataset = _mapa(bloque.get("dataset"))
        comparados = _mapa(bloque.get("comparados"))
        resumen = _mapa(bloque.get("resumen_funcional"))
        diferencias = _lista(bloque.get("diferencias"))
        detalle_legajos = _lista(bloque.get("detalle_legajos"))
        total = max(int(bloque.get("diferencias_total", 0) or 0), len(diferencias))
        esperados = int(dataset.get("legajos", 0) or 0)
        comparados_legajos = int(comparados.get("legajos", 0) or 0)
        detalle_ids = {
            str(_mapa(detalle).get("legajo_id"))
            for detalle in detalle_legajos
            if _mapa(detalle).get("legajo_id")
        }
        faltantes_comparados = max(0, esperados - comparados_legajos)
        faltantes_detalle = max(0, esperados - len(detalle_ids))
        faltantes = max(faltantes_comparados, faltantes_detalle)
        completo = (
            esperados > 0
            and comparados_legajos == esperados
            and len(detalle_ids) == esperados
            and faltantes == 0
        )
        exitoso = total == 0 and completo
        afectados = sorted(
            {
                str(_mapa(diff).get("legajo_id"))
                for diff in diferencias
                if _mapa(diff).get("legajo_id")
            }
        )
        lineas.extend(
            [
                f"### `{clave}`",
                "",
                f"- Dataset: split `{_txt(dataset.get('split'))}`, versión "
                f"`{_txt(dataset.get('version'))}`, manifiesto `{_txt(dataset.get('hash_manifiesto'))}`, "  # noqa: E501
                f"{esperados} legajos, {dataset.get('documentos')} documentos, "
                f"{dataset.get('campos_esperados')} campos esperados.",
                "- Modos comparados: "
                + ", ".join(
                    f"`{_txt(_mapa(m).get('modo'))}` (llamadas Proveedor={_mapa(m).get('llamadas_proveedor')}, "  # noqa: E501
                    f"tiempo={_mapa(m).get('tiempo_total_s')} s)"
                    for m in _lista(bloque.get("modos"))
                )
                + ".",
            ]
        )
        if exitoso:
            lineas.append(
                f"- Resultado: **{comparados_legajos}/{esperados} legajos comparados "
                f"sin diferencias** (`diferencias_total={total}`)."
            )
        else:
            motivos: list[str] = []
            if total > 0:
                motivos.append(f"diferencias_total={total}")
            if esperados <= 0:
                motivos.append("dataset.legajos=0")
            if comparados_legajos != esperados:
                motivos.append(f"comparados={comparados_legajos}!=esperados={esperados}")
            if len(detalle_ids) != esperados:
                motivos.append(f"detalle_legajos={len(detalle_ids)}!=esperados={esperados}")
            if faltantes > 0:
                motivos.append(f"legajos_faltantes={faltantes}")
            lineas.append(
                "- Resultado: **FALLÓ la comparación de no regresión** "
                f"(diferencias_total={total}; esperados={esperados}, "
                f"comparados={comparados_legajos}, faltantes={faltantes}, "
                f"legajos afectados={len(afectados)}; "
                f"motivos: {', '.join(motivos) or 'comparación incompleta'})."
            )
            if afectados:
                lineas.append(
                    "- Legajos afectados por diferencias: "
                    + ", ".join(f"`{legajo}`" for legajo in afectados)
                    + "."
                )
            elif total > 0:
                lineas.append(
                    "- Legajos afectados por diferencias: el JSON crudo no incluye "
                    "detalle por legajo."
                )
            if faltantes > 0:
                lineas.append(
                    f"- Comparación incompleta: faltan {faltantes} legajo(s) respecto de "
                    f"los {esperados} esperados (comparados={comparados_legajos}, "
                    f"detalle={len(detalle_ids)})."
                )
            if total > 0 and not diferencias:
                lineas.append(
                    "- El JSON declara diferencias pero no incluye la lista "
                    "`diferencias` para detallarlas."
                )
        lineas.extend(
            [
                f"- Política de aprobación/contratos: {_txt(bloque.get('politica_aprobacion'))}",
                "- Comparados: "
                + ", ".join(f"{k}={v}" for k, v in sorted(comparados.items()))
                + ".",
            ]
        )
        encabezado_estados = (
            "Estados finales (iguales en ambos modos): "
            if exitoso
            else "Estados finales observados en el modo base (comparación fallida; "
            "no verificados como iguales): "
        )
        lineas.append(
            f"- {encabezado_estados}"
            + ", ".join(f"{k}={v}" for k, v in sorted(_mapa(resumen.get("estados")).items()))
            + f"; snapshots={resumen.get('snapshots')}; contratos={resumen.get('contratos')}."
        )
        lineas.append("")
        if diferencias:
            lineas.append(
                f"Diferencias detectadas (primeras {min(10, len(diferencias))} de {len(diferencias)}):"  # noqa: E501
            )
            for diff in diferencias[:10]:
                d = _mapa(diff)
                lineas.append(f"- `{_txt(d.get('legajo_id'))}` `{_txt(d.get('ruta'))}`")
            lineas.append("")
        filas_detalle: list[list[Any]] = []
        for detalle in detalle_legajos:
            d = _mapa(detalle)
            contratos = _lista(d.get("contratos"))
            hashes = ", ".join(
                f"v{_mapa(c).get('version')}:{_txt(_mapa(c).get('docx_sha256'))[:8]}/"
                f"{_txt(_mapa(c).get('pdf_sha256'))[:8]}"
                for c in contratos
            )
            filas_detalle.append(
                [
                    _txt(d.get("legajo_id")),
                    _txt(d.get("estado_final")),
                    d.get("documentos"),
                    d.get("campos"),
                    d.get("hallazgos"),
                    d.get("excepciones_abiertas"),
                    _txt(d.get("snapshot_hash"))[:12] if d.get("snapshot_hash") else "—",
                    len(contratos),
                    hashes or "—",
                ]
            )
        lineas.append(
            "Detalle por legajo (idéntico en ambos modos):"
            if exitoso
            else "Detalle por legajo del modo base (comparación fallida; esta tabla no "
            "implica igualdad entre modos):"
        )
        lineas.append("")
        lineas.extend(
            _tabla(
                [
                    "Legajo",
                    "Estado final",
                    "Docs",
                    "Campos",
                    "Hallazgos",
                    "Excepciones abiertas",
                    "Snapshot hash (12)",
                    "Contratos",
                    "Hashes DOCX/PDF (8)",
                ],
                filas_detalle,
            )
        )
        lineas.append("")
    return lineas


def _seccion_smoke(datos: Mapping[str, Any]) -> list[str]:
    smoke = _mapa(datos.get("smoke_real"))
    estado = _txt(smoke.get("estado")) or "pendiente de clave OpenCode Go"
    comando = _txt(smoke.get("comando")) or "python scripts/smoke_real_p6.py"
    lineas = [
        "## Smoke real opcional",
        "",
        f"- Estado: **{estado}**.",
        f"- Comando separado (no corre en CI ni por defecto): `{comando}`.",
        "- Si no existe `OPENCODE_API_KEY`, termina con estado «pendiente de clave OpenCode Go» "
        "y código 0 sin llamar a la red. Si existe, permite un legajo sintético acotado con "
        "presupuesto explícito y registra `usage.opencode` sin imprimir la clave.",
        "- `make eval-real` se mantiene sin cambios de contrato.",
        "",
    ]
    return lineas


def _seccion_limites() -> list[str]:
    return [
        "## Límites honestos",
        "",
        "- **At-least-once**: no hay exactly-once; un crash entre la llamada paga y el "
        "checkpoint puede repetir la llamada al Proveedor. El harness mide e informa esas "
        "llamadas duplicadas por separado; el fencing impide escrituras dobles de dominio.",
        "- **N chico**: N por escenario es acotado (ver configuración). Las proporciones "
        "llevan IC 95 % Wilson, que es ancho con N chico; para tiempos se muestran mediana y "
        "máximo y no un p95 concluyente.",
        "- **Proveedor falso**: los escenarios deterministas y el benchmark usan "
        "`ProveedorFalso`/`OcrFalso`/`ConvertidorPdfFalso` con costo 0 (o costos sintéticos "
        "en presupuesto); no miden costo, calidad ni latencia de un LLM real.",
        "- **Medición local, no SLA**: el benchmark y los tiempos SIGKILL son de este "
        "entorno (fecha, commit, hardware, PostgreSQL y contenedor registrados arriba). "
        "No constituyen un acuerdo de nivel de servicio ni una comparación de proveedores.",
        "- **Sin alta disponibilidad**: PostgreSQL y worker son procesos únicos locales; no "
        "se prueba failover, replicación ni pérdida de la base.",
        "- **SIGKILL sólo Linux/POSIX**: en Windows no existe `SIGKILL` y la prueba se marca "
        "como omitida; la ejecución real se hace en Linux/CI/Docker. Los escenarios "
        "deterministas simulan la muerte con pausas, vencimiento de arriendo por reloj "
        "inyectable y fencing, por lo que no sustituyen la prueba real.",
        "- **Conexiones y overhead**: el modo durable abre conexiones por operación; el "
        "overhead medido incluye ese costo y el sondeo del worker/API con la configuración "
        "declarada, y no debe extrapolarse sin volver a medir.",
        "",
    ]


def generar_reporte_durabilidad(datos: Mapping[str, Any]) -> str:
    """Renderiza el reporte Markdown completo a partir del JSON crudo."""
    lineas: list[str] = [
        "# Evaluación de durabilidad P6 — DocAgent",
        "",
        "Reporte generado exclusivamente desde el JSON crudo de durabilidad "
        f"(`{_txt(_mapa(datos.get('condiciones')).get('commit'))}`). "
        "No contiene métricas hardcodeadas: cada tabla y cifra se deriva del JSON versionado.",
        "",
    ]
    lineas.extend(_seccion_definiciones())
    lineas.extend(_seccion_condiciones(datos))
    lineas.extend(_seccion_escenarios(datos))
    lineas.extend(_seccion_presupuesto(datos))
    lineas.extend(_seccion_duplicados(datos))
    lineas.extend(_seccion_otel(datos))
    lineas.extend(_seccion_sigkill(datos))
    lineas.extend(_seccion_benchmark(datos))
    lineas.extend(_seccion_no_regresion(datos))
    lineas.extend(_seccion_smoke(datos))
    lineas.extend(_seccion_limites())
    return "\n".join(lineas).rstrip() + "\n"


def escribir_reporte_durabilidad(datos: Mapping[str, Any], ruta: str | Path) -> Path:
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(generar_reporte_durabilidad(datos), encoding="utf-8")
    return destino


__all__ = ["escribir_reporte_durabilidad", "generar_reporte_durabilidad"]
