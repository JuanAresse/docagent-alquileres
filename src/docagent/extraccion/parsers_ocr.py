"""Parsers OCR determinísticos guiados por etiquetas visibles del dataset.

Cada parser recibe el texto OCR por página de un tipo de documento y devuelve
``{campo: CampoOcr(valor_normalizado, pagina, fragmento)}``. Tolera etiqueta y
valor en la misma línea (``EMPLEADOR: Constructora...``) o en la siguiente,
etiquetas con acentos/mayúsculas variables y variantes razonables (``N° DE
DOCUMENTO``, ``Nº``, ``Nro.``, ``Número``). Un valor visible que no normaliza
se omite (la fuente OCR no produce ese campo). ``fragmento`` es el texto
visible del valor para verificar su Evidencia contra el texto OCR.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from docagent.dominio import TipoDocumento
from docagent.extraccion.campos import normalizar_valor
from docagent.extraccion.modelos import CampoOcr
from docagent.ocr import TextoPorPagina

# Etiquetas por tipo: cada alias es una secuencia de palabras ya plegadas
# (sin acentos, minúsculas, solo alfanuméricos).
_Etiquetas = tuple[tuple[str, tuple[tuple[str, ...], ...]], ...]

_ETIQUETAS_DNI: _Etiquetas = (
    (
        "numero_dni",
        (
            ("n", "de", "documento"),
            ("no", "de", "documento"),
            ("nro", "de", "documento"),
            ("numero", "de", "documento"),
            ("num", "de", "documento"),
        ),
    ),
    ("apellidos", (("apellidos",), ("apellido",))),
    ("nombres", (("nombres",), ("nombre",))),
    ("fecha_nacimiento", (("fecha", "de", "nacimiento"),)),
    ("fecha_vencimiento", (("fecha", "de", "vencimiento"),)),
    ("domicilio", (("domicilio",),)),
)

_ETIQUETAS_RECIBO: _Etiquetas = (
    ("empleador", (("empleador",),)),
    ("trabajador_nombre", (("trabajador",),)),
    ("trabajador_cuil", (("cuil",),)),
    ("fecha_ingreso", (("fecha", "de", "ingreso"),)),
    ("fecha_emision", (("fecha", "de", "emision"),)),
    ("ingreso_neto", (("ingreso", "neto"),)),
)

_ETIQUETAS_CONTRATO: _Etiquetas = (
    ("locador_nombre", (("locador",),)),
    ("locatario_nombre", (("locatario",),)),
    ("inmueble_domicilio", (("domicilio", "del", "inmueble"),)),
    ("monto_alquiler", (("monto", "del", "alquiler"),)),
    ("moneda", (("moneda",),)),
    ("fecha_inicio", (("fecha", "de", "inicio"),)),
    ("fecha_fin", (("fecha", "de", "fin"),)),
    ("fecha_firma", (("fecha", "de", "firma"),)),
    ("ingreso_declarado", (("ingreso", "declarado"),)),
)

_ETIQUETAS_POR_TIPO: dict[TipoDocumento, _Etiquetas] = {
    TipoDocumento.DNI: _ETIQUETAS_DNI,
    TipoDocumento.RECIBO_SUELDO: _ETIQUETAS_RECIBO,
    TipoDocumento.CONTRATO_ALQUILER: _ETIQUETAS_CONTRATO,
    TipoDocumento.OTRO: (),
}

_PUNTUACION_BORDE = " \t:;.,-=_|"

# Primeras palabras que nunca son un valor extraíble (encabezados, pies y
# cláusulas fijas de las plantillas): si un campo viene sin valor, el parser no
# debe robarse la línea siguiente.
_PRIMERAS_PALABRAS_NO_VALOR: dict[TipoDocumento, frozenset[str]] = {
    TipoDocumento.DNI: frozenset({"documento", "ejemplar", "argentina", "muestra"}),
    TipoDocumento.RECIBO_SUELDO: frozenset(
        {"observaciones", "datos", "recibo", "este", "el", "los", "muestra"}
    ),
    TipoDocumento.CONTRATO_ALQUILER: frozenset(
        {
            "primera",
            "segunda",
            "tercera",
            "cuarta",
            "quinta",
            "sexta",
            "documento",
            "el",
            "entre",
            "muestra",
        }
    ),
    TipoDocumento.OTRO: frozenset(),
}


def _plegar_palabra(palabra: str) -> str:
    descompuesta = unicodedata.normalize("NFKD", palabra)
    sin_acentos = "".join(c for c in descompuesta if not unicodedata.combining(c))
    return "".join(c for c in sin_acentos.casefold() if c.isalnum())


_RE_TOKEN = re.compile(r"[^\s:;]+|[:;]")


def _tokens(linea: str) -> list[tuple[str, int]]:
    """Tokens con su posición inicial; ``:`` y ``;`` se separan para etiquetas."""
    return [
        (coincidencia.group(0), coincidencia.start())
        for coincidencia in _RE_TOKEN.finditer(linea)
    ]


def _a_distancia_uno(texto: str, referencia: str) -> bool:
    """True si ``texto`` está a distancia de edición <= 1 de ``referencia``."""
    if texto == referencia:
        return True
    largo_texto, largo_referencia = len(texto), len(referencia)
    if abs(largo_texto - largo_referencia) > 1:
        return False
    if largo_texto == largo_referencia:
        diferencias = sum(1 for a, b in zip(texto, referencia, strict=True) if a != b)
        return diferencias == 1
    corto, largo = (texto, referencia) if largo_texto < largo_referencia else (referencia, texto)
    indice_corto = indice_largo = 0
    saltos = 0
    while indice_corto < len(corto) and indice_largo < len(largo):
        if corto[indice_corto] == largo[indice_largo]:
            indice_corto += 1
            indice_largo += 1
            continue
        saltos += 1
        if saltos > 1:
            return False
        indice_largo += 1
    return True


def _coincide_alias(tokens: Sequence[str], alias: Sequence[str]) -> bool:
    if len(tokens) < len(alias):
        return False
    if len(alias) == 1:
        palabra = alias[0]
        token = _plegar_palabra(tokens[0])
        if token == palabra:
            return True
        # Tolera un error de OCR en etiquetas de una sola palabra (p. ej. CcuIL).
        return len(palabra) >= 4 and len(token) >= 3 and _a_distancia_uno(token, palabra)
    return all(
        _plegar_palabra(token) == palabra
        for token, palabra in zip(tokens, alias, strict=False)
    )


def _etiqueta_de_linea(
    linea: str, etiquetas: _Etiquetas
) -> tuple[str, str] | None:
    """Devuelve ``(campo, resto)`` si la línea empieza con una etiqueta conocida.

    ``resto`` es el texto original posterior a las palabras de la etiqueta,
    con la puntuación de borde (dos puntos, guiones) recortada; puede ser vacío.
    """
    tokens = _tokens(linea)
    if not tokens:
        return None
    palabras = [token for token, _inicio in tokens]
    for campo, aliases in etiquetas:
        for alias in aliases:
            if not _coincide_alias(palabras, alias):
                continue
            if len(tokens) > len(alias):
                inicio = tokens[len(alias)][1]
                resto = linea[inicio:].strip().lstrip(_PUNTUACION_BORDE).strip()
            else:
                resto = ""
            return campo, resto
    return None


def _es_linea_de_etiqueta(linea: str, etiquetas: _Etiquetas) -> bool:
    return _etiqueta_de_linea(linea, etiquetas) is not None


def _primera_palabra(linea: str) -> str:
    tokens = linea.split()
    return _plegar_palabra(tokens[0]) if tokens else ""


def _siguiente_no_vacia(lineas: Sequence[str], desde: int) -> str | None:
    for indice in range(desde, len(lineas)):
        if lineas[indice].strip():
            return lineas[indice].strip()
    return None


def _fragmento_visible(texto: str) -> str:
    return " ".join(texto.split())


def parsear_paginas(
    tipo: TipoDocumento, paginas: Sequence[tuple[int, str]]
) -> dict[str, CampoOcr]:
    """Parsea ``(numero, texto)`` por página y devuelve los campos canónicos detectados."""
    etiquetas = _ETIQUETAS_POR_TIPO.get(tipo, ())
    if not etiquetas:
        return {}
    no_valor = _PRIMERAS_PALABRAS_NO_VALOR[tipo]
    resultado: dict[str, CampoOcr] = {}
    for numero, texto in paginas:
        lineas = texto.splitlines()
        for indice, linea_cruda in enumerate(lineas):
            linea = linea_cruda.strip()
            if not linea:
                continue
            coincidencia = _etiqueta_de_linea(linea, etiquetas)
            if coincidencia is None:
                continue
            campo, resto = coincidencia
            if campo in resultado:
                continue
            candidatos: list[str] = []
            if resto and not _es_linea_de_etiqueta(resto, etiquetas):
                candidatos.append(resto)
            siguiente = _siguiente_no_vacia(lineas, indice + 1)
            if (
                siguiente is not None
                and siguiente not in candidatos
                and not _es_linea_de_etiqueta(siguiente, etiquetas)
                and _primera_palabra(siguiente) not in no_valor
            ):
                candidatos.append(siguiente)
            for candidato in candidatos:
                valor = normalizar_valor(campo, candidato)
                if valor is None:
                    continue
                resultado[campo] = CampoOcr(
                    valor_normalizado=valor,
                    pagina=numero,
                    fragmento=_fragmento_visible(candidato),
                )
                break
    return resultado


def parsear_ocr(tipo: TipoDocumento, texto: TextoPorPagina) -> dict[str, CampoOcr]:
    """Parsea el texto OCR por página de un Documento según su Tipo."""
    return parsear_paginas(
        tipo, [(pagina.numero, pagina.texto) for pagina in texto.paginas]
    )


__all__ = ["parsear_ocr", "parsear_paginas"]
