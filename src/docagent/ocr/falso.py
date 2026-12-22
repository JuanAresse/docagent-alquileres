"""OcrFalso: motor OCR determinista con fixtures por SHA-256 y contador de llamadas.

Formato exacto de ``fixtures`` (clave = SHA-256 hexadecimal del Documento)::

    {
        "<sha256>": {
            "paginas": [
                {"numero": 1, "texto": "<texto OCR>", "ancho": 640, "alto": 400}
            ]
        }
    }

Cada valor puede ser también un ``TextoPorPagina`` ya validado; ``ancho`` y
``alto`` son opcionales (``bbox`` sin dimensiones no es verificable). Un hash
sin fixture devuelve ``TextoPorPagina(paginas=[])`` (documento sin texto OCR).
``llamadas`` cuenta intentos por documento (incluidos los fallidos);
``fallar_en`` falla una vez por hash y ``fallar_siempre`` en cada llamada.

Perturbación determinista opcional para evals futuras: con ``semilla`` entera y
``tasa_error`` en ``[0, 1]``, cada página se vacía (texto ``""``, simulando una
página que el OCR no pudo leer) de forma reproducible con un RNG sembrado por
``(semilla, sha256, numero de página)``. Con ``tasa_error=0`` no cambia nada.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from docagent.fixtures import FixturesPorHash
from docagent.ocr.errores import ErrorOcr
from docagent.ocr.modelos import PaginaOcr, TextoPorPagina
from docagent.proveedores.modelos import DocumentoEntrada


def _texto_desde_crudo(valor: Any) -> TextoPorPagina:
    if isinstance(valor, TextoPorPagina):
        return valor
    if isinstance(valor, Mapping):
        return TextoPorPagina.model_validate(dict(valor))
    return TextoPorPagina.model_validate(valor)


class OcrFalso:
    """Motor OCR determinista sin binarios externos, con fixtures y contador."""

    def __init__(
        self,
        fixtures: Mapping[str, TextoPorPagina | Mapping[str, Any]] | str | Path | None = None,
        *,
        version: str = "falso@1",
        semilla: int | None = None,
        tasa_error: float = 0.0,
        fallar_en: Iterable[str] = (),
        fallar_siempre: Iterable[str] = (),
    ) -> None:
        if not 0.0 <= tasa_error <= 1.0:
            raise ValueError("tasa_error debe estar entre 0 y 1.")
        if tasa_error > 0.0 and semilla is None:
            raise ValueError("La perturbación de OcrFalso requiere semilla.")
        self._fuente: FixturesPorHash[TextoPorPagina] = FixturesPorHash(
            fixtures, normalizar=_texto_desde_crudo
        )
        self._version = version
        self._semilla = semilla
        self._tasa_error = float(tasa_error)
        self._fallar_en: set[str] = set(fallar_en)
        self._fallar_siempre: set[str] = set(fallar_siempre)
        self._llamadas: dict[str, int] = {}

    @property
    def nombre(self) -> str:
        return "falso"

    @property
    def version(self) -> str:
        return self._version

    @property
    def llamadas(self) -> dict[str, int]:
        """Copia del contador de llamadas por SHA-256 de Documento."""
        return dict(self._llamadas)

    @property
    def total_llamadas(self) -> int:
        return sum(self._llamadas.values())

    def llamadas_por_documento(self, sha256: str) -> int:
        return self._llamadas.get(sha256, 0)

    def _registrar_llamada_y_fallar(self, sha256: str) -> None:
        self._llamadas[sha256] = self._llamadas.get(sha256, 0) + 1
        if sha256 in self._fallar_siempre:
            raise ErrorOcr(
                "Fallo simulado del motor OCR para pruebas.",
                codigo="fallo_simulado_ocr",
                transitorio=True,
            )
        if sha256 in self._fallar_en:
            self._fallar_en.discard(sha256)
            raise ErrorOcr(
                "Fallo simulado del motor OCR para pruebas.",
                codigo="fallo_simulado_ocr",
                transitorio=True,
            )

    def _pagina_perturbada(self, sha256: str, pagina: PaginaOcr) -> PaginaOcr:
        if self._semilla is None or self._tasa_error <= 0.0:
            return pagina
        material = f"{self._semilla}:{sha256}:{pagina.numero}".encode()
        rng = random.Random(int.from_bytes(hashlib.sha256(material).digest(), "big"))
        if rng.random() < self._tasa_error:
            return PaginaOcr(
                numero=pagina.numero,
                texto="",
                ancho=pagina.ancho,
                alto=pagina.alto,
            )
        return pagina

    def ocr(self, documento: DocumentoEntrada) -> TextoPorPagina:
        self._registrar_llamada_y_fallar(documento.sha256)
        fixture = self._fuente.obtener(documento.sha256)
        if fixture is None:
            return TextoPorPagina(paginas=[])
        if self._semilla is None or self._tasa_error <= 0.0:
            return fixture
        return TextoPorPagina(
            paginas=[
                self._pagina_perturbada(documento.sha256, pagina)
                for pagina in fixture.paginas
            ]
        )


__all__ = ["OcrFalso"]
