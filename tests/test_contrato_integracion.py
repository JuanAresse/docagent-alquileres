"""Integración real: LibreOffice headless dentro de la imagen Docker convierte el contrato.

Requiere Docker y la imagen construida (``docker build -t docagent:local .``).
El test ejecuta ``renderizar_docx`` + ``LibreOfficeConvertidor`` dentro del
contenedor sobre el Snapshot sintético fijo de dev-001 con reloj congelado
(2026-03-10) y compara el texto normalizado del DOCX y del PDF contra el golden
versionado del repo:

    docker build -t docagent:local .
    .venv\\Scripts\\python -m pytest -m integracion tests/test_contrato_integracion.py

Si Docker no está disponible o la imagen no existe, el test se saltea para que
el camino por defecto (`pytest`) siga siendo determinista y sin servicios.

También se puede correr dentro de la propia imagen Docker (LibreOffice real, sin
docker-in-docker): montar `tests/` y `tests/golden` en `/golden` y definir
``DOCAGENT_EJECUCION_EN_CONTENEDOR=1``; el test ejecuta el mismo script con el
Python del contenedor. Ejemplo:

    docker compose run --rm \
      -e DOCAGENT_EJECUCION_EN_CONTENEDOR=1 \
      -v "${PWD}/tests:/app/tests:ro" -v "${PWD}/tests/golden:/golden:ro" \
      --entrypoint python app -m pytest -m integracion \
      tests/test_contrato_integracion.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import RAIZ_REPO

GOLDEN = RAIZ_REPO / "tests" / "golden"

_SCRIPT_CONTENEDOR = r"""
import hashlib, json, pathlib
from datetime import date
from docagent.contrato import (
    LibreOfficeConvertidor,
    VERSION_PLANTILLA,
    construir_contexto,
    extraer_texto_docx,
    extraer_texto_pdf,
    normalizar_texto,
    renderizar_docx,
)
from docagent.revision import ContenidoSnapshot

contenido = ContenidoSnapshot.model_validate({
    "version": 1,
    "fecha_referencia": "2026-07-18",
    "documentos": [
        {
            "documento_id": 1,
            "tipo": "contrato_alquiler",
            "campos": {
                "fecha_fin": "2028-08-20",
                "fecha_firma": "2026-07-04",
                "fecha_inicio": "2026-07-22",
                "ingreso_declarado": "2476800.00",
                "inmueble_domicilio": (
                    "Av. Libertador Gral. San Martín 2450, Piso 4 B, "
                    "Ciudad de Buenos Aires"
                ),
                "locador_nombre": "Benítez Nicolás",
                "locatario_nombre": "Zamora Esteban",
                "moneda": "ARS",
                "monto_alquiler": "640000.00",
            },
        },
        {
            "documento_id": 2,
            "tipo": "dni",
            "campos": {
                "domicilio": "Calle 50 725, La Plata, Buenos Aires",
                "fecha_vencimiento": "2030-10-25",
            },
        },
        {
            "documento_id": 3,
            "tipo": "dni",
            "campos": {
                "apellidos": "Zamora",
                "fecha_nacimiento": "1976-10-19",
                "nombres": "Esteban",
                "numero_dni": "34508525",
            },
        },
        {
            "documento_id": 4,
            "tipo": "recibo_sueldo",
            "campos": {
                "empleador": "Constructora Horizonte Andino S.A.",
                "fecha_emision": "2026-07-10",
                "fecha_ingreso": "2024-08-16",
                "ingreso_neto": "2476800.00",
                "trabajador_cuil": "20345085255",
                "trabajador_nombre": "Zamora Esteban",
            },
        },
    ],
    "campos_corregidos": [],
})
contexto = construir_contexto(contenido, date(2026, 3, 10))
docx = renderizar_docx(contexto)
convertidor = LibreOfficeConvertidor(timeout_segundos=180)
pdf = convertidor.convertir(docx)
golden = normalizar_texto(
    pathlib.Path("/golden/contrato_locacion_v1.txt").read_text(encoding="utf-8")
)
texto_docx = normalizar_texto(extraer_texto_docx(docx))
texto_pdf = normalizar_texto(extraer_texto_pdf(pdf))
print(json.dumps({
    "plantilla": VERSION_PLANTILLA,
    "docx_sha256": hashlib.sha256(docx).hexdigest(),
    "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
    "docx_igual_golden": texto_docx == golden,
    "pdf_igual_golden": texto_pdf == golden,
    "pdf_magico": pdf.startswith(b"%PDF-"),
    "pdf_bytes": len(pdf),
    "llamadas": convertidor.total_llamadas,
    "texto_pdf_len": len(texto_pdf),
}, ensure_ascii=True))
"""


@pytest.mark.integracion
def test_libreoffice_real_convierte_el_contrato_a_pdf_en_la_imagen_docker() -> None:
    if os.environ.get("DOCAGENT_EJECUCION_EN_CONTENEDOR") == "1":
        comando = [sys.executable, "-c", _SCRIPT_CONTENEDOR]
    else:
        imagen = os.environ.get("DOCAGENT_IMAGEN_DOCKER", "docagent:local")
        docker = shutil.which("docker")
        if docker is None:
            pytest.skip("Docker no está disponible en el host.")
        inspeccion = subprocess.run(
            [docker, "image", "inspect", imagen],
            capture_output=True,
            check=False,
            timeout=60,
        )
        if inspeccion.returncode != 0:
            pytest.skip(
                f"La imagen {imagen!r} no está construida; ejecute docker build -t {imagen} ."
            )
        comando = [
            docker,
            "run",
            "--rm",
            "-v",
            f"{GOLDEN.as_posix()}:/golden:ro",
            "--entrypoint",
            "python",
            imagen,
            "-c",
            _SCRIPT_CONTENEDOR,
        ]

    completado = subprocess.run(
        comando,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )
    assert completado.returncode == 0, completado.stderr[-2000:]
    lineas = [
        linea for linea in completado.stdout.splitlines() if linea.strip().startswith("{")
    ]
    assert len(lineas) == 1, completado.stdout[-2000:]
    resultado = json.loads(lineas[0])
    assert resultado["plantilla"] == "contrato_locacion@1"
    assert resultado["pdf_magico"] is True
    assert resultado["llamadas"] == 1
    assert resultado["pdf_bytes"] > 1000
    assert len(resultado["docx_sha256"]) == 64
    assert len(resultado["pdf_sha256"]) == 64
    assert resultado["docx_igual_golden"] is True, resultado
    assert resultado["pdf_igual_golden"] is True, resultado
    assert resultado["texto_pdf_len"] > 500


_SCRIPT_PDF_REPRODUCIBLE = r"""
import hashlib, io, json, time
from docx import Document
from pypdf import PdfReader
from docagent.contrato.documentos import LibreOfficeConvertidor, extraer_texto_pdf
from docagent.contrato.generador import _normalizar_pdf

documento = Document()
documento.add_paragraph("Contrato sintético de prueba reproducible")
buffer = io.BytesIO()
documento.save(buffer)
docx = buffer.getvalue()
convertidor = LibreOfficeConvertidor(timeout_segundos=180)
pdf_uno = convertidor.convertir(docx)
time.sleep(1.5)
pdf_dos = convertidor.convertir(docx)
norm_uno = _normalizar_pdf(pdf_uno)
norm_dos = _normalizar_pdf(pdf_dos)
lector = PdfReader(io.BytesIO(norm_uno))
texto = extraer_texto_pdf(norm_uno)
print(json.dumps({
    "crudos_distintos": pdf_uno != pdf_dos,
    "normalizados_iguales": norm_uno == norm_dos,
    "hash_igual": hashlib.sha256(norm_uno).hexdigest()
    == hashlib.sha256(norm_dos).hexdigest(),
    "paginas": len(lector.pages),
    "texto_ok": "Contrato sintético de prueba reproducible" in " ".join(texto.split()),
    "llamadas": convertidor.total_llamadas,
}, ensure_ascii=True))
"""


@pytest.mark.integracion
def test_libreoffice_real_pdf_normalizado_es_reproducible_entre_conversiones() -> None:
    if os.environ.get("DOCAGENT_EJECUCION_EN_CONTENEDOR") == "1":
        comando = [sys.executable, "-c", _SCRIPT_PDF_REPRODUCIBLE]
    else:
        imagen = os.environ.get("DOCAGENT_IMAGEN_DOCKER", "docagent:local")
        docker = shutil.which("docker")
        if docker is None:
            pytest.skip("Docker no está disponible en el host.")
        inspeccion = subprocess.run(
            [docker, "image", "inspect", imagen],
            capture_output=True,
            check=False,
            timeout=60,
        )
        if inspeccion.returncode != 0:
            pytest.skip(
                f"La imagen {imagen!r} no está construida; ejecute docker build -t {imagen} ."
            )
        src_dir = RAIZ_REPO / "src"
        comando = [
            docker,
            "run",
            "--rm",
            "-v",
            f"{src_dir.as_posix()}:/src:ro",
            "-e",
            "PYTHONPATH=/src",
            "--entrypoint",
            "python",
            imagen,
            "-c",
            _SCRIPT_PDF_REPRODUCIBLE,
        ]
    completado = subprocess.run(
        comando,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )
    assert completado.returncode == 0, completado.stderr[-2000:]
    lineas = [
        linea for linea in completado.stdout.splitlines() if linea.strip().startswith("{")
    ]
    assert len(lineas) == 1, completado.stdout[-2000:]
    resultado = json.loads(lineas[0])
    assert resultado["crudos_distintos"] is True, resultado
    assert resultado["normalizados_iguales"] is True, resultado
    assert resultado["hash_igual"] is True, resultado
    assert resultado["paginas"] >= 1, resultado
    assert resultado["texto_ok"] is True, resultado
    assert resultado["llamadas"] == 2, resultado
