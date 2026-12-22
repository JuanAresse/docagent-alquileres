"""Lectura de texto DOCX/PDF y conversores DOCX→PDF (LibreOffice real y falso).

- ``ConvertidorPdf``: Protocol con ``convertir(docx: bytes) -> bytes``.
- ``LibreOfficeConvertidor``: invoca ``soffice --headless --convert-to pdf``
  sobre archivos temporales propios (timeout configurable; limpia temporales)
  y traduce binario ausente, timeout o error de conversión a
  ``ErrorConversionPdf`` con códigos estables.
- ``ConvertidorPdfFalso``: determinista y sin binarios externos; renderiza el
  mismo texto visible del DOCX a un PDF mínimo con reportlab y cuenta llamadas.
"""

from __future__ import annotations

import io
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Protocol

from docx import Document
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from docagent.contrato.errores import ErrorConversionPdf

logger = logging.getLogger("docagent.contrato")

TIPO_CONTENIDO_DOCX = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
TIPO_CONTENIDO_PDF = "application/pdf"


class ConvertidorPdf(Protocol):
    """Contrato del conversor DOCX→PDF."""

    def convertir(self, docx: bytes) -> bytes:
        """Convierte un DOCX (bytes) a PDF (bytes) o lanza ``ErrorConversionPdf``."""
        ...


def extraer_texto_docx(datos: bytes) -> str:
    """Texto visible de los párrafos del DOCX, separado por saltos de línea."""
    documento: Any = Document(io.BytesIO(datos))
    return "\n".join(str(parrafo.text) for parrafo in documento.paragraphs)


def extraer_texto_pdf(datos: bytes) -> str:
    """Texto extraído de todas las páginas del PDF con pypdf."""
    lector: Any = PdfReader(io.BytesIO(datos))
    textos: list[str] = []
    for pagina in lector.pages:
        texto = pagina.extract_text()
        textos.append("" if texto is None else str(texto))
    return "\n".join(textos)


def _envolver_linea(texto: str, fuente: str, tamano: float, ancho_max: float) -> list[str]:
    palabras = texto.split()
    if not palabras:
        return []
    lineas: list[str] = []
    actual = palabras[0]
    for palabra in palabras[1:]:
        candidata = f"{actual} {palabra}"
        if stringWidth(candidata, fuente, tamano) <= ancho_max:
            actual = candidata
        else:
            lineas.append(actual)
            actual = palabra
    lineas.append(actual)
    return lineas


def _generar_pdf_minimo(parrafos: list[str]) -> bytes:
    """PDF mínimo con el mismo texto, determinista (reportlab invariant=1)."""
    fuente = "Helvetica"
    tamano = 10.0
    interlineado = 13.0
    ancho, alto = A4
    margen = 50.0
    ancho_util = ancho - 2 * margen
    limite_inferior = margen

    buffer = io.BytesIO()
    lienzo: Any = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    lienzo.setTitle("Contrato de locación — DOCUMENTO DE DEMOSTRACIÓN")
    lienzo.setAuthor("DocAgent (demo sintética)")
    lienzo.setSubject("contrato_locacion@1")
    lienzo.setCreator("DocAgent")
    y = alto - 60.0
    lienzo.setFont(fuente, tamano)
    for parrafo in parrafos:
        for linea in _envolver_linea(parrafo, fuente, tamano, ancho_util):
            if y < limite_inferior:
                lienzo.showPage()
                lienzo.setFont(fuente, tamano)
                y = alto - 60.0
            lienzo.drawString(margen, y, linea)
            y -= interlineado
        y -= 4.0
    lienzo.showPage()
    lienzo.save()
    return buffer.getvalue()


class ConvertidorPdfFalso:
    """Conversor PDF determinista para tests y camino rápido sin LibreOffice."""

    nombre = "falso-pdf"

    def __init__(self, *, fallar_siempre: bool = False) -> None:
        self.llamadas = 0
        self.fallar_siempre = fallar_siempre

    @property
    def total_llamadas(self) -> int:
        return self.llamadas

    def convertir(self, docx: bytes) -> bytes:
        self.llamadas += 1
        if self.fallar_siempre:
            raise ErrorConversionPdf(
                "Falla simulada del conversor PDF.", codigo="pdf_conversion_fallida"
            )
        parrafos = [linea for linea in extraer_texto_docx(docx).split("\n") if linea.strip()]
        return _generar_pdf_minimo(parrafos)


class LibreOfficeConvertidor:
    """Conversor real DOCX→PDF con LibreOffice headless (``soffice``)."""

    nombre = "libreoffice"

    def __init__(self, *, soffice: str = "soffice", timeout_segundos: float = 60.0) -> None:
        if timeout_segundos <= 0:
            raise ValueError("El timeout de conversión PDF debe ser mayor que cero.")
        self._soffice = soffice
        self._timeout = float(timeout_segundos)
        self.llamadas = 0

    @property
    def total_llamadas(self) -> int:
        return self.llamadas

    def convertir(self, docx: bytes) -> bytes:
        self.llamadas += 1
        with tempfile.TemporaryDirectory(prefix="docagent-pdf-") as directorio_tmp:
            base = Path(directorio_tmp)
            entrada = base / "contrato.docx"
            entrada.write_bytes(docx)
            perfil = base / "perfil"
            perfil.mkdir()
            salida = base / "contrato.pdf"
            orden = [
                self._soffice,
                "--headless",
                "--norestore",
                "--nologo",
                "--nodefault",
                f"-env:UserInstallation={perfil.as_uri()}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(base),
                str(entrada),
            ]
            try:
                completado = subprocess.run(
                    orden,
                    capture_output=True,
                    check=False,
                    timeout=self._timeout,
                )
            except FileNotFoundError as exc:
                logger.warning(
                    "pdf_conversion_no_disponible",
                    extra={"datos": {"motivo": "binario_ausente"}},
                )
                raise ErrorConversionPdf(
                    "LibreOffice (soffice) no está disponible para convertir el contrato a PDF.",
                    codigo="pdf_no_disponible",
                ) from exc
            except PermissionError as exc:
                logger.warning(
                    "pdf_conversion_no_disponible",
                    extra={"datos": {"motivo": "sin_permiso"}},
                )
                raise ErrorConversionPdf(
                    "LibreOffice (soffice) no se pudo ejecutar para convertir el contrato a PDF.",
                    codigo="pdf_no_disponible",
                ) from exc
            except subprocess.TimeoutExpired as exc:
                logger.warning(
                    "pdf_conversion_timeout",
                    extra={"datos": {"timeout_segundos": self._timeout}},
                )
                raise ErrorConversionPdf(
                    "LibreOffice superó el tiempo máximo para convertir el contrato a PDF.",
                    codigo="pdf_timeout",
                ) from exc
            except OSError as exc:
                logger.warning(
                    "pdf_conversion_no_disponible",
                    extra={"datos": {"motivo": "error_sistema"}},
                )
                raise ErrorConversionPdf(
                    "LibreOffice (soffice) no está disponible para convertir el contrato a PDF.",
                    codigo="pdf_no_disponible",
                ) from exc
            if completado.returncode != 0 or not salida.is_file():
                logger.warning(
                    "pdf_conversion_fallida",
                    extra={"datos": {"returncode": int(completado.returncode)}},
                )
                raise ErrorConversionPdf(
                    "LibreOffice no pudo convertir el contrato a PDF.",
                    codigo="pdf_conversion_fallida",
                )
            datos = salida.read_bytes()
        if not datos.startswith(b"%PDF-"):
            raise ErrorConversionPdf(
                "LibreOffice devolvió un archivo que no es un PDF válido.",
                codigo="pdf_conversion_fallida",
            )
        return datos


__all__ = [
    "TIPO_CONTENIDO_DOCX",
    "TIPO_CONTENIDO_PDF",
    "ConvertidorPdf",
    "ConvertidorPdfFalso",
    "LibreOfficeConvertidor",
    "extraer_texto_docx",
    "extraer_texto_pdf",
]
