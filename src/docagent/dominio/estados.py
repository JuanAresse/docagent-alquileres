"""Estado del legajo (máquina de estados de la spec) y tipos de archivo admitidos."""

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
