"""Cruce OCR, verificación de Evidencia y Confianza derivada (ADR 0003)."""

from __future__ import annotations

import pytest

from docagent.dominio import CausaConfianzaBaja, Confianza, OrigenCampo
from docagent.extraccion.cruce import (
    derivar_confianza,
    evaluar_campo,
    evidencia_verificable,
    normalizar_para_cote,
    verificar_evidencia,
)
from docagent.extraccion.modelos import CampoOcr
from docagent.ocr import PaginaOcr, TextoPorPagina
from docagent.proveedores import CampoPropuesto, EvidenciaPropuesta

PAGINA = PaginaOcr(
    numero=1,
    texto="EMPLEADOR\nConstructora Horizonte Andino S.A.\nINGRESO NETO\n$ 2.476.800,00",
    ancho=800.0,
    alto=1130.0,
)
PAGINAS = [PAGINA]


def _prop(
    valor: str,
    *,
    fragmento: str = "Constructora Horizonte Andino S.A.",
    pagina: int = 1,
    bbox: tuple[float, float, float, float] | None = None,
) -> CampoPropuesto:
    return CampoPropuesto(
        valor=valor,
        evidencia=EvidenciaPropuesta(pagina=pagina, fragmento=fragmento, bbox=bbox),
    )


def _ocr(
    valor: str,
    *,
    fragmento: str = "Constructora Horizonte Andino S.A.",
    pagina: int = 1,
) -> CampoOcr:
    return CampoOcr(valor_normalizado=valor, pagina=pagina, fragmento=fragmento)


def test_normalizar_para_cote_ignora_mayusculas_acentos_espacios_y_forma_nfkc() -> None:
    assert normalizar_para_cote("  Benítez   NICOLÁS ") == "benitez nicolas"
    assert normalizar_para_cote("BENITEZ\n nicolas") == "benitez nicolas"
    assert normalizar_para_cote("Ｂｅｎíｔｅｚ") == "benitez"
    assert normalizar_para_cote("   ") == ""


def test_verificar_evidencia_encuentra_fragmento_normalizado_en_la_pagina() -> None:
    evidencia = EvidenciaPropuesta(
        pagina=1, fragmento="constructora horizonte andino s.a."
    )
    assert verificar_evidencia(evidencia, PAGINAS) is True
    assert verificar_evidencia(evidencia, TextoPorPagina(paginas=[PAGINA])) is True
    assert evidencia_verificable is verificar_evidencia


@pytest.mark.parametrize(
    "evidencia",
    [
        EvidenciaPropuesta(pagina=2, fragmento="Constructora"),
        EvidenciaPropuesta(pagina=1, fragmento="Texto que no está"),
        EvidenciaPropuesta(pagina=1, fragmento=""),
        EvidenciaPropuesta(pagina=1, fragmento="   "),
    ],
)
def test_verificar_evidencia_falla_con_pagina_o_fragmento_ausente(
    evidencia: EvidenciaPropuesta,
) -> None:
    assert verificar_evidencia(evidencia, PAGINAS) is False
    assert verificar_evidencia(evidencia, []) is False
    assert verificar_evidencia(evidencia, None) is False


def test_verificar_evidencia_bbox_valida_contra_dimensiones_de_pagina() -> None:
    dentro = EvidenciaPropuesta(
        pagina=1, fragmento="Constructora", bbox=(10.0, 20.0, 300.0, 60.0)
    )
    assert verificar_evidencia(dentro, PAGINAS) is True

    borde = EvidenciaPropuesta(
        pagina=1, fragmento="Constructora", bbox=(0.0, 0.0, 800.0, 1130.0)
    )
    assert verificar_evidencia(borde, PAGINAS) is True


@pytest.mark.parametrize(
    "bbox",
    [
        (-1.0, 0.0, 100.0, 50.0),
        (0.0, -1.0, 100.0, 50.0),
        (0.0, 0.0, 801.0, 50.0),
        (0.0, 0.0, 100.0, 1131.0),
        (100.0, 0.0, 100.0, 50.0),
        (100.0, 0.0, 50.0, 50.0),
        (0.0, 50.0, 100.0, 50.0),
    ],
)
def test_verificar_evidencia_bbox_fuera_o_invalido_falla(
    bbox: tuple[float, float, float, float],
) -> None:
    evidencia = EvidenciaPropuesta(pagina=1, fragmento="Constructora", bbox=bbox)
    assert verificar_evidencia(evidencia, PAGINAS) is False


def test_verificar_evidencia_bbox_sin_dimensiones_de_pagina_no_es_verificable() -> None:
    sin_dimensiones = [PaginaOcr(numero=1, texto=PAGINA.texto)]
    evidencia = EvidenciaPropuesta(
        pagina=1, fragmento="Constructora", bbox=(10.0, 20.0, 300.0, 60.0)
    )
    assert verificar_evidencia(evidencia, sin_dimensiones) is False
    sin_bbox = EvidenciaPropuesta(pagina=1, fragmento="Constructora")
    assert verificar_evidencia(sin_bbox, sin_dimensiones) is True


def test_alta_cuando_proveedor_y_ocr_coinciden_normalizados_y_evidencia_verifica() -> None:
    resultado = evaluar_campo(
        "fecha_fin",
        _prop("20 de agosto de 2028", fragmento="20 de agosto de 2028"),
        _ocr("2028-08-20", fragmento="20 de agosto de 2028"),
        [
            PaginaOcr(
                numero=1,
                texto="FECHA DE FIN\n20 de agosto de 2028",
                ancho=800.0,
                alto=1130.0,
            )
        ],
    )
    assert resultado.valor == "2028-08-20"
    assert resultado.confianza is Confianza.ALTA
    assert resultado.origen is OrigenCampo.PROVEEDOR
    assert resultado.causa_baja is None
    assert resultado.candidatos is None
    assert resultado.evidencia is not None
    assert resultado.evidencia.fragmento == "20 de agosto de 2028"


def test_alta_compara_textos_ignorando_mayusculas_y_acentos() -> None:
    paginas = [PaginaOcr(numero=1, texto="TRABAJADOR\nZAMORA ESTEBAN", ancho=100, alto=100)]
    resultado = evaluar_campo(
        "trabajador_nombre",
        _prop("Zamora Esteban", fragmento="Zamora Esteban"),
        _ocr("ZAMORA ESTEBAN", fragmento="ZAMORA ESTEBAN"),
        paginas,
    )
    assert resultado.confianza is Confianza.ALTA
    assert resultado.valor == "Zamora Esteban"
    assert resultado.origen is OrigenCampo.PROVEEDOR


def test_alta_con_bbox_dentro_de_pagina() -> None:
    resultado = evaluar_campo(
        "monto_alquiler",
        _prop("$ 640.000,00", fragmento="$ 640.000,00", bbox=(10.0, 10.0, 200.0, 40.0)),
        _ocr("640000.00", fragmento="$ 640.000,00"),
        [PaginaOcr(numero=1, texto="MONTO DEL ALQUILER\n$ 640.000,00", ancho=800, alto=1130)],
    )
    assert resultado.confianza is Confianza.ALTA
    assert resultado.valor == "640000.00"


def test_baja_por_evidencia_no_verificable_si_fuentes_coinciden_pero_fragmento_ausente() -> None:
    resultado = evaluar_campo(
        "empleador",
        _prop("Constructora Horizonte Andino S.A.", fragmento="Otro texto"),
        _ocr("Constructora Horizonte Andino S.A."),
        PAGINAS,
    )
    assert resultado.valor == "Constructora Horizonte Andino S.A."
    assert resultado.confianza is Confianza.BAJA
    assert resultado.origen is OrigenCampo.PROVEEDOR
    assert resultado.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE
    assert resultado.candidatos is None


def test_baja_por_bbox_fuera_de_pagina_aunque_el_fragmento_aparezca() -> None:
    resultado = evaluar_campo(
        "empleador",
        _prop(
            "Constructora Horizonte Andino S.A.",
            bbox=(0.0, 0.0, 900.0, 50.0),
        ),
        _ocr("Constructora Horizonte Andino S.A."),
        PAGINAS,
    )
    assert resultado.confianza is Confianza.BAJA
    assert resultado.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE


def test_baja_por_bbox_sin_dimensiones_de_pagina() -> None:
    paginas = [PaginaOcr(numero=1, texto=PAGINA.texto)]
    resultado = evaluar_campo(
        "empleador",
        _prop("Constructora Horizonte Andino S.A.", bbox=(10.0, 10.0, 100.0, 50.0)),
        _ocr("Constructora Horizonte Andino S.A."),
        paginas,
    )
    assert resultado.confianza is Confianza.BAJA
    assert resultado.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE


def test_baja_por_discrepancia_entre_fuentes_con_candidatos_de_ambas() -> None:
    resultado = evaluar_campo(
        "monto_alquiler",
        _prop("$ 640.000,00", fragmento="$ 640.000,00"),
        _ocr("650000.00", fragmento="$ 650.000,00"),
        [
            PaginaOcr(
                numero=1,
                texto="MONTO DEL ALQUILER\n$ 640.000,00\n$ 650.000,00",
                ancho=800,
                alto=1130,
            )
        ],
    )
    assert resultado.valor == "640000.00"
    assert resultado.confianza is Confianza.BAJA
    assert resultado.origen is OrigenCampo.PROVEEDOR
    assert resultado.causa_baja is CausaConfianzaBaja.DISCREPANCIA_FUENTES
    assert resultado.candidatos == {"proveedor": "640000.00", "ocr": "650000.00"}
    assert resultado.evidencia is not None
    assert resultado.evidencia.fragmento == "$ 640.000,00"


def test_media_solo_proveedor_con_evidencia_verificada() -> None:
    resultado = evaluar_campo(
        "trabajador_nombre",
        _prop("Zamora Esteban"),
        None,
        PAGINAS,
    )
    assert resultado.valor == "Zamora Esteban"
    assert resultado.confianza is Confianza.MEDIA
    assert resultado.origen is OrigenCampo.PROVEEDOR
    assert resultado.causa_baja is None
    assert resultado.candidatos is None


def test_baja_solo_proveedor_sin_evidencia_verificable_o_sin_ocr() -> None:
    sin_fragmento = evaluar_campo(
        "trabajador_nombre",
        _prop("Zamora Esteban", fragmento="No está en la página"),
        None,
        PAGINAS,
    )
    assert sin_fragmento.confianza is Confianza.BAJA
    assert sin_fragmento.origen is OrigenCampo.PROVEEDOR
    assert sin_fragmento.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE

    sin_ocr = evaluar_campo("trabajador_nombre", _prop("Zamora Esteban"), None, [])
    assert sin_ocr.confianza is Confianza.BAJA
    assert sin_ocr.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE


def test_media_solo_ocr_con_fragmento_y_pagina_verificados() -> None:
    resultado = evaluar_campo(
        "empleador",
        None,
        _ocr("Constructora Horizonte Andino S.A."),
        PAGINAS,
    )
    assert resultado.valor == "Constructora Horizonte Andino S.A."
    assert resultado.confianza is Confianza.MEDIA
    assert resultado.origen is OrigenCampo.OCR
    assert resultado.causa_baja is None
    assert resultado.evidencia is not None
    assert resultado.evidencia.pagina == 1
    assert resultado.evidencia.fragmento == "Constructora Horizonte Andino S.A."
    assert resultado.evidencia.bbox is None


def test_baja_solo_ocr_si_su_evidencia_no_verifica() -> None:
    resultado = evaluar_campo(
        "empleador",
        None,
        _ocr("Constructora Horizonte Andino S.A.", fragmento="Fragmento inventado"),
        PAGINAS,
    )
    assert resultado.confianza is Confianza.BAJA
    assert resultado.origen is OrigenCampo.OCR
    assert resultado.causa_baja is CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE


def test_campo_ausente_sin_fuentes() -> None:
    resultado = evaluar_campo("domicilio", None, None, PAGINAS)
    assert resultado.valor is None
    assert resultado.confianza is None
    assert resultado.origen is None
    assert resultado.causa_baja is CausaConfianzaBaja.CAMPO_AUSENTE
    assert resultado.candidatos is None
    assert resultado.evidencia is None


def test_valor_no_normalizable_se_trata_como_fuente_ausente_y_registra_motivo() -> None:
    solo_invalido = evaluar_campo("fecha_fin", _prop("32/13/2028"), None, PAGINAS)
    assert solo_invalido.valor is None
    assert solo_invalido.confianza is None
    assert solo_invalido.causa_baja is CausaConfianzaBaja.CAMPO_AUSENTE
    assert solo_invalido.motivo_proveedor == "valor_no_normalizable"

    con_ocr = evaluar_campo(
        "monto_alquiler",
        _prop("dos mil pesos"),
        _ocr("640000.00", fragmento="$ 640.000,00"),
        [PaginaOcr(numero=1, texto="MONTO DEL ALQUILER\n$ 640.000,00", ancho=800, alto=1130)],
    )
    assert con_ocr.valor == "640000.00"
    assert con_ocr.confianza is Confianza.MEDIA
    assert con_ocr.origen is OrigenCampo.OCR
    assert con_ocr.motivo_proveedor == "valor_no_normalizable"


def test_valor_vacio_se_registra_con_motivo() -> None:
    resultado = evaluar_campo("domicilio", _prop("   "), None, PAGINAS)
    assert resultado.causa_baja is CausaConfianzaBaja.CAMPO_AUSENTE
    assert resultado.motivo_proveedor == "valor_vacio"


def test_derivar_confianza_devuelve_tupla() -> None:
    confianza, candidatos, causa = derivar_confianza(
        "monto_alquiler",
        _prop("$ 640.000,00", fragmento="$ 640.000,00"),
        _ocr("650000.00", fragmento="$ 650.000,00"),
        [PaginaOcr(numero=1, texto="$ 640.000,00 $ 650.000,00", ancho=800, alto=1130)],
    )
    assert confianza is Confianza.BAJA
    assert candidatos == {"proveedor": "640000.00", "ocr": "650000.00"}
    assert causa is CausaConfianzaBaja.DISCREPANCIA_FUENTES
