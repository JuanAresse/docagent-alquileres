"""Motivos estables de rechazo/ignorado de archivos y su texto en español."""

from __future__ import annotations

FORMATO_NO_ADMITIDO = "formato_no_admitido"
CONTENIDO_INVALIDO = "contenido_invalido"
VACIO = "vacio"
TAMANO_EXCEDIDO = "tamano_excedido"
RUTA_INSEGURA = "ruta_insegura"
LIMITE_ENTRADAS = "limite_entradas"
LIMITE_TAMANO_TOTAL = "limite_tamano_total"
ENTRADA_CORRUPTA = "entrada_corrupta"
ZIP_INVALIDO = "zip_invalido"
ZIP_MEZCLADO = "zip_mezclado"
SIN_ARCHIVOS = "sin_archivos"
SIN_DOCUMENTOS_ADMITIDOS = "sin_documentos_admitidos"
FECHA_REFERENCIA_INVALIDA = "fecha_referencia_invalida"
FORMATO_ISO_INVALIDO = "formato_iso_invalido"

MOTIVOS_TEXTO: dict[str, str] = {
    FORMATO_NO_ADMITIDO: "Extensión no admitida (solo PDF, PNG o JPG).",
    CONTENIDO_INVALIDO: (
        "El contenido no es un PDF, PNG o JPG válido o no coincide con la extensión."
    ),
    VACIO: "El archivo está vacío.",
    TAMANO_EXCEDIDO: "El archivo supera el tamaño máximo permitido.",
    RUTA_INSEGURA: "La entrada del ZIP tiene una ruta insegura.",
    LIMITE_ENTRADAS: "El ZIP supera la cantidad máxima de entradas permitidas.",
    LIMITE_TAMANO_TOTAL: "El ZIP supera el tamaño descomprimido total permitido.",
    ENTRADA_CORRUPTA: "La entrada del ZIP está corrupta o no se pudo leer.",
    ZIP_INVALIDO: "El ZIP está corrupto o no se pudo abrir.",
    ZIP_MEZCLADO: "Un ZIP debe enviarse solo, sin otros archivos.",
    SIN_ARCHIVOS: "No se seleccionaron archivos para crear el legajo.",
    SIN_DOCUMENTOS_ADMITIDOS: "El ZIP no contiene documentos admitidos.",
    FECHA_REFERENCIA_INVALIDA: "La fecha de referencia debe tener el formato ISO YYYY-MM-DD.",
    FORMATO_ISO_INVALIDO: "La fecha de referencia debe tener el formato ISO YYYY-MM-DD.",
}


def mensaje_motivo(motivo: str) -> str:
    """Texto legible para un motivo estable (cae al propio código si es desconocido)."""
    return MOTIVOS_TEXTO.get(motivo, motivo)
