"""Render de PDFs sintéticos con capa de texto y de PDFs escaneados sin capa.

ReportLab se usa en modo ``invariant=1`` (fecha fija, sin IDs aleatorios) para
que dos generaciones produzcan los mismos bytes. La fuente Helvetica estándar
(WinAnsi) cubre acentos y la raya de la leyenda «MUESTRA SINTÉTICA — SIN
VALIDEZ», que se dibuja en cada página y se repite en metadata del PDF.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from typing import Any

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from docagent.dataset.modelos import LEYENDA

ANCHO_A4, ALTO_A4 = A4

CAMPOS_RECIBO: tuple[tuple[str, str], ...] = (
    ("empleador", "EMPLEADOR"),
    ("trabajador_nombre", "TRABAJADOR"),
    ("trabajador_cuil", "CUIL"),
    ("fecha_ingreso", "FECHA DE INGRESO"),
    ("fecha_emision", "FECHA DE EMISIÓN"),
    ("ingreso_neto", "INGRESO NETO"),
)

CAMPOS_CONTRATO: tuple[tuple[str, str], ...] = (
    ("locador_nombre", "LOCADOR"),
    ("locatario_nombre", "LOCATARIO"),
    ("inmueble_domicilio", "DOMICILIO DEL INMUEBLE"),
    ("monto_alquiler", "MONTO DEL ALQUILER"),
    ("moneda", "MONEDA"),
    ("fecha_inicio", "FECHA DE INICIO"),
    ("fecha_fin", "FECHA DE FIN"),
    ("fecha_firma", "FECHA DE FIRMA"),
    ("ingreso_declarado", "INGRESO DECLARADO"),
)

DECLARACION_SINTETICA = (
    "El presente documento es una muestra sintética generada por DocAgent para "
    "pruebas y demostraciones. No tiene validez legal ni corresponde a personas "
    "o bienes reales."
)


def _canvas_nuevo(buffer: io.BytesIO, titulo: str = "Documento sintético DocAgent") -> Any:
    lienzo = canvas.Canvas(buffer, pagesize=A4, invariant=1)
    lienzo.setTitle(titulo)
    lienzo.setAuthor("DocAgent — dataset sintético")
    lienzo.setSubject(LEYENDA)
    lienzo.setKeywords(LEYENDA)
    lienzo.setCreator("docagent dataset sintetico-v1")
    return lienzo


def _leyenda(c: Any, color: tuple[float, float, float] = (0.1, 0.1, 0.1)) -> None:
    c.setStrokeColorRGB(0.55, 0.55, 0.55)
    c.setLineWidth(0.5)
    c.line(46, 42, ANCHO_A4 - 46, 42)
    c.setFillColorRGB(*color)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(46, 28, LEYENDA)


def _parrafo(
    c: Any,
    x: float,
    y: float,
    lineas: Sequence[str],
    *,
    tamano: float = 9.5,
    interlinea: float = 13.0,
    color: tuple[float, float, float] = (0.2, 0.2, 0.2),
) -> float:
    c.setFillColorRGB(*color)
    c.setFont("Helvetica", tamano)
    actual = y
    for linea in lineas:
        c.drawString(x, actual, linea)
        actual -= interlinea
    return actual


def _titulo_recibo(plantilla: int) -> str:
    return ("RECIBO DE SUELDO", "RECIBO DE HABERES", "RECIBO DE SUELDO — COPIA")[plantilla % 3]


def pdf_recibo(plantilla: int, frags: Mapping[str, str]) -> bytes:
    """Genera un recibo de sueldo PDF con capa de texto (3 plantillas)."""
    buffer = io.BytesIO()
    c = _canvas_nuevo(buffer, "Recibo de sueldo sintético")
    indice = plantilla % 3

    if indice == 0:
        c.setFillColorRGB(0.12, 0.23, 0.37)
        c.rect(0, 760, ANCHO_A4, 82, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 21)
        c.drawString(50, 798, _titulo_recibo(indice))
        c.setFont("Helvetica", 9.5)
        c.drawString(50, 778, "Documento sintético de demostración — sin validez")
        c.setFillColorRGB(0.4, 0.45, 0.5)
        c.setFont("Helvetica", 8)
        c.drawString(50, 735, "DATOS DEL RECIBO")
        y = 706.0
        for clave, etiqueta in CAMPOS_RECIBO:
            c.setFillColorRGB(0.42, 0.45, 0.5)
            c.setFont("Helvetica-Bold", 8)
            c.drawString(50, y, etiqueta)
            c.setFillColorRGB(0.08, 0.09, 0.12)
            c.setFont("Helvetica", 12.5)
            c.drawString(50, y - 17, frags[clave])
            c.setStrokeColorRGB(0.85, 0.87, 0.9)
            c.setLineWidth(0.6)
            c.line(50, y - 25, ANCHO_A4 - 50, y - 25)
            y -= 52
        _parrafo(
            c,
            50,
            140,
            [
                "Recibo emitido a los efectos de la demostración sintética de DocAgent.",
                "Los importes se expresan en pesos argentinos (ARS).",
                DECLARACION_SINTETICA,
            ],
            tamano=9,
            interlinea=12.5,
        )
        _leyenda(c)
    elif indice == 1:
        c.setFillColorRGB(0.18, 0.42, 0.31)
        c.rect(0, 0, 26, ALTO_A4, stroke=0, fill=1)
        c.setFillColorRGB(0.15, 0.35, 0.26)
        c.setFont("Helvetica-Bold", 20)
        c.drawString(56, 792, _titulo_recibo(indice))
        c.setFont("Helvetica", 9.5)
        c.setFillColorRGB(0.35, 0.4, 0.36)
        c.drawString(56, 774, "Comprobante de haberes — muestra sintética")
        y = 726.0
        for clave, etiqueta in CAMPOS_RECIBO:
            c.setFillColorRGB(0.93, 0.96, 0.94)
            c.roundRect(52, y - 22, ANCHO_A4 - 104, 52, 5, stroke=0, fill=1)
            c.setFillColorRGB(0.35, 0.42, 0.37)
            c.setFont("Helvetica-Bold", 7.8)
            c.drawString(64, y + 15, etiqueta)
            c.setFillColorRGB(0.1, 0.13, 0.11)
            c.setFont("Helvetica", 12)
            c.drawString(64, y - 4, frags[clave])
            y -= 62
        _parrafo(
            c,
            56,
            128,
            [
                "Este recibo carece de validez y forma parte del Dataset sintético.",
                DECLARACION_SINTETICA,
            ],
            tamano=9,
            interlinea=12.5,
        )
        _leyenda(c)
    else:
        c.setFillColorRGB(0.14, 0.2, 0.28)
        c.rect(0, 762, ANCHO_A4, 80, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 20)
        c.drawString(50, 798, _titulo_recibo(indice))
        c.setFont("Helvetica", 9)
        c.drawString(ANCHO_A4 - 180, 798, "MUESTRA SINTÉTICA")
        columnas = (
            (60.0, ("empleador", "trabajador_nombre", "fecha_ingreso")),
            (320.0, ("trabajador_cuil", "fecha_emision", "ingreso_neto")),
        )
        etiquetas = dict(CAMPOS_RECIBO)
        y_fila = 700.0
        for x, claves in columnas:
            for clave in claves:
                c.setFillColorRGB(0.42, 0.45, 0.5)
                c.setFont("Helvetica-Bold", 8)
                c.drawString(x, y_fila, etiquetas[clave])
                c.setFillColorRGB(0.08, 0.09, 0.12)
                c.setFont("Helvetica", 11.5)
                c.drawString(x, y_fila - 17, frags[clave])
                c.setStrokeColorRGB(0.82, 0.84, 0.88)
                c.setLineWidth(0.6)
                c.line(x, y_fila - 25, x + 215, y_fila - 25)
                y_fila -= 76
            y_fila = 700.0
        c.setFillColorRGB(0.94, 0.95, 0.97)
        c.rect(50, 430, ANCHO_A4 - 100, 62, stroke=0, fill=1)
        c.setFillColorRGB(0.2, 0.25, 0.32)
        c.setFont("Helvetica-Bold", 9)
        c.drawString(64, 472, "OBSERVACIONES")
        c.setFont("Helvetica", 9.5)
        c.drawString(
            64, 453, "Recibo sintético de demostración; no válido como comprobante de haberes."
        )
        _parrafo(
            c,
            50,
            150,
            [
                "Los datos personales y los importes son ficticios.",
                DECLARACION_SINTETICA,
            ],
            tamano=9,
            interlinea=12.5,
        )
        _leyenda(c)

    c.showPage()
    c.save()
    return buffer.getvalue()


def _titulo_contrato(plantilla: int) -> str:
    return (
        "CONTRATO DE LOCACIÓN DE VIVIENDA",
        "CONTRATO DE ALQUILER — USO HABITACIONAL",
        "CONTRATO DE LOCACIÓN — MUESTRA SINTÉTICA",
    )[plantilla % 3]


CLAUSULAS_SINTETICAS: tuple[str, ...] = (
    "PRIMERA. El LOCADOR entrega en locación el inmueble descripto al LOCATARIO, "
    "quien lo recibe en buen estado de conservación.",
    "SEGUNDA. El plazo de la locación y las fechas de inicio, fin y firma son "
    "las indicadas en el encabezado del presente.",
    "TERCERA. El LOCATARIO abonará el alquiler mensual en la moneda indicada y "
    "declara el ingreso que surge de la documentación acompañada.",
    "CUARTA. Las partes fijan domicilios en los aquí consignados y aceptan la "
    "jurisdicción de los tribunales ordinarios.",
)


def pdf_contrato(plantilla: int, frags: Mapping[str, str]) -> bytes:
    """Genera un contrato de alquiler PDF con capa de texto (3 plantillas)."""
    buffer = io.BytesIO()
    c = _canvas_nuevo(buffer, "Contrato de alquiler sintético")
    indice = plantilla % 3

    if indice == 0:
        c.setFillColorRGB(0.12, 0.23, 0.37)
        c.setFont("Helvetica-Bold", 17)
        c.drawString(50, 792, _titulo_contrato(indice))
        c.setStrokeColorRGB(0.12, 0.23, 0.37)
        c.setLineWidth(1.4)
        c.line(50, 782, ANCHO_A4 - 50, 782)
        _parrafo(
            c,
            50,
            758,
            [
                "Entre las partes intervinientes se celebra el presente contrato de "
                "locación, sujeto a las cláusulas y condiciones que se detallan.",
            ],
            tamano=9.5,
            interlinea=13,
        )
        y = 706.0
        for clave, etiqueta in CAMPOS_CONTRATO:
            c.setFillColorRGB(0.42, 0.45, 0.5)
            c.setFont("Helvetica-Bold", 7.6)
            c.drawString(50, y, etiqueta)
            c.setFillColorRGB(0.08, 0.09, 0.12)
            c.setFont("Helvetica", 10.5)
            c.drawString(50, y - 13, frags[clave])
            c.setStrokeColorRGB(0.87, 0.89, 0.92)
            c.setLineWidth(0.5)
            c.line(50, y - 20, ANCHO_A4 - 50, y - 20)
            y -= 42.5
        y = _parrafo(c, 50, min(y + 6, 322), CLAUSULAS_SINTETICAS, tamano=8.6, interlinea=11.6)
        _parrafo(c, 50, y - 4, [DECLARACION_SINTETICA], tamano=8.2, interlinea=11)
        _leyenda(c)
    elif indice == 1:
        c.setFillColorRGB(0.18, 0.42, 0.31)
        c.rect(0, 0, 24, ALTO_A4, stroke=0, fill=1)
        c.setFillColorRGB(0.15, 0.35, 0.26)
        c.setFont("Helvetica-Bold", 16.5)
        c.drawString(48, 792, _titulo_contrato(indice))
        c.setStrokeColorRGB(0.18, 0.42, 0.31)
        c.setLineWidth(1.2)
        c.line(48, 782, ANCHO_A4 - 48, 782)
        _parrafo(
            c,
            48,
            758,
            ["Documento sintético de demostración. Las partes ficticias acuerdan:"],
            tamano=9.2,
            interlinea=12.5,
        )
        y = 712.0
        for clave, etiqueta in CAMPOS_CONTRATO:
            c.setFillColorRGB(0.94, 0.97, 0.95)
            c.roundRect(44, y - 19, ANCHO_A4 - 88, 42, 4, stroke=0, fill=1)
            c.setFillColorRGB(0.3, 0.4, 0.34)
            c.setFont("Helvetica-Bold", 7.4)
            c.drawString(54, y + 8, etiqueta)
            c.setFillColorRGB(0.08, 0.13, 0.1)
            c.setFont("Helvetica", 10.5)
            c.drawString(54, y - 9, frags[clave])
            y -= 45
        y = _parrafo(c, 48, y - 2, CLAUSULAS_SINTETICAS, tamano=8.4, interlinea=11.2)
        _parrafo(c, 48, y - 2, [DECLARACION_SINTETICA], tamano=8.2, interlinea=11)
        _leyenda(c)
    else:
        c.setFillColorRGB(0.14, 0.2, 0.28)
        c.rect(0, 776, ANCHO_A4, 66, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(50, 798, _titulo_contrato(indice))
        _parrafo(
            c,
            50,
            752,
            [
                "El presente instrumento se celebra entre el LOCADOR y el LOCATARIO "
                "cuyos datos se consignan a continuación.",
            ],
            tamano=9.2,
            interlinea=12.5,
        )
        y = 704.0
        for posicion, (clave, etiqueta) in enumerate(CAMPOS_CONTRATO):
            if posicion % 2 == 0:
                c.setFillColorRGB(0.94, 0.95, 0.97)
                c.rect(46, y - 16, ANCHO_A4 - 92, 36, stroke=0, fill=1)
            c.setFillColorRGB(0.4, 0.44, 0.5)
            c.setFont("Helvetica-Bold", 7.4)
            c.drawString(54, y + 7, etiqueta)
            c.setFillColorRGB(0.08, 0.09, 0.12)
            c.setFont("Helvetica", 10.4)
            c.drawString(54, y - 10, frags[clave])
            y -= 40.5
        y = _parrafo(c, 50, min(y - 4, 318), CLAUSULAS_SINTETICAS, tamano=8.4, interlinea=11.2)
        _parrafo(c, 50, y - 2, [DECLARACION_SINTETICA], tamano=8.2, interlinea=11)
        _leyenda(c)

    c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_otro_certificado(empleador: str, trabajador: str, fecha: str) -> bytes:
    """Certificado de trabajo sintético (documento extra ``otro``)."""
    buffer = io.BytesIO()
    c = _canvas_nuevo(buffer, "Certificado de trabajo sintético")
    c.setFillColorRGB(0.18, 0.42, 0.31)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, 784, "CERTIFICADO DE TRABAJO")
    c.setStrokeColorRGB(0.18, 0.42, 0.31)
    c.setLineWidth(1.2)
    c.line(50, 772, ANCHO_A4 - 50, 772)
    _parrafo(
        c,
        50,
        730,
        [
            "Se certifica a los efectos de la demostración sintética que:",
            "",
            f"Trabajador: {trabajador}",
            f"Empleador: {empleador}",
            f"Fecha de emisión: {fecha}",
            "",
            "El presente certificado no acredita relación laboral real alguna y",
            "forma parte del Dataset sintético de DocAgent.",
        ],
        tamano=11,
        interlinea=18,
        color=(0.1, 0.12, 0.1),
    )
    _leyenda(c)
    c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_otro_garantia(locador: str, locatario: str, inmueble: str) -> bytes:
    """Garantía de alquiler sintética (documento extra ``otro``)."""
    buffer = io.BytesIO()
    c = _canvas_nuevo(buffer, "Garantía de alquiler sintética")
    c.setFillColorRGB(0.12, 0.23, 0.37)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(50, 784, "GARANTÍA DE ALQUILER")
    c.setStrokeColorRGB(0.12, 0.23, 0.37)
    c.setLineWidth(1.2)
    c.line(50, 772, ANCHO_A4 - 50, 772)
    _parrafo(
        c,
        50,
        730,
        [
            "Documento extra sintético, fuera del paquete documental de la v1.",
            "",
            f"Garante: {locador}",
            f"Locatario: {locatario}",
            f"Inmueble: {inmueble}",
            "",
            "La presente garantía es una muestra sin validez jurídica ni económica.",
        ],
        tamano=10.5,
        interlinea=17,
        color=(0.1, 0.12, 0.16),
    )
    _leyenda(c)
    c.showPage()
    c.save()
    return buffer.getvalue()


def pdf_desde_imagen(jpeg: bytes, titulo: str = "Documento escaneado sintético") -> bytes:
    """PDF de una página con una única imagen JPEG embebida (sin capa de texto)."""
    buffer = io.BytesIO()
    c = _canvas_nuevo(buffer, titulo)
    c.drawImage(ImageReader(io.BytesIO(jpeg)), 0, 0, width=ANCHO_A4, height=ALTO_A4)
    c.showPage()
    c.save()
    return buffer.getvalue()
