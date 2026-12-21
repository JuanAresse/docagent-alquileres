"""Dataset sintético abierto de DocAgent (``sintetico-v1``).

API pública del generador::

    from docagent.dataset import Composicion, Semillas, generar

    manifiesto = generar(
        "sintetico-v1",
        Semillas.desde_base(20261221),
        "data/sintetico/v1",
        composicion=Composicion(),  # por defecto: 20 dev + 30 eval
    )

Los legajos se leen con :func:`cargar_ground_truth` y el manifiesto con
:func:`cargar_manifiesto`. El detalle de composición, esquema y regeneración
vive en ``data/sintetico/v1/README.md``.
"""

from __future__ import annotations

from docagent.dataset.generador import (
    SEMILLA_BASE_POR_DEFECTO,
    Composicion,
    Semillas,
    generar,
)
from docagent.dataset.modelos import (
    GENERADO_POR_PREFIJO,
    LEYENDA,
    REGLA_A_TIPO,
    REGLAS_INYECTABLES,
    SALIDA_POR_DEFECTO,
    TIPO_A_REGLA,
    TIPOS_INYECTABLES,
    VERSION_POR_DEFECTO,
    ArchivoManifiesto,
    DocumentoGT,
    EvidenciaGT,
    GroundTruth,
    InconsistenciaInyectada,
    Manifiesto,
    calcular_hash_manifiesto,
    cargar_ground_truth,
    cargar_manifiesto,
)

__all__ = [
    "GENERADO_POR_PREFIJO",
    "LEYENDA",
    "REGLAS_INYECTABLES",
    "REGLA_A_TIPO",
    "SALIDA_POR_DEFECTO",
    "SEMILLA_BASE_POR_DEFECTO",
    "TIPOS_INYECTABLES",
    "TIPO_A_REGLA",
    "VERSION_POR_DEFECTO",
    "ArchivoManifiesto",
    "Composicion",
    "DocumentoGT",
    "EvidenciaGT",
    "GroundTruth",
    "InconsistenciaInyectada",
    "Manifiesto",
    "Semillas",
    "calcular_hash_manifiesto",
    "cargar_ground_truth",
    "cargar_manifiesto",
    "generar",
]
