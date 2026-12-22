"""Servidor HTTP falso local para el contrato de ProveedorOpenCodeGo (sin red externa).

Escucha en 127.0.0.1 en un puerto efímero, registra cada petición (método, ruta,
headers y cuerpo JSON) y responde con un guion de respuestas encoladas. Sirve
para verificar headers reales (Authorization, User-Agent, x-opencode-session),
cuerpo multimodal, códigos HTTP, timeouts y cortes de presupuesto.
"""

from __future__ import annotations

import contextlib
import json
import socket
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class RespuestaGuionada:
    """Respuesta que el servidor falso devuelve a la próxima petición."""

    status: int = 200
    cuerpo: Any = None
    texto: str | None = None
    demora: float = 0.0
    cerrar: bool = False
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class PeticionRegistrada:
    """Petición HTTP recibida por el servidor falso."""

    metodo: str
    ruta: str
    headers: dict[str, str]
    cuerpo: Any


@dataclass
class _Estado:
    guion: list[RespuestaGuionada] = field(default_factory=list)
    peticiones: list[PeticionRegistrada] = field(default_factory=list)


class _ServidorHttp(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    block_on_close = False


class ServidorFalso:
    """Servidor HTTP local guionado; usar como context manager."""

    def __init__(self) -> None:
        self._estado = _Estado()
        self._lock = threading.Lock()
        self._servidor = _ServidorHttp(("127.0.0.1", 0), self._crear_handler())
        self._puerto = int(self._servidor.server_address[1])
        self._hilo = threading.Thread(
            target=self._servidor.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        """Base URL compatible con OPENCODE_GO_BASE_URL apuntando al servidor local."""
        return f"http://127.0.0.1:{self._puerto}/inference/go/openai/v1"

    @property
    def url_chat(self) -> str:
        return f"{self.base_url}/chat/completions"

    @property
    def peticiones(self) -> list[PeticionRegistrada]:
        with self._lock:
            return list(self._estado.peticiones)

    def encolar(self, respuesta: RespuestaGuionada | None = None, **kwargs: Any) -> None:
        with self._lock:
            if respuesta is None:
                respuesta = RespuestaGuionada(**kwargs)
            self._estado.guion.append(respuesta)

    def encolar_chat(self, contenido: str | None, **kwargs: Any) -> None:
        """Encola una respuesta 200 con cuerpo chat-completions estándar."""
        opciones = {
            clave: kwargs.pop(clave)
            for clave in ("prompt_tokens", "completion_tokens", "opencode", "modelo")
            if clave in kwargs
        }
        self.encolar(
            RespuestaGuionada(
                status=kwargs.pop("status", 200),
                cuerpo=cuerpo_chat(contenido, **opciones),
                **kwargs,
            )
        )

    def iniciar(self) -> ServidorFalso:
        self._hilo.start()
        return self

    def detener(self) -> None:
        self._servidor.shutdown()
        self._servidor.server_close()
        self._hilo.join(timeout=2)

    def __enter__(self) -> ServidorFalso:
        return self.iniciar()

    def __exit__(self, *_exc: object) -> None:
        self.detener()

    def _crear_handler(self) -> type[BaseHTTPRequestHandler]:
        estado = self._estado
        lock = self._lock

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self) -> None:
                super().setup()
                # Evita el retardo de Nagle/delayed-ACK en localhost (Windows).
                with contextlib.suppress(OSError):
                    self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                largo = int(self.headers.get("Content-Length", "0") or "0")
                crudo = self.rfile.read(largo) if largo > 0 else b""
                try:
                    cuerpo: Any = json.loads(crudo.decode("utf-8")) if crudo else None
                except (UnicodeDecodeError, json.JSONDecodeError):
                    cuerpo = None
                headers = {clave.lower(): valor for clave, valor in self.headers.items()}
                with lock:
                    estado.peticiones.append(
                        PeticionRegistrada(
                            metodo="POST",
                            ruta=self.path,
                            headers=headers,
                            cuerpo=cuerpo,
                        )
                    )
                    respuesta = (
                        estado.guion.pop(0)
                        if estado.guion
                        else RespuestaGuionada(
                            status=500,
                            cuerpo={"error": "servidor_falso_sin_guion"},
                        )
                    )
                if respuesta.demora > 0:
                    time.sleep(respuesta.demora)
                if respuesta.cerrar:
                    self.close_connection = True
                    with contextlib.suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if respuesta.texto is not None:
                    datos = respuesta.texto.encode("utf-8")
                else:
                    datos = json.dumps(
                        respuesta.cuerpo if respuesta.cuerpo is not None else {},
                        ensure_ascii=False,
                    ).encode("utf-8")
                try:
                    self.send_response(respuesta.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(datos)))
                    self.send_header("Connection", "close")
                    for nombre, valor in respuesta.headers.items():
                        self.send_header(nombre, valor)
                    self.end_headers()
                    self.wfile.write(datos)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                self.close_connection = True

        return Handler


def cuerpo_chat(
    contenido: str | None,
    *,
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
    opencode: dict[str, Any] | None = None,
    modelo: str = "deepseek-v4.1-flash",
) -> dict[str, Any]:
    """Cuerpo de respuesta chat-completions compatible OpenAI."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    if opencode is not None:
        usage["opencode"] = opencode
    return {
        "id": "chatcmpl-falso",
        "object": "chat.completion",
        "model": modelo,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": contenido},
                "finish_reason": "stop",
            }
        ],
        "usage": usage,
    }
