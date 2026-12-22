"""TesseractOcr: adaptador OCR real con ``tesseract`` y ``pdftoppm`` (poppler).

- Imágenes (PNG/JPG): ejecuta ``tesseract <archivo> stdout -l <idioma>`` y toma
  las dimensiones de la imagen con Pillow.
- PDF: rasteriza cada página con ``pdftoppm -r <dpi> -png`` a un directorio
  temporal y aplica Tesseract a cada página; las dimensiones son las de la
  imagen rasterizada (unidades de píxel de la página).
- El binario no se busca al construir el adaptador: se verifica al invocar
  ``ocr()``. Si falta, lanza ``ErrorOcr`` con código ``ocr_no_disponible`` y
  mensaje claro (nunca incluye contenido del documento).
- Una página sin texto devuelve ``texto=""``; un documento corrupto o una
  falla del comando se convierte en ``ErrorOcr`` tipado, nunca en una excepción
  no controlada con contenido.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from docagent.ocr.errores import ErrorOcr
from docagent.ocr.modelos import PaginaOcr, TextoPorPagina
from docagent.proveedores.modelos import DocumentoEntrada

_IDIOMA_VALIDO = re.compile(r"^[A-Za-z0-9_+.-]+$")


class TesseractOcr:
    """Motor OCR real basado en Tesseract (y poppler para PDF)."""

    def __init__(
        self,
        *,
        idioma: str = "spa",
        binario: str = "tesseract",
        binario_pdftoppm: str = "pdftoppm",
        timeout_segundos: float = 120.0,
        resolucion_dpi: int = 200,
    ) -> None:
        if not _IDIOMA_VALIDO.fullmatch(idioma):
            raise ValueError("El idioma de Tesseract no es válido.")
        if timeout_segundos <= 0:
            raise ValueError("El timeout de OCR debe ser positivo.")
        if resolucion_dpi <= 0:
            raise ValueError("La resolución de rasterizado debe ser positiva.")
        self._idioma = idioma
        self._binario = binario
        self._binario_pdftoppm = binario_pdftoppm
        self._timeout = float(timeout_segundos)
        self._dpi = resolucion_dpi

    @property
    def nombre(self) -> str:
        return "tesseract"

    @property
    def version(self) -> str:
        return f"tesseract-{self._idioma}@1"

    def _requerir_binario(self, binario: str) -> None:
        if shutil.which(binario) is None:
            raise ErrorOcr(
                f"El binario '{binario}' del motor OCR no está disponible en el entorno.",
                codigo="ocr_no_disponible",
                transitorio=False,
            )

    def _ejecutar(self, argumentos: list[str]) -> bytes:
        try:
            completado = subprocess.run(
                argumentos,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise ErrorOcr(
                f"El binario '{argumentos[0]}' del motor OCR no está disponible en el entorno.",
                codigo="ocr_no_disponible",
                transitorio=False,
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise ErrorOcr(
                "El motor OCR agotó el tiempo de espera.",
                codigo="ocr_timeout",
                transitorio=True,
            ) from exc
        except OSError as exc:
            raise ErrorOcr(
                "No se pudo ejecutar el motor OCR.",
                codigo="ocr_no_disponible",
                transitorio=False,
            ) from exc
        if completado.returncode != 0:
            raise ErrorOcr(
                "El motor OCR no pudo procesar el documento.",
                codigo="ocr_fallo",
                transitorio=False,
            )
        return completado.stdout

    def _texto_imagen(self, ruta: Path) -> str:
        salida = self._ejecutar(
            [self._binario, str(ruta), "stdout", "-l", self._idioma]
        )
        return salida.decode("utf-8", errors="replace").replace("\x0c", "").strip()

    @staticmethod
    def _dimensiones(contenido: bytes) -> tuple[float, float]:
        try:
            with Image.open(io.BytesIO(contenido)) as imagen:
                ancho, alto = imagen.size
        except (UnidentifiedImageError, OSError) as exc:
            raise ErrorOcr(
                "El documento no se pudo leer como imagen para OCR.",
                codigo="ocr_documento_invalido",
                transitorio=False,
            ) from exc
        return float(ancho), float(alto)

    def _ocr_imagen(self, documento: DocumentoEntrada) -> TextoPorPagina:
        self._requerir_binario(self._binario)
        ancho, alto = self._dimensiones(documento.contenido)
        sufijo = f".{documento.tipo_archivo}"
        with tempfile.TemporaryDirectory(prefix="docagent-ocr-") as directorio:
            ruta = Path(directorio) / f"documento{sufijo}"
            ruta.write_bytes(documento.contenido)
            texto = self._texto_imagen(ruta)
        return TextoPorPagina(
            paginas=[PaginaOcr(numero=1, texto=texto, ancho=ancho, alto=alto)]
        )

    def _ocr_pdf(self, documento: DocumentoEntrada) -> TextoPorPagina:
        self._requerir_binario(self._binario)
        self._requerir_binario(self._binario_pdftoppm)
        with tempfile.TemporaryDirectory(prefix="docagent-ocr-") as directorio:
            base = Path(directorio)
            ruta_pdf = base / "documento.pdf"
            ruta_pdf.write_bytes(documento.contenido)
            prefijo = base / "pagina"
            try:
                rasterizado = subprocess.run(
                    [
                        self._binario_pdftoppm,
                        "-r",
                        str(self._dpi),
                        "-png",
                        str(ruta_pdf),
                        str(prefijo),
                    ],
                    capture_output=True,
                    timeout=self._timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise ErrorOcr(
                    "El rasterizado del PDF agotó el tiempo de espera.",
                    codigo="ocr_timeout",
                    transitorio=True,
                ) from exc
            except OSError as exc:
                raise ErrorOcr(
                    "No se pudo ejecutar el rasterizado de PDF.",
                    codigo="ocr_no_disponible",
                    transitorio=False,
                ) from exc
            if rasterizado.returncode != 0:
                raise ErrorOcr(
                    "El documento PDF no se pudo rasterizar para OCR.",
                    codigo="ocr_documento_invalido",
                    transitorio=False,
                )

            def _numero_pagina(ruta: Path) -> int:
                sufijo = ruta.stem.rsplit("-", 1)[-1]
                return int(sufijo) if sufijo.isdigit() else 0

            imagenes = sorted(base.glob("pagina-*.png"), key=_numero_pagina)
            paginas: list[PaginaOcr] = []
            for indice, imagen in enumerate(imagenes, start=1):
                numero = _numero_pagina(imagen) or indice
                try:
                    with Image.open(imagen) as abierta:
                        ancho, alto = abierta.size
                except (UnidentifiedImageError, OSError) as exc:
                    raise ErrorOcr(
                        "El documento PDF no se pudo rasterizar para OCR.",
                        codigo="ocr_documento_invalido",
                        transitorio=False,
                    ) from exc
                texto = self._texto_imagen(imagen)
                paginas.append(
                    PaginaOcr(
                        numero=numero,
                        texto=texto,
                        ancho=float(ancho),
                        alto=float(alto),
                    )
                )
        return TextoPorPagina(paginas=paginas)

    def ocr(self, documento: DocumentoEntrada) -> TextoPorPagina:
        if documento.tipo_archivo == "pdf":
            return self._ocr_pdf(documento)
        return self._ocr_imagen(documento)


__all__ = ["TesseractOcr"]
