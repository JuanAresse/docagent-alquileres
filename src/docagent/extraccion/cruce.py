"""Cruce OCR, verificación de Evidencia y Confianza derivada (ADR 0003).

Funciones puras y determinísticas, sin I/O ni reloj:

- :func:`normalizar_para_cote` pliega texto para comparar fragmentos (NFKC, sin
  distinguir mayúsculas ni acentos, espacios colapsados).
- :func:`verificar_evidencia` comprueba que la página citada existe en el texto
  OCR, que el fragmento normalizado aparece en esa página y, si hay bbox y la
  página informa dimensiones, que el bbox cae dentro de la página
  (``0 <= x0 < x1 <= ancho`` y ``0 <= y0 < y1 <= alto``). Un bbox sin
  dimensiones de página no es verificable.
- :func:`evaluar_campo` deriva valor vigente, Confianza, origen, candidatos y
  causa:

  * ``alta``: Proveedor y OCR coinciden (normalizados según el campo) y la
    Evidencia del Proveedor es verificable.
  * ``media``: una sola fuente produjo el campo y su Evidencia es verificable.
  * ``baja`` / ``discrepancia_fuentes``: ambas fuentes difieren; candidatos con
    ambos valores normalizados y valor vigente el del Proveedor.
  * ``baja`` / ``evidencia_no_verificable``: la Evidencia (del Proveedor si
    existe; si solo hay OCR, la del parser) no verifica, incluido bbox fuera de
    página o sin dimensiones. Si las fuentes coinciden pero la Evidencia del
    Proveedor no verifica, también es ``baja`` / ``evidencia_no_verificable``.
  * ausente: ninguna fuente produjo un valor normalizable; ``valor=None``,
    ``confianza=None``, ``origen=None`` y causa ``campo_ausente``.
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Sequence

from docagent.dominio import (
    CausaConfianzaBaja,
    Confianza,
    OrigenCampo,
)
from docagent.extraccion.campos import CAMPOS_TEXTO, normalizar_valor
from docagent.extraccion.modelos import CampoOcr, ResultadoCruce
from docagent.ocr import PaginaOcr, TextoPorPagina
from docagent.proveedores.modelos import CampoPropuesto, EvidenciaPropuesta

_Paginas = TextoPorPagina | Sequence[PaginaOcr] | None


def _sin_acentos(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def normalizar_para_cote(texto: str) -> str:
    """Normaliza para comparar: NFKC, sin acentos, minúsculas, espacios colapsados."""
    base = unicodedata.normalize("NFKC", texto)
    return " ".join(_sin_acentos(base).casefold().split())


def _lista_paginas(paginas: _Paginas) -> list[PaginaOcr]:
    if paginas is None:
        return []
    if isinstance(paginas, TextoPorPagina):
        return list(paginas.paginas)
    return list(paginas)


def _pagina_por_numero(paginas: _Paginas, numero: int) -> PaginaOcr | None:
    for pagina in _lista_paginas(paginas):
        if pagina.numero == numero:
            return pagina
    return None


def _bbox_en_pagina(bbox: tuple[float, float, float, float], pagina: PaginaOcr) -> bool:
    if pagina.ancho is None or pagina.alto is None:
        return False
    if not all(isinstance(valor, (int, float)) and math.isfinite(valor) for valor in bbox):
        return False
    x0, y0, x1, y1 = (float(valor) for valor in bbox)
    dentro = (
        0.0 <= x0 < x1 <= float(pagina.ancho)
        and 0.0 <= y0 < y1 <= float(pagina.alto)
    )
    return dentro


def verificar_evidencia(evidencia: EvidenciaPropuesta, paginas: _Paginas) -> bool:
    """True si el fragmento aparece en el texto OCR de la página y el bbox (si hay) es válido."""
    pagina = _pagina_por_numero(paginas, evidencia.pagina)
    if pagina is None:
        return False
    fragmento = normalizar_para_cote(evidencia.fragmento)
    if not fragmento:
        return False
    if fragmento not in normalizar_para_cote(pagina.texto):
        return False
    return evidencia.bbox is None or _bbox_en_pagina(evidencia.bbox, pagina)


evidencia_verificable = verificar_evidencia


def _valores_iguales(campo: str, proveedor: str, ocr: str) -> bool:
    if campo in CAMPOS_TEXTO:
        return normalizar_para_cote(proveedor) == normalizar_para_cote(ocr)
    return proveedor == ocr


def _normalizar_fuente(campo: str, bruto: str) -> tuple[str | None, str | None]:
    if not bruto.strip():
        return None, "valor_vacio"
    valor = normalizar_valor(campo, bruto)
    if valor is None:
        return None, "valor_no_normalizable"
    return valor, None


def evaluar_campo(
    campo: str,
    proveedor: CampoPropuesto | None,
    ocr: CampoOcr | None,
    paginas: _Paginas,
) -> ResultadoCruce:
    """Cruza las fuentes de un campo (valores crudos o canónicos) y deriva su Confianza."""
    valor_proveedor: str | None = None
    motivo_proveedor: str | None = None
    if proveedor is not None:
        valor_proveedor, motivo_proveedor = _normalizar_fuente(campo, proveedor.valor)
    valor_ocr: str | None = None
    motivo_ocr: str | None = None
    if ocr is not None:
        valor_ocr, motivo_ocr = _normalizar_fuente(campo, ocr.valor_normalizado)

    if valor_proveedor is None and valor_ocr is None:
        return ResultadoCruce(
            campo=campo,
            valor=None,
            confianza=None,
            origen=None,
            causa_baja=CausaConfianzaBaja.CAMPO_AUSENTE,
            candidatos=None,
            evidencia=None,
            motivo_proveedor=motivo_proveedor,
            motivo_ocr=motivo_ocr,
        )

    evidencia_proveedor = (
        proveedor.evidencia
        if (proveedor is not None and valor_proveedor is not None)
        else None
    )
    evidencia_ocr = (
        EvidenciaPropuesta(
            pagina=ocr.pagina,
            fragmento=ocr.fragmento,
        )
        if (ocr is not None and valor_ocr is not None)
        else None
    )

    motivos: dict[str, str | None] = {
        "motivo_proveedor": motivo_proveedor,
        "motivo_ocr": motivo_ocr,
    }
    if valor_proveedor is not None and valor_ocr is not None:
        assert evidencia_proveedor is not None
        if _valores_iguales(campo, valor_proveedor, valor_ocr):
            if verificar_evidencia(evidencia_proveedor, paginas):
                return ResultadoCruce(
                    campo=campo,
                    valor=valor_proveedor,
                    confianza=Confianza.ALTA,
                    origen=OrigenCampo.PROVEEDOR,
                    causa_baja=None,
                    candidatos=None,
                    evidencia=evidencia_proveedor,
                    **motivos,
                )
            return ResultadoCruce(
                campo=campo,
                valor=valor_proveedor,
                confianza=Confianza.BAJA,
                origen=OrigenCampo.PROVEEDOR,
                causa_baja=CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE,
                candidatos=None,
                evidencia=evidencia_proveedor,
                **motivos,
            )
        return ResultadoCruce(
            campo=campo,
            valor=valor_proveedor,
            confianza=Confianza.BAJA,
            origen=OrigenCampo.PROVEEDOR,
            causa_baja=CausaConfianzaBaja.DISCREPANCIA_FUENTES,
            candidatos={"proveedor": valor_proveedor, "ocr": valor_ocr},
            evidencia=evidencia_proveedor,
            **motivos,
        )

    if valor_proveedor is not None:
        assert evidencia_proveedor is not None
        confianza = (
            Confianza.MEDIA
            if verificar_evidencia(evidencia_proveedor, paginas)
            else Confianza.BAJA
        )
        return ResultadoCruce(
            campo=campo,
            valor=valor_proveedor,
            confianza=confianza,
            origen=OrigenCampo.PROVEEDOR,
            causa_baja=(
                None
                if confianza is Confianza.MEDIA
                else CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE
            ),
            candidatos=None,
            evidencia=evidencia_proveedor,
            **motivos,
        )

    assert valor_ocr is not None and evidencia_ocr is not None
    confianza = (
        Confianza.MEDIA
        if verificar_evidencia(evidencia_ocr, paginas)
        else Confianza.BAJA
    )
    return ResultadoCruce(
        campo=campo,
        valor=valor_ocr,
        confianza=confianza,
        origen=OrigenCampo.OCR,
    causa_baja=(
        None if confianza is Confianza.MEDIA else CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE
    ),
        candidatos=None,
        evidencia=evidencia_ocr,
        **motivos,
    )


def derivar_confianza(
    campo: str,
    proveedor: CampoPropuesto | None,
    ocr: CampoOcr | None,
    paginas: _Paginas,
) -> tuple[Confianza | None, dict[str, str] | None, CausaConfianzaBaja | None]:
    """Atajo ``(confianza, candidatos, causa_baja)`` de :func:`evaluar_campo`."""
    resultado = evaluar_campo(campo, proveedor, ocr, paginas)
    return resultado.confianza, resultado.candidatos, resultado.causa_baja


__all__ = [
    "derivar_confianza",
    "evaluar_campo",
    "evidencia_verificable",
    "normalizar_para_cote",
    "verificar_evidencia",
]
