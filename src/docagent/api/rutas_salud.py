"""Endpoints de salud: ``/api/health`` (sin base) y ``/api/ready`` (con base)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends

from docagent.api.dependencias import Servicios, obtener_servicios
from docagent.dominio import ErrorNoDisponible

router = APIRouter(tags=["salud"])


@router.get("/api/health")
def health() -> dict[str, str]:
    """Liveness: no toca la base ni otros servicios."""
    return {"estado": "ok", "servicio": "docagent"}


@router.get("/api/ready")
def ready(
    servicios: Annotated[Servicios, Depends(obtener_servicios)],
) -> dict[str, str]:
    """Readiness: 200 si la base responde y está migrada; 503 si no."""
    if not servicios.db.ping():
        raise ErrorNoDisponible(
            "La base de datos no está disponible.",
            codigo="base_no_disponible",
        )
    return {"estado": "ok", "base": "ok"}
