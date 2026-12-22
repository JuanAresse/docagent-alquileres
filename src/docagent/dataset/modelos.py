"""Modelos y constantes del Dataset sintético ``sintetico-v1``.

El **Ground truth** y el **manifiesto** son el contrato de datos del dataset
(ADR 0004): modelos Pydantic ``frozen`` con campos extra prohibidos. Los valores
canónicos se serializan como texto: fechas ``YYYY-MM-DD``, montos decimales con
dos decimales (``"1250000.00"``), ``moneda`` ``"ARS"``, DNI/CUIL como dígitos.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from docagent.canonico import serializar_canonico, sha256_hex

LEYENDA = "MUESTRA SINTÉTICA — SIN VALIDEZ"
VERSION_POR_DEFECTO = "sintetico-v1"
SALIDA_POR_DEFECTO = "data/sintetico/v1"
GENERADO_POR_PREFIJO = "docagent dataset generar"

TipoDocumento = Literal["dni", "recibo_sueldo", "contrato_alquiler", "otro"]
Calidad = Literal["legible", "rotado", "borroso", "ilegible"]
Split = Literal["dev", "eval"]

TIPOS_DOCUMENTO: tuple[TipoDocumento, ...] = ("dni", "recibo_sueldo", "contrato_alquiler", "otro")
CALIDADES: tuple[Calidad, ...] = ("legible", "rotado", "borroso", "ilegible")
SPLITS: tuple[Split, ...] = ("dev", "eval")

# Tipos de Inconsistencia inyectada (taxonomía del ticket 09) → regla de
# verificación `reglas@1` que debe detectarlos (contrato con el Verificador).
TIPO_A_REGLA: dict[str, str] = {
    "R01_documento_faltante": "R01_paquete_completo",
    "R02_cuil_invalido": "R02_cuil_valido",
    "R03_cuil_dni_incoherente": "R03_cuil_dni_coherente",
    "R04_nombre_incoherente": "R04_nombre_coherente",
    "R05_ingreso_declarado_inflado": "R05_ingreso_declarado_vs_recibo",
    "R06_ingreso_insuficiente": "R06_ingreso_minimo",
    "R07_fechas_contrato_incoherentes": "R07_fechas_contrato",
    "R08_dni_vencido": "R08_dni_vigente",
    "R09_recibo_antiguo": "R09_recibo_vigente",
    "C02_calidad_no_legible": "C02_calidad_no_legible",
    "C03_documento_otro": "C03_documento_fuera_de_paquete",
}
TIPOS_INYECTABLES: tuple[str, ...] = tuple(TIPO_A_REGLA)
REGLAS_INYECTABLES: tuple[str, ...] = tuple(TIPO_A_REGLA.values())
REGLA_A_TIPO: dict[str, str] = {regla: tipo for tipo, regla in TIPO_A_REGLA.items()}


class EvidenciaGT(BaseModel):
    """Evidencia esperada de un campo: archivo, página 1-based y fragmento visible."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    archivo: str = Field(min_length=1)
    pagina: int = Field(ge=1)
    fragmento: str = Field(min_length=1)

    def como_dict(self) -> dict[str, object]:
        return {"archivo": self.archivo, "pagina": self.pagina, "fragmento": self.fragmento}


class DocumentoGT(BaseModel):
    """Documento de un Legajo sintético tal como lo describe su Ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    doc_id: str = Field(min_length=1)
    archivo: str = Field(min_length=1)
    tipo: TipoDocumento
    calidad: Calidad
    paginas: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class InconsistenciaInyectada(BaseModel):
    """Inconsistencia introducida a propósito por el generador.

    ``regla_id`` es el id de la regla ``reglas@1`` que debe detectarla; la
    taxonomía de tipos inyectables del ticket 09 se mapea 1:1 en
    :data:`TIPO_A_REGLA` y se cuenta en el manifiesto.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    regla_id: str = Field(min_length=1)
    descripcion: str = Field(min_length=1)
    doc_id: str | None = None
    campo: str | None = None


class GroundTruth(BaseModel):
    """Ground truth de un Legajo del Dataset sintético."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    split: Split
    fecha_referencia: str
    documentos: list[DocumentoGT]
    campos: dict[str, dict[str, str]]
    evidencias: dict[str, dict[str, EvidenciaGT]]
    inconsistencias_inyectadas: list[InconsistenciaInyectada]

    def como_dict(self) -> dict[str, Any]:
        """Dict JSON-serializable, sin claves opcionales nulas."""
        datos: dict[str, Any] = self.model_dump(mode="json", exclude_none=True)
        return datos


class ArchivoManifiesto(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ruta: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=0)


class Manifiesto(BaseModel):
    """Manifiesto del Dataset sintético (versión, semillas, conteos y hashes)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    generado_por: str
    fecha_generacion: str
    semillas: dict[str, int]
    conteos: dict[str, Any]
    archivos: list[ArchivoManifiesto]
    hash_manifiesto: str = Field(pattern=r"^[0-9a-f]{64}$")

    def como_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


def calcular_hash_manifiesto(datos: Mapping[str, Any] | Manifiesto) -> str:
    """SHA-256 del JSON canónico del manifiesto sin fecha ni hash propios."""
    if isinstance(datos, Manifiesto):
        base: Mapping[str, Any] = datos.como_dict()
    else:
        base = datos
    contenido = {
        clave: valor
        for clave, valor in base.items()
        if clave not in {"fecha_generacion", "hash_manifiesto"}
    }
    return sha256_hex(serializar_canonico(contenido).encode("utf-8"))


def cargar_ground_truth(ruta: str | Path) -> GroundTruth:
    """Carga y valida el Ground truth de un legajo (archivo o directorio)."""
    camino = Path(ruta)
    if camino.is_dir():
        camino = camino / "ground_truth.json"
    return GroundTruth.model_validate_json(camino.read_text(encoding="utf-8"))


def cargar_manifiesto(directorio: str | Path) -> Manifiesto:
    """Carga y valida ``manifiesto.json`` de un dataset generado."""
    camino = Path(directorio) / "manifiesto.json"
    datos: Any = json.loads(camino.read_text(encoding="utf-8"))
    return Manifiesto.model_validate(datos)
