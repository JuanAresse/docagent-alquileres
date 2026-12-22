"""Estados y vocabulario persistido de dominio (máquina de estados de la spec)."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

TipoArchivo = Literal["pdf", "png", "jpg"]


class EstadoLegajo(StrEnum):
    """Estados persistidos de un Legajo; las transiciones válidas viven en el dominio."""

    INGRESADO = "ingresado"
    EN_PROCESAMIENTO = "en_procesamiento"
    REQUIERE_REVISION = "requiere_revision"
    LISTO_PARA_APROBACION = "listo_para_aprobacion"
    ERROR_PROCESAMIENTO = "error_procesamiento"
    APROBADO = "aprobado"
    CONTRATO_GENERADO = "contrato_generado"
    RECHAZADO = "rechazado"


class TipoDocumento(StrEnum):
    """Tipo de documento de la Clasificación (ADR 0001)."""

    DNI = "dni"
    RECIBO_SUELDO = "recibo_sueldo"
    CONTRATO_ALQUILER = "contrato_alquiler"
    OTRO = "otro"


class CalidadDocumento(StrEnum):
    """Calidad de legibilidad de un Documento."""

    LEGIBLE = "legible"
    ROTADO = "rotado"
    BORROSO = "borroso"
    ILEGIBLE = "ilegible"


class Confianza(StrEnum):
    """Grado de certeza (clasificación y campos extraídos): alta, media o baja."""

    ALTA = "alta"
    MEDIA = "media"
    BAJA = "baja"


class NombrePaso(StrEnum):
    """Pasos ejecutables del pipeline, en orden."""

    RECEPCION = "recepcion"
    CLASIFICACION = "clasificacion"
    EXTRACCION = "extraccion"
    VERIFICACION = "verificacion"
    GENERACION = "generacion"


class EstadoPaso(StrEnum):
    """Estados persistidos de un Paso."""

    PENDIENTE = "pendiente"
    EN_CURSO = "en_curso"
    COMPLETADO = "completado"
    FALLIDO = "fallido"


class OrigenCampo(StrEnum):
    """Origen del valor canónico de un Campo extraído."""

    PROVEEDOR = "proveedor"
    OCR = "ocr"
    CORRECCION_HUMANA = "correccion_humana"


class CausaConfianzaBaja(StrEnum):
    """Motivo por el que un Campo extraído tiene Confianza baja o está ausente."""

    DISCREPANCIA_FUENTES = "discrepancia_fuentes"
    EVIDENCIA_NO_VERIFICABLE = "evidencia_no_verificable"
    CAMPO_AUSENTE = "campo_ausente"


class ResultadoHallazgo(StrEnum):
    """Resultado de una Regla de verificación o de Clasificación."""

    CONFORME = "conforme"
    DISCREPANCIA = "discrepancia"
    NO_VERIFICABLE = "no_verificable"


class OrigenHallazgo(StrEnum):
    """Origen de un Hallazgo: reglas de verificación o de clasificación."""

    VERIFICACION = "verificacion"
    CLASIFICACION = "clasificacion"


class EstadoExcepcion(StrEnum):
    """Estado persistido de una Excepción."""

    ABIERTA = "abierta"
    RESUELTA = "resuelta"
    SUPERADA = "superada"


class AccionResolucion(StrEnum):
    """Acción persistida de una Resolución humana."""

    ASIGNAR_VALOR = "asignar_valor"
    ACEPTAR_JUSTIFICADA = "aceptar_justificada"
    RECHAZO = "rechazo"
