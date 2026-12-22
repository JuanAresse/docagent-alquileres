"""Módulo **Revisión humana** (HITL): Resoluciones humanas y Revisor."""

from docagent.revision.modelos import ResolucionHumana
from docagent.revision.repositorio import (
    actualizar_legajo,
    corregir_campo_extraido,
    guardar_resolucion,
    marcar_excepcion_resuelta,
    marcar_legajo_rechazado,
    obtener_estado_legajo,
    obtener_excepcion_para_revision,
    obtener_resoluciones,
    obtener_tipo_documento,
)
from docagent.revision.revisor import (
    ACCIONES_RESOLUCION,
    ESTADOS_RECHAZO,
    ESTADOS_RESOLUCION,
    REGLAS_ASIGNAR_VALOR,
    Revisor,
)

__all__ = [
    "ACCIONES_RESOLUCION",
    "ESTADOS_RECHAZO",
    "ESTADOS_RESOLUCION",
    "REGLAS_ASIGNAR_VALOR",
    "ResolucionHumana",
    "Revisor",
    "actualizar_legajo",
    "corregir_campo_extraido",
    "guardar_resolucion",
    "marcar_excepcion_resuelta",
    "marcar_legajo_rechazado",
    "obtener_estado_legajo",
    "obtener_excepcion_para_revision",
    "obtener_resoluciones",
    "obtener_tipo_documento",
]
