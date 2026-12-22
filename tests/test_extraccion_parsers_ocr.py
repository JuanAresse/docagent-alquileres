"""Parsers OCR determinísticos: etiquetas y formatos visibles del dataset."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pypdf import PdfReader

from conftest import RAIZ_REPO
from docagent.dominio import TipoDocumento
from docagent.extraccion.campos import CAMPOS_TEXTO, campos_de_tipo, normalizar_valor
from docagent.extraccion.cruce import normalizar_para_cote
from docagent.extraccion.parsers_ocr import parsear_ocr
from docagent.ocr import PaginaOcr, TextoPorPagina

DATASET = RAIZ_REPO / "data" / "sintetico" / "v1" / "dev"


def _texto_pdf(ruta: Path) -> TextoPorPagina:
    lector = PdfReader(str(ruta))
    return TextoPorPagina(
        paginas=[
            PaginaOcr(numero=indice + 1, texto=pagina.extract_text() or "")
            for indice, pagina in enumerate(lector.pages)
        ]
    )


def _igual(campo: str, obtenido: str, esperado: str) -> bool:
    if campo in CAMPOS_TEXTO:
        return normalizar_para_cote(obtenido) == normalizar_para_cote(esperado)
    return obtenido == esperado


@pytest.mark.parametrize("legajo", ["dev-001", "dev-002", "dev-005", "dev-006"])
def test_parsers_contra_texto_real_de_pdfs_del_dataset(legajo: str) -> None:
    directorio = DATASET / legajo
    gt = json.loads((directorio / "ground_truth.json").read_text(encoding="utf-8"))
    comparados = 0
    for documento in gt["documentos"]:
        if documento["tipo"] not in {"recibo_sueldo", "contrato_alquiler"}:
            continue
        if not documento["archivo"].endswith(".pdf"):
            continue
        texto = _texto_pdf(directorio / documento["archivo"])
        if not any(pagina.texto.strip() for pagina in texto.paginas):
            continue  # PDF escaneado sin capa de texto
        tipo = TipoDocumento(documento["tipo"])
        esperados = gt["campos"][documento["doc_id"]]
        parseados = parsear_ocr(tipo, texto)

        assert set(parseados) == set(campos_de_tipo(tipo)), (
            f"{legajo}/{documento['archivo']}: faltan {set(campos_de_tipo(tipo)) - set(parseados)}"
        )
        for campo, valor_esperado in esperados.items():
            assert campo in parseados, f"{legajo}/{documento['archivo']}: falta {campo}"
            campo_ocr = parseados[campo]
            assert _igual(campo, campo_ocr.valor_normalizado, valor_esperado), (
                f"{legajo}/{documento['archivo']}/{campo}: "
                f"{campo_ocr.valor_normalizado!r} != {valor_esperado!r}"
            )
            assert campo_ocr.pagina == 1
            assert campo_ocr.fragmento
            texto_pagina = normalizar_para_cote(texto.paginas[0].texto)
            assert normalizar_para_cote(campo_ocr.fragmento) in texto_pagina
            comparados += 1
    assert comparados >= 14


def test_parser_dni_reconoce_etiquetas_en_linea_siguiente_y_variantes() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "DOCUMENTO NACIONAL DE IDENTIDAD\n"
                    "APELLIDOS\n"
                    "Pérez\n"
                    "NOMBRES: JUAN CARLOS\n"
                    "FECHA DE NACIMIENTO\n"
                    "20 de agosto de 1990\n"
                    "Nº DE DOCUMENTO 34.508.525\n"
                ),
                ancho=640,
                alto=400,
            ),
            PaginaOcr(
                numero=2,
                texto=(
                    "DOMICILIO\n"
                    "Calle 50 725, La Plata, Buenos Aires\n"
                    "FECHA DE VENCIMIENTO:\n"
                    "2027-03-05\n"
                ),
                ancho=640,
                alto=400,
            ),
        ]
    )
    campos = parsear_ocr(TipoDocumento.DNI, texto)
    assert campos["numero_dni"].valor_normalizado == "34508525"
    assert campos["numero_dni"].fragmento == "34.508.525"
    assert campos["apellidos"].valor_normalizado == "Pérez"
    assert campos["nombres"].valor_normalizado == "JUAN CARLOS"
    assert campos["fecha_nacimiento"].valor_normalizado == "1990-08-20"
    assert campos["fecha_nacimiento"].pagina == 1
    assert campos["domicilio"].valor_normalizado == "Calle 50 725, La Plata, Buenos Aires"
    assert campos["domicilio"].pagina == 2
    assert campos["fecha_vencimiento"].valor_normalizado == "2027-03-05"
    assert campos["fecha_vencimiento"].pagina == 2


@pytest.mark.parametrize(
    "etiqueta",
    [
        "N° DE DOCUMENTO",
        "Nº DE DOCUMENTO",
        "Nro. de Documento",
        "NUMERO DE DOCUMENTO",
    ],
)
def test_parser_dni_acepta_variantes_de_etiqueta_de_documento(etiqueta: str) -> None:
    texto = TextoPorPagina(
        paginas=[PaginaOcr(numero=1, texto=f"{etiqueta}\n31415926\n")]
    )
    campos = parsear_ocr(TipoDocumento.DNI, texto)
    assert campos["numero_dni"].valor_normalizado == "31415926"


def test_parser_tolera_etiqueta_y_valor_en_la_misma_linea_o_en_la_siguiente() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "RECIBO DE SUELDO\n"
                    "EMPLEADOR: Constructora Horizonte Andino S.A.\n"
                    "TRABAJADOR\n"
                    "  ZAMORA ESTEBAN \n"
                    "CUIL: 20-34508525-5\n"
                    "FECHA DE INGRESO\n"
                    "\n"
                    "16 de agosto de 2024\n"
                    "FECHA DE EMISIÓN: 10/07/2026\n"
                    "INGRESO NETO\n"
                    "ARS 2.476.800,00\n"
                )
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.RECIBO_SUELDO, texto)
    assert campos["empleador"].valor_normalizado == "Constructora Horizonte Andino S.A."
    assert campos["empleador"].fragmento == "Constructora Horizonte Andino S.A."
    assert campos["trabajador_nombre"].valor_normalizado == "ZAMORA ESTEBAN"
    assert campos["trabajador_cuil"].valor_normalizado == "20345085255"
    assert campos["fecha_ingreso"].valor_normalizado == "2024-08-16"
    assert campos["fecha_ingreso"].fragmento == "16 de agosto de 2024"
    assert campos["fecha_emision"].valor_normalizado == "2026-07-10"
    assert campos["ingreso_neto"].valor_normalizado == "2476800.00"


def test_parser_ignora_valores_no_normalizables_y_etiquetas_sin_valor() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "EMPLEADOR\n"
                    "OBSERVACIONES\n"
                    "TRABAJADOR\n"
                    "Zamora Esteban\n"
                    "FECHA DE INGRESO\n"
                    "fecha inventada\n"
                    "INGRESO NETO\n"
                    "mil pesos\n"
                )
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.RECIBO_SUELDO, texto)
    assert set(campos) == {"trabajador_nombre"}


def test_parser_no_roba_la_etiqueta_siguiente_como_valor() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "DOMICILIO\n"
                    "FECHA DE VENCIMIENTO\n"
                    "05/03/2027\n"
                )
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.DNI, texto)
    assert "domicilio" not in campos
    assert campos["fecha_vencimiento"].valor_normalizado == "2027-03-05"


def test_parser_tolera_un_error_de_ocr_en_etiqueta_de_una_palabra() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "EMPLEADOR\n"
                    "Transportes Cordillera S.R.L.\n"
                    "TRABAJADOR\n"
                    "JUÁREZ GONZALO\n"
                    "CcuIL\n"
                    "27-29476437-8\n"
                )
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.RECIBO_SUELDO, texto)
    assert campos["trabajador_cuil"].valor_normalizado == "27294764378"
    assert campos["trabajador_cuil"].fragmento == "27-29476437-8"


def test_parser_no_confunde_valores_con_etiquetas_parecidas() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "EMPLEADOR\n"
                    "Constructora Horizonte Andino S.A.\n"
                    "LOCATARIO\n"
                    "Zamora Esteban\n"
                )
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.RECIBO_SUELDO, texto)
    assert campos["empleador"].valor_normalizado == "Constructora Horizonte Andino S.A."
    assert "locatario_nombre" not in campos


def test_parser_de_otro_no_extrae_campos() -> None:
    texto = TextoPorPagina(
        paginas=[PaginaOcr(numero=1, texto="EMPLEADOR\nCualquiera\n")]
    )
    assert parsear_ocr(TipoDocumento.OTRO, texto) == {}


def test_fragmento_del_parser_es_el_texto_visible_del_valor() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto=(
                    "CONTRATO DE ALQUILER\n"
                    "MONTO DEL ALQUILER\n"
                    "$ 640.000,00\n"
                ),
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.CONTRATO_ALQUILER, texto)
    assert campos["monto_alquiler"].fragmento == "$ 640.000,00"
    assert campos["monto_alquiler"].valor_normalizado == normalizar_valor(
        "monto_alquiler", "$ 640.000,00"
    )
    assert campos["monto_alquiler"].pagina == 1


def test_parser_misma_linea_conserva_puntuacion_interna_del_valor() -> None:
    texto = TextoPorPagina(
        paginas=[
            PaginaOcr(
                numero=1,
                texto="DOMICILIO DEL INMUEBLE Av. Libertador 2450: Piso 4 B; CABA\n",
            )
        ]
    )
    campos = parsear_ocr(TipoDocumento.CONTRATO_ALQUILER, texto)
    assert campos["inmueble_domicilio"].fragmento == "Av. Libertador 2450: Piso 4 B; CABA"
    assert campos["inmueble_domicilio"].valor_normalizado == "Av. Libertador 2450: Piso 4 B; CABA"
