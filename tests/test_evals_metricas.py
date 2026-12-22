"""Métricas puras de la Evaluación: Wilson, percentiles, texto, confusión, detección y flujo."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from conftest import RAIZ_REPO
from docagent.dataset import cargar_ground_truth
from docagent.evals.metricas import (
    CampoObservado,
    ContratoObservado,
    DocumentoObservado,
    LegajoObservado,
    LlamadaObservada,
    comparar_deteccion,
    construir_golden_contrato,
    evaluar_texto_contrato,
    f1_tokens_texto,
    hechos_desde_ground_truth,
    matriz_confusion,
    normalizar_texto_campo,
    oraculo_legajo,
    percentil,
    resumen_clasificacion,
    resumen_costo_latencia,
    resumen_documento_generado,
    resumen_extraccion,
    resumen_flujo,
    wilson_interval,
)
from docagent.evals.simulador import ConfigSimulador, Simulador


def test_wilson_interval_coincide_con_valores_de_tabla() -> None:
    # Valores calculados de forma independiente con la fórmula de Wilson (z = 1,959964).
    assert wilson_interval(5, 10) == pytest.approx((0.236593, 0.763407), abs=1e-6)
    assert wilson_interval(0, 10) == pytest.approx((0.0, 0.277533), abs=1e-6)
    assert wilson_interval(10, 10) == pytest.approx((0.722467, 1.0), abs=1e-6)
    assert wilson_interval(8, 10) == pytest.approx((0.490162, 0.943318), abs=1e-6)
    assert wilson_interval(1, 30) == pytest.approx((0.005909, 0.166704), abs=1e-6)
    assert wilson_interval(29, 30) == pytest.approx((0.833296, 0.994091), abs=1e-6)


def test_wilson_interval_rechaza_n_no_positivo() -> None:
    with pytest.raises(ValueError):
        wilson_interval(0, 0)
    with pytest.raises(ValueError):
        wilson_interval(-1, 5)
    with pytest.raises(ValueError):
        wilson_interval(6, 5)


def test_percentil_interpolacion_lineal_metodo_type7() -> None:
    # [100, 200, 300, 400]: p50 = 250; p95 = 300 + 0,85 * 100 = 385.
    assert percentil([100, 200, 300, 400], 50) == pytest.approx(250.0)
    assert percentil([100, 200, 300, 400], 95) == pytest.approx(385.0)
    assert percentil([400, 100, 300, 200], 50) == pytest.approx(250.0)
    assert percentil([100, 200, 300, 400], 0) == pytest.approx(100.0)
    assert percentil([100, 200, 300, 400], 100) == pytest.approx(400.0)
    assert percentil([], 50) is None
    assert percentil([42.5], 95) == pytest.approx(42.5)
    with pytest.raises(ValueError):
        percentil([1, 2], 101)


def test_normalizar_texto_campo_minusculas_sin_acentos_y_espacios() -> None:
    assert normalizar_texto_campo("  CÓRDOBA   Camila Rocío ") == "cordoba camila rocio"
    assert normalizar_texto_campo("Av. España 1125, Mendoza") == "av. espana 1125, mendoza"
    assert normalizar_texto_campo("  ") == ""


def test_f1_tokens_texto_ejemplo_resuelto_a_mano() -> None:
    # Esperado: "Juan Carlos Pérez" (3 tokens); obtenido: "Juan Pérez" (2 tokens).
    # TP = 2 (juan, perez), FP = 0, FN = 1 (carlos) -> P = 1,0; R = 2/3; F1 = 4/5 = 0.8.
    resultado = f1_tokens_texto("Juan Carlos Pérez", "Juan Pérez")
    assert resultado["tp"] == 2
    assert resultado["fp"] == 0
    assert resultado["fn"] == 1
    assert resultado["precision"] == pytest.approx(1.0)
    assert resultado["recall"] == pytest.approx(2 / 3)
    assert resultado["f1"] == pytest.approx(0.8)

    # Obtenido con un token de más: "Juan Carlos Pérez López" -> FP = 1, FN = 0.
    extra = f1_tokens_texto("Juan Carlos Pérez", "Juan Carlos Pérez López")
    assert (extra["tp"], extra["fp"], extra["fn"]) == (3, 1, 0)
    assert extra["precision"] == pytest.approx(0.75)
    assert extra["recall"] == pytest.approx(1.0)
    assert extra["f1"] == pytest.approx(6 / 7)

    # Campo ausente: todo FN, F1 = 0.
    ausente = f1_tokens_texto("Juan Carlos Pérez", None)
    assert (ausente["tp"], ausente["fp"], ausente["fn"]) == (0, 0, 3)
    assert ausente["f1"] == pytest.approx(0.0)


def test_f1_tokens_cuenta_multiplicidades() -> None:
    # "Calle Calle 50" vs "Calle 50 50": multiconjunto TP = 2 (calle, 50), FP = 1, FN = 1.
    resultado = f1_tokens_texto("Calle Calle 50", "Calle 50 50")
    assert (resultado["tp"], resultado["fp"], resultado["fn"]) == (2, 1, 1)
    assert resultado["f1"] == pytest.approx(2 / 3)


# --------------------------------------------------------------- oráculo


def test_oraculo_sobre_eval_reproduce_inconsistencias_inyectadas() -> None:
    raiz = RAIZ_REPO / "data" / "sintetico" / "v1" / "eval"
    with_derived: dict[str, list[str]] = {}
    for ruta in sorted(raiz.iterdir()):
        gt = cargar_ground_truth(ruta)
        oraculo = oraculo_legajo(gt)
        inyectadas = {entrada.regla_id for entrada in gt.inconsistencias_inyectadas}
        no_conformes = set(oraculo["no_conformes"])
        discrepancias = set(oraculo["discrepancias"])
        no_verificables = set(oraculo["no_verificables"])
        if not inyectadas:
            assert no_conformes == set(), (gt.legajo_id, no_conformes)
            continue
        assert inyectadas <= no_conformes
        # Toda inconsistencia inyectada se reproduce como discrepancia (no como
        # no_verificable) y no aparece ninguna discrepancia no inyectada.
        assert discrepancias == inyectadas, (gt.legajo_id, discrepancias, inyectadas)
        derivadas = no_verificables - inyectadas
        assert no_conformes == inyectadas | derivadas
        assert discrepancias.isdisjoint(no_verificables)
        if derivadas:
            with_derived[gt.legajo_id] = sorted(derivadas)
            # Las reglas no verificables derivadas solo aparecen cuando falta un
            # documento del paquete (R01) y dependen de datos de ese documento.
            assert "R01_paquete_completo" in inyectadas
    assert len(with_derived) == 6
    assert with_derived["eval-011"] == [
        "R02_cuil_valido",
        "R03_cuil_dni_coherente",
        "R04_nombre_coherente",
        "R05_ingreso_declarado_vs_recibo",
        "R06_ingreso_minimo",
        "R09_recibo_vigente",
    ]


def test_oraculo_sobre_dev_no_produce_no_conformes_en_limpios() -> None:
    raiz = RAIZ_REPO / "data" / "sintetico" / "v1" / "dev"
    for ruta in sorted(raiz.iterdir()):
        gt = cargar_ground_truth(ruta)
        oraculo = oraculo_legajo(gt)
        inyectadas = {entrada.regla_id for entrada in gt.inconsistencias_inyectadas}
        if not inyectadas:
            assert oraculo["no_conformes"] == [], gt.legajo_id
        else:
            assert set(oraculo["discrepancias"]) == inyectadas
            assert set(oraculo["no_conformes"]) >= inyectadas


def test_hechos_desde_ground_truth_usan_confianza_alta_y_documentos_del_gt() -> None:
    gt = cargar_ground_truth(RAIZ_REPO / "data" / "sintetico" / "v1" / "eval" / "eval-001")
    hechos = hechos_desde_ground_truth(gt)
    assert len(hechos.documentos) == len(gt.documentos)
    for documento, doc_gt in zip(hechos.documentos, gt.documentos, strict=True):
        assert documento.tipo.value == doc_gt.tipo
        assert documento.calidad.value == doc_gt.calidad
        assert documento.confianza_clasificacion.value == "alta"
        assert set(documento.campos) == set(gt.campos[doc_gt.doc_id])
        assert all(campo.confianza is not None and campo.confianza.value == "alta"
                   for campo in documento.campos.values())


# -------------------------------------------------------- clasificación


def _doc(
    legajo_id: str,
    doc_id: str,
    tipo_gt: str,
    calidad_gt: str,
    tipo_pipeline: str | None,
    calidad_pipeline: str | None,
) -> DocumentoObservado:
    return DocumentoObservado(
        legajo_id=legajo_id,
        doc_id=doc_id,
        sha256="a" * 64,
        tipo_gt=tipo_gt,
        calidad_gt=calidad_gt,
        tipo_pipeline=tipo_pipeline,
        calidad_pipeline=calidad_pipeline,
        confianza_clasificacion="alta" if tipo_pipeline is not None else None,
    )


def test_matriz_confusion_ejemplo_a_mano() -> None:
    pares = [("dni", "dni"), ("dni", "otro"), ("otro", "otro"), ("dni", None)]
    matriz = matriz_confusion(pares, ["dni", "recibo_sueldo", "contrato_alquiler", "otro"])
    assert matriz["clases"] == ["dni", "recibo_sueldo", "contrato_alquiler", "otro"]
    assert matriz["filas"] == [
        [1, 0, 0, 1],
        [0, 0, 0, 0],
        [0, 0, 0, 0],
        [0, 0, 0, 1],
    ]
    assert matriz["sin_clasificar"] == 1


def test_resumen_clasificacion_y_calidad_a_mano() -> None:
    documentos = [
        _doc("L1", "a", "dni", "legible", "dni", "legible"),
        _doc("L1", "b", "dni", "legible", "otro", "rotado"),
        _doc("L2", "c", "recibo_sueldo", "rotado", "recibo_sueldo", "rotado"),
        _doc("L2", "d", "contrato_alquiler", "borroso", "otro", "ilegible"),
        _doc("L3", "e", "otro", "ilegible", None, None),
    ]
    resumen = resumen_clasificacion(documentos)
    assert resumen["n"] == 5
    tipo = resumen["tipo"]
    assert tipo["accuracy"]["k"] == 2
    assert tipo["accuracy"]["n"] == 5
    assert tipo["accuracy"]["valor"] == pytest.approx(0.4)
    assert tipo["accuracy"]["ic95"] == pytest.approx(list(wilson_interval(2, 5)))
    assert tipo["matriz_confusion"]["filas"] == [
        [1, 0, 0, 1],
        [0, 1, 0, 0],
        [0, 0, 0, 1],
        [0, 0, 0, 0],
    ]
    assert tipo["sin_clasificar"] == 1

    calidad = resumen["calidad"]
    # Aciertos de calidad: L1.a (legible) y L2.c (rotado); L3.e queda sin clasificar.
    assert calidad["accuracy"]["k"] == 2
    assert calidad["accuracy"]["n"] == 5
    assert calidad["accuracy"]["valor"] == pytest.approx(0.4)
    assert calidad["matriz_confusion"]["filas"] == [
        [1, 1, 0, 0],
        [0, 1, 0, 0],
        [0, 0, 0, 1],
        [0, 0, 0, 0],
    ]
    assert calidad["sin_clasificar"] == 1


# ------------------------------------------------------------ extracción


def _campo(
    legajo_id: str,
    doc_id: str,
    tipo_documento: str,
    campo: str,
    esperado: str,
    obtenido: str | None,
) -> CampoObservado:
    return CampoObservado(
        legajo_id=legajo_id,
        doc_id=doc_id,
        tipo_documento=tipo_documento,
        campo=campo,
        esperado=esperado,
        obtenido=obtenido,
    )


def test_resumen_extraccion_ejemplo_a_mano() -> None:
    campos = [
        _campo("L1", "recibo", "recibo_sueldo", "ingreso_neto", "100.00", "100.00"),
        _campo("L2", "recibo", "recibo_sueldo", "ingreso_neto", "200.00", "200.01"),
        _campo("L3", "recibo", "recibo_sueldo", "ingreso_neto", "300.00", None),
        _campo("L1", "recibo", "recibo_sueldo", "trabajador_nombre", "Pérez Juan", "PEREZ JUAN"),
        _campo(
            "L1", "recibo", "recibo_sueldo", "empleador", "Estudio Sur S.A.", "Estudio Norte S.A."
        ),
    ]
    resumen = resumen_extraccion(campos)
    global_ = resumen["global"]
    assert global_["n"] == 5
    assert global_["aciertos"] == 2
    assert global_["exactitud"]["k"] == 2
    assert global_["exactitud"]["n"] == 5
    assert global_["exactitud"]["valor"] == pytest.approx(0.4)
    assert global_["exactitud"]["ic95"] == pytest.approx(list(wilson_interval(2, 5)))
    # Macro sobre campos con N > 0: (1/3 + 1 + 0) / 3 = 4/9.
    assert global_["macro_exactitud"]["valor"] == pytest.approx(4 / 9)
    assert global_["macro_exactitud"]["n_campos"] == 3

    por_campo = resumen["por_campo"]
    assert set(por_campo) == {"ingreso_neto", "trabajador_nombre", "empleador"}
    assert por_campo["ingreso_neto"]["categoria"] == "exacto"
    assert por_campo["ingreso_neto"]["n"] == 3
    assert por_campo["ingreso_neto"]["aciertos"] == 1
    assert por_campo["ingreso_neto"]["exactitud"]["valor"] == pytest.approx(1 / 3)
    assert "tokens" not in por_campo["ingreso_neto"]
    assert por_campo["trabajador_nombre"]["categoria"] == "texto"
    assert por_campo["trabajador_nombre"]["exactitud"]["valor"] == pytest.approx(1.0)
    assert por_campo["trabajador_nombre"]["tokens"]["f1"] == pytest.approx(1.0)
    assert por_campo["empleador"]["exactitud"]["valor"] == pytest.approx(0.0)
    assert por_campo["empleador"]["tokens"]["tp"] == 3
    assert por_campo["empleador"]["tokens"]["fp"] == 1
    assert por_campo["empleador"]["tokens"]["fn"] == 1
    assert por_campo["empleador"]["tokens"]["f1"] == pytest.approx(0.75)

    texto = global_["texto"]
    assert texto["tp"] == 5
    assert texto["fp"] == 1
    assert texto["fn"] == 1
    assert texto["precision"]["k"] == 5
    assert texto["precision"]["n"] == 6
    assert texto["precision"]["valor"] == pytest.approx(5 / 6)
    assert texto["recall"]["valor"] == pytest.approx(5 / 6)
    assert texto["f1"] == pytest.approx(5 / 6)
    assert texto["f1_macro"]["valor"] == pytest.approx((1.0 + 0.75) / 2)
    assert texto["f1_macro"]["n_campos"] == 2

    por_tipo = resumen["por_tipo_documento"]
    assert set(por_tipo) == {"recibo_sueldo"}
    assert por_tipo["recibo_sueldo"]["exactitud"]["k"] == 2
    assert por_tipo["recibo_sueldo"]["exactitud"]["n"] == 5


# ------------------------------------------------------------ detección


def test_comparar_deteccion_tp_fp_fn_precision_recall_micro_macro() -> None:
    esperados = {("L1", "R01_paquete_completo"), ("L1", "R03_cuil_dni_coherente"),
                 ("L2", "R02_cuil_valido")}
    emitidos = {("L1", "R01_paquete_completo"), ("L1", "R02_cuil_valido"),
                ("L2", "R02_cuil_valido"), ("L3", "R06_ingreso_minimo")}
    resultado = comparar_deteccion(esperados, emitidos)
    micro = resultado["micro"]
    assert (micro["tp"], micro["fp"], micro["fn"]) == (2, 2, 1)
    assert micro["precision"]["k"] == 2
    assert micro["precision"]["n"] == 4
    assert micro["precision"]["valor"] == pytest.approx(0.5)
    assert micro["recall"]["k"] == 2
    assert micro["recall"]["n"] == 3
    assert micro["recall"]["valor"] == pytest.approx(2 / 3)

    # Macro solo sobre reglas con al menos un positivo del oráculo: R01, R02 y R03.
    # Precisión por regla: R01 = 1; R02 = 1/2; R03 = 0 (positivo del oráculo sin
    # predicciones -> se cuenta 0). Macro precisión = (1 + 0,5 + 0) / 3 = 0,5.
    # Recall por regla: R01 = 1; R02 = 1; R03 = 0 -> macro recall = 2/3.
    assert resultado["reglas_macro"] == [
        "R01_paquete_completo",
        "R02_cuil_valido",
        "R03_cuil_dni_coherente",
    ]
    assert resultado["macro_precision"]["valor"] == pytest.approx(0.5)
    assert resultado["macro_precision"]["n_reglas"] == 3
    assert resultado["macro_recall"]["valor"] == pytest.approx(2 / 3)
    assert resultado["macro_recall"]["n_reglas"] == 3

    por_regla = resultado["por_regla"]
    assert por_regla["R01_paquete_completo"]["tp"] == 1
    assert por_regla["R01_paquete_completo"]["recall"]["valor"] == pytest.approx(1.0)
    assert por_regla["R02_cuil_valido"]["tp"] == 1
    assert por_regla["R02_cuil_valido"]["fp"] == 1
    assert por_regla["R02_cuil_valido"]["precision"]["valor"] == pytest.approx(0.5)
    assert por_regla["R03_cuil_dni_coherente"]["fn"] == 1
    assert por_regla["R03_cuil_dni_coherente"]["precision"]["n"] == 0
    assert por_regla["R03_cuil_dni_coherente"]["precision"]["valor"] is None
    assert por_regla["R03_cuil_dni_coherente"]["recall"]["valor"] == pytest.approx(0.0)
    # R06 no tiene positivos del oráculo: su FP suma al micro y queda en la tabla.
    assert por_regla["R06_ingreso_minimo"]["fp"] == 1
    assert por_regla["R06_ingreso_minimo"]["recall"]["valor"] is None
    assert por_regla["R06_ingreso_minimo"]["precision"]["valor"] == pytest.approx(0.0)
    assert resultado["falsos_positivos"] == [
        {"legajo_id": "L1", "regla_id": "R02_cuil_valido"},
        {"legajo_id": "L3", "regla_id": "R06_ingreso_minimo"},
    ]
    assert resultado["falsos_negativos"] == [
        {"legajo_id": "L1", "regla_id": "R03_cuil_dni_coherente"}
    ]


# ----------------------------------------------------------------- flujo


def test_resumen_flujo_straight_through_excepciones_y_fugas_a_mano() -> None:
    estados = {
        "L1": "listo_para_aprobacion",  # limpio
        "L2": "requiere_revision",
        "L3": "requiere_revision",
        "L4": "listo_para_aprobacion",  # fuga: oráculo no conforme
        "L5": "error_procesamiento",
    }
    excepciones = {"L1": [], "L2": ["R03_cuil_dni_coherente"],
                   "L3": ["R03_cuil_dni_coherente"], "L4": [], "L5": []}
    oraculos = {
        "L1": set(),
        "L2": {"R03_cuil_dni_coherente"},
        "L3": {"R03_cuil_dni_coherente", "R09_recibo_vigente"},
        "L4": {"R06_ingreso_minimo"},
        "L5": set(),
    }
    inyectadas = {
        ("L2", "R03_cuil_dni_coherente"),
        ("L3", "R03_cuil_dni_coherente"),
        ("L3", "R09_recibo_vigente"),
        ("L4", "R06_ingreso_minimo"),
    }
    resumen = resumen_flujo(estados, excepciones, oraculos, inyectadas)
    assert resumen["estados"]["listo_para_aprobacion"]["conteo"] == 2
    assert resumen["estados"]["listo_para_aprobacion"]["proporcion"]["valor"] == pytest.approx(
        0.4
    )
    assert resumen["estados"]["requiere_revision"]["conteo"] == 2
    assert resumen["estados"]["requiere_revision"]["proporcion"]["valor"] == pytest.approx(0.4)
    assert resumen["estados"]["error_procesamiento"]["conteo"] == 1
    assert resumen["estados"]["error_procesamiento"]["proporcion"]["valor"] == pytest.approx(
        0.2
    )
    assert resumen["tasa_straight_through"]["k"] == 2
    assert resumen["tasa_straight_through"]["n"] == 5
    assert resumen["tasa_straight_through"]["valor"] == pytest.approx(0.4)

    dist = resumen["excepciones_abiertas_por_legajo"]
    assert dist["media"] == pytest.approx(0.4)
    assert dist["mediana"] == pytest.approx(0.0)
    assert dist["max"] == 1
    assert dist["distribucion"] == {"0": 3, "1": 2}
    assert dist["total"] == 2
    assert resumen["excepciones_por_regla"]["R03_cuil_dni_coherente"] == {
        "legajos": 2,
        "total": 2,
    }
    assert resumen["inconsistencias_inyectadas_que_llegan_a_excepcion"]["k"] == 2
    assert resumen["inconsistencias_inyectadas_que_llegan_a_excepcion"]["n"] == 4
    assert resumen["inconsistencias_inyectadas_que_llegan_a_excepcion"]["valor"] == pytest.approx(
        0.5
    )
    fuga = resumen["tasa_fugas"]
    assert fuga["k"] == 1
    assert fuga["n"] == 3
    assert fuga["valor"] == pytest.approx(1 / 3)
    assert fuga["legajos"] == ["L4"]
    assert fuga["objetivo"] == 0


# ----------------------------------------------------- documento generado


def _legajo_obs(legajo_id: str, estado: str, contrato: ContratoObservado | None) -> LegajoObservado:
    return LegajoObservado(
        legajo_id=legajo_id,
        fecha_referencia="2026-05-02",
        estado_procesamiento=estado,
        estado_final="contrato_generado" if contrato is not None else estado,
        contrato=contrato,
        fuera_de_metrica_contrato=(
            None if contrato is not None else (
                "requiere_revision" if estado == "requiere_revision" else "error_procesamiento"
            )
        ),
        paso_fallido="extraccion" if estado == "error_procesamiento" else None,
        error_codigo="extraccion_no_disponible" if estado == "error_procesamiento" else None,
    )


def _contrato_ok(**cambios: Any) -> ContratoObservado:
    base: dict[str, Any] = {
        "docx_exacto": True,
        "pdf_exacto": True,
        "docx_campos_correctos": 13,
        "pdf_campos_correctos": 13,
        "campos_total": 13,
        "golden_sha256": "b" * 64,
    }
    base.update(cambios)
    return ContratoObservado(**base)


def test_resumen_documento_generado_a_mano() -> None:
    observaciones = [
        _legajo_obs("L1", "listo_para_aprobacion", _contrato_ok()),
        _legajo_obs(
            "L2",
            "listo_para_aprobacion",
            _contrato_ok(
                docx_exacto=True,
                pdf_exacto=False,
                docx_campos_correctos=12,
                pdf_campos_correctos=11,
                docx_campos_faltantes=["fecha_fin"],
                pdf_campos_faltantes=["fecha_fin"],
                pdf_campos_incorrectos=["monto_alquiler"],
                pdf_tokens_de_mas=["958.000,00"],
            ),
        ),
        _legajo_obs("L3", "requiere_revision", None),
        _legajo_obs("L4", "error_procesamiento", None),
    ]
    resumen = resumen_documento_generado(observaciones, date(2026, 12, 22))
    assert resumen["evaluados"] == 2
    assert resumen["fuera_de_metrica"]["total"] == 2
    assert resumen["fuera_de_metrica"]["requiere_revision"] == 1
    assert resumen["fuera_de_metrica"]["error_procesamiento"] == 1
    assert len(resumen["fuera_de_metrica"]["motivos"]) == 2
    assert resumen["fuera_de_metrica"]["motivos"][0]["legajo_id"] == "L3"

    docx = resumen["docx"]
    assert docx["texto_exacto"]["k"] == 2
    assert docx["texto_exacto"]["n"] == 2
    assert docx["texto_exacto"]["valor"] == pytest.approx(1.0)
    assert docx["campos_correctos"]["k"] == 25
    assert docx["campos_correctos"]["n"] == 26
    assert docx["campos_correctos"]["valor"] == pytest.approx(25 / 26)
    assert docx["faltantes_por_marcador"] == {"fecha_fin": 1}
    assert docx["incorrectos_por_marcador"] == {}
    assert docx["tokens_de_mas_total"] == 0

    pdf = resumen["pdf"]
    assert pdf["texto_exacto"]["k"] == 1
    assert pdf["texto_exacto"]["n"] == 2
    assert pdf["texto_exacto"]["valor"] == pytest.approx(0.5)
    assert pdf["campos_correctos"]["k"] == 24
    assert pdf["campos_correctos"]["n"] == 26
    assert pdf["faltantes_por_marcador"] == {"fecha_fin": 1}
    assert pdf["incorrectos_por_marcador"] == {"monto_alquiler": 1}
    assert pdf["tokens_de_mas_total"] == 1
    assert resumen["golden"]["plantilla"] == "contrato_locacion@1"
    assert resumen["golden"]["fecha_emision"] == "22/12/2026"
    assert resumen["golden"]["marcadores_total"] == 13


# ------------------------------------------------ contrato golden y campos


def test_golden_contrato_desde_plantilla_y_ground_truth() -> None:
    gt = cargar_ground_truth(RAIZ_REPO / "data" / "sintetico" / "v1" / "eval" / "eval-001")
    golden = construir_golden_contrato(gt, date(2026, 12, 22))
    valores = golden["valores_visibles"]
    assert valores == {
        "locador_nombre": "Urquiza Ramiro",
        "locatario_nombre": "Córdoba Camila Rocío",
        "numero_dni": "44505717",
        "inmueble_domicilio": "Av. España 1125, Mendoza",
        "monto_alquiler": "$ 957.000,00",
        "moneda": "ARS",
        "fecha_inicio": "14/05/2026",
        "fecha_fin": "13/05/2029",
        "fecha_firma": "26/04/2026",
        "ingreso_neto": "$ 3.828.000,00",
        "empleador": "Constructora Horizonte Andino S.A.",
        "ingreso_declarado": "$ 3.828.000,00",
        "fecha_emision": "22/12/2026",
    }
    texto = golden["texto_normalizado"]
    assert "{{" not in texto and "}}" not in texto
    assert (
        "Entre Urquiza Ramiro, en adelante «el locador», y Córdoba Camila Rocío, "
        "titular del Documento Nacional de Identidad N° 44505717"
    ) in texto
    assert "El monto mensual del alquiler es de $ 957.000,00 (moneda ARS)" in texto
    assert "Fecha de emisión: 22/12/2026" in texto
    assert texto.endswith("DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL")


def test_evaluar_texto_contrato_detecta_marcador_incorrecto_y_faltante() -> None:
    gt = cargar_ground_truth(RAIZ_REPO / "data" / "sintetico" / "v1" / "eval" / "eval-001")
    fecha = date(2026, 12, 22)
    golden = construir_golden_contrato(gt, fecha)["texto_normalizado"]
    ok = evaluar_texto_contrato(gt, fecha, golden, golden)
    assert ok.docx_exacto is True and ok.pdf_exacto is True
    assert ok.docx_campos_correctos == 13 and ok.pdf_campos_correctos == 13
    assert ok.docx_campos_faltantes == [] and ok.docx_campos_incorrectos == []
    assert ok.docx_tokens_de_mas == []

    # Monto alterado: el marcador se captura con otro valor -> incorrecto.
    alterado = golden.replace("$ 957.000,00", "$ 958.000,00")
    resultado = evaluar_texto_contrato(gt, fecha, alterado, golden)
    assert resultado.docx_exacto is False
    assert resultado.pdf_exacto is True
    assert resultado.docx_campos_correctos == 12
    assert resultado.docx_campos_incorrectos == ["monto_alquiler"]
    assert resultado.docx_campos_faltantes == []
    assert resultado.docx_tokens_de_mas == ["958.000,00"]

    # Bloque de plantilla eliminado: el marcador fecha_emision queda faltante
    # (aunque su valor aparezca en la otra mención del texto).
    sin_bloque = golden.replace(" Fecha de emisión: 22/12/2026", "")
    faltante = evaluar_texto_contrato(gt, fecha, golden, sin_bloque)
    assert faltante.pdf_exacto is False
    assert faltante.pdf_campos_correctos == 12
    assert faltante.pdf_campos_faltantes == ["fecha_emision"]
    assert faltante.pdf_campos_incorrectos == []
    assert faltante.pdf_tokens_de_mas == []


# ---------------------------------------------------------- costo/latencia


def test_resumen_costo_latencia_percentiles_y_totales() -> None:
    from docagent.evals.metricas import UsoObservado, UsoPasoObservado

    uso_a = UsoObservado(
        llamadas=3,
        tokens_entrada=100,
        tokens_salida=20,
        costo_estimado_usd="0.001",
        latencia_ms=30,
        por_paso=[
            UsoPasoObservado(
                paso="clasificacion", llamadas=1, tokens_entrada=40, tokens_salida=5,
                costo_estimado_usd="0.0004", latencia_ms=10,
            ),
            UsoPasoObservado(
                paso="extraccion", llamadas=2, tokens_entrada=60, tokens_salida=15,
                costo_estimado_usd="0.0006", latencia_ms=20,
            ),
        ],
    )
    uso_b = UsoObservado(
        llamadas=3,
        tokens_entrada=200,
        tokens_salida=40,
        costo_estimado_usd="0.002",
        latencia_ms=60,
        por_paso=[
            UsoPasoObservado(
                paso="clasificacion", llamadas=1, tokens_entrada=80, tokens_salida=10,
                costo_estimado_usd="0.0008", latencia_ms=20,
            ),
            UsoPasoObservado(
                paso="extraccion", llamadas=2, tokens_entrada=120, tokens_salida=30,
                costo_estimado_usd="0.0012", latencia_ms=40,
            ),
        ],
    )
    observaciones = [
        LegajoObservado(
            legajo_id="L1",
            fecha_referencia="2026-05-02",
            estado_procesamiento="requiere_revision",
            estado_final="requiere_revision",
            uso_proveedor=uso_a,
            llamadas_proveedor=[
                LlamadaObservada(paso="clasificacion", latencia_ms=100),
                LlamadaObservada(paso="extraccion", latencia_ms=200),
                LlamadaObservada(paso="extraccion", latencia_ms=300),
            ],
            latencias_ms={
                "recepcion": 10.0, "procesamiento": 100.0, "aprobacion": None,
                "generacion": None, "total": 110.0,
            },
        ),
        LegajoObservado(
            legajo_id="L2",
            fecha_referencia="2026-05-03",
            estado_procesamiento="listo_para_aprobacion",
            estado_final="contrato_generado",
            uso_proveedor=uso_b,
            llamadas_proveedor=[
                LlamadaObservada(paso="clasificacion", latencia_ms=400),
                LlamadaObservada(paso="extraccion", latencia_ms=500),
                LlamadaObservada(paso="extraccion", latencia_ms=600),
            ],
            latencias_ms={
                "recepcion": 30.0, "procesamiento": 300.0, "aprobacion": 40.0,
                "generacion": 60.0, "total": 430.0,
            },
        ),
    ]
    resumen = resumen_costo_latencia(
        observaciones, llamadas_adaptador_proveedor=6, llamadas_adaptador_ocr=5
    )
    fases = resumen["latencia_pared_por_fase"]
    assert fases["recepcion"]["n"] == 2
    assert fases["recepcion"]["p50_ms"] == pytest.approx(20.0)
    assert fases["recepcion"]["p95_ms"] == pytest.approx(29.0)
    assert fases["procesamiento"]["p50_ms"] == pytest.approx(200.0)
    assert fases["procesamiento"]["p95_ms"] == pytest.approx(290.0)
    assert fases["aprobacion"]["n"] == 1
    assert fases["aprobacion"]["p50_ms"] == pytest.approx(40.0)
    assert fases["total"]["n"] == 2
    assert fases["total"]["p50_ms"] == pytest.approx(270.0)
    assert fases["total"]["p95_ms"] == pytest.approx(414.0)

    total = resumen["total"]
    assert total["llamadas_uso_proveedor"] == 6
    assert total["llamadas_adaptador_proveedor"] == 6
    assert total["llamadas_adaptador_ocr"] == 5
    assert total["tokens_entrada"] == 300
    assert total["tokens_salida"] == 60
    assert total["costo_estimado_usd"] == "0.003"
    assert total["latencia_proveedor_ms"] == 90

    clasif = resumen["por_paso"]["clasificacion"]
    assert clasif["n_legajos"] == 2
    assert clasif["llamadas_total"] == 2
    assert clasif["tokens_entrada_total"] == 120
    assert clasif["tokens_salida_total"] == 15
    assert clasif["costo_estimado_usd_total"] == "0.0012"
    assert clasif["latencia_proveedor_ms_total"] == 30
    assert clasif["latencia_proveedor_ms_p50"] == pytest.approx(15.0)
    assert clasif["latencia_proveedor_ms_p95"] == pytest.approx(19.5)
    extraccion = resumen["por_paso"]["extraccion"]
    assert extraccion["llamadas_por_legajo_p50"] == pytest.approx(2.0)
    assert extraccion["tokens_entrada_total"] == 180
    assert extraccion["latencia_proveedor_ms_total"] == 60
    assert resumen["por_legajo"]["n"] == 2
    assert resumen["por_legajo"]["latencia_total_ms_p50"] == pytest.approx(270.0)
    assert resumen["por_legajo"]["latencia_total_ms_p95"] == pytest.approx(414.0)
    # Latencias individuales por llamada: 100, 200, 300, 400, 500, 600.
    por_llamada = resumen["por_llamada"]
    assert por_llamada["n"] == 6
    assert por_llamada["latencia_proveedor_ms_p50"] == pytest.approx(350.0)
    assert por_llamada["latencia_proveedor_ms_p95"] == pytest.approx(575.0)
    assert por_llamada["latencia_proveedor_ms_total"] == 2100
    assert por_llamada["por_paso"]["clasificacion"]["n"] == 2
    assert por_llamada["por_paso"]["clasificacion"]["latencia_proveedor_ms_p50"] == pytest.approx(
        250.0
    )
    assert por_llamada["por_paso"]["extraccion"]["n"] == 4
    assert por_llamada["por_paso"]["extraccion"]["latencia_proveedor_ms_p50"] == pytest.approx(
        400.0
    )
    assert por_llamada["por_paso"]["extraccion"]["latencia_proveedor_ms_p95"] == pytest.approx(
        585.0
    )


def test_simulador_default_sobre_eval_es_coherente_con_perturbaciones() -> None:
    raiz = RAIZ_REPO / "data" / "sintetico" / "v1" / "eval"
    legajos = [cargar_ground_truth(ruta) for ruta in sorted(raiz.iterdir())]
    simuladas = Simulador(ConfigSimulador()).construir(legajos)
    assert len(simuladas.proveedor) == 122
    assert len(simuladas.ocr) == 122
    perturbaciones = {
        (p.legajo_id, p.doc_id, p.campo, p.tipo) for p in simuladas.perturbaciones
    }
    from docagent.dominio import Confianza, TipoDocumento
    from docagent.extraccion.cruce import normalizar_para_cote
    from docagent.extraccion.parsers_ocr import parsear_ocr

    for gt in legajos:
        for doc in gt.documentos:
            fixture = simuladas.proveedor[doc.sha256]
            if doc.tipo == "otro":
                assert fixture.extraccion is None
            else:
                extraccion = fixture.extraccion
                assert extraccion is not None
                campos_ocr = parsear_ocr(TipoDocumento(doc.tipo), simuladas.ocr[doc.sha256])
                for campo, esperado in gt.campos[doc.doc_id].items():
                    clave = (gt.legajo_id, doc.doc_id, campo)
                    if (*clave, "campo_omitido") in perturbaciones:
                        assert campo not in extraccion.campos
                    else:
                        assert campo in extraccion.campos
                        if (*clave, "valor_erroneo") in perturbaciones:
                            assert extraccion.campos[campo].valor != esperado
                        else:
                            assert extraccion.campos[campo].valor == esperado
                    if (*clave, "error_ocr") in perturbaciones:
                        assert normalizar_para_cote(
                            campos_ocr[campo].valor_normalizado
                        ) != normalizar_para_cote(esperado)
                    else:
                        assert (
                            normalizar_para_cote(campos_ocr[campo].valor_normalizado)
                            == normalizar_para_cote(esperado)
                        )
            if fixture.clasificacion.confianza is not Confianza.ALTA:
                assert (
                    gt.legajo_id, doc.doc_id, None, "clasificacion_confianza_baja"
                ) in perturbaciones
