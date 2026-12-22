"""Catálogo de campos v1, modelos Pydantic por tipo y normalización de valores crudos.

Los valores canónicos se guardan como texto (ADR 0004): fechas ``YYYY-MM-DD``,
montos con dos decimales (``"1250000.00"``), ``numero_dni`` y
``trabajador_cuil`` solo dígitos, ``moneda`` con tres letras mayúsculas y textos
con espacios colapsados conservando acentos y mayúsculas.

``normalizar_valor(campo, bruto) -> str | None`` es pura y determinística:
acepta los formatos visibles del dataset (fechas ``dd/mm/yyyy``, ISO y largo;
montos ``es_ar``, ``ars`` y ``en_us``) y variantes razonables, y devuelve
``None`` cuando el valor no es normalizable. El llamador decide el motivo
(``valor_vacio`` o ``valor_no_normalizable``) con :func:`normalizar_valor_detallado`.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from docagent.dominio import TipoDocumento

VERSION_CATALOGO_CAMPOS = "campos@1"
VERSION_CATALOGO = VERSION_CATALOGO_CAMPOS

Monto = Annotated[
    Decimal,
    Field(max_digits=20, decimal_places=2, allow_inf_nan=False),
]

_MESES: dict[str, int] = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

_RE_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_RE_DMA = re.compile(r"^(\d{1,2})([/.-])(\d{1,2})\2(\d{4})$")
_RE_LARGO = re.compile(r"^(\d{1,2})\s+de\s+([^\W\d_]+)\s+de(?:l)?\s+(\d{4})$", re.UNICODE)
_RE_MONTO = re.compile(
    r"^([+-]?)\s*(?:ARS\s*\$?\s*|\$\s*)?(.*?)\s*(?:\s(?:ARS|\$))?$", re.IGNORECASE
)
_RE_TEXTO = re.compile(r"^\d+$")


def _sin_acentos(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def _normalizar_texto(bruto: str) -> str | None:
    texto = " ".join(unicodedata.normalize("NFC", bruto).split())
    return texto or None


def _normalizar_fecha(bruto: str) -> str | None:
    texto = " ".join(unicodedata.normalize("NFC", bruto).split())
    if not texto:
        return None
    try:
        coincidencia_iso = _RE_ISO.fullmatch(texto)
        if coincidencia_iso is not None:
            anio, mes, dia = (int(parte) for parte in coincidencia_iso.groups())
            return date(anio, mes, dia).isoformat()
        coincidencia_dma = _RE_DMA.fullmatch(texto)
        if coincidencia_dma is not None:
            dia = int(coincidencia_dma.group(1))
            mes = int(coincidencia_dma.group(3))
            anio = int(coincidencia_dma.group(4))
            return date(anio, mes, dia).isoformat()
        coincidencia_largo = _RE_LARGO.fullmatch(texto)
        if coincidencia_largo is not None:
            dia_largo = int(coincidencia_largo.group(1))
            mes_txt = _sin_acentos(coincidencia_largo.group(2)).casefold()
            mes_largo = _MESES.get(mes_txt)
            if mes_largo is None:
                return None
            anio_largo = int(coincidencia_largo.group(3))
            return date(anio_largo, mes_largo, dia_largo).isoformat()
    except ValueError:
        return None
    return None


def _normalizar_cuerpo_monto(cuerpo: str) -> str | None:
    if not cuerpo or not re.fullmatch(r"[0-9][0-9.,]*", cuerpo):
        return None
    tiene_punto = "." in cuerpo
    tiene_coma = "," in cuerpo
    if tiene_punto and tiene_coma:
        ultimo_punto = cuerpo.rfind(".")
        ultima_coma = cuerpo.rfind(",")
        if ultima_coma > ultimo_punto:
            separador_miles, separador_decimal = ".", ","
        else:
            separador_miles, separador_decimal = ",", "."
        if cuerpo.count(separador_decimal) != 1:
            return None
        parte_entera, parte_decimal = cuerpo.split(separador_decimal)
        if separador_miles == ",":
            if not re.fullmatch(r"^\d{1,3}(?:,\d{3})+$", parte_entera):
                return None
        elif not re.fullmatch(r"^\d{1,3}(?:\.\d{3})+$", parte_entera):
            return None
        if not parte_decimal.isdigit():
            return None
        entero = parte_entera.replace(separador_miles, "")
        return f"{entero}.{parte_decimal}"
    if tiene_coma:
        if "," in cuerpo and re.fullmatch(r"^\d{1,3}(?:,\d{3})+$", cuerpo):
            return cuerpo.replace(",", "")
        if re.fullmatch(r"^\d+,\d+$", cuerpo):
            return cuerpo.replace(",", ".")
        return None
    if tiene_punto:
        if re.fullmatch(r"^\d{1,3}(?:\.\d{3})+$", cuerpo):
            return cuerpo.replace(".", "")
        if re.fullmatch(r"^\d+\.\d+$", cuerpo):
            return cuerpo
        return None
    if _RE_TEXTO.fullmatch(cuerpo):
        return cuerpo
    return None


def _normalizar_monto(bruto: str) -> str | None:
    texto = bruto.strip()
    if not texto:
        return None
    coincidencia = _RE_MONTO.fullmatch(texto)
    if coincidencia is None:
        return None
    signo = coincidencia.group(1)
    cuerpo = coincidencia.group(2).replace(" ", "")
    normalizado = _normalizar_cuerpo_monto(cuerpo)
    if normalizado is None:
        return None
    try:
        valor = Decimal(f"{'-' if signo == '-' else ''}{normalizado}")
    except InvalidOperation:
        return None
    if not valor.is_finite():
        return None
    cuantizado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if cuantizado == 0:
        cuantizado = Decimal("0.00")
    return f"{cuantizado:.2f}"


def _normalizar_digitos(bruto: str, largo: int) -> str | None:
    texto = bruto.strip()
    if not texto:
        return None
    limpio = re.sub(r"[.\-\s]", "", texto)
    if not limpio.isdigit() or len(limpio) != largo:
        return None
    return limpio


def _normalizar_moneda(bruto: str) -> str | None:
    texto = unicodedata.normalize("NFKC", bruto).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", texto):
        return None
    return texto


_CATEGORIA_POR_CAMPO: dict[str, str] = {
    "numero_dni": "dni",
    "apellidos": "texto",
    "nombres": "texto",
    "fecha_nacimiento": "fecha",
    "fecha_vencimiento": "fecha",
    "domicilio": "texto",
    "empleador": "texto",
    "trabajador_nombre": "texto",
    "trabajador_cuil": "cuil",
    "fecha_ingreso": "fecha",
    "fecha_emision": "fecha",
    "ingreso_neto": "monto",
    "locador_nombre": "texto",
    "locatario_nombre": "texto",
    "inmueble_domicilio": "texto",
    "monto_alquiler": "monto",
    "moneda": "moneda",
    "fecha_inicio": "fecha",
    "fecha_fin": "fecha",
    "fecha_firma": "fecha",
    "ingreso_declarado": "monto",
}

CAMPOS_TEXTO: frozenset[str] = frozenset(
    campo for campo, categoria in _CATEGORIA_POR_CAMPO.items() if categoria == "texto"
)

CATEGORIA_POR_CAMPO: dict[str, str] = dict(_CATEGORIA_POR_CAMPO)

CAMPOS_DNI: tuple[str, ...] = (
    "numero_dni",
    "apellidos",
    "nombres",
    "fecha_nacimiento",
    "fecha_vencimiento",
    "domicilio",
)
CAMPOS_RECIBO: tuple[str, ...] = (
    "empleador",
    "trabajador_nombre",
    "trabajador_cuil",
    "fecha_ingreso",
    "fecha_emision",
    "ingreso_neto",
)
CAMPOS_CONTRATO: tuple[str, ...] = (
    "locador_nombre",
    "locatario_nombre",
    "inmueble_domicilio",
    "monto_alquiler",
    "moneda",
    "fecha_inicio",
    "fecha_fin",
    "fecha_firma",
    "ingreso_declarado",
)

_REQUERIDOS_DNI: tuple[str, ...] = (
    "numero_dni",
    "apellidos",
    "nombres",
    "fecha_vencimiento",
)


def _validar_texto_canonico(valor: str | None) -> str | None:
    if valor is None:
        return None
    if not valor or valor != " ".join(valor.split()):
        raise ValueError("El texto canónico debe tener espacios colapsados y no estar vacío.")
    return valor


class CamposDni(BaseModel):
    """Campos canónicos de un DNI (frente y dorso comparten catálogo)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    numero_dni: str = Field(pattern=r"^\d{8}$")
    apellidos: str = Field(min_length=1)
    nombres: str = Field(min_length=1)
    fecha_nacimiento: date | None = None
    fecha_vencimiento: date
    domicilio: str | None = Field(default=None, min_length=1)

    @field_validator("apellidos", "nombres", "domicilio")
    @classmethod
    def _textos_canonicos(cls, valor: str | None) -> str | None:
        return _validar_texto_canonico(valor)


class CamposRecibo(BaseModel):
    """Campos canónicos de un recibo de sueldo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    empleador: str = Field(min_length=1)
    trabajador_nombre: str = Field(min_length=1)
    trabajador_cuil: str = Field(pattern=r"^\d{11}$")
    fecha_ingreso: date
    fecha_emision: date
    ingreso_neto: Monto

    @field_validator("empleador", "trabajador_nombre")
    @classmethod
    def _textos_canonicos(cls, valor: str | None) -> str | None:
        return _validar_texto_canonico(valor)


class CamposContrato(BaseModel):
    """Campos canónicos de un contrato de alquiler."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    locador_nombre: str = Field(min_length=1)
    locatario_nombre: str = Field(min_length=1)
    inmueble_domicilio: str = Field(min_length=1)
    monto_alquiler: Monto
    moneda: str = Field(pattern=r"^[A-Z]{3}$")
    fecha_inicio: date
    fecha_fin: date
    fecha_firma: date
    ingreso_declarado: Monto

    @field_validator("locador_nombre", "locatario_nombre", "inmueble_domicilio")
    @classmethod
    def _textos_canonicos(cls, valor: str | None) -> str | None:
        return _validar_texto_canonico(valor)


ModeloCampos = type[CamposDni] | type[CamposRecibo] | type[CamposContrato]

CATALOGO: dict[TipoDocumento, ModeloCampos | None] = {
    TipoDocumento.DNI: CamposDni,
    TipoDocumento.RECIBO_SUELDO: CamposRecibo,
    TipoDocumento.CONTRATO_ALQUILER: CamposContrato,
    TipoDocumento.OTRO: None,
}

CAMPOS_POR_TIPO: dict[TipoDocumento, tuple[str, ...]] = {
    TipoDocumento.DNI: CAMPOS_DNI,
    TipoDocumento.RECIBO_SUELDO: CAMPOS_RECIBO,
    TipoDocumento.CONTRATO_ALQUILER: CAMPOS_CONTRATO,
    TipoDocumento.OTRO: (),
}

REQUERIDOS_POR_TIPO: dict[TipoDocumento, tuple[str, ...]] = {
    TipoDocumento.DNI: _REQUERIDOS_DNI,
    TipoDocumento.RECIBO_SUELDO: CAMPOS_RECIBO,
    TipoDocumento.CONTRATO_ALQUILER: CAMPOS_CONTRATO,
    TipoDocumento.OTRO: (),
}

TIPOS_CON_EXTRACCION: frozenset[TipoDocumento] = frozenset(
    {
        TipoDocumento.DNI,
        TipoDocumento.RECIBO_SUELDO,
        TipoDocumento.CONTRATO_ALQUILER,
    }
)


def campos_de_tipo(tipo: TipoDocumento) -> tuple[str, ...]:
    """Campos canónicos del catálogo v1 para un Tipo de documento (en orden)."""
    return CAMPOS_POR_TIPO[tipo]


def modelo_de_tipo(tipo: TipoDocumento) -> ModeloCampos | None:
    """Modelo Pydantic tipado del catálogo para un Tipo de documento."""
    return CATALOGO[tipo]


def normalizar_valor(campo: str, bruto: str) -> str | None:
    """Normaliza un valor crudo al formato canónico de texto del campo.

    Lanza ``ValueError`` si el campo no pertenece al catálogo v1. Devuelve
    ``None`` cuando el valor no es normalizable (incluido texto vacío).
    """
    categoria = _CATEGORIA_POR_CAMPO.get(campo)
    if categoria is None:
        raise ValueError(f"Campo desconocido en el catálogo v1: {campo!r}")
    if categoria == "fecha":
        return _normalizar_fecha(bruto)
    if categoria == "monto":
        return _normalizar_monto(bruto)
    if categoria == "dni":
        return _normalizar_digitos(bruto, 8)
    if categoria == "cuil":
        return _normalizar_digitos(bruto, 11)
    if categoria == "moneda":
        return _normalizar_moneda(bruto)
    return _normalizar_texto(bruto)


def normalizar_valor_detallado(campo: str, bruto: str) -> tuple[str | None, str | None]:
    """Normaliza y devuelve ``(valor_canonico, motivo)``; motivo es ``None`` si normalizó.

    Motivos estables (sin el valor crudo, ADR 0005): ``valor_vacio`` y
    ``valor_no_normalizable``.
    """
    if not isinstance(bruto, str) or not bruto.strip():
        return None, "valor_vacio"
    valor = normalizar_valor(campo, bruto)
    if valor is None:
        return None, "valor_no_normalizable"
    return valor, None


__all__ = [
    "CAMPOS_CONTRATO",
    "CAMPOS_DNI",
    "CAMPOS_POR_TIPO",
    "CAMPOS_RECIBO",
    "CAMPOS_TEXTO",
    "CATALOGO",
    "CATEGORIA_POR_CAMPO",
    "REQUERIDOS_POR_TIPO",
    "TIPOS_CON_EXTRACCION",
    "VERSION_CATALOGO",
    "VERSION_CATALOGO_CAMPOS",
    "CamposContrato",
    "CamposDni",
    "CamposRecibo",
    "campos_de_tipo",
    "modelo_de_tipo",
    "normalizar_valor",
    "normalizar_valor_detallado",
]
