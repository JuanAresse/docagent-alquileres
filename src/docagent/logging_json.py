"""Logging estructurado en JSON (una línea por evento) con redacción de secretos.

El logger ``docagent`` no propaga al logger raíz: escribe líneas JSON a stdout
con ``ts``, ``nivel``, ``logger``, ``mensaje``, ``datos`` opcional y
``excepcion`` opcional. Cualquier valor secreto conocido se reemplaza por
``***`` en la línea completa (incluido traceback) antes de emitirla.
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

LOGGER_RAIZ = "docagent"


def redactar(texto: str, secretos: Iterable[str]) -> str:
    """Reemplaza cada secreto no vacío por ``***``."""
    for secreto in secretos:
        if secreto:
            texto = texto.replace(secreto, "***")
    return texto


class FormateadorJson(logging.Formatter):
    """Formateador JSON con redacción de secretos sobre la línea completa."""

    def __init__(self, secretos: Iterable[str] = ()) -> None:
        super().__init__()
        self._secretos: tuple[str, ...] = tuple(secreto for secreto in secretos if secreto)

    def format(self, record: logging.LogRecord) -> str:
        marca = datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds")
        entrada: dict[str, Any] = {
            "ts": marca.replace("+00:00", "Z"),
            "nivel": record.levelname,
            "logger": record.name,
            "mensaje": record.getMessage(),
        }
        datos = getattr(record, "datos", None)
        if isinstance(datos, dict):
            entrada["datos"] = datos
        if record.exc_info:
            entrada["excepcion"] = self.formatException(record.exc_info)
        elif record.exc_text:
            entrada["excepcion"] = record.exc_text
        if record.stack_info:
            entrada["stack"] = self.formatStack(record.stack_info)
        linea: str = json.dumps(entrada, ensure_ascii=False, default=str)
        return redactar(linea, self._secretos)


def configurar_logging(nivel: str = "INFO", secretos: Iterable[str] = ()) -> None:
    """Configura el logger ``docagent`` con un handler JSON idempotente."""
    logger = logging.getLogger(LOGGER_RAIZ)
    logger.setLevel(nivel)
    logger.propagate = False
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(FormateadorJson(secretos))
    logger.handlers[:] = [handler]
