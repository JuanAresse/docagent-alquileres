"""Utilidades de tests de la corrida real: guiones de servidor HTTP falso desde el GT."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from docagent.dataset import GroundTruth
from servidor_http_falso import ServidorFalso

_SCRIPT_PDFTOPPM = """\
import sys
from pathlib import Path

args = sys.argv[1:]
paginas = 1
prefijo = args[-1] if args else None
i = 0
while i < len(args):
    if args[i] == "-l" and i + 1 < len(args):
        paginas = int(args[i + 1])
        i += 2
        continue
    i += 1
if prefijo is None:
    sys.exit(2)
png = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02000000"
    "0b4944415478da6364600000000600023081d02f0000000049454e44ae426082"
)
for pagina in range(1, max(1, paginas) + 1):
    Path(f"{prefijo}-{pagina}.png").write_bytes(png)
"""


def crear_pdftoppm_falso(directorio: Path) -> Path:
    """Crea un ejecutable ``pdftoppm`` falso cross-platform que escribe PNG 1x1."""
    directorio.mkdir(parents=True, exist_ok=True)
    script = directorio / "pdftoppm_falso.py"
    script.write_text(_SCRIPT_PDFTOPPM, encoding="utf-8")
    if os.name == "nt":
        wrapper = directorio / "pdftoppm.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="ascii"
        )
    else:
        wrapper = directorio / "pdftoppm"
        wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="ascii"
        )
        wrapper.chmod(0o755)
    return wrapper


def respuesta_clasificacion(gt: GroundTruth, doc_id: str) -> str:
    documento = next(doc for doc in gt.documentos if doc.doc_id == doc_id)
    return json.dumps(
        {"tipo": documento.tipo, "calidad": documento.calidad, "confianza": "alta"},
        ensure_ascii=False,
    )


def respuesta_extraccion(gt: GroundTruth, doc_id: str) -> str:
    campos: dict[str, Any] = {}
    for campo, valor in gt.campos.get(doc_id, {}).items():
        evidencia = gt.evidencias.get(doc_id, {}).get(campo)
        if evidencia is not None:
            fragmento = evidencia.fragmento
            pagina = evidencia.pagina
        else:
            fragmento = valor
            pagina = 1
        campos[campo] = {
            "valor": fragmento,
            "evidencia": {"pagina": pagina, "fragmento": fragmento, "bbox": None},
        }
    return json.dumps({"campos": campos}, ensure_ascii=False)


def guion_legajo(gt: GroundTruth) -> list[str]:
    """Respuestas chat-completions en el orden en que las pide el pipeline."""
    contenidos: list[str] = []
    for documento in gt.documentos:
        contenidos.append(respuesta_clasificacion(gt, documento.doc_id))
    for documento in gt.documentos:
        if documento.tipo == "otro":
            continue
        contenidos.append(respuesta_extraccion(gt, documento.doc_id))
    return contenidos


def encolar_legajo(
    servidor: ServidorFalso,
    gt: GroundTruth,
    *,
    prompt_tokens: int = 100,
    completion_tokens: int = 20,
    list_cost: float = 0.0005,
    allowance: float = 0.0006,
    modelo: str = "deepseek-v4.1-flash",
) -> None:
    for contenido in guion_legajo(gt):
        servidor.encolar_chat(
            contenido,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            opencode={
                "billing_source": "go-plus",
                "list_cost": list_cost,
                "allowance": allowance,
                "tokens": {
                    "input": prompt_tokens,
                    "output": completion_tokens,
                    "reasoning": 5,
                    "cache_read": 0,
                    "cache_write_5m": 0,
                    "cache_write_1h": 0,
                },
            },
            modelo=modelo,
        )


def ejecutar_real_subconjunto(
    dataset: Path,
    tmp_path: Path,
    *,
    commit: str = "commit-real-prueba",
    sesion: str = "eval-real-prueba",
) -> dict[str, Any]:
    """Corre el arnés real sobre el subconjunto estándar con servidor y poppler falsos."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from ayudas_evals import LEGAJOS_SUBCONJUNTO
    from docagent.dataset import cargar_ground_truth
    from docagent.evals.arnes import ejecutar_evaluacion, serializar_json
    from docagent.proveedores import ProveedorOpenCodeGo

    legajos = {
        legajo_id: cargar_ground_truth(dataset / "eval" / legajo_id)
        for legajo_id in LEGAJOS_SUBCONJUNTO
    }
    pdftoppm = crear_pdftoppm_falso(tmp_path / "bin_real")
    with ServidorFalso() as servidor:
        for legajo_id in LEGAJOS_SUBCONJUNTO:
            encolar_legajo(servidor, legajos[legajo_id])
        proveedor = ProveedorOpenCodeGo(
            api_key="clave-sintetica-ayuda-real",
            base_url=servidor.base_url,
            sesion_id=sesion,
            modelo_clasificacion="deepseek-v4.1-flash",
            modelo_extraccion="deepseek-v4.1-flash",
            presupuesto_usd_corrida=Decimal("2.00"),
            binario_pdftoppm=str(pdftoppm),
        )
        resultado = ejecutar_evaluacion(
            dataset,
            split="eval",
            proveedor=proveedor,
            presupuesto_usd_legajo=Decimal("0.25"),
            commit=commit,
            fecha_corrida=datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC),
        )
        proveedor.cerrar()
    datos: dict[str, Any] = json.loads(serializar_json(resultado))
    return datos
