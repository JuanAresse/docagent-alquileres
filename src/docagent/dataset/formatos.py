"""Formatos visibles y serialización canónica de valores del dataset.

Los valores canónicos del Ground truth son fechas ISO ``YYYY-MM-DD`` y montos
con dos decimales (``"1250000.00"``). En los documentos esos mismos valores se
dibujan en varios formatos humanos; el fragmento de Evidencia es exactamente el
texto visible dibujado.
"""

from __future__ import annotations

import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

FORMATOS_FECHA: tuple[str, ...] = ("dd/mm/yyyy", "iso", "largo")
FORMATOS_MONTO: tuple[str, ...] = ("es_ar", "ars", "en_us")

MESES: tuple[str, ...] = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)

CENTAVOS = Decimal("0.01")


def cuantizar_monto(valor: Decimal) -> Decimal:
    """Normaliza un monto a dos decimales (redondeo half-up)."""
    return valor.quantize(CENTAVOS, rounding=ROUND_HALF_UP)


def serializar_monto(valor: Decimal) -> str:
    """Serialización canónica de montos: string decimal con dos decimales."""
    return f"{cuantizar_monto(valor):.2f}"


def formatear_fecha(valor: date, formato: str) -> str:
    """Formatea una fecha al estilo visible pedido (``dd/mm/yyyy``, ``iso``, ``largo``)."""
    if formato == "dd/mm/yyyy":
        return f"{valor.day:02d}/{valor.month:02d}/{valor.year:04d}"
    if formato == "iso":
        return valor.isoformat()
    if formato == "largo":
        return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"
    raise ValueError(f"Formato de fecha desconocido: {formato!r}")


def _miles_es(valor: Decimal) -> str:
    return f"{valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def formatear_monto(valor: Decimal, formato: str) -> str:
    """Formatea un monto al estilo visible pedido (``es_ar``, ``ars``, ``en_us``)."""
    cuantizado = cuantizar_monto(valor)
    if formato == "es_ar":
        return f"$ {_miles_es(cuantizado)}"
    if formato == "ars":
        return f"ARS {_miles_es(cuantizado)}"
    if formato == "en_us":
        return f"$ {cuantizado:,.2f}"
    raise ValueError(f"Formato de monto desconocido: {formato!r}")


def formatear_cuil(cuil: str) -> str:
    """Formato visible usual de CUIL: ``PP-DDDDDDDD-D``."""
    if len(cuil) != 11 or not cuil.isdigit():
        raise ValueError("CUIL inválido para formatear.")
    return f"{cuil[:2]}-{cuil[2:10]}-{cuil[10]}"


def formatear_dni(dni: str, con_puntos: bool) -> str:
    """Número de DNI visible, con o sin puntos de miles."""
    if len(dni) != 8 or not dni.isdigit():
        raise ValueError("DNI inválido para formatear.")
    if not con_puntos:
        return dni
    return f"{dni[:2]}.{dni[2:5]}.{dni[5:]}"


def renderizar_nombre(nombre: str, mayusculas: bool) -> str:
    """Alterna mayúsculas y capitalización conservando los acentos."""
    return nombre.upper() if mayusculas else nombre


def normalizar_texto_visible(texto: str) -> str:
    """Normaliza texto visible para comparar fragmentos (NFC y espacios colapsados)."""
    return " ".join(unicodedata.normalize("NFC", texto).split())
