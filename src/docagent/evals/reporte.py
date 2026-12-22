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


def _seccion_resumen(datos: Mapping[str, Any]) -> list[str]:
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
            f"USD {_num(total_costo.get('costo_estimado_usd'), 2)} — con ProveedorFalso no aplica "
            "(uso simbólico)",
            _txt(dataset.get("legajos")),
            "legajos evaluados; tokens de entrada/salida = 0",
        ],
        [
            "Latencia de pared total por legajo (p50 / p95)",
            f"{_ms(por_legajo.get('latencia_total_ms_p50'))} / "
            f"{_ms(por_legajo.get('latencia_total_ms_p95'))} ms",
            _txt(por_legajo.get("n")),
            "overhead propio del pipeline y arnés; no determinista",
        ],
    ]
    lineas = [
        "## Resumen de resultados",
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


def _seccion_condiciones(datos: Mapping[str, Any]) -> list[str]:
    condiciones = _mapa(datos["condiciones"])
    dataset = _mapa(datos["dataset"])
    simulador = _mapa(datos["simulador"])
    config = _mapa(simulador["config"])
    reglas = _mapa(condiciones["reglas"])
    parametros = _mapa(reglas["parametros"])
    entorno = _mapa(condiciones["entorno"])
    prompts = _mapa(condiciones["versiones_prompt"])
    dataset_cond = _mapa(condiciones["dataset"])
    lineas = [
        "## Condiciones",
        "",
        f"- **Fecha de la corrida**: `{_txt(condiciones['fecha_corrida'])}`.",
        f"- **Commit evaluado**: `{_txt(condiciones['commit'])}`.",
        f"- **Tipo de corrida**: `{_txt(condiciones['tipo_corrida'])}` "
        "(sin red ni clave; ProveedorFalso + OcrFalso + ConvertidorPdfFalso).",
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
        "- **Simulador**: versión "
        f"`{_txt(config.get('version'))}`, semilla `{_txt(config.get('semilla'))}`, "
        f"`tasa_error_clasificacion` = {_txt(config.get('tasa_error_clasificacion'))}, "
        f"`tasa_campo_omitido` = {_txt(config.get('tasa_campo_omitido'))}, "
        f"`tasa_valor_erroneo` = {_txt(config.get('tasa_valor_erroneo'))}, "
        f"`tasa_error_ocr` = {_txt(config.get('tasa_error_ocr'))}.",
        f"- **Entorno**: Python `{_txt(entorno.get('python'))}`, "
        f"`{_txt(entorno.get('plataforma'))}`, paquete `docagent` "
        f"`{_txt(entorno.get('docagent'))}`.",
        "",
    ]
    conteos = _mapa(simulador["conteos"])
    if conteos:
        lineas.append(
            "Perturbaciones sembradas aplicadas por el simulador: "
            + ", ".join(f"`{_txt(k)}` {_txt(v)}" for k, v in conteos.items())
            + "."
        )
        lineas.append("")
    return lineas


def _seccion_composicion(datos: Mapping[str, Any]) -> list[str]:
    dataset = _mapa(datos["dataset"])
    lineas = [
        "## Composición del dataset",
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


def _seccion_oraculo(datos: Mapping[str, Any]) -> list[str]:
    oraculo = _mapa(_mapa(datos["metricas"])["oraculo"])
    lineas = [
        "## Oráculo",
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


def _seccion_extraccion(datos: Mapping[str, Any]) -> list[str]:
    extraccion = _mapa(_mapa(datos["metricas"])["extraccion"])
    global_ext = _mapa(extraccion["global"])
    texto = _mapa(global_ext["texto"])
    lineas = [
        "## Exactitud por campo",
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
        "### Por tipo de documento",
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
    lineas.extend(["", "### Por campo", ""])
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
    lineas.extend(["", "### F1 de tokens por campo de texto", ""])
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


def _seccion_clasificacion(datos: Mapping[str, Any]) -> list[str]:
    clasificacion = _mapa(_mapa(datos["metricas"])["clasificacion"])
    tipo = _mapa(clasificacion["tipo"])
    calidad = _mapa(clasificacion["calidad"])
    lineas = [
        "## Clasificación y calidad",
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


def _seccion_deteccion(datos: Mapping[str, Any]) -> list[str]:
    deteccion = _mapa(_mapa(datos["metricas"])["deteccion"])
    micro = _mapa(deteccion["micro"])
    instancias = _mapa(deteccion["instancias_inyectadas"])
    reglas_macro = [str(regla) for regla in _lista(deteccion.get("reglas_macro"))]
    lineas = [
        "## Detección de inconsistencias",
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


def _seccion_flujo(datos: Mapping[str, Any]) -> list[str]:
    flujo = _mapa(_mapa(datos["metricas"])["flujo"])
    estados = _mapa(flujo["estados"])
    excepciones = _mapa(flujo["excepciones_abiertas_por_legajo"])
    fugas = _mapa(flujo["tasa_fugas"])
    lineas = [
        "## Flujo humano: straight-through, revisión y fugas",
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


def _seccion_documento(datos: Mapping[str, Any]) -> list[str]:
    metricas = _mapa(datos["metricas"])
    documento = _mapa(metricas["documento_generado"])
    fuera = _mapa(documento["fuera_de_metrica"])
    docx = _mapa(documento["docx"])
    pdf = _mapa(documento["pdf"])
    golden = _mapa(documento["golden"])
    lineas = [
        "## Documento generado",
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
    else:
        lineas.append("Todos los contratos generados coinciden exactamente con el golden.")
    lineas.append("")
    return lineas


def _seccion_costo(datos: Mapping[str, Any]) -> list[str]:
    costo = _mapa(_mapa(datos["metricas"])["costo_latencia"])
    fases = _mapa(costo["latencia_pared_por_fase"])
    total = _mapa(costo["total"])
    por_paso = _mapa(costo["por_paso"])
    por_legajo = _mapa(costo["por_legajo"])
    lineas = [
        "## Costo y latencia",
        "",
        f"> {_txt(costo.get('nota'))}",
        "",
        f"Método de percentil: {_txt(costo.get('metodo_percentil'))}.",
        "",
        "### Latencia de pared por fase (overhead del pipeline y arnés, ms)",
        "",
        "Fases medidas por el arnés alrededor de las llamadas HTTP: `recepcion` "
        "(POST /api/legajos), `procesamiento` (POST /procesar: Clasificación + Extracción "
        "+ Verificación), `aprobacion` (POST /aprobar), `generacion` (POST /contrato + "
        "descargas DOCX/PDF) y `total` por legajo. No incluye latencia de red ni de "
        "modelo; es dependiente del host y no determinista.",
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
            "### Uso del Proveedor por Paso (desde `uso_proveedor` del detalle)",
            "",
        ]
    )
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
                    "Latencia Proveedor total (ms)",
                    "p50 por legajo (ms)",
                    "p95 por legajo (ms)",
                ],
                filas_pasos,
            )
        )
    else:
        lineas.append("Sin uso registrado del Proveedor.")
    lineas.extend(
        [
            "",
            "### Totales y distribución por legajo",
            "",
            f"- Llamadas registradas en `uso_proveedor`: "
            f"**{_txt(total.get('llamadas_uso_proveedor'))}** "
            f"(adaptador ProveedorFalso: {_txt(total.get('llamadas_adaptador_proveedor'))}; "
            f"adaptador OcrFalso: {_txt(total.get('llamadas_adaptador_ocr'))}).",
            f"- Tokens de entrada: **{_txt(total.get('tokens_entrada'))}**; tokens de salida: "
            f"**{_txt(total.get('tokens_salida'))}**; costo estimado: "
            f"**USD {_num(total.get('costo_estimado_usd'), 4)}**; latencia informada por el "
            f"Proveedor: **{_txt(total.get('latencia_proveedor_ms'))} ms**.",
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


def _seccion_fallas(datos: Mapping[str, Any]) -> list[str]:
    fallas = _mapa(_mapa(datos["metricas"])["analisis_fallas"])
    lineas = [
        "## Análisis de fallas",
        "",
        "Causas cruzadas con las perturbaciones sembradas del simulador (semilla y tasas "
        "en Condiciones). Todos los ids de legajo y valores mostrados son sintéticos del "
        "dataset versionado.",
        "",
        "### Perturbaciones del simulador",
        "",
    ]
    resumen = _mapa(fallas["resumen_perturbaciones"])
    filas_pert = [
        [f"`{_txt(tipo)}`", _txt(cantidad)]
        for tipo, cantidad in _mapa(resumen.get("por_tipo")).items()
    ]
    filas_pert.append(["**Total**", f"**{_txt(resumen.get('total'))}**"])
    lineas.extend(_tabla(["Tipo de perturbación", "Cantidad"], filas_pert))
    lineas.extend(["", "### Peores campos (menor exact-match)", ""])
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
    lineas.extend(["", "### Peores reglas (menor recall / más FP)", ""])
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
    lineas.extend(["", "### Falsos positivos más frecuentes", ""])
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
    lineas.extend(["", "### Ejemplos de errores en campos", ""])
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
                    "Causa simulada",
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
    lineas.extend(["", "### Ejemplos de errores de clasificación", ""])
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
        lineas.extend(["", f"### {titulo}", ""])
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
    lineas.extend(["", "### Legajos con error_procesamiento", ""])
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


def _seccion_limites(datos: Mapping[str, Any]) -> list[str]:
    dataset = _mapa(datos["dataset"])
    n_legajos = _txt(dataset.get("legajos"))
    n_documentos = _txt(dataset.get("documentos"))
    return [
        "## Límites",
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


def generar_reporte(datos: Mapping[str, Any]) -> str:
    """Devuelve el markdown completo del reporte a partir del JSON crudo."""
    lineas: list[str] = [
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
    lineas.extend(_seccion_corrida_real())

    texto = "\n".join(lineas)
    while "\n\n\n" in texto:
        texto = texto.replace("\n\n\n", "\n\n")
    return texto.rstrip() + "\n"


def escribir_reporte(datos: Mapping[str, Any], ruta: str | Path) -> Path:
    """Escribe el reporte markdown en ``ruta`` creando directorios si faltan."""
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(generar_reporte(datos), encoding="utf-8")
    return destino


__all__ = ["ENCABEZADO_REAL", "escribir_reporte", "generar_reporte"]
