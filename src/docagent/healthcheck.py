"""Sonda de healthcheck para Docker Compose (sin dependencias externas).

Uso: ``python -m docagent.healthcheck [url]``. Sale con 0 si la URL responde
200 y con 1 en cualquier otro caso (503, timeout, conexión rechazada, etc.).
No imprime secretos ni cuerpos de respuesta.
"""

from __future__ import annotations

import sys
import urllib.error
import urllib.request

URL_POR_DEFECTO = "http://127.0.0.1:8000/api/ready"


def main(url: str = URL_POR_DEFECTO, timeout: float = 3.0) -> int:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as respuesta:
            return 0 if respuesta.status == 200 else 1
    except (urllib.error.URLError, OSError, ValueError):
        return 1


if __name__ == "__main__":
    objetivo = sys.argv[1] if len(sys.argv) > 1 else URL_POR_DEFECTO
    raise SystemExit(main(objetivo))
