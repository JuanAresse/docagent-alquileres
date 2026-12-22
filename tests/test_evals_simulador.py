"""Simulador determinista de evaluación: fixtures para ProveedorFalso y OcrFalso."""

from __future__ import annotations

from collections import Counter
from typing import Any

import pytest
from pydantic import ValidationError

from conftest import RAIZ_REPO
from docagent.dataset import GroundTruth, cargar_ground_truth
from docagent.dominio import CalidadDocumento, Confianza, TipoDocumento
from docagent.evals.simulador import (
    ConfigSimulador,
    Simulador,
    construir_texto_ocr,
)
from docagent.extraccion.campos import CAMPOS_TEXTO, normalizar_valor
from docagent.extraccion.cruce import normalizar_para_cote, verificar_evidencia
from docagent.extraccion.parsers_ocr import parsear_ocr
from docagent.ocr import OcrFalso
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorExtraccionNoDisponible,
    ProveedorFalso,
)

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"
LEGAJOS = ("eval-001", "eval-012", "eval-030")
SIN_PERTURBACIONES = ConfigSimulador(
    tasa_error_clasificacion=0.0,
    tasa_campo_omitido=0.0,
    tasa_valor_erroneo=0.0,
    tasa_error_ocr=0.0,
)


def _cargar(legajo_id: str, split: str = "eval") -> GroundTruth:
    return cargar_ground_truth(RAIZ_DATASET / split / legajo_id)


def _igual_campo(campo: str, obtenido: str, esperado: str) -> bool:
    if campo in CAMPOS_TEXTO:
        return normalizar_para_cote(obtenido) == normalizar_para_cote(esperado)
    return obtenido == esperado


def _entrada(doc: Any) -> DocumentoEntrada:
    return DocumentoEntrada(
        id=1,
        sha256=doc["sha256"],
        tipo_archivo="pdf" if doc["archivo"].endswith(".pdf") else "png",
        paginas=1,
        contenido=b"contenido-sintetico",
    )


def test_config_simulador_defaults_documentados_y_validacion() -> None:
    config = ConfigSimulador()
    assert config.version == "simulador@1"
    assert config.semilla == 20261222
    assert config.tasa_error_clasificacion == pytest.approx(0.05)
    assert config.tasa_campo_omitido == pytest.approx(0.05)
    assert config.tasa_valor_erroneo == pytest.approx(0.05)
    assert config.tasa_error_ocr == pytest.approx(0.05)
    with pytest.raises(ValidationError):
        ConfigSimulador(tasa_error_ocr=1.5)
    with pytest.raises(ValidationError):
        ConfigSimulador(tasa_campo_omitido=-0.1)
    with pytest.raises(ValidationError):
        ConfigSimulador(extra_desconocido=1)  # type: ignore[call-arg]


def test_fixtures_sin_perturbaciones_son_compatibles_con_proveedor_y_ocr() -> None:
    legajos = [_cargar(legajo_id) for legajo_id in LEGAJOS]
    simuladas = Simulador(SIN_PERTURBACIONES).construir(legajos)
    assert simuladas.perturbaciones == []

    proveedor = ProveedorFalso(fixtures=simuladas.proveedor)
    ocr = OcrFalso(fixtures=simuladas.ocr)

    for gt in legajos:
        assert {doc.sha256 for doc in gt.documentos} <= set(simuladas.proveedor)
        assert {doc.sha256 for doc in gt.documentos} <= set(simuladas.ocr)
        for doc in gt.documentos:
            entrada = _entrada(doc.model_dump())
            clasificacion = proveedor.clasificar(entrada).propuesta
            assert clasificacion.tipo.value == doc.tipo
            assert clasificacion.calidad.value == doc.calidad
            assert clasificacion.confianza is Confianza.ALTA

            texto = ocr.ocr(entrada)
            assert [pagina.numero for pagina in texto.paginas] == [1]
            campos_ocr = parsear_ocr(TipoDocumento(doc.tipo), texto)

            if doc.tipo == "otro":
                with pytest.raises(ErrorExtraccionNoDisponible):
                    proveedor.extraer(entrada, TipoDocumento.OTRO)
                assert gt.campos[doc.doc_id] == {}
                assert campos_ocr == {}
                continue

            extraccion = proveedor.extraer(entrada, TipoDocumento(doc.tipo)).propuesta
            assert set(extraccion.campos) == set(gt.campos[doc.doc_id])
            assert set(campos_ocr) == set(gt.campos[doc.doc_id])
            for campo, valor_esperado in gt.campos[doc.doc_id].items():
                propuesto = extraccion.campos[campo]
                evidencia_gt = gt.evidencias[doc.doc_id][campo]
                assert propuesto.valor == valor_esperado
                assert propuesto.evidencia.pagina == evidencia_gt.pagina
                assert propuesto.evidencia.fragmento == evidencia_gt.fragmento
                assert verificar_evidencia(propuesto.evidencia, texto.paginas)
                campo_ocr = campos_ocr[campo]
                assert _igual_campo(campo, campo_ocr.valor_normalizado, valor_esperado)
                assert campo_ocr.pagina == evidencia_gt.pagina
                assert campo_ocr.fragmento == evidencia_gt.fragmento


def test_simulador_es_determinista_con_la_misma_semilla_y_cambia_con_otra() -> None:
    legajos = [_cargar(legajo_id) for legajo_id in LEGAJOS]
    config = ConfigSimulador(semilla=777, tasa_error_clasificacion=0.5,
                             tasa_campo_omitido=0.4, tasa_valor_erroneo=0.4,
                             tasa_error_ocr=0.4)
    primero = Simulador(config).construir(legajos)
    segundo = Simulador(config).construir(legajos)
    assert primero.proveedor == segundo.proveedor
    assert primero.ocr == segundo.ocr
    assert primero.perturbaciones == segundo.perturbaciones
    assert primero.conteos_perturbaciones == segundo.conteos_perturbaciones

    otro = Simulador(config.model_copy(update={"semilla": 778})).construir(legajos)
    assert (primero.proveedor, primero.ocr) != (otro.proveedor, otro.ocr)
    assert primero.perturbaciones != otro.perturbaciones

    # El orden de los legajos de entrada no altera las decisiones sembradas.
    invertido = Simulador(config).construir(list(reversed(legajos)))
    assert invertido.proveedor == primero.proveedor
    assert invertido.ocr == primero.ocr
    assert invertido.perturbaciones == primero.perturbaciones


def test_tasas_cero_no_generan_perturbaciones_en_todo_eval() -> None:
    legajos = [
        cargar_ground_truth(RAIZ_DATASET / "eval" / f"eval-{i:03d}")
        for i in range(1, 31)
    ]
    simuladas = Simulador(SIN_PERTURBACIONES).construir(legajos)
    assert simuladas.perturbaciones == []
    assert len(simuladas.proveedor) == 122
    assert len(simuladas.ocr) == 122
    for gt in legajos:
        for doc in gt.documentos:
            if doc.tipo == "otro":
                assert simuladas.proveedor[doc.sha256].extraccion is None
            else:
                extraccion = simuladas.proveedor[doc.sha256].extraccion
                assert extraccion is not None
                assert set(extraccion.campos) == set(gt.campos[doc.doc_id])


def test_tasas_altas_perturban_clasificacion_campos_y_ocr() -> None:
    legajos = [_cargar(legajo_id) for legajo_id in LEGAJOS]
    config = ConfigSimulador(
        semilla=42,
        tasa_error_clasificacion=1.0,
        tasa_campo_omitido=0.0,
        tasa_valor_erroneo=1.0,
        tasa_error_ocr=1.0,
    )
    simuladas = Simulador(config).construir(legajos)
    conteos = Counter(p.tipo for p in simuladas.perturbaciones)
    total_campos = sum(len(gt.campos[doc.doc_id]) for gt in legajos for doc in gt.documentos)
    assert conteos["clasificacion_tipo"] + conteos["clasificacion_calidad"] + (
        conteos["clasificacion_confianza_baja"]
    ) == 12
    assert conteos["valor_erroneo"] == total_campos
    assert conteos["error_ocr"] == total_campos
    assert conteos["campo_omitido"] == 0

    for gt in legajos:
        for doc in gt.documentos:
            fixture = simuladas.proveedor[doc.sha256]
            cambios = [
                fixture.clasificacion.tipo.value != doc.tipo,
                fixture.clasificacion.calidad.value != doc.calidad,
                fixture.clasificacion.confianza is not Confianza.ALTA,
            ]
            assert sum(cambios) == 1
            if doc.tipo == "otro":
                assert fixture.extraccion is None
                continue
            extraccion = fixture.extraccion
            assert extraccion is not None
            texto_ocr = simuladas.ocr[doc.sha256]
            campos_ocr = parsear_ocr(TipoDocumento(doc.tipo), texto_ocr)
            for campo, esperado in gt.campos[doc.doc_id].items():
                propuesto = extraccion.campos[campo]
                assert propuesto.valor != esperado
                assert normalizar_valor(campo, propuesto.valor) is not None
                evidencia_gt = gt.evidencias[doc.doc_id][campo]
                # El valor alterado conserva la evidencia del Ground truth.
                assert propuesto.evidencia.fragmento == evidencia_gt.fragmento
                assert propuesto.evidencia.pagina == evidencia_gt.pagina
                # El texto OCR visible del campo cambió y ya no parsea al valor GT.
                assert campo in campos_ocr
                assert campos_ocr[campo].fragmento != evidencia_gt.fragmento
                assert not _igual_campo(campo, campos_ocr[campo].valor_normalizado, esperado)


def test_tasas_uno_en_clasificacion_cubre_las_tres_variantes() -> None:
    legajos = [
        cargar_ground_truth(RAIZ_DATASET / "eval" / f"eval-{i:03d}")
        for i in range(1, 31)
    ]
    config = ConfigSimulador(
        semilla=20261222,
        tasa_error_clasificacion=1.0,
        tasa_campo_omitido=0.0,
        tasa_valor_erroneo=0.0,
        tasa_error_ocr=0.0,
    )
    simuladas = Simulador(config).construir(legajos)
    conteos = Counter(p.tipo for p in simuladas.perturbaciones)
    assert conteos["clasificacion_tipo"] > 0
    assert conteos["clasificacion_calidad"] > 0
    assert conteos["clasificacion_confianza_baja"] > 0
    assert sum(conteos.values()) == 122
    docs = {doc.sha256: doc for gt in legajos for doc in gt.documentos}
    for perturbacion in simuladas.perturbaciones:
        fixture = simuladas.proveedor[perturbacion.sha256]
        clasificacion = fixture.clasificacion
        doc = docs[perturbacion.sha256]
        assert perturbacion.legajo_id and perturbacion.doc_id and perturbacion.detalle
        if perturbacion.tipo == "clasificacion_tipo":
            assert clasificacion.tipo.value != doc.tipo
            assert clasificacion.calidad.value == doc.calidad
            assert clasificacion.confianza is Confianza.ALTA
        elif perturbacion.tipo == "clasificacion_calidad":
            assert clasificacion.tipo.value == doc.tipo
            assert clasificacion.calidad.value != doc.calidad
            assert clasificacion.confianza is Confianza.ALTA
        else:
            assert clasificacion.tipo.value == doc.tipo
            assert clasificacion.calidad.value == doc.calidad
            assert clasificacion.confianza is Confianza.BAJA
            assert clasificacion.calidad in set(CalidadDocumento)


def test_campo_omitido_deja_la_extraccion_vacia_y_el_ocr_intacto() -> None:
    gt = _cargar("eval-001")
    config = ConfigSimulador(
        tasa_error_clasificacion=0.0,
        tasa_campo_omitido=1.0,
        tasa_valor_erroneo=0.0,
        tasa_error_ocr=0.0,
    )
    simuladas = Simulador(config).construir([gt])
    conteos = Counter(p.tipo for p in simuladas.perturbaciones)
    total_campos = sum(len(campos) for campos in gt.campos.values())
    assert conteos["campo_omitido"] == total_campos
    assert conteos["valor_erroneo"] == 0
    for doc in gt.documentos:
        fixture = simuladas.proveedor[doc.sha256]
        if doc.tipo == "otro":
            assert fixture.extraccion is None
        else:
            assert fixture.extraccion is not None
            assert fixture.extraccion.campos == {}
        texto = simuladas.ocr[doc.sha256]
        if doc.tipo != "otro":
            campos_ocr = parsear_ocr(TipoDocumento(doc.tipo), texto)
            for campo, esperado in gt.campos[doc.doc_id].items():
                assert campo in campos_ocr
                assert _igual_campo(campo, campos_ocr[campo].valor_normalizado, esperado)


def test_construir_texto_ocr_usa_etiquetas_de_frente_y_dorso_del_dni() -> None:
    gt = _cargar("eval-001")
    texto_frente = construir_texto_ocr(gt, "dni_frente")
    texto_dorso = construir_texto_ocr(gt, "dni_dorso")
    assert "N° DE DOCUMENTO: 44.505.717" in texto_frente
    assert "APELLIDOS: CÓRDOBA" in texto_frente
    assert "NOMBRES: CAMILA ROCÍO" in texto_frente
    assert "FECHA DE NACIMIENTO: 20/11/1981" in texto_frente
    assert "FECHA DE VENCIMIENTO: 2030-03-25" in texto_dorso
    assert "DOMICILIO: Calle 50 725, La Plata, Buenos Aires" in texto_dorso
    # Campos del dorso no aparecen en el frente y viceversa.
    assert "FECHA DE VENCIMIENTO" not in texto_frente
    assert "APELLIDOS" not in texto_dorso


def test_conteos_de_perturbaciones_incluyen_todas_las_claves() -> None:
    gt = _cargar("eval-001")
    simuladas = Simulador(ConfigSimulador(semilla=1, tasa_error_clasificacion=0.2,
                                         tasa_campo_omitido=0.2, tasa_valor_erroneo=0.2,
                                         tasa_error_ocr=0.2)).construir([gt])
    assert set(simuladas.conteos_perturbaciones) == {
        "clasificacion_tipo",
        "clasificacion_calidad",
        "clasificacion_confianza_baja",
        "campo_omitido",
        "valor_erroneo",
        "error_ocr",
    }
    assert sum(simuladas.conteos_perturbaciones.values()) == len(simuladas.perturbaciones)


def test_simulador_rechaza_legajos_con_sha_duplicado_incompatible() -> None:
    gt = _cargar("eval-001")
    with pytest.raises(ValueError):
        Simulador(SIN_PERTURBACIONES).construir([gt, gt])
