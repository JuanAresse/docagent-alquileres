"""Reproducibilidad del PDF del Contrato ante metadatos variables del conversor."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pypdf import PdfReader

from ayudas_contrato import (
    contexto_dev001,
    preparar_aprobado,
    rutas_contrato,
    texto_golden,
)
from docagent.contrato import (
    ConvertidorPdfFalso,
    extraer_texto_pdf,
    normalizar_texto,
    renderizar_docx,
)
from docagent.contrato.generador import _normalizar_pdf

_ID_RE = re.compile(rb"(/ID\s*\[\s*<)([0-9A-Fa-f]+)(>\s*<)([0-9A-Fa-f]+)(>\s*\])")


def _pdf_falso() -> bytes:
    return ConvertidorPdfFalso().convertir(renderizar_docx(contexto_dev001()))


def _variar_pdf(pdf: bytes, *, marca: str, hex_id: bytes) -> bytes:
    variado = re.sub(rb"D:\d{14}", f"D:{marca}".encode("ascii"), pdf)
    return _ID_RE.sub(
        lambda m: m.group(1)
        + hex_id
        + m.group(3)
        + hex_id
        + m.group(5),
        variado,
    )


class ConvertidorPdfVariable(ConvertidorPdfFalso):
    """Simula dos conversiones reales del mismo DOCX en momentos distintos."""

    def __init__(self) -> None:
        super().__init__()
        self._conversion = 0

    def convertir(self, docx: bytes) -> bytes:
        pdf = super().convertir(docx)
        self._conversion += 1
        if self._conversion % 2 == 1:
            return _variar_pdf(pdf, marca="20261222091741", hex_id=b"A" * 32)
        return _variar_pdf(pdf, marca="20261222091744", hex_id=b"B" * 32)


def test_normalizar_pdf_iguala_variantes_de_id_y_fechas_y_sigue_valido() -> None:
    pdf = _pdf_falso()
    variante_a = _variar_pdf(pdf, marca="20261222091741", hex_id=b"A" * 32)
    variante_b = _variar_pdf(pdf, marca="20261222091744", hex_id=b"B" * 32)
    assert variante_a != variante_b
    assert len(variante_a) == len(variante_b) == len(pdf)

    normal_a = _normalizar_pdf(variante_a)
    normal_b = _normalizar_pdf(variante_b)
    assert normal_a == normal_b
    assert _normalizar_pdf(normal_a) == normal_a
    assert len(normal_a) == len(variante_a)
    assert b"20261222091741" not in normal_a
    assert b"20261222091744" not in normal_b
    assert b"A" * 32 not in normal_a
    assert b"B" * 32 not in normal_b

    lector = PdfReader(io.BytesIO(normal_a))
    assert len(lector.pages) >= 1
    texto = normalizar_texto(extraer_texto_pdf(normal_a))
    assert texto == texto_golden()


def test_normalizar_pdf_normaliza_xmp_pdf_dates_id_y_docchecksum_misma_longitud() -> None:
    def documento(
        fecha_iso: bytes, fecha_pdf: bytes, hex_id: bytes, checksum: bytes
    ) -> bytes:
        return (
            b"%PDF-1.4\n"
            b"<x:xmpmeta><xmp:CreateDate>" + fecha_iso + b"</xmp:CreateDate>"
            b"<xmp:ModifyDate>" + fecha_iso + b"</xmp:ModifyDate></x:xmpmeta>\n"
            b"<</CreationDate(D:" + fecha_pdf + b"Z')/ModDate(D:" + fecha_pdf
            + b"Z')>>\n"
            b"trailer\n<</Size 1/ID [ <" + hex_id * 2 + b">\n<" + hex_id * 2 + b"> ]"
            b"/DocChecksum /" + checksum * 2 + b">>\n%%EOF\n"
        )

    primero = documento(
        b"2026-12-22T09:17:41Z",
        b"20261222091741",
        b"0123456789ABCDEF",
        b"0123456789ABCDEF",
    )
    segundo = documento(
        b"2026-12-22T09:17:44Z",
        b"20261222091744",
        b"FEDCBA9876543210",
        b"FEDCBA9876543210",
    )
    normal_primero = _normalizar_pdf(primero)
    normal_segundo = _normalizar_pdf(segundo)
    assert normal_primero == normal_segundo
    assert len(normal_primero) == len(primero) == len(segundo)
    assert b"2026-12-22T09:17:41Z" not in normal_primero
    assert b"20261222091741" not in normal_primero
    assert b"0123456789ABCDEF" * 2 not in normal_primero
    assert b"2000-01-01T00:00:00Z" in normal_primero
    assert b"D:20000101000000Z'" in normal_primero


def test_generar_contrato_con_pdfs_variables_produce_mismos_hashes(tmp_path: Path) -> None:
    convertidor = ConvertidorPdfVariable()
    caso_uno = preparar_aprobado(tmp_path / "uno", convertidor=convertidor)
    caso_dos = preparar_aprobado(tmp_path / "dos", convertidor=convertidor)
    with TestClient(caso_uno.app) as client_uno:
        generado_uno = client_uno.post(f"/api/legajos/{caso_uno.legajo_id}/contrato")
    with TestClient(caso_dos.app) as client_dos:
        generado_dos = client_dos.post(f"/api/legajos/{caso_dos.legajo_id}/contrato")
    assert generado_uno.status_code == 201, generado_uno.text
    assert generado_dos.status_code == 201, generado_dos.text
    contrato_uno: dict[str, Any] = generado_uno.json()
    contrato_dos: dict[str, Any] = generado_dos.json()
    assert convertidor.total_llamadas == 2
    assert contrato_uno["docx_sha256"] == contrato_dos["docx_sha256"]
    assert contrato_uno["pdf_sha256"] == contrato_dos["pdf_sha256"]

    ruta_docx_uno, ruta_pdf_uno = rutas_contrato(caso_uno.data_dir, caso_uno.legajo_id)
    ruta_docx_dos, ruta_pdf_dos = rutas_contrato(caso_dos.data_dir, caso_dos.legajo_id)
    assert ruta_docx_uno.read_bytes() == ruta_docx_dos.read_bytes()
    pdf_uno = ruta_pdf_uno.read_bytes()
    pdf_dos = ruta_pdf_dos.read_bytes()
    assert pdf_uno == pdf_dos
    lector = PdfReader(io.BytesIO(pdf_uno))
    assert len(lector.pages) >= 1
    texto_pdf = normalizar_texto(extraer_texto_pdf(pdf_uno))
    assert texto_pdf == texto_golden()
    assert "10/03/2026" in texto_pdf
