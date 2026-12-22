"""Utilidades de tests de Generación del contrato (ticket 08) con datos sintéticos."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ayudas_recepcion import MOMENTO_FIJO
from ayudas_revision import OPERADOR, CasoRevision, preparar_legajo
from ayudas_verificacion import gt_limpio
from docagent.api import Servicios
from docagent.contrato import (
    ContextoContrato,
    ConvertidorPdf,
    ConvertidorPdfFalso,
    construir_contexto,
    normalizar_texto,
)
from docagent.revision import (
    CampoCorregido,
    ContenidoSnapshot,
    DocumentoSnapshot,
)

RUTA_GOLDEN = Path(__file__).resolve().parent / "golden" / "contrato_locacion_v1.txt"

# Valores visibles esperados del contrato sintético (fuente independiente del
# renderer: ground truth sintético de dev-001 y reloj congelado 2026-03-10).
VALORES_ESPERADOS_DEV001: dict[str, str] = {
    "locador_nombre": "Benítez Nicolás",
    "locatario_nombre": "Zamora Esteban",
    "numero_dni": "34508525",
    "inmueble_domicilio": (
        "Av. Libertador Gral. San Martín 2450, Piso 4 B, Ciudad de Buenos Aires"
    ),
    "monto_alquiler": "$ 640.000,00",
    "moneda": "ARS",
    "fecha_inicio": "22/07/2026",
    "fecha_fin": "20/08/2028",
    "fecha_firma": "04/07/2026",
    "ingreso_neto": "$ 2.476.800,00",
    "empleador": "Constructora Horizonte Andino S.A.",
    "ingreso_declarado": "$ 2.476.800,00",
    "fecha_emision": "10/03/2026",
}


def contenido_snapshot_fijo() -> ContenidoSnapshot:
    """Contenido canónico del Snapshot aprobado de dev-001 (sin legajo_id)."""
    return ContenidoSnapshot(
        version=1,
        fecha_referencia=date(2026, 7, 18),
        documentos=[
            DocumentoSnapshot(
                documento_id=1,
                tipo="contrato_alquiler",
                campos={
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
            ),
            DocumentoSnapshot(
                documento_id=2,
                tipo="dni",
                campos={
                    "domicilio": "Calle 50 725, La Plata, Buenos Aires",
                    "fecha_vencimiento": "2030-10-25",
                },
            ),
            DocumentoSnapshot(
                documento_id=3,
                tipo="dni",
                campos={
                    "apellidos": "Zamora",
                    "fecha_nacimiento": "1976-10-19",
                    "nombres": "Esteban",
                    "numero_dni": "34508525",
                },
            ),
            DocumentoSnapshot(
                documento_id=4,
                tipo="recibo_sueldo",
                campos={
                    "empleador": "Constructora Horizonte Andino S.A.",
                    "fecha_emision": "2026-07-10",
                    "fecha_ingreso": "2024-08-16",
                    "ingreso_neto": "2476800.00",
                    "trabajador_cuil": "20345085255",
                    "trabajador_nombre": "Zamora Esteban",
                },
            ),
        ],
        campos_corregidos=[],
    )


def contexto_dev001() -> ContextoContrato:
    return construir_contexto(contenido_snapshot_fijo(), date(2026, 3, 10))


def texto_golden() -> str:
    return normalizar_texto(RUTA_GOLDEN.read_text(encoding="utf-8"))


@dataclass(frozen=True)
class CasoContrato:
    app: FastAPI
    legajo_id: str
    convertidor: ConvertidorPdfFalso
    caso_revision: CasoRevision
    momento: datetime = MOMENTO_FIJO

    @property
    def servicios(self) -> Servicios:
        servicios: Servicios = self.app.state.servicios
        return servicios

    @property
    def data_dir(self) -> Path:
        return self.servicios.settings.data_dir


def preparar_aprobado(
    tmp_path: Path,
    gt: dict[str, Any] | None = None,
    *,
    convertidor: ConvertidorPdfFalso | None = None,
    operador: str = OPERADOR,
    momento: datetime = MOMENTO_FIJO,
    **ajustes: Any,
) -> CasoContrato:
    """Crea un Legajo sintético, lo procesa y lo aprueba (estado ``aprobado``)."""
    convertidor_efectivo = convertidor if convertidor is not None else ConvertidorPdfFalso()
    caso_revision = preparar_legajo(
        tmp_path,
        gt if gt is not None else gt_limpio(),
        operador=operador,
        momento=momento,
        convertidor_pdf=convertidor_efectivo,
        **ajustes,
    )
    with TestClient(caso_revision.app) as client:
        aprobacion = client.post(f"/api/legajos/{caso_revision.legajo_id}/aprobar")
        assert aprobacion.status_code == 200, aprobacion.text
        assert aprobacion.json()["estado"] == "aprobado"
    return CasoContrato(
        app=caso_revision.app,
        legajo_id=caso_revision.legajo_id,
        convertidor=convertidor_efectivo,
        caso_revision=caso_revision,
        momento=momento,
    )


def rutas_contrato(data_dir: Path, legajo_id: str, version: int = 1) -> tuple[Path, Path]:
    base = data_dir / "contratos" / legajo_id / f"v{version}"
    return base / "contrato.docx", base / "contrato.pdf"


__all__ = [
    "OPERADOR",
    "RUTA_GOLDEN",
    "VALORES_ESPERADOS_DEV001",
    "CampoCorregido",
    "CasoContrato",
    "ContextoContrato",
    "ConvertidorPdf",
    "ConvertidorPdfFalso",
    "contenido_snapshot_fijo",
    "contexto_dev001",
    "preparar_aprobado",
    "rutas_contrato",
    "texto_golden",
]
