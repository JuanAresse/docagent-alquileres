"""Integración real: Tesseract dentro de la imagen Docker sobre documentos sintéticos.

Requiere Docker y la imagen construida (``docker build -t docagent:local .``).
El test ejecuta ``TesseractOcr`` y los parsers OCR dentro del contenedor sobre
documentos versionados del dataset (sin red):

    docker build -t docagent:local .
    .venv\\Scripts\\python -m pytest -m integracion tests/test_ocr_tesseract_integracion.py

Si Docker no está disponible o la imagen no existe, el test se saltea para que
el camino por defecto (`pytest`) siga siendo determinista y sin servicios.

También se puede correr dentro de la propia imagen Docker (Tesseract real, sin
docker-in-docker): montar `tests/` y `data/` y definir
``DOCAGENT_EJECUCION_EN_CONTENEDOR=1``; en ese caso el test ejecuta el mismo
script con el Python del contenedor. Ejemplo:

    docker compose run --rm \
      -e DOCAGENT_EJECUCION_EN_CONTENEDOR=1 \
      -v "${PWD}/tests:/app/tests:ro" -v "${PWD}/data:/data:ro" \
      --entrypoint python app -m pytest -m integracion \
      tests/test_ocr_tesseract_integracion.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import RAIZ_REPO

DATOS = RAIZ_REPO / "data"

_SCRIPT_CONTENEDOR = r"""
import hashlib, json, pathlib
from docagent.dominio import TipoDocumento
from docagent.extraccion.campos import CAMPOS_TEXTO
from docagent.extraccion.cruce import normalizar_para_cote
from docagent.extraccion.parsers_ocr import parsear_ocr
from docagent.ocr import TesseractOcr
from docagent.proveedores import DocumentoEntrada

motor = TesseractOcr()
base = pathlib.Path('/data/sintetico/v1/dev')
casos = [
    ('dev-001', 'dni_frente.png'),
    ('dev-001', 'dni_dorso.jpg'),
    ('dev-002', 'contrato_alquiler.pdf'),
]
for legajo, archivo in casos:
    ruta = base / legajo / archivo
    gt = json.loads((base / legajo / 'ground_truth.json').read_text(encoding='utf-8'))
    doc = next(d for d in gt['documentos'] if d['archivo'] == archivo)
    datos = ruta.read_bytes()
    tipo_archivo = (
        'pdf' if archivo.endswith('.pdf') else ('png' if archivo.endswith('.png') else 'jpg')
    )
    entrada = DocumentoEntrada(
        id=1,
        sha256=hashlib.sha256(datos).hexdigest(),
        tipo_archivo=tipo_archivo,
        paginas=doc['paginas'],
        contenido=datos,
    )
    texto = motor.ocr(entrada)
    parseados = parsear_ocr(TipoDocumento(doc['tipo']), texto)
    esperados = gt['campos'][doc['doc_id']]
    correctos = 0
    fallas = []
    for campo, esperado in esperados.items():
        if campo not in parseados:
            fallas.append(campo)
            continue
        obtenido = parseados[campo].valor_normalizado
        if campo in CAMPOS_TEXTO:
            ok = normalizar_para_cote(obtenido) == normalizar_para_cote(esperado)
        else:
            ok = obtenido == esperado
        if ok:
            correctos += 1
        else:
            fallas.append(campo)
    pagina = texto.paginas[0] if texto.paginas else None
    print(json.dumps({
        'caso': legajo + '/' + archivo,
        'paginas': len(texto.paginas),
        'ancho': pagina.ancho if pagina is not None else None,
        'alto': pagina.alto if pagina is not None else None,
        'texto_len': len(pagina.texto) if pagina is not None else 0,
        'esperados': len(esperados),
        'correctos': correctos,
        'fallas': fallas,
    }, ensure_ascii=True))
"""


@pytest.mark.integracion
def test_tesseract_real_dentro_de_la_imagen_docker_sobre_el_dataset() -> None:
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
            f"{DATOS.as_posix()}:/data:ro",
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
        timeout=240,
    )
    assert completado.returncode == 0, completado.stderr[-2000:]
    casos = [
        json.loads(linea)
        for linea in completado.stdout.splitlines()
        if linea.strip().startswith("{")
    ]
    assert [caso["caso"] for caso in casos] == [
        "dev-001/dni_frente.png",
        "dev-001/dni_dorso.jpg",
        "dev-002/contrato_alquiler.pdf",
    ]
    for caso in casos:
        assert caso["paginas"] == 1
        assert caso["ancho"] and caso["ancho"] > 0
        assert caso["alto"] and caso["alto"] > 0
        assert caso["texto_len"] > 0
        assert caso["fallas"] == []
        assert caso["correctos"] == caso["esperados"]
    assert sum(caso["esperados"] for caso in casos) == 15  # 4 + 2 DNI + 9 contrato
