"""Módulo **Extracción**: catálogo de campos v1, normalización, Cruce OCR y parsers."""

from docagent.extraccion.campos import (
    CAMPOS_POR_TIPO,
    CATALOGO,
    REQUERIDOS_POR_TIPO,
    VERSION_CATALOGO_CAMPOS,
    CamposContrato,
    CamposDni,
    CamposRecibo,
    campos_de_tipo,
    modelo_de_tipo,
    normalizar_valor,
    normalizar_valor_detallado,
)
from docagent.extraccion.cruce import (
    derivar_confianza,
    evaluar_campo,
    evidencia_verificable,
    normalizar_para_cote,
    verificar_evidencia,
)
from docagent.extraccion.modelos import CampoExtraido, CampoOcr, ResultadoCruce
from docagent.extraccion.parsers_ocr import parsear_ocr, parsear_paginas
from docagent.extraccion.repositorio import obtener_campos_extraidos

__all__ = [
    "CAMPOS_POR_TIPO",
    "CATALOGO",
    "REQUERIDOS_POR_TIPO",
    "VERSION_CATALOGO_CAMPOS",
    "CampoExtraido",
    "CampoOcr",
    "CamposContrato",
    "CamposDni",
    "CamposRecibo",
    "ResultadoCruce",
    "campos_de_tipo",
    "derivar_confianza",
    "evaluar_campo",
    "evidencia_verificable",
    "modelo_de_tipo",
    "normalizar_para_cote",
    "normalizar_valor",
    "normalizar_valor_detallado",
    "obtener_campos_extraidos",
    "parsear_ocr",
    "parsear_paginas",
    "verificar_evidencia",
]
