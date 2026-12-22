"""Integración real dentro de la imagen Docker: pipeline con ProveedorFalso + Tesseract.

Requiere ``tesseract``, ``pdftoppm`` (poppler) y el dataset versionado; corre
dentro de la imagen ``docagent:local``. En el host sin Tesseract el test se
saltea si no hay Docker ni la imagen construida; con la imagen construida,
delega la ejecución en un contenedor (igual que los otros tests de integración).
Dentro del contenedor de la app se corre con el resto:

    docker compose run --rm \
      -e DOCAGENT_EJECUCION_EN_CONTENEDOR=1 \
      -v "${PWD}/tests:/app/tests:ro" \
      --entrypoint python app -m pytest -m integracion \
      tests/test_pipeline_ocr_real_integracion.py

ProveedorFalso responde con los fixtures derivados del Ground truth (vía
``construir_fixtures`` del seed) y OcrFalso se reemplaza por ``TesseractOcr``
real (``DOCAGENT_OCR=tesseract``) sobre ``dev-004`` (legajo limpio): el pipeline
completo (Clasificación → Extracción → Verificación) termina
``listo_para_aprobacion`` con todos los campos en Confianza alta y auditables.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_recepcion import reloj_fijo, url_sqlite
from conftest import RAIZ_REPO
from docagent.api import create_app
from docagent.config import Settings
from docagent.ocr import TesseractOcr
from docagent.proveedores import ProveedorFalso
from docagent.seed import construir_fixtures

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"
ORIGEN = "dev-004"


def _tipo_contenido(archivo: str) -> str:
    if archivo.endswith(".pdf"):
        return "application/pdf"
    if archivo.endswith(".png"):
        return "image/png"
    return "image/jpeg"


def _ejecutar_en_docker() -> None:
    imagen = os.environ.get("DOCAGENT_IMAGEN_DOCKER", "docagent:local")
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("Requiere Tesseract/poppler (imagen Docker); Docker no está en el host.")
    inspeccion = subprocess.run(
        [docker, "image", "inspect", imagen],
        capture_output=True,
        check=False,
        timeout=60,
    )
    if inspeccion.returncode != 0:
        pytest.skip(
            f"Requiere Tesseract/poppler dentro de la imagen {imagen!r} "
            f"(construir con docker build -t {imagen} .)."
        )
    completado = subprocess.run(
        [
            docker,
            "run",
            "--rm",
            "-e",
            "DOCAGENT_EJECUCION_EN_CONTENEDOR=1",
            "-v",
            f"{(RAIZ_REPO / 'tests').as_posix()}:/app/tests:ro",
            "--entrypoint",
            "python",
            imagen,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-m",
            "integracion",
            "tests/test_pipeline_ocr_real_integracion.py",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=300,
    )
    assert completado.returncode == 0, (
        f"Docker run falló:\n{completado.stdout[-2000:]}\n{completado.stderr[-2000:]}"
    )


@pytest.mark.integracion
def test_pipeline_con_proveedor_falso_y_tesseract_real_termina_listo_para_aprobar(
    tmp_path: Path,
) -> None:
    if os.environ.get("DOCAGENT_EJECUCION_EN_CONTENEDOR") != "1":
        _ejecutar_en_docker()
        return
    if shutil.which("tesseract") is None or shutil.which("pdftoppm") is None:
        pytest.skip("Requiere Tesseract y poppler (imagen Docker); no está en el host.")

    gt: dict[str, Any] = json.loads(
        (RAIZ_DATASET / "dev" / ORIGEN / "ground_truth.json").read_text(encoding="utf-8")
    )
    fixtures = construir_fixtures(RAIZ_DATASET)
    settings = Settings(
        _env_file=None,
        db_url=url_sqlite(tmp_path / "var" / "docagent.db"),
        data_dir=tmp_path / "var" / "datos",
        proveedor="falso",
        ocr="tesseract",
        ocr_idioma="spa",
        operador="operador-demo",
    )
    app = create_app(
        settings,
        reloj=reloj_fijo(),
        proveedor=ProveedorFalso(fixtures=fixtures.proveedor),
        ocr=TesseractOcr(idioma="spa"),
    )
    base = RAIZ_DATASET / "dev" / ORIGEN
    archivos = [
        (
            "archivos",
            (
                doc["archivo"],
                (base / doc["archivo"]).read_bytes(),
                _tipo_contenido(doc["archivo"]),
            ),
        )
        for doc in gt["documentos"]
    ]
    with TestClient(app) as client:
        subida = client.post(
            "/api/legajos",
            files=archivos,
            data={"fecha_referencia": gt["fecha_referencia"]},
        )
        assert subida.status_code == 201, subida.text
        legajo_id = subida.json()["id"]
        procesado = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert procesado.status_code == 200, procesado.text
        detalle: dict[str, Any] = procesado.json()
        integridad = client.get(f"/api/legajos/{legajo_id}/auditoria/integridad")
        assert integridad.status_code == 200, integridad.text
        assert integridad.json()["valido"] is True

    assert detalle["estado"] == "listo_para_aprobacion"
    assert [p["estado"] for p in detalle["pasos"]] == ["completado"] * 4
    assert [p["paso"] for p in detalle["pasos"]] == [
        "recepcion",
        "clasificacion",
        "extraccion",
        "verificacion",
    ]
    abiertas = [e for e in detalle["excepciones"] if e["estado"] == "abierta"]
    assert abiertas == []
    assert {h["resultado"] for h in detalle["hallazgos"]} == {"conforme"}

    documento_a_gt = {d["archivo"]: d for d in gt["documentos"]}
    por_id = {d["id"]: d for d in detalle["documentos"]}
    assert len(por_id) == len(gt["documentos"])
    for doc in detalle["documentos"]:
        gt_doc = documento_a_gt[doc["nombre_original"]]
        assert doc["clasificacion"]["tipo"] == gt_doc["tipo"]
        assert doc["clasificacion"]["calidad"] == gt_doc["calidad"]
        assert doc["clasificacion"]["confianza"] == "alta"

    campos_con_valor = [c for c in detalle["campos"] if c["valor"] is not None]
    assert len(campos_con_valor) == sum(len(v) for v in gt["campos"].values()) == 21
    for campo in campos_con_valor:
        doc = por_id[campo["documento_id"]]
        gt_doc_id = documento_a_gt[doc["nombre_original"]]["doc_id"]
        esperado = gt["campos"][gt_doc_id][campo["campo"]]
        assert campo["valor"] == esperado, (gt_doc_id, campo["campo"])
        assert campo["confianza"] == "alta", (gt_doc_id, campo["campo"])
        assert campo["evidencia"] is not None, (gt_doc_id, campo["campo"])
        assert campo["evidencia"]["pagina"] == 1
        assert campo["evidencia"]["fragmento"]
