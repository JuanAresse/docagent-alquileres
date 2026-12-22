"""Módulo **Revisión humana** (HITL): Resoluciones humanas, Snapshot aprobado y Revisor."""

from docagent.revision.modelos import (
    CampoCorregido,
    ContenidoSnapshot,
    DocumentoSnapshot,
    ResolucionHumana,
    SnapshotAprobado,
)
from docagent.revision.repositorio import (
    actualizar_legajo,
    corregir_campo_extraido,
    guardar_resolucion,
    guardar_snapshot_aprobado,
    marcar_excepcion_resuelta,
    marcar_legajo_aprobado,
    marcar_legajo_rechazado,
    obtener_estado_legajo,
    obtener_excepcion_para_revision,
    obtener_resoluciones,
    obtener_snapshot_aprobado,
    obtener_tipo_documento,
)
from docagent.revision.revisor import (
    ACCIONES_RESOLUCION,
    ESTADOS_APROBACION,
    ESTADOS_RECHAZO,
    ESTADOS_RESOLUCION,
    REGLAS_ASIGNAR_VALOR,
    Revisor,
)
from docagent.revision.snapshot import (
    calcular_hash_contenido,
    construir_contenido_snapshot,
    serializar_contenido,
)

__all__ = [
    "ACCIONES_RESOLUCION",
    "ESTADOS_APROBACION",
    "ESTADOS_RECHAZO",
    "ESTADOS_RESOLUCION",
    "REGLAS_ASIGNAR_VALOR",
    "CampoCorregido",
    "ContenidoSnapshot",
    "DocumentoSnapshot",
    "ResolucionHumana",
    "Revisor",
    "SnapshotAprobado",
    "actualizar_legajo",
    "calcular_hash_contenido",
    "construir_contenido_snapshot",
    "corregir_campo_extraido",
    "guardar_resolucion",
    "guardar_snapshot_aprobado",
    "marcar_excepcion_resuelta",
    "marcar_legajo_aprobado",
    "marcar_legajo_rechazado",
    "obtener_estado_legajo",
    "obtener_excepcion_para_revision",
    "obtener_resoluciones",
    "obtener_snapshot_aprobado",
    "obtener_tipo_documento",
    "serializar_contenido",
]
