"""Utilidades de tests de Evaluación: subconjuntos temporales del dataset versionado."""

from __future__ import annotations

import shutil
from pathlib import Path

from conftest import RAIZ_REPO

RAIZ_DATASET_VERSIONADO = RAIZ_REPO / "data" / "sintetico" / "v1"
LEGAJOS_SUBCONJUNTO: tuple[str, ...] = ("eval-001", "eval-012", "eval-030")


def copiar_subconjunto(
    destino: Path,
    legajos: tuple[str, ...] = LEGAJOS_SUBCONJUNTO,
    *,
    split: str = "eval",
) -> Path:
    """Copia legajos del split y el manifiesto a un dataset temporal."""
    for legajo_id in legajos:
        shutil.copytree(
            RAIZ_DATASET_VERSIONADO / split / legajo_id,
            destino / split / legajo_id,
        )
    shutil.copy2(RAIZ_DATASET_VERSIONADO / "manifiesto.json", destino / "manifiesto.json")
    return destino


__all__ = [
    "LEGAJOS_SUBCONJUNTO",
    "RAIZ_DATASET_VERSIONADO",
    "copiar_subconjunto",
]
