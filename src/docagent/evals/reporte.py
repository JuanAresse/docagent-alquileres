"""Genera el reporte markdown ``docs/evaluacion-docagent.md`` desde el JSON crudo.

``generar_reporte(datos)`` solo lee el diccionario del JSON crudo versionado
(``docs/eval/determinista.json``): no ejecuta el pipeline, no consulta la base,
no recalcula métricas ni lee el reloj o git. Regenerar el reporte desde el JSON
produce exactamente el mismo texto.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

ENCABEZADO_REAL = "## Corrida real — pendiente de clave OpenCode Go (ticket 12)"
ENCABEZADO_REAL_EJECUTADA = "## Corrida real — OpenCode Go"


def _subnivel(nivel: str) -> str:
    return "#" * (len(nivel) + 1)


def _mapa(valor: Any) -> Mapping[str, Any]:
    return valor if isinstance(valor, Mapping) else {}


def _lista(valor: Any) -> list[Any]:
    return list(valor) if isinstance(valor, list) else []


def _txt(valor: Any) -> str:
    return "" if valor is None else str(valor)


def _celda(valor: Any) -> str:
    return _txt(valor).replace("|", "\\|").replace("\n", " ").strip()


def _pct(valor: Any) -> str:
    return f"{float(valor) * 100:.1f} %"


def _pct_num(valor: Any) -> str:
    return f"{float(valor) * 100:.1f}"


def _prop_celda(prop: Mapping[str, Any]) -> str:
    n = int(prop.get("n", 0) or 0)
    valor = prop.get("valor")
    if n == 0 or valor is None:
        return "— (N=0)"
    k = int(prop.get("k", 0) or 0)
    intervalo = _lista(prop.get("ic95"))
    if len(intervalo) == 2:
        return (
            f"{k}/{n} = {_pct(valor)} "
            f"(IC 95 % {_pct_num(intervalo[0])}\u2013{_pct_num(intervalo[1])} %)"
        )
    return f"{k}/{n} = {_pct(valor)}"


def _num(valor: Any, decimales: int = 3) -> str:
    if valor is None:
        return "—"
    return f"{float(valor):.{decimales}f}"


def _ms(valor: Any) -> str:
    if valor is None:
        return "—"
    return f"{float(valor):.1f}"


def _tabla(encabezados: list[str], filas: list[list[str]]) -> list[str]:
    lineas = [
        "| " + " | ".join(encabezados) + " |",
        "|" + "|".join("---" for _ in encabezados) + "|",
    ]
    lineas.extend("| " + " | ".join(fila) + " |" for fila in filas)
    return lineas


def _macro_texto(macro: Mapping[str, Any], unidad: str) -> str:
    valor = macro.get("valor")
    if valor is None:
        return "—"
    cantidad = macro.get(
        "n", macro.get("n_campos", macro.get("n_reglas", macro.get("n_tipos", 0)))
    )
    return f"{float(valor) * 100:.1f} % (media macro de {int(cantidad)} {unidad}, sin IC)"


def _f1_macro_texto(macro: Mapping[str, Any]) -> str:
    valor = macro.get("valor")
    if valor is None:
        return "—"
    return f"{float(valor):.4f} (media macro de {int(macro.get('n_campos', 0))} campos, sin IC)"


def _bullet_lista(elementos: list[str]) -> list[str]:
    return [f"- {elemento}" for elemento in elementos]


# ------------------------------------------------------------------ secciones


def _seccion_resumen(
    datos: Mapping[str, Any], *, nivel: str = "##", es_real: bool = False
) -> list[str]:
    metricas = _mapa(datos["metricas"])
    extraccion = _mapa(metricas["extraccion"])
    global_ext = _mapa(extraccion["global"])
    texto = _mapa(global_ext["texto"])
    clasificacion = _mapa(metricas["clasificacion"])
    deteccion = _mapa(metricas["deteccion"])
    micro = _mapa(deteccion["micro"])
    flujo = _mapa(metricas["flujo"])
    documento = _mapa(metricas["documento_generado"])
    docx = _mapa(documento["docx"])
    pdf = _mapa(documento["pdf"])
    costo = _mapa(metricas["costo_latencia"])
    total_costo = _mapa(costo["total"])
    por_legajo = _mapa(costo["por_legajo"])
    por_llamada = _mapa(costo.get("por_llamada"))
    dataset = _mapa(datos["dataset"])
    estados = _mapa(flujo["estados"])
    n_legajos = _txt(dataset.get("legajos"))

    filas: list[list[str]] = [
        [
            "Exactitud por campo (micro)",
            _prop_celda(_mapa(global_ext["exactitud"])),
            _txt(_mapa(global_ext["exactitud"]).get("n")),
            "todos los campos esperados del Ground truth",
        ],
        [
            "Exactitud por campo (macro)",
            _macro_texto(_mapa(global_ext["macro_exactitud"]), "campos"),
            _txt(_mapa(global_ext["macro_exactitud"]).get("n_campos")),
            "media de exactitudes por campo con N>0",
        ],
        [
            "Precisión de tokens de texto (micro)",
            _prop_celda(_mapa(texto["precision"])),
            _txt(_mapa(texto["precision"]).get("n")),
            "tokens normalizados de campos de texto",
        ],
        [
            "Recall de tokens de texto (micro)",
            _prop_celda(_mapa(texto["recall"])),
            _txt(_mapa(texto["recall"]).get("n")),
            "tokens normalizados de campos de texto",
        ],
        [
            "F1 de tokens de texto (micro)",
            f"{_num(texto.get('f1'), 4)} (armónico de P y R de tokens)",
            _txt(texto.get("n_campos")),
            "campos de texto evaluados",
        ],
        [
            "F1 de tokens de texto (macro)",
            _f1_macro_texto(_mapa(texto["f1_macro"])),
            _txt(_mapa(texto["f1_macro"]).get("n_campos")),
            "media de F1 por campo de texto",
        ],
        [
            "Exactitud de clasificación (tipo)",
            _prop_celda(_mapa(_mapa(clasificacion["tipo"])["accuracy"])),
            _txt(_mapa(_mapa(clasificacion["tipo"])["accuracy"]).get("n")),
            "documentos del split (4 clases)",
        ],
        [
            "Exactitud de calidad",
            _prop_celda(_mapa(_mapa(clasificacion["calidad"])["accuracy"])),
            _txt(_mapa(_mapa(clasificacion["calidad"])["accuracy"]).get("n")),
            "documentos del split (4 clases)",
        ],
        [
            "Precisión de detección de inconsistencias (micro)",
            _prop_celda(_mapa(micro["precision"])),
            _txt(_mapa(micro["precision"]).get("n")),
            "pares (legajo, regla) emitidos como Excepción abierta",
        ],
        [
            "Recall de detección de inconsistencias (micro)",
            _prop_celda(_mapa(micro["recall"])),
            _txt(_mapa(micro["recall"]).get("n")),
            "pares (legajo, regla) del oráculo",
        ],
        [
            "Precisión de detección (macro)",
            _macro_texto(_mapa(deteccion["macro_precision"]), "reglas"),
            _txt(_mapa(deteccion["macro_precision"]).get("n_reglas")),
            "reglas con al menos un positivo del oráculo",
        ],
        [
            "Recall de detección (macro)",
            _macro_texto(_mapa(deteccion["macro_recall"]), "reglas"),
            _txt(_mapa(deteccion["macro_recall"]).get("n_reglas")),
            "reglas con al menos un positivo del oráculo",
        ],
        [
            "Recall por instancia inyectada",
            _prop_celda(_mapa(_mapa(deteccion["instancias_inyectadas"])["recall"])),
            _txt(_mapa(deteccion["instancias_inyectadas"]).get("total")),
            "pares (legajo, regla) de inconsistencias_inyectadas",
        ],
        [
            "Tasa straight-through (listo_para_aprobacion)",
            _prop_celda(_mapa(flujo["tasa_straight_through"])),
            _txt(_mapa(flujo["tasa_straight_through"]).get("n")),
            "legajos evaluados; estado tras POST /procesar",
        ],
        [
            "Tasa de requiere_revision",
            _prop_celda(_mapa(_mapa(estados.get("requiere_revision"))["proporcion"])),
            _txt(_mapa(_mapa(estados.get("requiere_revision"))["proporcion"]).get("n")),
            "legajos con al menos una Excepción abierta",
        ],
        [
            "Tasa de error_procesamiento",
            _prop_celda(_mapa(_mapa(estados.get("error_procesamiento"))["proporcion"])),
            _txt(_mapa(_mapa(estados.get("error_procesamiento"))["proporcion"]).get("n")),
            "legajos con un Paso fallido",
        ],
        [
            "Tasa de fugas (objetivo 0)",
            _prop_celda(_mapa(flujo["tasa_fugas"])),
            _txt(_mapa(flujo["tasa_fugas"]).get("n")),
            "legajos con Hallazgos no conformes del oráculo que terminan en "
            "listo_para_aprobacion",
        ],
        [
            "Contrato generado — texto DOCX exact-match",
            _prop_celda(_mapa(docx["texto_exacto"])),
            _txt(_mapa(docx["texto_exacto"]).get("n")),
            "legajos en listo_para_aprobacion aprobados y generados",
        ],
        [
            "Contrato generado — texto PDF exact-match",
            _prop_celda(_mapa(pdf["texto_exacto"])),
            _txt(_mapa(pdf["texto_exacto"]).get("n")),
            "golden derivado de contrato_locacion@1 + Ground truth",
        ],
        [
            "Contrato generado — campos correctos (DOCX)",
            _prop_celda(_mapa(docx["campos_correctos"])),
            _txt(_mapa(docx["campos_correctos"]).get("n")),
            "marcadores correctos sobre el total evaluado",
        ],
        [
            "Contrato generado — campos correctos (PDF)",
            _prop_celda(_mapa(pdf["campos_correctos"])),
            _txt(_mapa(pdf["campos_correctos"]).get("n")),
            "marcadores correctos sobre el total evaluado",
        ],
        [
            "Costo estimado del Proveedor (total)",
            (
                f"USD {_num(total_costo.get('costo_estimado_usd'), 4)}"
                if es_real
                else f"USD {_num(total_costo.get('costo_estimado_usd'), 2)} — con "
                "ProveedorFalso no aplica (uso simbólico)"
            ),
            _txt(dataset.get("legajos")),
            (
                "legajos evaluados; costo medido en uso_proveedor (list_cost en Uso "
                "OpenCode)"
                if es_real
                else "legajos evaluados; tokens de entrada/salida = 0"
            ),
        ],
        [
            "Latencia de pared total por legajo (p50 / p95)",
            f"{_ms(por_legajo.get('latencia_total_ms_p50'))} / "
            f"{_ms(por_legajo.get('latencia_total_ms_p95'))} ms",
            _txt(por_legajo.get("n")),
            (
                "latencia de pared real por legajo (incluye red y modelo); no determinista"
                if es_real
                else "overhead propio del pipeline y arnés; no determinista"
            ),
        ],
        [
            "Latencia del Proveedor por llamada (p50 / p95)",
            f"{_ms(por_llamada.get('latencia_proveedor_ms_p50'))} / "
            f"{_ms(por_llamada.get('latencia_proveedor_ms_p95'))} ms",
            _txt(por_llamada.get("n")),
            (
                "latencia informada por el Proveedor por llamada lógica (fila uso_proveedor)"
                if es_real
                else "uso simbólico del ProveedorFalso (0 ms por llamada)"
            ),
        ],
    ]
    if es_real:
        filas.extend(
            [
                [
                    "Costo estimado del Proveedor por legajo (p50 / p95)",
                    f"USD {_num(total_costo.get('costo_estimado_usd_p50'), 4)} / "
                    f"USD {_num(total_costo.get('costo_estimado_usd_p95'), 4)}",
                    _txt(por_legajo.get("n")),
                    "percentil tipo 7 sobre costo por legajo (uso_proveedor)",
                ],
                [
                    "Latencia del Proveedor por legajo (p50 / p95)",
                    f"{_ms(total_costo.get('latencia_proveedor_ms_p50'))} / "
                    f"{_ms(total_costo.get('latencia_proveedor_ms_p95'))} ms",
                    _txt(por_legajo.get("n")),
                    "total por legajo (suma de llamadas); percentil entre legajos",
                ],
            ]
        )
    lineas = [
        f"{nivel} Resumen de resultados",
        "",
        "Todas las proporciones informan N e intervalo de confianza Wilson del 95 % "
        "(z = 1.959964). Las medias macro son promedios de proporciones y no llevan IC; "
        "se indica su N. Los valores se leen del JSON crudo versionado.",
        "",
        "N legajos evaluados: "
        f"{n_legajos}. Condiciones completas en la sección siguiente.",
        "",
    ]
    lineas.extend(
        _tabla(
            ["Métrica", "Resultado (IC 95 % Wilson)", "N", "Condiciones / definición"],
            filas,
        )
    )
    return lineas


def _seccion_condiciones(
    datos: Mapping[str, Any], *, nivel: str = "##", es_real: bool = False
) -> list[str]:
    condiciones = _mapa(datos["condiciones"])
    dataset = _mapa(datos["dataset"])
    simulador = _mapa(datos["simulador"])
    config = _mapa(simulador["config"])
    reglas = _mapa(condiciones["reglas"])
    parametros = _mapa(reglas["parametros"])
    entorno = _mapa(condiciones["entorno"])
    prompts = _mapa(condiciones["versiones_prompt"])
    dataset_cond = _mapa(condiciones["dataset"])
    metricas = _mapa(datos["metricas"])
    costo_total = _mapa(_mapa(metricas["costo_latencia"])["total"])
    uso_opencode = _mapa(datos.get("uso_opencode"))
    total_opencode = _mapa(uso_opencode.get("total"))
    parcial = _mapa(datos.get("corrida_parcial"))
    lineas = [
        f"{nivel} Condiciones",
        "",
        f"- **Fecha de la corrida**: `{_txt(condiciones['fecha_corrida'])}`.",
        f"- **Commit evaluado**: `{_txt(condiciones['commit'])}`.",
        f"- **Tipo de corrida**: `{_txt(condiciones['tipo_corrida'])}` "
        + (
            "(red y clave OpenCode Go; ProveedorOpenCodeGo + OcrFalso con texto del "
            "Ground truth sin perturbaciones + ConvertidorPdfFalso)."
            if es_real
            else "(sin red ni clave; ProveedorFalso + OcrFalso + ConvertidorPdfFalso)."
        ),
        f"- **Proveedor**: `{_txt(condiciones['proveedor'])}` — modelos "
        f"`{_txt(condiciones['modelo_clasificacion'])}` (clasificación) y "
        f"`{_txt(condiciones['modelo_extraccion'])}` (extracción).",
        f"- **Motor OCR**: `{_txt(condiciones['ocr'])}`; **convertidor PDF**: "
        f"`{_txt(condiciones['convertidor_pdf'])}`.",
        "- **Versiones de prompts**: "
        + ", ".join(f"`{_txt(clave)}` = `{_txt(valor)}`" for clave, valor in prompts.items())
        + ".",
        f"- **Catálogo de campos**: `{_txt(condiciones['catalogo_campos'])}`.",
        f"- **Reglas**: `{_txt(reglas['version'])}` — factor de ingreso mínimo "
        f"`{_txt(parametros['factor_ingreso_minimo'])}`, antigüedad máxima del recibo "
        f"`{_txt(parametros['max_antiguedad_recibo_dias'])}` días, tolerancia entre "
        f"ingreso declarado y recibo `{_txt(parametros['tolerancia_ingreso_declarado'])}`.",
        f"- **Reloj fijo de evaluación**: `{_txt(condiciones['reloj_evaluacion'])}` "
        f"(fecha de emisión del contrato y de referencia usada por el pipeline en la "
        "corrida).",
        f"- **Operador sintético de evaluación**: `{_txt(condiciones['operador_evaluacion'])}`.",
        f"- **Dataset**: `{_txt(dataset_cond.get('directorio'))}` — versión "
        f"`{_txt(dataset.get('version'))}`, split `{_txt(dataset.get('split'))}`, "
        f"hash del manifiesto `{_txt(dataset.get('hash_manifiesto'))}`.",
    ]
    if es_real:
        ocr_condicion = condiciones.get("ocr_condicion")
        if ocr_condicion:
            lineas.append(f"- **OCR de referencia**: {_txt(ocr_condicion)}.")
        sesion = condiciones.get("sesion_opencode")
        if sesion:
            lineas.append(
                f"- **Sesión OpenCode (`x-opencode-session`)**: `{_txt(sesion)}`."
            )
        presupuesto_corrida = condiciones.get("presupuesto_usd_corrida")
        presupuesto_legajo = condiciones.get("presupuesto_usd_legajo")
        if presupuesto_corrida or presupuesto_legajo:
            lineas.append(
                "- **Presupuesto**: tope de corrida "
                f"`USD {_txt(presupuesto_corrida or '—')}`, tope por legajo "
                f"`USD {_txt(presupuesto_legajo or '—')}`; costo total medido "
                f"`USD {_txt(costo_total.get('costo_estimado_usd'))}`, `list_cost` "
                f"informado por el proveedor "
                f"`USD {_txt(total_opencode.get('list_cost_usd', '—'))}`, `allowance` "
                f"`USD {_txt(total_opencode.get('allowance_usd', '—'))}`."
            )
        if parcial:
            if bool(parcial.get("parcial")):
                lineas.append(
                    "- **Corrida parcial**: sí — motivo "
                    f"`{_txt(parcial.get('motivo'))}`, legajos completados "
                    f"**{_txt(parcial.get('legajos_completados'))}** de "
                    f"{_txt(parcial.get('legajos_totales'))}, costo total "
                    f"`USD {_txt(parcial.get('costo_total_usd'))}`."
                )
            else:
                lineas.append(
                    "- **Corrida parcial**: no — legajos completados "
                    f"**{_txt(parcial.get('legajos_completados'))}** de "
                    f"{_txt(parcial.get('legajos_totales'))}."
                )
        lineas.extend(
            [
                "- **Simulador**: no aplica en la corrida real; `OcrFalso` usa el texto "
                "derivado del Ground truth sin perturbaciones y no se aplican "
                "perturbaciones del simulador (tasas 0).",
            ]
        )
    else:
        lineas.append(
            "- **Simulador**: versión "
            f"`{_txt(config.get('version'))}`, semilla `{_txt(config.get('semilla'))}`, "
            f"`tasa_error_clasificacion` = {_txt(config.get('tasa_error_clasificacion'))}, "
            f"`tasa_campo_omitido` = {_txt(config.get('tasa_campo_omitido'))}, "
            f"`tasa_valor_erroneo` = {_txt(config.get('tasa_valor_erroneo'))}, "
            f"`tasa_error_ocr` = {_txt(config.get('tasa_error_ocr'))}."
        )
    lineas.append(
        f"- **Entorno**: Python `{_txt(entorno.get('python'))}`, "
        f"`{_txt(entorno.get('plataforma'))}`, paquete `docagent` "
        f"`{_txt(entorno.get('docagent'))}`."
    )
    lineas.append("")
    conteos = _mapa(simulador["conteos"])
    if conteos and not es_real:
        lineas.append(
            "Perturbaciones sembradas aplicadas por el simulador: "
            + ", ".join(f"`{_txt(k)}` {_txt(v)}" for k, v in conteos.items())
            + "."
        )
        lineas.append("")
    elif es_real:
        lineas.append(
            "Perturbaciones del simulador en la corrida real: ninguna "
            "(`OcrFalso` derivado del Ground truth sin ruido)."
        )
        lineas.append("")
    return lineas


def _seccion_composicion(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    dataset = _mapa(datos["dataset"])
    lineas = [
        f"{nivel} Composición del dataset",
        "",
        f"- Legajos: **{_txt(dataset['legajos'])}** "
        f"(limpios {_txt(dataset['legajos_limpios'])}, con inconsistencias inyectadas "
        f"{_txt(dataset['legajos_con_inconsistencias'])}).",
        f"- Documentos: **{_txt(dataset['documentos'])}**; PDFs escaneados sin capa de "
        f"texto: {_txt(dataset['pdfs_escaneados'])}.",
        f"- Entradas de `inconsistencias_inyectadas`: "
        f"{_txt(dataset['entradas_inconsistencia'])}; pares únicos `(legajo, regla)`: "
        f"**{_txt(dataset['pares_inyectados'])}**.",
        f"- Campos esperados del Ground truth (todos los documentos del paquete, "
        f"incluidos opcionales presentes): **{_txt(dataset['campos_esperados'])}**.",
        "",
        "Documentos por tipo y calidad:",
        "",
    ]
    por_tipo = _mapa(dataset["documentos_por_tipo"])
    por_calidad = _mapa(dataset["documentos_por_calidad"])
    lineas.extend(
        _tabla(
            ["Tipo de documento", "Documentos"],
            [[f"`{_txt(k)}`", _txt(v)] for k, v in por_tipo.items()],
        )
    )
    lineas.append("")
    lineas.extend(
        _tabla(
            ["Calidad", "Documentos"],
            [[f"`{_txt(k)}`", _txt(v)] for k, v in por_calidad.items()],
        )
    )
    lineas.extend(["", "Pares inyectados únicos `(legajo, regla)` por regla:", ""])
    pares = _mapa(dataset["pares_inyectados_por_regla"])
    lineas.extend(
        _tabla(
            ["Regla", "Pares (legajo, regla)"],
            [[f"`{_txt(k)}`", _txt(v)] for k, v in pares.items()],
        )
    )
    lineas.extend(["", "Campos esperados por tipo de documento:", ""])
    campos_tipo = _mapa(dataset["campos_esperados_por_tipo_documento"])
    lineas.extend(
        _tabla(
            ["Tipo de documento", "Campos esperados"],
            [[f"`{_txt(k)}`", _txt(v)] for k, v in campos_tipo.items()],
        )
    )
    lineas.append("")
    return lineas


def _seccion_oraculo(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    oraculo = _mapa(_mapa(datos["metricas"])["oraculo"])
    lineas = [
        f"{nivel} Oráculo",
        "",
        "Oráculo por legajo = Hallazgos no conformes (`discrepancia` o `no_verificable`) "
        "que el Verificador puro produce con `ConfigReglas()` por defecto sobre los "
        "documentos y campos del Ground truth (confianza alta, sin waivers).",
        "",
        f"- Legajos limpios sin Hallazgos no conformes del oráculo: "
        f"**{_txt(oraculo['legajos_limpios_sin_no_conformes'])}** de "
        f"{_txt(oraculo['legajos_limpios'])}.",
        f"- Pares `(legajo, regla)` del oráculo: **{_txt(oraculo['pares_oraculo'])}** = "
        f"{_txt(oraculo['pares_inyectados'])} inyectados + "
        f"{_txt(oraculo['pares_no_verificable_derivados'])} `no_verificable` derivados.",
        f"- Las `discrepancias` del oráculo igualan exactamente las "
        f"`inconsistencias_inyectadas` de cada legajo: "
        f"**{_txt(oraculo['discrepancias_igualan_inyectadas'])}**.",
        "- Los `no_verificable` derivados aparecen en legajos con `R01_paquete_completo` "
        "(falta un documento del paquete): reglas que dependen de ese documento también "
        "son no conformes y generan Excepción según la spec.",
        "",
    ]
    por_regla = _mapa(oraculo["por_regla"])
    filas = [
        [
            f"`{_txt(regla)}`",
            _txt(datos_regla.get("oraculo_positivos")),
            _txt(datos_regla.get("discrepancias")),
            _txt(datos_regla.get("no_verificables")),
            _txt(datos_regla.get("inyectadas")),
        ]
        for regla, datos_regla in ((k, _mapa(v)) for k, v in por_regla.items())
    ]
    lineas.extend(
        _tabla(
            [
                "Regla",
                "Pares del oráculo",
                "Discrepancias",
                "No verificables",
                "Inyectadas",
            ],
            filas,
        )
    )
    lineas.append("")
    return lineas


def _seccion_extraccion(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    extraccion = _mapa(_mapa(datos["metricas"])["extraccion"])
    global_ext = _mapa(extraccion["global"])
    texto = _mapa(global_ext["texto"])
    sub = _subnivel(nivel)
    lineas = [
        f"{nivel} Exactitud por campo",
        "",
        "Definiciones: campos de valor exacto (fechas, montos, documentos, CUIL, moneda) "
        "por igualdad canónica; campos de texto (nombres, domicilios, empleador) por "
        "igualdad tras normalizar minúsculas, sin acentos y con espacios colapsados, "
        "más F1 de tokens normalizados (multiconjunto; precisión/recall de tokens). Un "
        "campo ausente o de un documento mal clasificado cuenta como error. Global micro "
        "= aciertos / campos esperados; macro = media de las exactitudes por campo con N>0.",
        "",
        f"- Exactitud global micro: **{_prop_celda(_mapa(global_ext['exactitud']))}**.",
        f"- Exactitud global macro (por campo): "
        f"**{_macro_texto(_mapa(global_ext['macro_exactitud']), 'campos')}**.",
        f"- Exactitud global macro (por tipo de documento): "
        f"**{_macro_texto(_mapa(global_ext['macro_exactitud_por_tipo']), 'tipos')}**.",
        f"- Tokens de texto: TP={_txt(texto.get('tp'))}, FP={_txt(texto.get('fp'))}, "
        f"FN={_txt(texto.get('fn'))}; precisión micro "
        f"**{_prop_celda(_mapa(texto['precision']))}**; recall micro "
        f"**{_prop_celda(_mapa(texto['recall']))}**; F1 micro "
        f"**{_num(texto.get('f1'), 4)}**; F1 macro "
        f"**{_f1_macro_texto(_mapa(texto['f1_macro']))}**.",
        "",
        f"{sub} Por tipo de documento",
        "",
    ]
    por_tipo = _mapa(extraccion["por_tipo_documento"])
    filas_tipo = []
    for tipo, datos_tipo in ((k, _mapa(v)) for k, v in por_tipo.items()):
        tokens_tipo = _mapa(datos_tipo.get("texto"))
        filas_tipo.append(
            [
                f"`{_txt(tipo)}`",
                _txt(datos_tipo.get("n")),
                _txt(datos_tipo.get("aciertos")),
                _prop_celda(_mapa(datos_tipo["exactitud"])),
                _prop_celda(_mapa(tokens_tipo.get("precision"))),
                _prop_celda(_mapa(tokens_tipo.get("recall"))),
                _num(tokens_tipo.get("f1"), 4),
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Tipo de documento",
                "N",
                "Aciertos",
                "Exactitud (IC 95 %)",
                "Precisión tokens (IC 95 %)",
                "Recall tokens (IC 95 %)",
                "F1 tokens",
            ],
            filas_tipo,
        )
    )
    lineas.extend(["", f"{sub} Por campo", ""])
    por_campo = _mapa(extraccion["por_campo"])
    filas_campo = []
    for nombre, datos_campo in ((k, _mapa(v)) for k, v in por_campo.items()):
        tokens = _mapa(datos_campo.get("tokens"))
        filas_campo.append(
            [
                f"`{_txt(nombre)}`",
                f"`{_txt(datos_campo.get('tipo_documento'))}`",
                _txt(datos_campo.get("categoria")),
                _txt(datos_campo.get("n")),
                _txt(datos_campo.get("aciertos")),
                _prop_celda(_mapa(datos_campo["exactitud"])),
                "—" if not tokens else _num(tokens.get("f1"), 4),
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Campo",
                "Tipo de documento",
                "Categoría",
                "N",
                "Aciertos",
                "Exactitud (IC 95 %)",
                "F1 tokens",
            ],
            filas_campo,
        )
    )
    lineas.extend(["", f"{sub} F1 de tokens por campo de texto", ""])
    filas_texto = []
    for nombre, datos_campo in ((k, _mapa(v)) for k, v in por_campo.items()):
        tokens = _mapa(datos_campo.get("tokens"))
        if not tokens:
            continue
        filas_texto.append(
            [
                f"`{_txt(nombre)}`",
                _txt(tokens.get("tp")),
                _txt(tokens.get("fp")),
                _txt(tokens.get("fn")),
                _prop_celda(_mapa(tokens["precision"])),
                _prop_celda(_mapa(tokens["recall"])),
                _num(tokens.get("f1"), 4),
            ]
        )
    if filas_texto:
        lineas.extend(
            _tabla(
                [
                    "Campo",
                    "TP",
                    "FP",
                    "FN",
                    "Precisión tokens (IC 95 %)",
                    "Recall tokens (IC 95 %)",
                    "F1",
                ],
                filas_texto,
            )
        )
    else:
        lineas.append("Sin campos de texto evaluados.")
    lineas.append("")
    return lineas


def _matriz_confusion_md(titulo: str, datos: Mapping[str, Any], sin_clasificar: int) -> list[str]:
    clases = [str(clase) for clase in _lista(datos.get("clases"))]
    filas = [_lista(fila) for fila in _lista(datos.get("filas"))]
    cuerpo: list[list[str]] = []
    for indice, clase in enumerate(clases):
        valores = filas[indice] if indice < len(filas) else []
        cuerpo.append(
            [f"`{clase}`"]
            + [
                str(valores[columna] if columna < len(valores) else 0)
                for columna in range(len(clases))
            ]
        )
    lineas = [f"**{titulo}** (filas = esperado, columnas = predicho por el pipeline):", ""]
    lineas.extend(_tabla(["Esperado \\ Predicho", *[f"`{clase}`" for clase in clases]], cuerpo))
    lineas.append("")
    lineas.append(f"Documentos sin clasificar (predicho ausente): {sin_clasificar}.")
    lineas.append("")
    return lineas


def _seccion_clasificacion(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    clasificacion = _mapa(_mapa(datos["metricas"])["clasificacion"])
    tipo = _mapa(clasificacion["tipo"])
    calidad = _mapa(clasificacion["calidad"])
    lineas = [
        f"{nivel} Clasificación y calidad",
        "",
        f"Documentos evaluados: **{_txt(clasificacion.get('n'))}**.",
        "",
        f"- Accuracy de **tipo** (4 clases): **{_prop_celda(_mapa(tipo['accuracy']))}**.",
        f"- Accuracy de **calidad** (4 clases): **{_prop_celda(_mapa(calidad['accuracy']))}**.",
        "",
    ]
    lineas.extend(
        _matriz_confusion_md(
            "Matriz de confusión de tipo",
            _mapa(tipo["matriz_confusion"]),
            int(tipo.get("sin_clasificar", 0) or 0),
        )
    )
    lineas.extend(
        _matriz_confusion_md(
            "Matriz de confusión de calidad",
            _mapa(calidad["matriz_confusion"]),
            int(calidad.get("sin_clasificar", 0) or 0),
        )
    )
    return lineas


def _seccion_deteccion(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    deteccion = _mapa(_mapa(datos["metricas"])["deteccion"])
    micro = _mapa(deteccion["micro"])
    instancias = _mapa(deteccion["instancias_inyectadas"])
    reglas_macro = [str(regla) for regla in _lista(deteccion.get("reglas_macro"))]
    lineas = [
        f"{nivel} Detección de inconsistencias",
        "",
        "Se compara por `(legajo, regla)` el conjunto de reglas con Excepción abierta "
        "emitida por el pipeline (último intento de Verificación del detalle) contra el "
        "oráculo del Ground truth: TP, FP y FN. Recall por instancia inyectada = pares "
        "únicos `(legajo, regla)` de `inconsistencias_inyectadas` con Excepción abierta "
        "de esa regla.",
        "",
        f"- Global micro: TP={_txt(micro.get('tp'))}, FP={_txt(micro.get('fp'))}, "
        f"FN={_txt(micro.get('fn'))}; precisión **{_prop_celda(_mapa(micro['precision']))}**; "
        f"recall **{_prop_celda(_mapa(micro['recall']))}**.",
        f"- Global macro precisión: "
        f"**{_macro_texto(_mapa(deteccion['macro_precision']), 'reglas')}**; "
        f"macro recall: **{_macro_texto(_mapa(deteccion['macro_recall']), 'reglas')}**.",
        "- El macro se calcula solo sobre reglas con al menos un positivo del oráculo: "
        + (", ".join(f"`{regla}`" for regla in reglas_macro) if reglas_macro else "ninguna")
        + ". En el macro, una regla con positivos del oráculo y ninguna Excepción emitida "
        "cuenta precisión 0; las reglas sin positivos del oráculo no entran en el macro "
        "(sus FP sí suman al micro y se muestran en la tabla).",
        f"- Recall por instancia inyectada: **{_prop_celda(_mapa(instancias['recall']))}** "
        f"({_txt(instancias.get('detectadas'))}/{_txt(instancias.get('total'))} pares).",
        "",
    ]
    por_regla = _mapa(deteccion["por_regla"])
    filas = []
    for regla, datos_regla in ((k, _mapa(v)) for k, v in por_regla.items()):
        precision = _mapa(datos_regla.get("precision"))
        recall = _mapa(datos_regla.get("recall"))
        filas.append(
            [
                f"`{_txt(regla)}`",
                _txt(recall.get("n")),
                _txt(precision.get("n")),
                _txt(datos_regla.get("tp")),
                _txt(datos_regla.get("fp")),
                _txt(datos_regla.get("fn")),
                _prop_celda(precision),
                _prop_celda(recall),
                _prop_celda(_mapa(datos_regla.get("recall_inyectadas"))),
                f"{_txt(datos_regla.get('detectadas_inyectadas'))}/"
                f"{_txt(datos_regla.get('inyectadas'))}",
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Regla",
                "Positivos oráculo (N)",
                "Emitidas (N)",
                "TP",
                "FP",
                "FN",
                "Precisión (IC 95 %)",
                "Recall (IC 95 %)",
                "Recall instancias inyectadas (IC 95 %)",
                "Detectadas / inyectadas",
            ],
            filas,
        )
    )
    lineas.append("")
    return lineas


def _seccion_flujo(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    flujo = _mapa(_mapa(datos["metricas"])["flujo"])
    estados = _mapa(flujo["estados"])
    excepciones = _mapa(flujo["excepciones_abiertas_por_legajo"])
    fugas = _mapa(flujo["tasa_fugas"])
    lineas = [
        f"{nivel} Flujo humano: straight-through, revisión y fugas",
        "",
        "Estados tras `POST /procesar` (antes de la aprobación sintética de evaluación):",
        "",
    ]
    orden_estados = ["listo_para_aprobacion", "requiere_revision", "error_procesamiento"]
    estados_ordenados = [e for e in orden_estados if e in estados] + sorted(
        set(estados) - set(orden_estados)
    )
    filas_estados = [
        [
            f"`{_txt(estado)}`",
            _txt(_mapa(estados.get(estado)).get("conteo")),
            _prop_celda(_mapa(_mapa(estados.get(estado)).get("proporcion"))),
        ]
        for estado in estados_ordenados
    ]
    lineas.extend(_tabla(["Estado", "Legajos", "Proporción (IC 95 % Wilson)"], filas_estados))
    lineas.extend(
        [
            "",
            f"- Tasa straight-through (`listo_para_aprobacion`): "
            f"**{_prop_celda(_mapa(flujo['tasa_straight_through']))}**.",
            f"- Excepciones abiertas por legajo: media "
            f"**{_num(excepciones.get('media'), 3)}**, mediana "
            f"**{_num(excepciones.get('mediana'), 1)}**, máximo "
            f"**{_txt(excepciones.get('max'))}**, total "
            f"**{_txt(excepciones.get('total'))}** en "
            f"{_txt(excepciones.get('n_legajos'))} legajos.",
            "- Distribución de cantidad de Excepciones abiertas por legajo: "
            + (
                ", ".join(
                    f"{_txt(cantidad)} excepción(es): {_txt(legajos)} legajo(s)"
                    for cantidad, legajos in sorted(
                        _mapa(excepciones.get("distribucion")).items(),
                        key=lambda item: int(item[0]) if str(item[0]).isdigit() else 10**9,
                    )
                )
                or "—"
            )
            + ".",
            f"- Proporción de inconsistencias inyectadas que llegan a Excepción: "
            f"**{_prop_celda(_mapa(flujo['inconsistencias_inyectadas_que_llegan_a_excepcion']))}**.",
            f"- **Tasa de fugas** = legajos con Hallazgos no conformes del oráculo que "
            f"terminan en `listo_para_aprobacion`: "
            f"**{_prop_celda(fugas)}** (objetivo 0; N = legajos con Hallazgos no conformes "
            "del oráculo).",
            "- Legajos con fuga: "
            + (", ".join(f"`{x}`" for x in _lista(fugas.get("legajos"))) or "ninguno")
            + ".",
            "",
            "Excepciones abiertas por regla (solo reglas con al menos una):",
            "",
        ]
    )
    por_regla = _mapa(flujo["excepciones_por_regla"])
    filas_reglas = [
        [
            f"`{_txt(regla)}`",
            _txt(_mapa(datos_regla).get("legajos")),
            _txt(_mapa(datos_regla).get("total")),
        ]
        for regla, datos_regla in por_regla.items()
        if int(_mapa(datos_regla).get("total", 0) or 0) > 0
    ]
    if filas_reglas:
        lineas.extend(
            _tabla(["Regla", "Legajos con Excepción", "Total de Excepciones"], filas_reglas)
        )
    else:
        lineas.append("Sin Excepciones abiertas.")
    lineas.append("")
    return lineas


def _seccion_documento(datos: Mapping[str, Any], *, nivel: str = "##") -> list[str]:
    metricas = _mapa(datos["metricas"])
    documento = _mapa(metricas["documento_generado"])
    fuera = _mapa(documento["fuera_de_metrica"])
    docx = _mapa(documento["docx"])
    pdf = _mapa(documento["pdf"])
    golden = _mapa(documento["golden"])
    lineas = [
        f"{nivel} Documento generado",
        "",
        "Para cada legajo que termina en `listo_para_aprobacion`, el arnés invoca "
        "`POST /aprobar` y `POST /contrato` (Generación real) con el Operador sintético "
        "de evaluación y compara el texto normalizado extraído del DOCX (python-docx) y "
        "del PDF (pypdf) contra el golden derivado de la plantilla "
        f"`{_txt(golden.get('plantilla'))}` y del Ground truth, con fecha de emisión "
        f"`{_txt(golden.get('fecha_emision'))}` (reloj fijo).",
        "",
        f"- Legajos evaluados con contrato generado: **{_txt(documento.get('evaluados'))}**.",
        f"- Legajos fuera de esta métrica: **{_txt(fuera.get('total'))}** "
        f"(requiere_revision {_txt(fuera.get('requiere_revision'))}, "
        f"error_procesamiento {_txt(fuera.get('error_procesamiento'))}, "
        f"otros {_txt(fuera.get('otros'))}). Los legajos que requieren revisión no se "
        "aprueban en la evaluación.",
        "- Motivos y legajos fuera de la métrica:",
    ]
    motivos = [_mapa(motivo) for motivo in _lista(fuera.get("motivos"))]
    motivos_por_clave: dict[str, list[str]] = {}
    for motivo in motivos:
        clave = _txt(motivo.get("motivo"))
        legajo_id_motivo = _txt(motivo.get("legajo_id"))
        if clave == "error_procesamiento":
            detalle = (
                f"{legajo_id_motivo} ({_txt(motivo.get('paso_fallido'))}: "
                f"{_txt(motivo.get('error_codigo'))})"
            )
        else:
            detalle = legajo_id_motivo
        motivos_por_clave.setdefault(clave, []).append(detalle)
    if motivos_por_clave:
        for clave, ids_motivo in motivos_por_clave.items():
            lineas.append(
                f"  - `{clave}` ({len(ids_motivo)}): "
                + ", ".join(f"`{x}`" for x in ids_motivo)
                + "."
            )
    else:
        lineas.append("  - ninguno.")
    lineas.extend(
        [
            "",
            f"Golden: plantilla `{_txt(golden.get('plantilla'))}`, "
            f"{_txt(golden.get('marcadores_total'))} marcadores ("
            + ", ".join(f"`{_txt(m)}`" for m in _lista(golden.get("marcadores")))
            + ").",
            "",
        ]
    )

    def _resumen_mapa(mapa: Mapping[str, Any]) -> str:
        if not mapa:
            return "ninguno"
        return ", ".join(f"`{_txt(k)}` ({_txt(v)})" for k, v in mapa.items())

    filas = []
    for formato, datos_formato in (("DOCX", docx), ("PDF", pdf)):
        filas.append(
            [
                formato,
                _prop_celda(_mapa(datos_formato["texto_exacto"])),
                _prop_celda(_mapa(datos_formato["campos_correctos"])),
                _resumen_mapa(_mapa(datos_formato.get("faltantes_por_marcador"))),
                _resumen_mapa(_mapa(datos_formato.get("incorrectos_por_marcador"))),
                _txt(datos_formato.get("tokens_de_mas_total")),
            ]
        )
    lineas.extend(
        _tabla(
            [
                "Formato",
                "Texto normalizado exact-match al golden (IC 95 %)",
                "Campos/marcadores correctos (IC 95 %)",
                "Campos faltantes (marcador/casos)",
                "Campos con valor incorrecto (marcador/casos)",
                "Tokens de más",
            ],
            filas,
        )
    )
    lineas.extend(["", "Contratos generados que difieren del golden:", ""])
    legajos_obs = [_mapa(legajo) for legajo in _lista(datos.get("legajos"))]

    def _lista_corta(valor: Any) -> str:
        elementos = [_txt(item) for item in _lista(valor)]
        return ", ".join(f"`{item}`" for item in elementos) if elementos else "ninguno"

    filas_contratos = []
    for legajo_obs in legajos_obs:
        contrato_obs = legajo_obs.get("contrato")
        if not isinstance(contrato_obs, Mapping):
            continue
        if bool(contrato_obs.get("docx_exacto")) and bool(contrato_obs.get("pdf_exacto")):
            continue
        filas_contratos.append(
            [
                f"`{_txt(legajo_obs.get('legajo_id'))}`",
                "sí" if contrato_obs.get("docx_exacto") else "no",
                "sí" if contrato_obs.get("pdf_exacto") else "no",
                _lista_corta(contrato_obs.get("docx_campos_faltantes")),
                _lista_corta(contrato_obs.get("docx_campos_incorrectos")),
                _lista_corta(contrato_obs.get("docx_tokens_de_mas")),
                _lista_corta(contrato_obs.get("pdf_campos_faltantes")),
                _lista_corta(contrato_obs.get("pdf_campos_incorrectos")),
                _lista_corta(contrato_obs.get("pdf_tokens_de_mas")),
            ]
        )
    if filas_contratos:
        lineas.extend(
            _tabla(
                [
                    "Legajo",
                    "DOCX exacto",
                    "PDF exacto",
                    "DOCX faltantes",
                    "DOCX incorrectos",
                    "DOCX tokens de más",
                    "PDF faltantes",
                    "PDF incorrectos",
                    "PDF tokens de más",
                ],
                filas_contratos,
            )
        )
    elif int(documento.get("evaluados", 0) or 0) == 0:
        lineas.append("Sin contratos generados en esta corrida (N=0).")
    else:
        lineas.append("Todos los contratos generados coinciden exactamente con el golden.")
    lineas.append("")
    return lineas


def _seccion_costo(
    datos: Mapping[str, Any], *, nivel: str = "##", es_real: bool = False
) -> list[str]:
    costo = _mapa(_mapa(datos["metricas"])["costo_latencia"])
    fases = _mapa(costo["latencia_pared_por_fase"])
    total = _mapa(costo["total"])
    por_paso = _mapa(costo["por_paso"])
    por_llamada = _mapa(costo.get("por_llamada"))
    por_llamada_pasos = _mapa(por_llamada.get("por_paso"))
    por_legajo = _mapa(costo["por_legajo"])
    sub = _subnivel(nivel)
    lineas = [
        f"{nivel} Costo y latencia",
        "",
        f"> {_txt(costo.get('nota'))}",
        "",
        f"Método de percentil: {_txt(costo.get('metodo_percentil'))}.",
        "",
        (
            f"{sub} Latencia de pared por fase (ms, incluye red y modelo)"
            if es_real
            else f"{sub} Latencia de pared por fase (overhead del pipeline y arnés, ms)"
        ),
        "",
        (
            "Fases medidas por el arnés alrededor de las llamadas HTTP: `recepcion` "
            "(POST /api/legajos), `procesamiento` (POST /procesar: Clasificación + "
            "Extracción + Verificación), `aprobacion` (POST /aprobar), `generacion` "
            "(POST /contrato + descargas DOCX/PDF) y `total` por legajo. En la corrida "
            "real incluye la latencia de red y del modelo; es dependiente del host y no "
            "determinista."
            if es_real
            else "Fases medidas por el arnés alrededor de las llamadas HTTP: `recepcion` "
            "(POST /api/legajos), `procesamiento` (POST /procesar: Clasificación + Extracción "
            "+ Verificación), `aprobacion` (POST /aprobar), `generacion` (POST /contrato + "
            "descargas DOCX/PDF) y `total` por legajo. No incluye latencia de red ni de "
            "modelo; es dependiente del host y no determinista."
        ),
        "",
    ]
    orden_fases = ["recepcion", "procesamiento", "aprobacion", "generacion", "total"]
    fases_ordenadas = [f for f in orden_fases if f in fases] + sorted(
        set(fases) - set(orden_fases)
    )
    filas_fases = [
        [
            f"`{_txt(fase)}`",
            _txt(_mapa(fases.get(fase)).get("n")),
            _ms(_mapa(fases.get(fase)).get("p50_ms")),
            _ms(_mapa(fases.get(fase)).get("p95_ms")),
            _ms(_mapa(fases.get(fase)).get("total_ms")),
        ]
        for fase in fases_ordenadas
    ]
    lineas.extend(_tabla(["Fase", "N", "p50 (ms)", "p95 (ms)", "Total (ms)"], filas_fases))
    lineas.extend(
        [
            "",
            f"{sub} Latencia del Proveedor por llamada (desde `uso_proveedor`)",
            "",
            "Cada fila de `uso_proveedor` es una llamada lógica (una Clasificación o "
            "Extracción por Documento, con sus reintentos internos agregados).",
            "",
            f"- Llamadas con latencia registrada: **{_txt(por_llamada.get('n'))}**; "
            f"latencia por llamada p50 **{_ms(por_llamada.get('latencia_proveedor_ms_p50'))} ms**, "
            f"p95 **{_ms(por_llamada.get('latencia_proveedor_ms_p95'))} ms**, total "
            f"**{_ms(por_llamada.get('latencia_proveedor_ms_total'))} ms**.",
            "",
        ]
    )
    filas_llamada = [
        [
            f"`{_txt(paso)}`",
            _txt(_mapa(datos_paso).get("n")),
            _ms(_mapa(datos_paso).get("latencia_proveedor_ms_p50")),
            _ms(_mapa(datos_paso).get("latencia_proveedor_ms_p95")),
            _ms(_mapa(datos_paso).get("latencia_proveedor_ms_total")),
        ]
        for paso, datos_paso in por_llamada_pasos.items()
    ]
    if filas_llamada:
        lineas.extend(
            _tabla(
                [
                    "Paso",
                    "Llamadas",
                    "p50 por llamada (ms)",
                    "p95 por llamada (ms)",
                    "Total (ms)",
                ],
                filas_llamada,
            )
        )
        lineas.append("")
    lineas.extend(
        [
            f"{sub} Uso del Proveedor por Paso (desde `uso_proveedor` del detalle)",
            "",
        ]
    )
    if es_real:
        filas_pasos = [
            [
                f"`{_txt(paso)}`",
                _txt(_mapa(datos_paso).get("n_legajos")),
                _txt(_mapa(datos_paso).get("llamadas_total")),
                _txt(_mapa(datos_paso).get("tokens_entrada_total")),
                _txt(_mapa(datos_paso).get("tokens_salida_total")),
                _num(_mapa(datos_paso).get("costo_estimado_usd_total"), 4),
                f"{_txt(_mapa(datos_paso).get('costo_estimado_usd_por_legajo_p50'))} / "
                f"{_txt(_mapa(datos_paso).get('costo_estimado_usd_por_legajo_p95'))}",
                _txt(_mapa(datos_paso).get("latencia_proveedor_ms_total")),
                f"{_ms(_mapa(datos_paso).get('latencia_proveedor_ms_p50'))} / "
                f"{_ms(_mapa(datos_paso).get('latencia_proveedor_ms_p95'))}",
                _prop_celda(_mapa(_mapa(datos_paso).get("tasa_error"))),
                _txt(_mapa(datos_paso).get("errores_legajos")),
            ]
            for paso, datos_paso in por_paso.items()
        ]
        if filas_pasos:
            lineas.extend(
                _tabla(
                    [
                        "Paso",
                        "Legajos con uso",
                        "Llamadas",
                        "Tokens entrada total",
                        "Tokens salida total",
                        "Costo USD total",
                        "Costo USD p50 / p95 por legajo",
                        "Latencia Proveedor total por legajo (ms)",
                        "Latencia Proveedor por legajo p50 / p95 (ms)",
                        "Tasa de error (IC 95 %)",
                        "Errores",
                    ],
                    filas_pasos,
                )
            )
        else:
            lineas.append("Sin uso registrado del Proveedor.")
    else:
        filas_pasos = [
            [
                f"`{_txt(paso)}`",
                _txt(_mapa(datos_paso).get("n_legajos")),
                _txt(_mapa(datos_paso).get("llamadas_total")),
                _txt(_mapa(datos_paso).get("tokens_entrada_total")),
                _txt(_mapa(datos_paso).get("tokens_salida_total")),
                _num(_mapa(datos_paso).get("costo_estimado_usd_total"), 4),
                _txt(_mapa(datos_paso).get("latencia_proveedor_ms_total")),
                _ms(_mapa(datos_paso).get("latencia_proveedor_ms_p50")),
                _ms(_mapa(datos_paso).get("latencia_proveedor_ms_p95")),
            ]
            for paso, datos_paso in por_paso.items()
        ]
        if filas_pasos:
            lineas.extend(
                _tabla(
                    [
                        "Paso",
                        "Legajos",
                        "Llamadas",
                        "Tokens entrada",
                        "Tokens salida",
                        "Costo estimado USD",
                        "Latencia Proveedor total por legajo (ms)",
                        "p50 por legajo (ms)",
                        "p95 por legajo (ms)",
                    ],
                    filas_pasos,
                )
            )
        else:
            lineas.append("Sin uso registrado del Proveedor.")
    if es_real:
        lineas.extend(
            [
                "",
                f"{sub} Totales y distribución por legajo",
                "",
                f"- Llamadas registradas en `uso_proveedor`: "
                f"**{_txt(total.get('llamadas_uso_proveedor'))}** "
                f"(adaptador OpenCode Go (HTTP): "
                f"{_txt(total.get('llamadas_adaptador_proveedor'))}; "
                f"adaptador OcrFalso: {_txt(total.get('llamadas_adaptador_ocr'))}).",
                f"- Tokens de entrada: **{_txt(total.get('tokens_entrada'))}**; tokens de "
                f"salida: **{_txt(total.get('tokens_salida'))}**; costo estimado: "
                f"**USD {_num(total.get('costo_estimado_usd'), 4)}**; latencia informada "
                f"por el Proveedor total por legajo (suma de llamadas): "
                f"**{_txt(total.get('latencia_proveedor_ms'))} ms**; por llamada p50/p95 "
                f"**{_ms(por_llamada.get('latencia_proveedor_ms_p50'))}/"
                f"{_ms(por_llamada.get('latencia_proveedor_ms_p95'))} ms** "
                f"(N={_txt(por_llamada.get('n'))} llamadas).",
                f"- Tasa de error_procesamiento: "
                f"**{_prop_celda(_mapa(total.get('tasa_error_procesamiento')))}** "
                f"({_txt(total.get('legajos_error_procesamiento'))} legajos con Paso "
                "fallido).",
                f"- Por legajo (N={_txt(por_legajo.get('n'))}): latencia de pared total p50 "
                f"**{_ms(por_legajo.get('latencia_total_ms_p50'))} ms**, p95 "
                f"**{_ms(por_legajo.get('latencia_total_ms_p95'))} ms**; llamadas p50 "
                f"**{_ms(por_legajo.get('llamadas_p50'))}**, p95 "
                f"**{_ms(por_legajo.get('llamadas_p95'))}**; tokens de entrada/salida "
                f"totales **{_txt(por_legajo.get('tokens_entrada_total'))}/"
                f"{_txt(por_legajo.get('tokens_salida_total'))}** "
                f"(p50/p95 entrada "
                f"**{_ms(por_legajo.get('tokens_entrada_p50'))}/"
                f"{_ms(por_legajo.get('tokens_entrada_p95'))}**, salida "
                f"**{_ms(por_legajo.get('tokens_salida_p50'))}/"
                f"{_ms(por_legajo.get('tokens_salida_p95'))}**); costo total "
                f"**USD {_num(por_legajo.get('costo_estimado_usd_total'), 4)}** "
                f"(p50/p95 **USD {_txt(por_legajo.get('costo_estimado_usd_p50'))}/"
                f"{_txt(por_legajo.get('costo_estimado_usd_p95'))}**); latencia del "
                f"Proveedor p50/p95 **{_ms(por_legajo.get('latencia_proveedor_ms_p50'))}/"
                f"{_ms(por_legajo.get('latencia_proveedor_ms_p95'))} ms**.",
                "",
                "En la corrida real el costo y la latencia del Proveedor son valores "
                "medidos (costo `list_cost`/tabla en `uso_proveedor`; latencia informada "
                "por el adaptador); la latencia de pared incluye red y modelo.",
                "",
            ]
        )
        uso_opencode = _mapa(datos.get("uso_opencode"))
        if uso_opencode:
            por_modelo = _mapa(uso_opencode.get("por_modelo"))
            lineas.extend([f"{sub} Uso OpenCode por modelo (usage.opencode)", ""])
            filas_modelo = [
                [
                    f"`{_txt(_mapa(datos_modelo).get('proveedor'))}`",
                    f"`{_txt(_mapa(datos_modelo).get('modelo'))}`",
                    _txt(_mapa(datos_modelo).get("llamadas_http")),
                    _txt(_mapa(datos_modelo).get("tokens_entrada")),
                    _txt(_mapa(datos_modelo).get("tokens_salida")),
                    _txt(_mapa(datos_modelo).get("list_cost_usd")),
                    _txt(_mapa(datos_modelo).get("allowance_usd")),
                    _txt(_mapa(datos_modelo).get("billing_source") or "—"),
                ]
                for _, datos_modelo in por_modelo.items()
            ]
            if filas_modelo:
                lineas.extend(
                    _tabla(
                        [
                            "Proveedor",
                            "Modelo",
                            "Llamadas HTTP",
                            "Tokens entrada",
                            "Tokens salida",
                            "list_cost USD",
                            "allowance USD",
                            "billing_source",
                        ],
                        filas_modelo,
                    )
                )
            else:
                lineas.append("Sin llamadas registradas en usage.opencode.")
            lineas.append("")
            filas_tokens_opencode = []
            for _modelo, datos_modelo in por_modelo.items():
                tokens_opencode = _mapa(_mapa(datos_modelo).get("tokens_opencode"))
                if tokens_opencode:
                    detalle = ", ".join(
                        f"`{_txt(clave)}`={_txt(valor)}"
                        for clave, valor in tokens_opencode.items()
                    )
                    filas_tokens_opencode.append(
                        [f"`{_txt(_mapa(datos_modelo).get('modelo'))}`", detalle]
                    )
            if filas_tokens_opencode:
                lineas.extend(
                    [
                        f"{sub} Tokens reportados en `usage.opencode.tokens`",
                        "",
                    ]
                )
                lineas.extend(_tabla(["Modelo", "Tokens usage.opencode"], filas_tokens_opencode))
                lineas.append("")
            cotejo = _mapa(uso_opencode.get("cotejo"))
            if cotejo:
                lineas.extend(
                    [
                        f"{sub} Cotejo `usage.opencode` vs `uso_proveedor`",
                        "",
                        f"- Llamadas HTTP: **{_txt(cotejo.get('llamadas_http'))}** vs "
                        f"`uso_proveedor` **{_txt(cotejo.get('llamadas_uso_proveedor'))}** "
                        f"(coinciden: {'sí' if cotejo.get('llamadas_http_coinciden') else 'no'}).",
                        f"- Tokens de entrada: **{_txt(cotejo.get('tokens_entrada'))}** vs "
                        f"`uso_proveedor` **{_txt(cotejo.get('tokens_entrada_uso_proveedor'))}** "
                        f"(coinciden: {'sí' if cotejo.get('tokens_entrada_coinciden') else 'no'}); "
                        f"tokens de salida: **{_txt(cotejo.get('tokens_salida'))}** vs "
                        f"`uso_proveedor` **{_txt(cotejo.get('tokens_salida_uso_proveedor'))}** "
                        f"(coinciden: {'sí' if cotejo.get('tokens_salida_coinciden') else 'no'}).",
                        f"- Costo `list_cost`: **USD {_txt(cotejo.get('list_cost_usd'))}** vs "
                        f"`uso_proveedor` **USD {_txt(cotejo.get('costo_uso_proveedor_usd'))}**; "
                        f"diferencia **USD {_txt(cotejo.get('diferencia_costo_usd'))}** "
                        f"(coincide: {'sí' if cotejo.get('costo_coincide') else 'no'}).",
                        f"- Nota: {_txt(cotejo.get('nota'))}",
                        "",
                    ]
                )
        legajos_obs = [_mapa(legajo) for legajo in _lista(datos.get("legajos"))]
        if legajos_obs:
            lineas.extend([f"{sub} Por legajo (costo, latencia, tokens y error)", ""])
            filas_legajo = []
            for legajo in legajos_obs:
                uso_legajo = _mapa(legajo.get("uso_proveedor"))
                latencias = _mapa(legajo.get("latencias_ms"))
                es_error = legajo.get("estado_procesamiento") == "error_procesamiento"
                error_txt = (
                    f"{_txt(legajo.get('paso_fallido'))}: "
                    f"{_txt(legajo.get('error_codigo'))}"
                    if es_error
                    else "—"
                )
                filas_legajo.append(
                    [
                        f"`{_txt(legajo.get('legajo_id'))}`",
                        f"`{_txt(legajo.get('estado_procesamiento'))}`",
                        _txt(uso_legajo.get("llamadas")),
                        _txt(uso_legajo.get("tokens_entrada")),
                        _txt(uso_legajo.get("tokens_salida")),
                        _num(uso_legajo.get("costo_estimado_usd"), 4),
                        _txt(uso_legajo.get("latencia_ms")),
                        _ms(latencias.get("total")),
                        error_txt,
                    ]
                )
            lineas.extend(
                _tabla(
                    [
                        "Legajo",
                        "Estado",
                        "Llamadas",
                        "Tokens entrada",
                        "Tokens salida",
                        "Costo USD",
                        "Latencia Proveedor (ms)",
                        "Latencia pared (ms)",
                        "Error",
                    ],
                    filas_legajo,
                )
            )
            lineas.append("")
        return lineas
    lineas.extend(
        [
            "",
            f"{sub} Totales y distribución por legajo",
            "",
            f"- Llamadas registradas en `uso_proveedor`: "
            f"**{_txt(total.get('llamadas_uso_proveedor'))}** "
            f"(adaptador ProveedorFalso: {_txt(total.get('llamadas_adaptador_proveedor'))}; "
            f"adaptador OcrFalso: {_txt(total.get('llamadas_adaptador_ocr'))}).",
            f"- Tokens de entrada: **{_txt(total.get('tokens_entrada'))}**; tokens de salida: "
            f"**{_txt(total.get('tokens_salida'))}**; costo estimado: "
            f"**USD {_num(total.get('costo_estimado_usd'), 4)}**; latencia informada por el "
            f"Proveedor total por legajo (suma de llamadas): "
            f"**{_txt(total.get('latencia_proveedor_ms'))} ms**; por llamada p50/p95 "
            f"**{_ms(por_llamada.get('latencia_proveedor_ms_p50'))}/"
            f"{_ms(por_llamada.get('latencia_proveedor_ms_p95'))} ms** "
            f"(N={_txt(por_llamada.get('n'))} llamadas).",
            f"- Por legajo (N={_txt(por_legajo.get('n'))}): latencia de pared total p50 "
            f"**{_ms(por_legajo.get('latencia_total_ms_p50'))} ms**, p95 "
            f"**{_ms(por_legajo.get('latencia_total_ms_p95'))} ms**; llamadas p50 "
            f"**{_ms(por_legajo.get('llamadas_p50'))}**, p95 "
            f"**{_ms(por_legajo.get('llamadas_p95'))}**; tokens de entrada/salida totales "
            f"**{_txt(por_legajo.get('tokens_entrada_total'))}/"
            f"{_txt(por_legajo.get('tokens_salida_total'))}**; "
            f"costo total **USD {_num(por_legajo.get('costo_estimado_usd_total'), 4)}**; latencia "
            f"del Proveedor p50/p95 **{_ms(por_legajo.get('latencia_proveedor_ms_p50'))}/"
            f"{_ms(por_legajo.get('latencia_proveedor_ms_p95'))} ms**.",
            "",
            "Con ProveedorFalso el costo y la latencia del modelo no aplican (el adaptador "
            "informa uso simbólico: 0 tokens de entrada/salida, USD 0 y 0 ms); lo medido en "
            "la tabla de fases es el overhead propio del pipeline y del arnés.",
            "",
        ]
    )
    return lineas


def _seccion_fallas(
    datos: Mapping[str, Any], *, nivel: str = "##", es_real: bool = False
) -> list[str]:
    fallas = _mapa(_mapa(datos["metricas"])["analisis_fallas"])
    sub = _subnivel(nivel)
    lineas = [
        f"{nivel} Análisis de fallas",
        "",
        (
            "Sin perturbaciones del simulador en la corrida real: las causas se derivan "
            "de la salida del modelo y del pipeline. Todos los ids de legajo y valores "
            "mostrados son sintéticos del dataset versionado."
            if es_real
            else "Causas cruzadas con las perturbaciones sembradas del simulador (semilla "
            "y tasas en Condiciones). Todos los ids de legajo y valores mostrados son "
            "sintéticos del dataset versionado."
        ),
        "",
        f"{sub} Perturbaciones del simulador",
        "",
    ]
    if es_real:
        lineas.extend(
            [
                "No se aplicaron perturbaciones del simulador en la corrida real "
                "(`OcrFalso` usa el texto derivado del Ground truth sin ruido).",
                "",
            ]
        )
    else:
        resumen = _mapa(fallas["resumen_perturbaciones"])
        filas_pert = [
            [f"`{_txt(tipo)}`", _txt(cantidad)]
            for tipo, cantidad in _mapa(resumen.get("por_tipo")).items()
        ]
        filas_pert.append(["**Total**", f"**{_txt(resumen.get('total'))}**"])
        lineas.extend(_tabla(["Tipo de perturbación", "Cantidad"], filas_pert))
    lineas.extend(["", f"{sub} Peores campos (menor exact-match)", ""])
    peores_campos = [_mapa(item) for item in _lista(fallas.get("peores_campos"))]
    if peores_campos:
        lineas.extend(
            _tabla(
                ["Campo", "Tipo de documento", "N", "Aciertos", "Errores", "Exactitud (IC 95 %)"],
                [
                    [
                        f"`{_txt(item.get('campo'))}`",
                        f"`{_txt(item.get('tipo_documento'))}`",
                        _txt(item.get("n")),
                        _txt(item.get("aciertos")),
                        _txt(item.get("errores")),
                        _prop_celda(_mapa(item.get("exactitud"))),
                    ]
                    for item in peores_campos
                ],
            )
        )
    else:
        lineas.append("Sin errores de exactitud por campo en esta corrida.")
    lineas.extend(["", f"{sub} Peores reglas (menor recall / más FP)", ""])
    peores_reglas = [_mapa(item) for item in _lista(fallas.get("peores_reglas"))]
    if peores_reglas:
        lineas.extend(
            _tabla(
                ["Regla", "TP", "FP", "FN", "Precisión (IC 95 %)", "Recall (IC 95 %)"],
                [
                    [
                        f"`{_txt(item.get('regla_id'))}`",
                        _txt(item.get("tp")),
                        _txt(item.get("fp")),
                        _txt(item.get("fn")),
                        _prop_celda(_mapa(item.get("precision"))),
                        _prop_celda(_mapa(item.get("recall"))),
                    ]
                    for item in peores_reglas
                ],
            )
        )
    else:
        lineas.append("Sin falsos positivos ni falsos negativos contra el oráculo.")
    lineas.extend(["", f"{sub} Falsos positivos más frecuentes", ""])
    fp_frecuentes = [_mapa(item) for item in _lista(fallas.get("falsos_positivos_frecuentes"))]
    if fp_frecuentes:
        lineas.extend(
            _tabla(
                ["Regla", "FP"],
                [
                    [f"`{_txt(item.get('regla_id'))}`", _txt(item.get("fp"))]
                    for item in fp_frecuentes
                ],
            )
        )
    else:
        lineas.append("Sin falsos positivos.")
    lineas.extend(["", f"{sub} Ejemplos de errores en campos", ""])
    ejemplos = [_mapa(item) for item in _lista(fallas.get("ejemplos_campos"))]
    total_ejemplos = int(fallas.get("ejemplos_campos_total", len(ejemplos)) or 0)
    if ejemplos:
        lineas.append(f"Mostrando {len(ejemplos)} de {total_ejemplos} errores de campo.")
        lineas.append("")
        lineas.extend(
            _tabla(
                [
                    "Legajo",
                    "Documento",
                    "Campo",
                    "Esperado (GT)",
                    "Obtenido (pipeline)",
                    "Confianza / origen / causa",
                    "Causa / origen" if es_real else "Causa simulada",
                ],
                [
                    [
                        f"`{_txt(item.get('legajo_id'))}`",
                        f"`{_txt(item.get('doc_id'))}`",
                        f"`{_txt(item.get('campo'))}`",
                        _celda(item.get("esperado")),
                        _celda(item.get("obtenido"))
                        if item.get("obtenido") is not None
                        else "— (ausente)",
                        f"{_txt(item.get('confianza') or '—')} / "
                        f"{_txt(item.get('origen') or '—')} / "
                        f"{_txt(item.get('causa_baja') or '—')}",
                        _celda(item.get("causa")),
                    ]
                    for item in ejemplos
                ],
            )
        )
    else:
        lineas.append("Sin errores de extracción en esta corrida.")
    lineas.extend(["", f"{sub} Ejemplos de errores de clasificación", ""])
    ejemplos_cls = [_mapa(item) for item in _lista(fallas.get("ejemplos_clasificacion"))]
    if ejemplos_cls:
        lineas.extend(
            _tabla(
                [
                    "Legajo",
                    "Documento",
                    "Tipo esperado → obtenido",
                    "Calidad esperada → obtenida",
                    "Causa",
                ],
                [
                    [
                        f"`{_txt(item.get('legajo_id'))}`",
                        f"`{_txt(item.get('doc_id'))}`",
                        f"`{_txt(item.get('tipo_esperado'))}` → "
                        f"`{_txt(item.get('tipo_obtenido'))}`",
                        f"`{_txt(item.get('calidad_esperada'))}` → "
                        f"`{_txt(item.get('calidad_obtenida'))}`",
                        _celda(item.get("causa")),
                    ]
                    for item in ejemplos_cls
                ],
            )
        )
    else:
        lineas.append("Sin errores de clasificación en esta corrida.")
    for titulo, clave in (
        ("Ejemplos de reglas — falsos negativos", "ejemplos_reglas_fn"),
        ("Ejemplos de reglas — falsos positivos", "ejemplos_reglas_fp"),
    ):
        lineas.extend(["", f"{sub} {titulo}", ""])
        ejemplos_regla = [_mapa(item) for item in _lista(fallas.get(clave))]
        if ejemplos_regla:
            lineas.extend(
                _tabla(
                    ["Legajo", "Regla", "Esperado", "Obtenido", "Causa"],
                    [
                        [
                            f"`{_txt(item.get('legajo_id'))}`",
                            f"`{_txt(item.get('regla_id'))}`",
                            _celda(item.get("esperado")),
                            _celda(item.get("obtenido")),
                            _celda(item.get("causa")),
                        ]
                        for item in ejemplos_regla
                    ],
                )
            )
        else:
            lineas.append("Sin casos en esta corrida.")
    lineas.extend(["", f"{sub} Legajos con error_procesamiento", ""])
    errores = [_mapa(item) for item in _lista(fallas.get("legajos_error_procesamiento"))]
    if errores:
        lineas.extend(
            _tabla(
                ["Legajo", "Paso fallido", "Código", "Causa"],
                [
                    [
                        f"`{_txt(item.get('legajo_id'))}`",
                        f"`{_txt(item.get('paso_fallido'))}`",
                        f"`{_txt(item.get('error_codigo'))}`",
                        _celda(item.get("causa")),
                    ]
                    for item in errores
                ],
            )
        )
    else:
        lineas.append("Sin legajos en `error_procesamiento` en esta corrida.")
    lineas.append("")
    return lineas


def _seccion_limites(
    datos: Mapping[str, Any], *, nivel: str = "##", es_real: bool = False
) -> list[str]:
    dataset = _mapa(datos["dataset"])
    n_legajos = _txt(dataset.get("legajos"))
    n_documentos = _txt(dataset.get("documentos"))
    if es_real:
        condiciones = _mapa(datos["condiciones"])
        modelos = (
            f"`{_txt(condiciones.get('modelo_clasificacion'))}` / "
            f"`{_txt(condiciones.get('modelo_extraccion'))}`"
        )
        return [
            f"{nivel} Límites",
            "",
            "- esta corrida real con OpenCode Go mide el modelo y el pipeline completo "
            "sobre el split `eval` congelado con N=30; no es producción ni un benchmark "
            "independiente.",
            f"- N chico: {n_legajos} legajos y {n_documentos} documentos sintéticos; los "
            "intervalos de Wilson son anchos y no reemplazan una medición con más casos.",
            "- El dataset es sintético y de demostración (plantillas, nombres y montos "
            "inventados): no representa documentos reales ni PII real; los resultados no "
            "son asesoramiento legal.",
            "- No es holdout ciego: se usó `dev` para desarrollo y ajuste de prompts; el "
            "split `eval` se usó para medir en esta corrida.",
            f"- Una sola corrida, un solo modelo ({modelos}) y una sola fecha UTC; no mide "
            "variabilidad entre corridas, proveedores ni modelos alternativos.",
            "- El OCR de referencia es `OcrFalso` con el texto derivado del Ground truth "
            "sin perturbaciones (sin ruido): mide el modelo sobre texto visible perfecto y "
            "no mide OCR real (Tesseract) ni documentos reales.",
            "- El costo (`list_cost`/`allowance` informados por OpenCode Go) y la latencia "
            "dependen del proveedor, del plan, de los precios de lista y de la red/host; "
            "no son una factura propia ni una latencia garantizada.",
            "- El PDF del contrato se genera con ConvertidorPdfFalso (reportlab), no con "
            "LibreOffice real; no se resuelven Excepciones humanas ni se reintentan Pasos "
            "fallidos: los legajos con error o revisión quedan fuera de la métrica del "
            "contrato generado.",
            "- Los parámetros de las reglas son los declarados en Condiciones y son "
            "decisiones de demostración (ADR 0011), no reglas legales de negocio.",
            "",
        ]
    return [
        f"{nivel} Límites",
        "",
        "- esta corrida determinista con ProveedorFalso/OcrFalso mide pipeline, reglas y "
        "arnés; no mide la calidad de un LLM; el split eval no es holdout ciego: se usó "
        "dev para desarrollo.",
        f"- N chico: {n_legajos} legajos y {n_documentos} documentos sintéticos; los "
        "intervalos de Wilson son anchos y no reemplazan una medición con más casos.",
        "- El dataset es sintético y de demostración (plantillas, nombres y montos "
        "inventados): no representa documentos reales ni PII real; los resultados no son "
        "asesoramiento legal.",
        "- ProveedorFalso/OcrFalso y el simulador son deterministas y simbólicos: los "
        "tokens, el costo y la latencia del Proveedor son 0 (no aplican) y las tasas de "
        "perturbación declaradas en Condiciones son parámetros de diseño del arnés, no "
        "errores medidos de un modelo.",
        "- La latencia de pared se mide sobre TestClient en el host, incluye el overhead "
        "del arnés y no es determinista ni comparable entre máquinas.",
        "- El PDF del contrato se genera con ConvertidorPdfFalso (reportlab), no con "
        "LibreOffice real; el OCR es OcrFalso, no Tesseract real; la corrida no usa red "
        "ni clave de OpenCode Go.",
        "- Los parámetros de las reglas y del simulador son los declarados en Condiciones "
        "y son decisiones de demostración (ADR 0011), no reglas legales de negocio.",
        "- La corrida no resuelve Excepciones humanas ni reintenta Pasos fallidos: los "
        "legajos que requieren revisión quedan fuera de la métrica del contrato generado.",
        "",
    ]


def _seccion_corrida_real() -> list[str]:
    return [
        ENCABEZADO_REAL,
        "",
        "La corrida real con OpenCode Go sobre el split `eval` congelado no se ejecutó en "
        "este ticket: queda **pendiente de clave OpenCode Go** y se habilita en el ticket "
        "12. Esta sección no reporta números reales ni simulados como reales.",
        "",
        "Comando previsto (requiere `OPENCODE_API_KEY` en el entorno o `.env.local` y "
        "presupuesto acotado):",
        "",
        "```bash",
        "make eval-real",
        "docagent eval --proveedor opencode-go --split eval",
        "```",
        "",
    ]


def _seccion_corrida_real_ejecutada(datos_real: Mapping[str, Any]) -> list[str]:
    condiciones = _mapa(datos_real.get("condiciones"))
    dataset = _mapa(datos_real.get("dataset"))
    parcial = _mapa(datos_real.get("corrida_parcial"))
    uso_opencode = _mapa(datos_real.get("uso_opencode"))
    total_opencode = _mapa(uso_opencode.get("total"))
    costo = _mapa(_mapa(_mapa(datos_real.get("metricas")).get("costo_latencia")).get("total"))
    lineas: list[str] = [
        ENCABEZADO_REAL_EJECUTADA,
        "",
        "> Sección generada desde el JSON crudo `docs/eval/real-opencode.json`; no editar "
        "a mano. Dataset sintético: todos los legajos, ids y valores son ficticios y sin "
        "PII real.",
        "",
        "Esta es la corrida real del split `eval` con `ProveedorOpenCodeGo` y `OcrFalso` "
        "derivado del Ground truth sin perturbaciones. Mide el modelo real y el pipeline "
        "completo (Recepción → Clasificación → Extracción → Verificación → Aprobación "
        "sintética → Generación); la corrida determinista de la sección anterior mide el "
        "pipeline, las reglas y el arnés con ProveedorFalso/OcrFalso y simulador.",
        "",
    ]
    if bool(parcial.get("parcial")):
        lineas.extend(
            [
                "> **Corrida parcial por presupuesto**: legajos completados "
                f"**{_txt(parcial.get('legajos_completados'))}** de "
                f"{_txt(parcial.get('legajos_totales'))}; motivo "
                f"`{_txt(parcial.get('motivo'))}`; costo total "
                f"**USD {_txt(parcial.get('costo_total_usd'))}** "
                f"(`list_cost` **USD {_txt(parcial.get('list_cost_total_usd', '—'))}**, "
                f"`uso_proveedor` **USD {_txt(parcial.get('costo_uso_proveedor_usd', '—'))}**); "
                f"tope de corrida `USD {_txt(condiciones.get('presupuesto_usd_corrida', '—'))}`. "
                "Los legajos alcanzados por el corte quedan en `error_procesamiento` con "
                "código `presupuesto_excedido` y no se hicieron llamadas posteriores.",
                "",
            ]
        )
    else:
        lineas.extend(
            [
                f"- **Corrida completa**: legajos completados "
                f"**{_txt(parcial.get('legajos_completados'))}** de "
                f"{_txt(parcial.get('legajos_totales'))}; costo total "
                f"**USD {_txt(parcial.get('costo_total_usd', costo.get('costo_estimado_usd')))}** "
                f"(`list_cost` **USD {_txt(total_opencode.get('list_cost_usd', '—'))}**); "
                f"dataset `{_txt(dataset.get('version'))}` split "
                f"`{_txt(dataset.get('split'))}`, hash del manifiesto "
                f"`{_txt(dataset.get('hash_manifiesto'))}`.",
                "",
            ]
        )
    lineas.extend(_seccion_resumen(datos_real, nivel="###", es_real=True))
    lineas.append("")
    lineas.extend(_seccion_condiciones(datos_real, nivel="###", es_real=True))
    lineas.extend(_seccion_composicion(datos_real, nivel="###"))
    lineas.extend(_seccion_oraculo(datos_real, nivel="###"))
    lineas.extend(_seccion_extraccion(datos_real, nivel="###"))
    lineas.extend(_seccion_clasificacion(datos_real, nivel="###"))
    lineas.extend(_seccion_deteccion(datos_real, nivel="###"))
    lineas.extend(_seccion_flujo(datos_real, nivel="###"))
    lineas.extend(_seccion_documento(datos_real, nivel="###"))
    lineas.extend(_seccion_costo(datos_real, nivel="###", es_real=True))
    lineas.extend(_seccion_fallas(datos_real, nivel="###", es_real=True))
    lineas.extend(_seccion_limites(datos_real, nivel="###", es_real=True))
    return lineas


def _secciones_deterministas(datos: Mapping[str, Any]) -> list[str]:
    lineas: list[str] = []
    lineas.extend(_seccion_resumen(datos))
    lineas.append("")
    lineas.extend(_seccion_condiciones(datos))
    lineas.extend(_seccion_composicion(datos))
    lineas.extend(_seccion_oraculo(datos))
    lineas.extend(_seccion_extraccion(datos))
    lineas.extend(_seccion_clasificacion(datos))
    lineas.extend(_seccion_deteccion(datos))
    lineas.extend(_seccion_flujo(datos))
    lineas.extend(_seccion_documento(datos))
    lineas.extend(_seccion_costo(datos))
    lineas.extend(_seccion_fallas(datos))
    lineas.extend(_seccion_limites(datos))
    return lineas


def generar_reporte(
    datos: Mapping[str, Any] | None = None,
    *,
    datos_real: Mapping[str, Any] | None = None,
) -> str:
    """Devuelve el markdown completo del reporte desde el/los JSON crudos.

    - ``generar_reporte(datos)``: reporte de la corrida determinista con la sección
      de corrida real pendiente (compatibilidad con el ticket 11).
    - ``generar_reporte(datos, datos_real=real)``: reporte final con la corrida
      determinista íntegra y la sección «Corrida real — OpenCode Go» generada
      desde el JSON real.
    - ``generar_reporte(datos_real=real)``: reporte solo de la corrida real.
    """
    if datos is None and datos_real is None:
        raise ValueError("Se requiere el JSON de la corrida determinista o el real.")
    lineas: list[str] = []
    if datos is not None and datos_real is None:
        lineas.extend(
            [
                "# Evaluación de DocAgent — corrida determinista",
                "",
                "> Archivo generado por `docagent eval` (o `make eval`) desde el JSON crudo "
                "`docs/eval/determinista.json`; no editar a mano. Dataset sintético: todos los "
                "legajos, ids y valores son ficticios y sin PII real.",
                "",
                "Esta es la corrida determinista del split `eval` con ProveedorFalso, OcrFalso y "
                "ConvertidorPdfFalso, sin red ni clave. Mide el pipeline real (Recepción → "
                "Clasificación → Extracción → Verificación → Aprobación sintética → Generación) "
                "sobre el dataset versionado; la corrida real con OpenCode Go queda pendiente "
                "para el ticket 12 (ver la última sección).",
                "",
            ]
        )
        lineas.extend(_secciones_deterministas(datos))
        lineas.extend(_seccion_corrida_real())
    elif datos is not None and datos_real is not None:
        lineas.extend(
            [
                "# Evaluación de DocAgent",
                "",
                "> Archivo generado por `docagent eval` desde los JSON crudos "
                "`docs/eval/determinista.json` y `docs/eval/real-opencode.json`; no editar a "
                "mano. Dataset sintético: todos los legajos, ids y valores son ficticios y sin "
                "PII real.",
                "",
                "## Qué mide cada corrida",
                "",
                "- **Corrida determinista (`ProveedorFalso` + `OcrFalso` + simulador):** mide "
                "el pipeline, las reglas, el arnés y la reproducibilidad con perturbaciones "
                "sembradas declaradas; no mide la calidad de un LLM.",
                "- **Corrida real (OpenCode Go + `OcrFalso` con texto derivado del Ground truth "
                "sin perturbaciones):** mide el modelo real y el pipeline completo sobre el "
                "split `eval` congelado; es una sola corrida con N=30, datos sintéticos y OCR "
                "de referencia sin ruido.",
                "",
                "## Corrida determinista — ProveedorFalso",
                "",
                "Corrida determinista del split `eval` con ProveedorFalso, OcrFalso y "
                "ConvertidorPdfFalso, sin red ni clave. Mide el pipeline real (Recepción → "
                "Clasificación → Extracción → Verificación → Aprobación sintética → Generación) "
                "sobre el dataset versionado; sus números son reproducibles con `make eval`.",
                "",
            ]
        )
        lineas.extend(_secciones_deterministas(datos))
        lineas.extend(_seccion_corrida_real_ejecutada(datos_real))
    else:
        assert datos_real is not None
        lineas.extend(
            [
                "# Evaluación de DocAgent — corrida real OpenCode Go",
                "",
                "> Archivo generado por `docagent eval --proveedor opencode-go` desde el JSON "
                "crudo `docs/eval/real-opencode.json`; no editar a mano. Dataset sintético: "
                "todos los legajos, ids y valores son ficticios y sin PII real.",
                "",
            ]
        )
        lineas.extend(_seccion_corrida_real_ejecutada(datos_real))

    texto = "\n".join(lineas)
    while "\n\n\n" in texto:
        texto = texto.replace("\n\n\n", "\n\n")
    return texto.rstrip() + "\n"


def escribir_reporte(
    datos: Mapping[str, Any] | None,
    ruta: str | Path,
    *,
    datos_real: Mapping[str, Any] | None = None,
) -> Path:
    """Escribe el reporte markdown en ``ruta`` creando directorios si faltan."""
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(generar_reporte(datos, datos_real=datos_real), encoding="utf-8")
    return destino


__all__ = [
    "ENCABEZADO_REAL",
    "ENCABEZADO_REAL_EJECUTADA",
    "escribir_reporte",
    "generar_reporte",
]
