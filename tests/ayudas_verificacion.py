"""Utilidades de tests de Verificación: fixtures sintéticos de `dev-001` (datos sintéticos)."""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from conftest import RAIZ_REPO

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"
RUTA_GT_LIMPIO = RAIZ_DATASET / "dev" / "dev-001" / "ground_truth.json"

TIPOS_CONTENIDO: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def gt_limpio() -> dict[str, Any]:
    """Ground truth sintético limpio de ``dev-001`` (copia mutable)."""
    datos: dict[str, Any] = json.loads(RUTA_GT_LIMPIO.read_text(encoding="utf-8"))
    return copy.deepcopy(datos)


def _bytes_de_archivo(archivo: str, archivos_extra: Mapping[str, bytes] | None) -> bytes:
    if archivos_extra is not None and archivo in archivos_extra:
        return archivos_extra[archivo]
    return (RUTA_GT_LIMPIO.parent / archivo).read_bytes()


def documentos_para_subir(
    gt: dict[str, Any], *, archivos_extra: Mapping[str, bytes] | None = None
) -> list[tuple[str, bytes, str]]:
    """Archivos (nombre, bytes, content-type) de los Documentos presentes en ``gt``."""
    resultado: list[tuple[str, bytes, str]] = []
    for doc in gt["documentos"]:
        archivo = str(doc["archivo"])
        contenido = _bytes_de_archivo(archivo, archivos_extra)
        extension = Path(archivo).suffix.lower()
        resultado.append((archivo, contenido, TIPOS_CONTENIDO[extension]))
    return resultado


def fixtures_para_gt(
    gt: dict[str, Any],
    *,
    ocultar_en_ocr: frozenset[tuple[str, str]] = frozenset(),
    archivos_extra: Mapping[str, bytes] | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fixtures de ProveedorFalso y OcrFalso derivados del Ground truth.

    El Proveedor propone los campos canónicos con la Evidencia del Ground truth
    y el OCR devuelve una página con los fragmentos visibles en orden; así la
    Evidencia verifica y la Confianza derivada es ``media`` (solo Proveedor).
    ``ocultar_en_ocr`` permite quitar fragmentos del texto OCR para forzar
    ``evidencia_no_verificable`` (confianza baja).
    """
    fixtures_proveedor: dict[str, dict[str, Any]] = {}
    fixtures_ocr: dict[str, dict[str, Any]] = {}
    for doc in gt["documentos"]:
        sha = str(doc["sha256"])
        doc_id = str(doc["doc_id"])
        tipo = str(doc["tipo"])
        calidad = str(doc["calidad"])
        confianza = str(doc.get("confianza_clasificacion", "alta"))
        fixture: dict[str, Any] = {
            "clasificacion": {"tipo": tipo, "calidad": calidad, "confianza": confianza}
        }
        texto = ""
        if tipo != "otro":
            campos_gt: dict[str, str] = dict(gt["campos"].get(doc_id, {}))
            evidencias_gt: dict[str, dict[str, Any]] = dict(gt["evidencias"].get(doc_id, {}))
            campos_fixture: dict[str, dict[str, Any]] = {}
            fragmentos: list[str] = []
            for campo, valor in campos_gt.items():
                evidencia = evidencias_gt.get(campo, {"pagina": 1, "fragmento": valor})
                pagina = int(evidencia.get("pagina", 1))
                fragmento = str(evidencia.get("fragmento", valor))
                campos_fixture[campo] = {
                    "valor": valor,
                    "evidencia": {"pagina": pagina, "fragmento": fragmento},
                }
                if (doc_id, campo) not in ocultar_en_ocr:
                    fragmentos.append(fragmento)
            fixture["extraccion"] = {"campos": campos_fixture}
            texto = "\n".join(fragmentos) if fragmentos else "SIN TEXTO OCR"
        fixtures_proveedor[sha] = fixture
        fixtures_ocr[sha] = {
            "paginas": [{"numero": 1, "texto": texto, "ancho": 800, "alto": 1130}]
        }
    assert archivos_extra is None or isinstance(archivos_extra, Mapping)
    return fixtures_proveedor, fixtures_ocr


# ------------------------------------------------------- mutaciones del GT


def _doc(gt: dict[str, Any], doc_id: str) -> dict[str, Any]:
    for doc in gt["documentos"]:
        if doc["doc_id"] == doc_id:
            encontrado: dict[str, Any] = doc
            return encontrado
    raise AssertionError(f"doc_id inexistente en el GT: {doc_id}")


def mutar_campo(gt: dict[str, Any], doc_id: str, campo: str, valor: str) -> dict[str, Any]:
    """Cambia valor canónico y fragmento de Evidencia de un campo (y su OCR)."""
    gt["campos"].setdefault(doc_id, {})[campo] = valor
    doc = _doc(gt, doc_id)
    evidencia = gt["evidencias"].setdefault(doc_id, {}).setdefault(
        campo, {"archivo": doc["archivo"], "pagina": 1, "fragmento": valor}
    )
    evidencia["fragmento"] = valor
    return gt


def quitar_campo(gt: dict[str, Any], doc_id: str, campo: str) -> dict[str, Any]:
    gt["campos"].get(doc_id, {}).pop(campo, None)
    gt["evidencias"].get(doc_id, {}).pop(campo, None)
    return gt


def quitar_tipo_documento(gt: dict[str, Any], tipo: str) -> dict[str, Any]:
    quitados = [doc["doc_id"] for doc in gt["documentos"] if doc["tipo"] == tipo]
    gt["documentos"] = [doc for doc in gt["documentos"] if doc["tipo"] != tipo]
    for doc_id in quitados:
        gt["campos"].pop(doc_id, None)
        gt["evidencias"].pop(doc_id, None)
    return gt


def cambiar_documento(gt: dict[str, Any], doc_id: str, **cambios: Any) -> dict[str, Any]:
    _doc(gt, doc_id).update(cambios)
    return gt


def agregar_otro(gt: dict[str, Any], archivos_extra: dict[str, bytes]) -> dict[str, Any]:
    """Agrega un Documento ``otro`` legible sintético (PDF en blanco de 2 páginas)."""
    from ayudas_recepcion import pdf_sintetico

    contenido = pdf_sintetico(paginas=2)
    sha = hashlib.sha256(contenido).hexdigest()
    archivo = "anexo_otro.pdf"
    archivos_extra[archivo] = contenido
    gt["documentos"].append(
        {
            "doc_id": "otro_1",
            "archivo": archivo,
            "tipo": "otro",
            "calidad": "legible",
            "paginas": 2,
            "sha256": sha,
        }
    )
    gt["campos"]["otro_1"] = {}
    gt["evidencias"]["otro_1"] = {}
    return gt
