"""Render de documentos de imagen (DNI, comprobante, páginas escaneadas).

Las imágenes se dibujan con Pillow usando las fuentes TrueType incluidas en
ReportLab (Vera), de modo que el resultado no depende de fuentes del sistema y
es determinista byte a byte. Cada imagen lleva la leyenda visible y, además,
la leyenda en metadata (PNG iTXt o comentario JPEG) para los tests.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path

import reportlab
from PIL import Image, ImageDraw, ImageFilter, ImageFont, PngImagePlugin

from docagent.dataset.modelos import LEYENDA, Calidad

TAMANO_DNI = (640, 400)
TAMANO_ESCANEO = (800, 1130)
TAMANO_COMPROBANTE = (640, 400)

Color = tuple[int, int, int]


@lru_cache(maxsize=64)
def _fuente(tamano: int, negrita: bool = False) -> ImageFont.FreeTypeFont:
    base = Path(reportlab.__file__).resolve().parent / "fonts"
    archivo = base / ("VeraBd.ttf" if negrita else "Vera.ttf")
    return ImageFont.truetype(str(archivo), size=tamano)


def _ancho_texto(draw: ImageDraw.ImageDraw, texto: str, fuente: ImageFont.FreeTypeFont) -> float:
    caja = draw.textbbox((0, 0), texto, font=fuente)
    return float(caja[2] - caja[0])


def _dibujar_ajustado(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    texto: str,
    color: Color,
    tamano: int,
    ancho_maximo: int,
    *,
    negrita: bool = False,
    tamano_minimo: int = 9,
) -> None:
    """Dibuja el texto en una sola línea, achicando la fuente si no entra."""
    actual = tamano
    fuente = _fuente(actual, negrita)
    while actual > tamano_minimo and _ancho_texto(draw, texto, fuente) > ancho_maximo:
        actual -= 1
        fuente = _fuente(actual, negrita)
    draw.text(xy, texto, fill=color, font=fuente)


def _leyenda_pie(
    draw: ImageDraw.ImageDraw,
    ancho: int,
    alto: int,
    *,
    alto_banda: int = 38,
    tamano: int = 14,
    fondo: Color = (255, 243, 196),
    texto_color: Color = (20, 20, 20),
) -> None:
    top = alto - alto_banda
    draw.rectangle((0, top, ancho, alto), fill=fondo)
    draw.line((0, top, ancho, top), fill=(120, 100, 40), width=1)
    fuente = _fuente(tamano, True)
    ancho_texto = _ancho_texto(draw, LEYENDA, fuente)
    x = max(8, int((ancho - ancho_texto) / 2))
    y = top + max(4, int((alto_banda - tamano * 1.25) / 2))
    draw.text((x, y), LEYENDA, fill=texto_color, font=fuente)


def _foto_placeholder(draw: ImageDraw.ImageDraw, caja: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = caja
    draw.rectangle(caja, fill=(203, 213, 225), outline=(100, 116, 139), width=2)
    ancho = x1 - x0
    alto = y1 - y0
    cx = (x0 + x1) // 2
    radio = max(8, ancho // 5)
    draw.ellipse(
        (cx - radio, y0 + alto // 7, cx + radio, y0 + alto // 7 + 2 * radio),
        fill=(148, 163, 184),
    )
    draw.pieslice(
        (cx - ancho // 3, y0 + alto // 2, cx + ancho // 3, y1 + alto // 3),
        180,
        360,
        fill=(148, 163, 184),
    )


def _barcode(draw: ImageDraw.ImageDraw, x: int, y: int, ancho: int, alto: int) -> None:
    patron = (2, 1, 1, 2, 1, 3, 1, 1, 2, 2, 1, 1, 3, 1, 2, 1, 1, 2, 3, 1, 1, 2, 1, 2)
    cursor = x
    indice = 0
    color = (30, 41, 59)
    while cursor < x + ancho:
        grosor = patron[indice % len(patron)]
        if indice % 2 == 0:
            draw.rectangle((cursor, y, cursor + grosor, y + alto), fill=color)
        cursor += grosor
        indice += 1


def render_dni_frente(plantilla: int, frags: Mapping[str, str]) -> Image.Image:
    """Dibuja el frente del DNI en una de tres plantillas visuales."""
    ancho, alto = TAMANO_DNI
    if plantilla == 0:
        imagen = Image.new("RGB", (ancho, alto), (234, 242, 251))
        draw = ImageDraw.Draw(imagen)
        draw.rectangle((0, 0, ancho, 70), fill=(31, 58, 95))
        draw.text(
            (24, 23),
            "DOCUMENTO NACIONAL DE IDENTIDAD",
            fill=(255, 255, 255),
            font=_fuente(18, True),
        )
        _foto_placeholder(draw, (26, 92, 186, 330))
        etiqueta = (71, 85, 105)
        tinta = (15, 23, 42)
        x = 214
        draw.text((x, 88), "APELLIDOS", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 102), frags["apellidos"], tinta, 22, 400, negrita=True)
        draw.text((x, 148), "NOMBRES", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 162), frags["nombres"], tinta, 21, 400, negrita=True)
        if "fecha_nacimiento" in frags:
            draw.text((x, 208), "FECHA DE NACIMIENTO", fill=etiqueta, font=_fuente(11, True))
            _dibujar_ajustado(
                draw, (x, 222), frags["fecha_nacimiento"], tinta, 19, 400, negrita=False
            )
        draw.text((x, 266), "N° DE DOCUMENTO", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 280), frags["numero_dni"], tinta, 23, 260, negrita=True)
        draw.text((x, 326), "EJEMPLAR SINTÉTICO", fill=(100, 116, 139), font=_fuente(10, True))
        _leyenda_pie(draw, ancho, alto)
        return imagen

    if plantilla == 1:
        imagen = Image.new("RGB", (ancho, alto), (251, 247, 236))
        draw = ImageDraw.Draw(imagen)
        draw.rectangle((0, 0, 26, alto), fill=(47, 107, 79))
        draw.rectangle((26, 0, ancho, 11), fill=(47, 107, 79))
        draw.text(
            (54, 28),
            "DOCUMENTO NACIONAL DE IDENTIDAD",
            fill=(38, 70, 56),
            font=_fuente(18, True),
        )
        _foto_placeholder(draw, (452, 88, 606, 314))
        etiqueta = (90, 98, 85)
        tinta = (28, 37, 30)
        x = 54
        draw.text((x, 90), "APELLIDOS", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 104), frags["apellidos"], tinta, 22, 370, negrita=True)
        draw.text((x, 150), "NOMBRES", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 164), frags["nombres"], tinta, 21, 370, negrita=True)
        if "fecha_nacimiento" in frags:
            draw.text((x, 210), "FECHA DE NACIMIENTO", fill=etiqueta, font=_fuente(11, True))
            _dibujar_ajustado(
                draw, (x, 224), frags["fecha_nacimiento"], tinta, 19, 370, negrita=False
            )
        draw.text((x, 270), "N° DE DOCUMENTO", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (x, 284), frags["numero_dni"], tinta, 23, 240, negrita=True)
        draw.text((x, 326), "EJEMPLAR SINTÉTICO", fill=(120, 113, 108), font=_fuente(10, True))
        _leyenda_pie(draw, ancho, alto, fondo=(235, 245, 236), texto_color=(20, 45, 30))
        return imagen

    imagen = Image.new("RGB", (ancho, alto), (238, 240, 242))
    draw = ImageDraw.Draw(imagen)
    draw.rectangle((0, 0, ancho, 62), fill=(36, 52, 71))
    draw.text(
        (24, 19),
        "DOCUMENTO NACIONAL DE IDENTIDAD",
        fill=(248, 250, 252),
        font=_fuente(17, True),
    )
    _foto_placeholder(draw, (26, 88, 168, 312))
    etiqueta = (71, 85, 105)
    tinta = (15, 23, 42)
    draw.text((194, 86), "APELLIDOS", fill=etiqueta, font=_fuente(11, True))
    _dibujar_ajustado(draw, (194, 100), frags["apellidos"], tinta, 20, 190, negrita=True)
    draw.text((194, 152), "NOMBRES", fill=etiqueta, font=_fuente(11, True))
    _dibujar_ajustado(draw, (194, 166), frags["nombres"], tinta, 18, 190, negrita=True)
    draw.text((402, 86), "N° DE DOCUMENTO", fill=etiqueta, font=_fuente(11, True))
    _dibujar_ajustado(draw, (402, 100), frags["numero_dni"], tinta, 20, 210, negrita=True)
    if "fecha_nacimiento" in frags:
        draw.text((402, 152), "FECHA DE NACIMIENTO", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(
            draw, (402, 166), frags["fecha_nacimiento"], tinta, 15, 210, negrita=False
        )
    draw.rectangle((194, 232, 612, 234), fill=(148, 163, 184))
    draw.text(
        (194, 250),
        "EJEMPLAR SINTÉTICO — NO VÁLIDO",
        fill=(100, 116, 139),
        font=_fuente(10, True),
    )
    draw.text((194, 280), "ARGENTINA", fill=(36, 52, 71), font=_fuente(22, True))
    _leyenda_pie(draw, ancho, alto)
    return imagen


def render_dni_dorso(plantilla: int, frags: Mapping[str, str], numero_visible: str) -> Image.Image:
    """Dibuja el dorso del DNI en una de tres plantillas visuales."""
    ancho, alto = TAMANO_DNI
    if plantilla == 0:
        imagen = Image.new("RGB", (ancho, alto), (241, 241, 241))
        draw = ImageDraw.Draw(imagen)
        draw.rectangle((0, 0, ancho, 56), fill=(122, 31, 43))
        draw.text(
            (24, 17),
            "DOCUMENTO NACIONAL DE IDENTIDAD — DORSO",
            fill=(255, 255, 255),
            font=_fuente(15, True),
        )
        etiqueta = (90, 90, 90)
        tinta = (24, 24, 27)
        draw.text((44, 82), "DOMICILIO", fill=etiqueta, font=_fuente(11, True))
        if "domicilio" in frags:
            _dibujar_ajustado(draw, (44, 97), frags["domicilio"], tinta, 17, 552, negrita=False)
        draw.text((44, 160), "FECHA DE VENCIMIENTO", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (44, 175), frags["fecha_vencimiento"], tinta, 21, 400, negrita=True)
        draw.text((44, 232), f"N° {numero_visible}", fill=(70, 70, 70), font=_fuente(12, True))
        _barcode(draw, 360, 226, 220, 70)
        draw.text((44, 300), "EJEMPLAR SINTÉTICO", fill=(110, 110, 110), font=_fuente(10, True))
        _leyenda_pie(draw, ancho, alto)
        return imagen

    if plantilla == 1:
        imagen = Image.new("RGB", (ancho, alto), (255, 249, 219))
        draw = ImageDraw.Draw(imagen)
        draw.rectangle((612, 0, ancho, alto), fill=(183, 121, 31))
        draw.rectangle((0, 0, ancho, 12), fill=(183, 121, 31))
        draw.text(
            (44, 26),
            "DOCUMENTO NACIONAL DE IDENTIDAD — DORSO",
            fill=(94, 62, 16),
            font=_fuente(15, True),
        )
        etiqueta = (120, 100, 60)
        tinta = (40, 32, 18)
        draw.text((44, 92), "DOMICILIO", fill=etiqueta, font=_fuente(11, True))
        if "domicilio" in frags:
            _dibujar_ajustado(draw, (44, 107), frags["domicilio"], tinta, 17, 530, negrita=False)
        draw.text((44, 170), "FECHA DE VENCIMIENTO", fill=etiqueta, font=_fuente(11, True))
        _dibujar_ajustado(draw, (44, 185), frags["fecha_vencimiento"], tinta, 21, 400, negrita=True)
        draw.text((44, 242), f"N° {numero_visible}", fill=(100, 80, 40), font=_fuente(12, True))
        _barcode(draw, 44, 274, 240, 52)
        draw.rounded_rectangle((330, 262, 540, 326), radius=10, outline=(183, 121, 31), width=3)
        draw.text((350, 282), "EJEMPLAR SINTÉTICO", fill=(130, 90, 30), font=_fuente(13, True))
        _leyenda_pie(draw, ancho, alto, fondo=(250, 236, 190), texto_color=(60, 42, 10))
        return imagen

    imagen = Image.new("RGB", (ancho, alto), (230, 246, 248))
    draw = ImageDraw.Draw(imagen)
    draw.rectangle((0, 0, ancho, 56), fill=(29, 106, 122))
    draw.text(
        (24, 17),
        "DOCUMENTO NACIONAL DE IDENTIDAD — DORSO",
        fill=(255, 255, 255),
        font=_fuente(15, True),
    )
    etiqueta = (60, 100, 108)
    tinta = (12, 40, 46)
    x = 54
    draw.text((x, 86), "DOMICILIO", fill=etiqueta, font=_fuente(11, True))
    if "domicilio" in frags:
        _dibujar_ajustado(draw, (x, 101), frags["domicilio"], tinta, 17, 540, negrita=False)
    draw.text((x, 166), "FECHA DE VENCIMIENTO", fill=etiqueta, font=_fuente(11, True))
    _dibujar_ajustado(draw, (x, 181), frags["fecha_vencimiento"], tinta, 21, 380, negrita=True)
    draw.text((x, 238), f"N° {numero_visible}", fill=(40, 90, 100), font=_fuente(12, True))
    draw.rectangle((x, 282, 600, 284), fill=(120, 170, 178))
    draw.text(
        (x, 298),
        "EJEMPLAR SINTÉTICO — NO VÁLIDO",
        fill=(70, 110, 118),
        font=_fuente(10, True),
    )
    _barcode(draw, 430, 274, 150, 38)
    _leyenda_pie(draw, ancho, alto, fondo=(214, 240, 243), texto_color=(10, 45, 52))
    return imagen


def render_comprobante(lineas: Sequence[str]) -> Image.Image:
    """Dibuja un comprobante sintético (documento extra ``otro``) en imagen."""
    ancho, alto = TAMANO_COMPROBANTE
    imagen = Image.new("RGB", (ancho, alto), (246, 246, 244))
    draw = ImageDraw.Draw(imagen)
    draw.rectangle((0, 0, ancho, 64), fill=(15, 118, 110))
    draw.text((24, 19), "COMPROBANTE DE SERVICIO", fill=(255, 255, 255), font=_fuente(20, True))
    draw.text(
        (24, 82),
        "DOCUMENTO EXTRA — FUERA DEL PAQUETE",
        fill=(100, 116, 139),
        font=_fuente(11, True),
    )
    y = 118
    for linea in lineas[:4]:
        _dibujar_ajustado(draw, (24, y), linea, (24, 32, 42), 17, ancho - 48, negrita=False)
        y += 40
    draw.rounded_rectangle(
        (448, 286, 600, 336),
        radius=10,
        fill=(220, 252, 231),
        outline=(21, 128, 61),
        width=2,
    )
    draw.text((482, 300), "PAGADO", fill=(21, 128, 61), font=_fuente(18, True))
    _leyenda_pie(draw, ancho, alto)
    return imagen


def render_pagina_escaneada(
    plantilla: int,
    titulo: str,
    campos: Sequence[tuple[str, str]],
    pie: str,
) -> Image.Image:
    """Dibuja una página A4 escaneada (sin capa de texto) para un PDF escaneado."""
    ancho, alto = TAMANO_ESCANEO
    colores: tuple[Color, ...] = ((31, 58, 95), (47, 107, 79), (36, 52, 71))
    color = colores[plantilla % len(colores)]
    imagen = Image.new("RGB", (ancho, alto), (253, 252, 248))
    draw = ImageDraw.Draw(imagen)
    draw.rectangle((0, 0, ancho, 104), fill=color)
    draw.text((44, 34), titulo, fill=(255, 255, 255), font=_fuente(28, True))
    draw.text((ancho - 254, 46), "COPIA ESCANEADA", fill=(226, 232, 240), font=_fuente(14, True))
    y = 146
    paso = min(96, 800 // max(1, len(campos)))
    etiqueta = (90, 100, 110)
    tinta = (18, 24, 33)
    for nombre, valor in campos:
        draw.text((44, y), nombre, fill=etiqueta, font=_fuente(14, True))
        _dibujar_ajustado(draw, (44, y + 22), valor, tinta, 23, ancho - 88, negrita=False)
        y += paso
    _dibujar_ajustado(draw, (44, alto - 150), pie, (90, 100, 110), 15, ancho - 88, negrita=False)
    _leyenda_pie(draw, ancho, alto, alto_banda=64, tamano=19)
    return imagen


def aplicar_calidad(imagen: Image.Image, calidad: Calidad) -> Image.Image:
    """Aplica una transformación real de calidad: rotación, blur o baja resolución."""
    if calidad == "legible":
        return imagen
    if calidad == "rotado":
        return imagen.transpose(Image.Transpose.ROTATE_90)
    if calidad == "borroso":
        return imagen.filter(ImageFilter.GaussianBlur(radius=2.4))
    ancho, alto = imagen.size
    pequena = imagen.resize((max(1, ancho // 8), max(1, alto // 8)), Image.Resampling.BILINEAR)
    return pequena.resize((ancho, alto), Image.Resampling.BILINEAR).filter(
        ImageFilter.GaussianBlur(radius=2.0)
    )


def codificar_imagen(imagen: Image.Image, formato: str) -> bytes:
    """Codifica PNG/JPG con la leyenda en metadata, de forma determinista."""
    buffer = io.BytesIO()
    if formato == "png":
        info = PngImagePlugin.PngInfo()
        info.add_itxt("Title", "Documento sintético DocAgent")
        info.add_itxt("Description", LEYENDA)
        info.add_itxt("Software", "docagent dataset sintetico-v1")
        imagen.save(buffer, format="PNG", pnginfo=info, optimize=True)
    elif formato == "jpg":
        imagen.save(
            buffer,
            format="JPEG",
            quality=72,
            optimize=True,
            progressive=False,
            comment=LEYENDA.encode("utf-8"),
        )
    else:
        raise ValueError(f"Formato de imagen no soportado: {formato!r}")
    return buffer.getvalue()


def codificar_jpeg_escaneo(imagen: Image.Image) -> bytes:
    """Codifica la imagen de una página escaneada como JPEG liviano."""
    buffer = io.BytesIO()
    imagen.save(
        buffer,
        format="JPEG",
        quality=58,
        optimize=True,
        progressive=False,
        comment=LEYENDA.encode("utf-8"),
    )
    return buffer.getvalue()
