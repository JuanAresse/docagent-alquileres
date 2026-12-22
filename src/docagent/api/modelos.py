"""Modelos Pydantic de la API del Legajo (contrato de datos, ADR 0004).

``DetalleLegajo`` es el contrato de ``GET /api/legajos/{id}`` y de la respuesta
de ``POST /api/legajos/{id}/procesar``. Incluye Documentos con Clasificación,
Pasos, uso acumulado del Proveedor y ``campos`` con valor canónico, Confianza,
origen, causa, candidatos y Evidencia (ticket 04). Los tickets 05-08 lo
extienden con hallazgos, excepciones, snapshot y contratos sin cambiar los
campos existentes.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from docagent.dominio import (
    CalidadDocumento,
    CausaConfianzaBaja,
    Confianza,
    EstadoExcepcion,
    EstadoLegajo,
    EstadoPaso,
    NombrePaso,
    OrigenCampo,
    ResultadoHallazgo,
    TipoArchivo,
    TipoDocumento,
)
from docagent.pipeline.modelos import ErrorPaso
from docagent.revision.modelos import ContenidoSnapshot
from docagent.verificacion.modelos import Referencia


class ClasificacionDetalle(BaseModel):
    """Tipo, Calidad y confianza de la Clasificación de un Documento."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tipo: TipoDocumento
    calidad: CalidadDocumento
    confianza: Confianza
    proveedor: str
    modelo: str
    version_prompt: str


class DocumentoDetalle(BaseModel):
    """Documento con su Procedencia y su Clasificación (``null`` si no se clasificó)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    nombre_original: str
    tamano: int
    sha256: str
    tipo_archivo: TipoArchivo
    paginas: int
    operador: str
    creado_en: datetime
    clasificacion: ClasificacionDetalle | None = None


class PasoDetalle(BaseModel):
    """Paso del pipeline con su estado, clave de idempotencia y error saneado."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: NombrePaso
    estado: EstadoPaso
    version_paso: str
    hash_entradas: str
    intento: int
    iniciado_en: datetime | None
    terminado_en: datetime | None
    error: ErrorPaso | None = None
    resultado: dict[str, Any] | None = None


class UsoPorPaso(BaseModel):
    """Uso acumulado del Proveedor en un Paso."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: NombrePaso
    llamadas: int
    tokens_entrada: int
    tokens_salida: int
    costo_estimado_usd: Decimal
    latencia_ms: int


class UsoAcumulado(BaseModel):
    """Uso acumulado del Proveedor en el Legajo (tokens, costo y latencia)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    llamadas: int
    tokens_entrada: int
    tokens_salida: int
    costo_estimado_usd: Decimal
    latencia_ms: int
    por_paso: list[UsoPorPaso]


class EvidenciaDetalle(BaseModel):
    """Evidencia de un Campo extraído: página, fragmento visible y bbox opcional."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    pagina: int = Field(ge=1)
    fragmento: str
    bbox: list[float] | None = None


class CampoExtraidoDetalle(BaseModel):
    """Campo extraído con su valor canónico, Confianza, origen, candidatos y Evidencia."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    documento_id: int
    campo: str
    valor: str | None = None
    confianza: Confianza | None = None
    origen: OrigenCampo | None = None
    causa_baja: CausaConfianzaBaja | None = None
    candidatos: dict[str, str] | None = None
    evidencia: EvidenciaDetalle | None = None


class HallazgoDetalle(BaseModel):
    """Hallazgo del último intento de Verificación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    regla_id: str
    resultado: ResultadoHallazgo
    explicacion: str
    referencias: list[Referencia]
    valores_comparados: dict[str, Any]
    waiver_aplicado: bool
    version_reglas: str


class ExcepcionDetalle(BaseModel):
    """Excepción persistida del Legajo (abierta, resuelta o superada)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    regla_id: str
    estado: EstadoExcepcion
    intento: int
    explicacion: str
    referencias: list[Referencia]
    valores_comparados: dict[str, Any]
    version_reglas: str


class ResumenLegajo(BaseModel):
    """Resumen de un Legajo para la lista y la Bandeja de excepciones."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    estado: EstadoLegajo
    fecha_recepcion: datetime
    fecha_referencia: date
    cantidad_documentos: int = Field(ge=0)
    excepciones_abiertas: int = Field(ge=0)


class ResolverExcepcionSolicitud(BaseModel):
    """Cuerpo de ``POST /api/legajos/{id}/excepciones/{excepcion_id}/resolver``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    accion: Literal["asignar_valor", "aceptar_justificada"]
    motivo: str
    valor: str | None = None
    documento_id: int | None = None
    campo: str | None = None


class RechazarLegajoSolicitud(BaseModel):
    """Cuerpo de ``POST /api/legajos/{id}/rechazar``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    motivo: str


class SnapshotAprobadoDetalle(BaseModel):
    """Snapshot aprobado expuesto en el detalle del Legajo (API/UI)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    version: int
    hash_contenido: str
    aprobado_por: str
    aprobado_en: datetime
    contenido: ContenidoSnapshot


class ContratoGeneradoDetalle(BaseModel):
    """Contrato generado expuesto en la API, la UI y el detalle del Legajo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    version: int
    plantilla: str
    snapshot_version: int
    snapshot_hash: str
    docx_sha256: str
    pdf_sha256: str
    generado_por: str
    generado_en: datetime


class DetalleLegajo(BaseModel):
    """Detalle completo del Legajo tal como lo devuelve la API."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    estado: EstadoLegajo
    operador: str
    fecha_recepcion: datetime
    fecha_referencia: date
    creado_en: datetime
    actualizado_en: datetime
    documentos: list[DocumentoDetalle]
    pasos: list[PasoDetalle]
    uso_proveedor: UsoAcumulado
    campos: list[CampoExtraidoDetalle] = Field(default_factory=list)
    hallazgos: list[HallazgoDetalle] = Field(default_factory=list)
    excepciones: list[ExcepcionDetalle] = Field(default_factory=list)
    snapshot: SnapshotAprobadoDetalle | None = None
    contratos: list[ContratoGeneradoDetalle] = Field(default_factory=list)
