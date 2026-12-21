"""Serialización JSON canónica compartida (claves ordenadas, sin espacios).

Los hashes de Auditoría, Snapshot aprobado y contrato se calculan sobre esta
representación para que sean estables entre corridas (ADR 0004, ADR 0008).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def serializar_canonico(valor: Any) -> str:
    """JSON canónico UTF-8: claves ordenadas, separadores compactos, sin NaN."""
    texto: str = json.dumps(
        valor,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return texto


def sha256_hex(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()
