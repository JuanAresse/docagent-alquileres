"""Utilidades de tests de revisión humana (HITL, ticket 06) con datos sintéticos."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ayudas_recepcion import MOMENTO_FIJO, reloj_fijo, settings_de
from ayudas_verificacion import documentos_para_subir, fixtures_para_gt
from docagent.api import Servicios, create_app
from docagent.contrato import ConvertidorPdf
from docagent.db import BaseDatos
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.proveedores import ProveedorFalso
from docagent.verificacion.config import ConfigReglas

OPERADOR = "operador-demo"

# Etiquetas visibles por tipo de documento para que los parsers OCR extraigan
# valores desde el texto OCR con etiquetas (texto sintético, sin PII real).
ETIQUETAS_OCR: dict[str, dict[str, str]] = {
    "recibo": {
        "empleador": "Empleador",
        "trabajador_nombre": "Trabajador",
        "trabajador_cuil": "CUIL",
        "fecha_ingreso": "Fecha de ingreso",
        "fecha_emision": "Fecha de emisión",
        "ingreso_neto": "Ingreso neto",
    },
    "contrato": {
        "locador_nombre": "Locador",
        "locatario_nombre": "Locatario",
        "inmueble_domicilio": "Domicilio del inmueble",
        "monto_alquiler": "Monto del alquiler",
        "moneda": "Moneda",
        "fecha_inicio": "Fecha de inicio",
        "fecha_fin": "Fecha de fin",
        "fecha_firma": "Fecha de firma",
        "ingreso_declarado": "Ingreso declarado",
    },
    "dni_frente": {
        "numero_dni": "N° de documento",
        "apellidos": "Apellidos",
        "nombres": "Nombres",
        "fecha_nacimiento": "Fecha de nacimiento",
    },
    "dni_dorso": {
        "fecha_vencimiento": "Fecha de vencimiento",
        "domicilio": "Domicilio",
    },
}


@dataclass(frozen=True)
class CasoRevision:
    app: FastAPI
    legajo_id: str
    proveedor: ProveedorFalso
    ocr: OcrFalso
    momento: datetime = MOMENTO_FIJO

    @property
    def servicios(self) -> Servicios:
        servicios: Servicios = self.app.state.servicios
        return servicios


def _sha(gt: dict[str, Any], doc_id: str) -> str:
    for documento in gt["documentos"]:
        if documento["doc_id"] == doc_id:
            return str(documento["sha256"])
    raise AssertionError(f"doc_id inexistente en el GT: {doc_id}")


def poner_ocr_etiquetado(
    gt: dict[str, Any],
    fixtures_ocr: dict[str, dict[str, Any]],
    doc_ids: Sequence[str],
    *,
    reemplazos: Mapping[tuple[str, str], str] | None = None,
) -> None:
    """Reemplaza el texto OCR de ``doc_ids`` por líneas ``Etiqueta: valor visible``.

    ``reemplazos`` permite mostrar en OCR un valor visible distinto al fragmento
    del Ground truth (para simular discrepancia entre Proveedor y OCR).
    """
    for doc_id in doc_ids:
        etiquetas = ETIQUETAS_OCR.get(doc_id, {})
        lineas: list[str] = []
        for campo in gt["campos"].get(doc_id, {}):
            etiqueta = etiquetas.get(campo)
            if etiqueta is None:
                continue
            visible = (reemplazos or {}).get((doc_id, campo))
            if visible is None:
                evidencia = gt["evidencias"].get(doc_id, {}).get(campo, {})
                visible = str(evidencia.get("fragmento", gt["campos"][doc_id][campo]))
            lineas.append(f"{etiqueta}: {visible}")
        sha = _sha(gt, doc_id)
        pagina = fixtures_ocr[sha]["paginas"][0]
        pagina["texto"] = "\n".join(lineas)


def fijar_fixtures_proveedor(
    gt: dict[str, Any],
    fixtures_proveedor: dict[str, dict[str, Any]],
    *,
    valores: Mapping[tuple[str, str], str] | None = None,
    fragmentos: Mapping[tuple[str, str], str] | None = None,
) -> None:
    """Cambia valores crudos y/o fragmentos de Evidencia del ProveedorFalso."""
    for (doc_id, campo), valor in (valores or {}).items():
        sha = _sha(gt, doc_id)
        fixtures_proveedor[sha]["extraccion"]["campos"][campo]["valor"] = valor
    for (doc_id, campo), fragmento in (fragmentos or {}).items():
        sha = _sha(gt, doc_id)
        fixtures_proveedor[sha]["extraccion"]["campos"][campo]["evidencia"]["fragmento"] = (
            fragmento
        )


def crear_app_revision(
    tmp_path: Path,
    gt: dict[str, Any],
    *,
    ocultar_en_ocr: frozenset[tuple[str, str]] = frozenset(),
    archivos_extra: Mapping[str, bytes] | None = None,
    config_reglas: ConfigReglas | None = None,
    operador: str = OPERADOR,
    momento: datetime = MOMENTO_FIJO,
    ajustar_proveedor: Callable[[dict[str, dict[str, Any]]], None] | None = None,
    ajustar_ocr: Callable[[dict[str, dict[str, Any]]], None] | None = None,
    convertidor_pdf: ConvertidorPdf | None = None,
) -> tuple[FastAPI, ProveedorFalso, OcrFalso]:
    fixtures_proveedor, fixtures_ocr = fixtures_para_gt(
        gt, ocultar_en_ocr=ocultar_en_ocr, archivos_extra=archivos_extra
    )
    if ajustar_proveedor is not None:
        ajustar_proveedor(fixtures_proveedor)
    if ajustar_ocr is not None:
        ajustar_ocr(fixtures_ocr)
    proveedor = ProveedorFalso(fixtures=fixtures_proveedor)
    ocr = OcrFalso(fixtures=fixtures_ocr)
    app = create_app(
        settings_de(tmp_path, operador=operador),
        reloj=reloj_fijo(momento),
        proveedor=proveedor,
        ocr=ocr,
        config_reglas=config_reglas,
        convertidor_pdf=convertidor_pdf,
    )
    return app, proveedor, ocr


def subir_legajo(
    client: TestClient,
    gt: dict[str, Any],
    *,
    archivos_extra: Mapping[str, bytes] | None = None,
) -> str:
    documentos = documentos_para_subir(gt, archivos_extra=archivos_extra)
    subida = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in documentos],
        data={"fecha_referencia": gt["fecha_referencia"]},
    )
    assert subida.status_code == 201, subida.text
    return str(subida.json()["id"])


def subir_y_procesar(
    client: TestClient,
    gt: dict[str, Any],
    *,
    archivos_extra: Mapping[str, bytes] | None = None,
) -> str:
    legajo_id = subir_legajo(client, gt, archivos_extra=archivos_extra)
    procesado = client.post(f"/api/legajos/{legajo_id}/procesar")
    assert procesado.status_code == 200, procesado.text
    return legajo_id


def preparar_legajo(
    tmp_path: Path,
    gt: dict[str, Any],
    *,
    ocultar_en_ocr: frozenset[tuple[str, str]] = frozenset(),
    archivos_extra: Mapping[str, bytes] | None = None,
    config_reglas: ConfigReglas | None = None,
    operador: str = OPERADOR,
    momento: datetime = MOMENTO_FIJO,
    ajustar_proveedor: Callable[[dict[str, dict[str, Any]]], None] | None = None,
    ajustar_ocr: Callable[[dict[str, dict[str, Any]]], None] | None = None,
    convertidor_pdf: ConvertidorPdf | None = None,
) -> CasoRevision:
    app, proveedor, ocr = crear_app_revision(
        tmp_path,
        gt,
        ocultar_en_ocr=ocultar_en_ocr,
        archivos_extra=archivos_extra,
        config_reglas=config_reglas,
        operador=operador,
        momento=momento,
        ajustar_proveedor=ajustar_proveedor,
        ajustar_ocr=ajustar_ocr,
        convertidor_pdf=convertidor_pdf,
    )
    with TestClient(app) as client:
        legajo_id = subir_y_procesar(client, gt, archivos_extra=archivos_extra)
    return CasoRevision(
        app=app,
        legajo_id=legajo_id,
        proveedor=proveedor,
        ocr=ocr,
        momento=momento,
    )


def procesador_del_caso(
    caso: CasoRevision, *, config_reglas: ConfigReglas | None = None
) -> Procesador:
    servicios = caso.servicios
    return Procesador(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=caso.proveedor,
        reloj=reloj_fijo(caso.momento),
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=caso.ocr,
        config_reglas=config_reglas,
    )


def abiertas(detalle: dict[str, Any]) -> list[dict[str, Any]]:
    return [excepcion for excepcion in detalle["excepciones"] if excepcion["estado"] == "abierta"]


def excepcion_de(detalle: dict[str, Any], regla_id: str) -> dict[str, Any]:
    coincidencias = [e for e in detalle["excepciones"] if e["regla_id"] == regla_id]
    assert coincidencias, f"No hay excepción de la regla {regla_id}: {detalle['excepciones']}"
    abiertas_regla = [e for e in coincidencias if e["estado"] == "abierta"]
    return (abiertas_regla or coincidencias)[-1]


def campo_de(detalle: dict[str, Any], documento_id: int, campo: str) -> dict[str, Any]:
    for item in detalle["campos"]:
        if item["documento_id"] == documento_id and item["campo"] == campo:
            return item
    raise AssertionError(f"No está el campo {campo} del documento {documento_id}")


def documento_id_de(detalle: dict[str, Any], tipo: str) -> int:
    for documento in detalle["documentos"]:
        clasificacion = documento.get("clasificacion")
        if clasificacion is not None and clasificacion["tipo"] == tipo:
            return int(documento["id"])
    raise AssertionError(f"No hay documento clasificado como {tipo}")


def sembrar_legajo(
    db: BaseDatos,
    legajo_id: str,
    estado: str,
    *,
    documentos: int = 1,
    abiertas: int = 0,
    fecha_recepcion: str = "2026-03-10T09:30:00.000000Z",
    fecha_referencia: str = "2026-07-18",
) -> None:
    """Inserta filas mínimas para probar el read-model de bandeja/listado."""
    reglas = (
        "R06_ingreso_minimo",
        "R04_nombre_coherente",
        "R02_cuil_valido",
    )
    if abiertas > len(reglas):
        raise AssertionError("Demasiadas excepciones sembradas para el test.")
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                legajo_id,
                estado,
                OPERADOR,
                fecha_recepcion,
                fecha_referencia,
                fecha_recepcion,
                fecha_recepcion,
            ),
        )
        for indice in range(documentos):
            sha = hashlib.sha256(f"{legajo_id}-{indice}".encode()).hexdigest()
            con.execute(
                "INSERT INTO documentos (legajo_id, nombre_original, tamano, sha256, "
                "tipo_archivo, paginas, operador, creado_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    legajo_id,
                    f"doc_{indice}.pdf",
                    100 + indice,
                    sha,
                    "pdf",
                    1,
                    OPERADOR,
                    fecha_recepcion,
                ),
            )
        for indice in range(abiertas):
            regla = reglas[indice]
            cursor = con.execute(
                "INSERT INTO hallazgos (legajo_id, intento, regla_id, version_reglas, "
                "resultado, explicacion, referencias_json, valores_json, waiver_aplicado, "
                "origen, creado_en) VALUES (?, 1, ?, 'reglas@1', 'discrepancia', ?, '[]', "
                "'{}', 0, 'verificacion', ?)",
                (legajo_id, regla, f"Hallazgo sembrado de {regla}.", fecha_recepcion),
            )
            hallazgo_id = cursor.lastrowid
            assert hallazgo_id is not None
            con.execute(
                "INSERT INTO excepciones (legajo_id, hallazgo_id, regla_id, version_reglas, "
                "intento, estado, creado_en, actualizado_en) VALUES (?, ?, ?, 'reglas@1', 1, "
                "'abierta', ?, ?)",
                (legajo_id, hallazgo_id, regla, fecha_recepcion, fecha_recepcion),
            )
