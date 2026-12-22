"""Modo durable de DocAgent: tareas PostgreSQL, worker con arriendo y fencing."""

from docagent.durable.errores import (
    ErrorArriendoVencido,
    ErrorEsperaDurable,
    ErrorIntentosAgotados,
)
from docagent.durable.modelos import (
    EjecucionLegajo,
    EstadoIntento,
    EstadoTarea,
    Intento,
    IntentoEjecucion,
    TareaDurable,
    TareaEjecucion,
    TareaReclamada,
    TipoTarea,
)
from docagent.durable.worker import ResultadoTrabajo, Worker

__all__ = [
    "EjecucionLegajo",
    "ErrorArriendoVencido",
    "ErrorEsperaDurable",
    "ErrorIntentosAgotados",
    "EstadoIntento",
    "EstadoTarea",
    "Intento",
    "IntentoEjecucion",
    "ResultadoTrabajo",
    "TareaDurable",
    "TareaEjecucion",
    "TareaReclamada",
    "TipoTarea",
    "Worker",
]
