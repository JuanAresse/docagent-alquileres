"""Arnés de Evaluación: corre el pipeline completo real sobre un split del dataset.

Usa ``create_app`` + ``TestClient`` con base SQLite y directorio de datos
temporales (nunca la base de demo), ``ProveedorFalso`` y ``OcrFalso``
inyectados con los fixtures del simulador, ``ConvertidorPdfFalso``, reloj fijo
de evaluación y Operador sintético ``eval-operador``.

Por legajo: sube sus documentos reales del dataset (``POST /api/legajos`` con
``fecha_referencia`` del Ground truth), ejecuta ``POST /procesar`` y lee el
detalle; si termina en ``listo_para_aprobacion`` invoca ``POST /aprobar`` y
``POST /contrato`` y descarga DOCX/PDF para compararlos contra el golden
derivado de la plantilla y del Ground truth. Mide latencia de pared por fase
con ``time.perf_counter`` y lee ``uso_proveedor`` del detalle. Todo lo que
reporta sale de esta corrida real; no hay métricas hardcodeadas.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
import time
from collections import Counter
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict

from docagent import __version__
from docagent.api import create_app
from docagent.canonico import sha256_hex
from docagent.config import Settings
from docagent.contrato import ConvertidorPdfFalso, extraer_texto_pdf
from docagent.dataset import GroundTruth, Manifiesto, cargar_ground_truth, cargar_manifiesto
from docagent.dominio import NombrePaso
from docagent.evals.metricas import (
    CampoObservado,
    DocumentoObservado,
    HallazgoObservado,
    LegajoObservado,
    UsoObservado,
    UsoPasoObservado,
    calcular_metricas,
    comparar_contrato,
)
from docagent.evals.simulador import (
    ConfigSimulador,
    PerturbacionSimulador,
    Simulador,
)
from docagent.extraccion.campos import VERSION_CATALOGO_CAMPOS
from docagent.ocr import MotorOcr
from docagent.proveedores import Proveedor
from docagent.reloj import Reloj, asegurar_utc
from docagent.verificacion.config import ConfigReglas, decimal_canonico

RELOJ_EVALUACION = "2026-12-22T12:00:00Z"
OPERADOR_EVALUACION = "eval-operador"
SCHEMA_EVALUACION = "evaluacion@1"
SPLITS_VALIDOS: tuple[str, ...] = ("eval", "dev")

_CONTENT_TYPE_POR_EXTENSION = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


class ErrorEvaluacion(Exception):
    """Error de dominio de la Evaluación con mensaje claro en español."""


class CondicionesEvaluacion(BaseModel):
    """Condiciones declaradas de la corrida (fecha, commit, dataset, versiones, reloj)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fecha_corrida: str
    commit: str
    tipo_corrida: str
    proveedor: str
    modelo_clasificacion: str
    modelo_extraccion: str
    ocr: str
    convertidor_pdf: str
    versiones_prompt: dict[str, str]
    catalogo_campos: str
    reglas: dict[str, Any]
    reloj_evaluacion: str
    operador_evaluacion: str
    entorno: dict[str, str]
    dataset: dict[str, Any]
    sesion_opencode: str | None = None
    presupuesto_usd_corrida: str | None = None
    presupuesto_usd_legajo: str | None = None
    ocr_condicion: str | None = None


class ComposicionDataset(BaseModel):
    """Composición del split evaluado derivada de los Ground truths y archivos."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    split: str
    hash_manifiesto: str
    legajos: int
    legajos_limpios: int
    legajos_con_inconsistencias: int
    documentos: int
    documentos_por_tipo: dict[str, int]
    documentos_por_calidad: dict[str, int]
    pdfs_escaneados: int
    entradas_inconsistencia: int
    pares_inyectados: int
    pares_inyectados_por_regla: dict[str, int]
    campos_esperados: int
    campos_esperados_por_tipo_documento: dict[str, int]


class SimuladorResumen(BaseModel):
    """Configuración, conteos y perturbaciones sembradas del simulador."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    config: ConfigSimulador
    conteos: dict[str, int]
    perturbaciones: list[PerturbacionSimulador]


class CorridaParcial(BaseModel):
    """Estado de completitud de la corrida real (corte por presupuesto o errores)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    parcial: bool = False
    motivo: str | None = None
    legajos_completados: int = 0
    legajos_totales: int = 0
    legajos_error_procesamiento: int = 0
    legajos_presupuesto_excedido: int = 0
    costo_total_usd: str = "0"
    costo_uso_proveedor_usd: str = "0"
    list_cost_total_usd: str | None = None
    presupuesto_usd_corrida: str | None = None


class ResultadoEvaluacion(BaseModel):
    """Resultado crudo versionable de una corrida de Evaluación."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = SCHEMA_EVALUACION
    condiciones: CondicionesEvaluacion
    dataset: ComposicionDataset
    simulador: SimuladorResumen
    legajos: list[LegajoObservado]
    metricas: dict[str, Any]
    uso_opencode: dict[str, Any] | None = None
    corrida_parcial: CorridaParcial | None = None


def reloj_evaluacion() -> datetime:
    """Reloj fijo de la corrida determinista (``2026-12-22T12:00:00Z``)."""
    return datetime.fromisoformat(RELOJ_EVALUACION.replace("Z", "+00:00")).astimezone(UTC)


def _formatear_fecha_hora(momento: datetime) -> str:
    return (
        asegurar_utc(momento)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _commit_git() -> str:
    """SHA del commit actual con ``git rev-parse HEAD``; ``desconocido`` si falla."""
    env_commit = os.environ.get("DOCAGENT_EVAL_COMMIT", "").strip()
    if env_commit:
        return env_commit
    raiz = Path(__file__).resolve().parents[3]
    try:
        completado = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=raiz,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "desconocido"
    if completado.returncode != 0:
        return "desconocido"
    commit = completado.stdout.strip()
    return commit or "desconocido"


def _content_type(archivo: str) -> str:
    sufijo = Path(archivo).suffix.lower()
    return _CONTENT_TYPE_POR_EXTENSION.get(sufijo, "application/octet-stream")


def _cargar_legajos(
    directorio: Path, split: str
) -> tuple[Manifiesto, list[GroundTruth], dict[str, dict[str, bytes]]]:
    """Carga manifiesto, Ground truths y bytes de cada Documento validando SHA-256."""
    if split not in SPLITS_VALIDOS:
        raise ErrorEvaluacion(
            f"Split inválido: {split!r}. Valores admitidos: {', '.join(SPLITS_VALIDOS)}."
        )
    carpeta_split = directorio / split
    if not carpeta_split.is_dir():
        raise ErrorEvaluacion(
            f"El dataset no tiene el split {split!r} en {directorio}."
        )
    try:
        manifiesto = cargar_manifiesto(directorio)
    except FileNotFoundError as exc:
        raise ErrorEvaluacion(f"Falta manifiesto.json en el dataset {directorio}.") from exc
    legajos: list[GroundTruth] = []
    archivos: dict[str, dict[str, bytes]] = {}
    for ruta in sorted(carpeta_split.iterdir()):
        if not ruta.is_dir() or not (ruta / "ground_truth.json").is_file():
            continue
        gt = cargar_ground_truth(ruta)
        if gt.split != split:
            raise ErrorEvaluacion(
                f"El Ground truth de {gt.legajo_id} declara split {gt.split!r} "
                f"dentro de {split!r}."
            )
        datos_legajo: dict[str, bytes] = {}
        for documento in gt.documentos:
            ruta_archivo = ruta / documento.archivo
            if not ruta_archivo.is_file():
                raise ErrorEvaluacion(
                    f"Falta el Documento {documento.archivo} del legajo {gt.legajo_id}."
                )
            datos = ruta_archivo.read_bytes()
            if sha256_hex(datos) != documento.sha256:
                raise ErrorEvaluacion(
                    f"El SHA-256 de {documento.archivo} no coincide con el Ground truth "
                    f"de {gt.legajo_id}."
                )
            datos_legajo[documento.doc_id] = datos
        legajos.append(gt)
        archivos[gt.legajo_id] = datos_legajo
    if not legajos:
        raise ErrorEvaluacion(f"El split {split!r} de {directorio} no tiene legajos.")
    legajos.sort(key=lambda gt: gt.legajo_id)
    return manifiesto, legajos, archivos


def _composicion_dataset(
    manifiesto: Manifiesto,
    legajos: list[GroundTruth],
    archivos: dict[str, dict[str, bytes]],
    split: str,
) -> ComposicionDataset:
    tipos = Counter(doc.tipo for gt in legajos for doc in gt.documentos)
    calidades = Counter(doc.calidad for gt in legajos for doc in gt.documentos)
    pdfs_escaneados = 0
    for gt in legajos:
        for documento_gt in gt.documentos:
            if documento_gt.archivo.lower().endswith(".pdf"):
                texto = extraer_texto_pdf(archivos[gt.legajo_id][documento_gt.doc_id])
                if not texto.strip():
                    pdfs_escaneados += 1
    pares = {
        (gt.legajo_id, entrada.regla_id)
        for gt in legajos
        for entrada in gt.inconsistencias_inyectadas
    }
    pares_por_regla = Counter(regla for _, regla in pares)
    campos_por_tipo: Counter[str] = Counter()
    for gt in legajos:
        docs_por_id = {doc.doc_id: doc for doc in gt.documentos}
        for doc_id, campos in gt.campos.items():
            documento_de_campos = docs_por_id.get(doc_id)
            if documento_de_campos is not None:
                campos_por_tipo[documento_de_campos.tipo] += len(campos)
    return ComposicionDataset(
        version=manifiesto.version,
        split=split,
        hash_manifiesto=manifiesto.hash_manifiesto,
        legajos=len(legajos),
        legajos_limpios=sum(1 for gt in legajos if not gt.inconsistencias_inyectadas),
        legajos_con_inconsistencias=sum(
            1 for gt in legajos if gt.inconsistencias_inyectadas
        ),
        documentos=sum(tipos.values()),
        documentos_por_tipo={
            tipo: tipos.get(tipo, 0)
            for tipo in ("dni", "recibo_sueldo", "contrato_alquiler", "otro")
        },
        documentos_por_calidad={
            calidad: calidades.get(calidad, 0)
            for calidad in ("legible", "rotado", "borroso", "ilegible")
        },
        pdfs_escaneados=pdfs_escaneados,
        entradas_inconsistencia=sum(
            len(gt.inconsistencias_inyectadas) for gt in legajos
        ),
        pares_inyectados=len(pares),
        pares_inyectados_por_regla={
            regla: pares_por_regla[regla] for regla in sorted(pares_por_regla)
        },
        campos_esperados=sum(campos_por_tipo.values()),
        campos_esperados_por_tipo_documento={
            tipo: campos_por_tipo.get(tipo, 0)
            for tipo in ("dni", "recibo_sueldo", "contrato_alquiler")
            if campos_por_tipo.get(tipo, 0) > 0
        },
    )


def _uso_desde_detalle(detalle: dict[str, Any]) -> UsoObservado:
    uso = detalle.get("uso_proveedor") or {}
    por_paso = [
        UsoPasoObservado(
            paso=str(paso["paso"]),
            llamadas=int(paso["llamadas"]),
            tokens_entrada=int(paso["tokens_entrada"]),
            tokens_salida=int(paso["tokens_salida"]),
            costo_estimado_usd=decimal_canonico(
                Decimal(str(paso["costo_estimado_usd"]))
            ),
            latencia_ms=int(paso["latencia_ms"]),
        )
        for paso in uso.get("por_paso", [])
    ]
    return UsoObservado(
        llamadas=int(uso.get("llamadas", 0)),
        tokens_entrada=int(uso.get("tokens_entrada", 0)),
        tokens_salida=int(uso.get("tokens_salida", 0)),
        costo_estimado_usd=decimal_canonico(
            Decimal(str(uso.get("costo_estimado_usd", "0")))
        ),
        latencia_ms=int(uso.get("latencia_ms", 0)),
        por_paso=por_paso,
    )


def _codigo_error_respuesta(respuesta: Any) -> str:
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return f"HTTP {respuesta.status_code}"
    if isinstance(cuerpo, dict):
        detalle = cuerpo.get("detail")
        if isinstance(detalle, dict) and detalle.get("codigo"):
            return str(detalle["codigo"])
        if cuerpo.get("codigo"):
            return str(cuerpo["codigo"])
    return f"HTTP {respuesta.status_code}"


def _paso_fallido(detalle: dict[str, Any]) -> tuple[str | None, str | None]:
    for paso in detalle.get("pasos", []):
        if paso.get("estado") == "fallido":
            error = paso.get("error") or {}
            return str(paso.get("paso")), (
                None if error.get("codigo") is None else str(error.get("codigo"))
            )
    return None, None


def _intento_verificacion(detalle: dict[str, Any]) -> int | None:
    for paso in detalle.get("pasos", []):
        if paso.get("paso") == NombrePaso.VERIFICACION.value:
            intento = paso.get("intento")
            return None if intento is None else int(intento)
    return None


def _observar_documentos_y_campos(
    gt: GroundTruth, detalle: dict[str, Any]
) -> tuple[list[DocumentoObservado], list[CampoObservado]]:
    """Mapea Documentos del pipeline a GT por SHA-256 y arma campos esperados/obtenidos."""
    documentos_pipeline = list(detalle.get("documentos", []))
    por_sha = {str(documento["sha256"]): documento for documento in documentos_pipeline}
    campos_pipeline: dict[tuple[int, str], dict[str, Any]] = {}
    for campo in detalle.get("campos", []):
        campos_pipeline[(int(campo["documento_id"]), str(campo["campo"]))] = campo

    documentos_obs: list[DocumentoObservado] = []
    campos_obs: list[CampoObservado] = []
    for documento_gt in gt.documentos:
        documento_pipe = por_sha.get(documento_gt.sha256)
        if documento_pipe is None:
            raise ErrorEvaluacion(
                f"El detalle del legajo {gt.legajo_id} no incluye el Documento "
                f"{documento_gt.archivo}."
            )
        clasificacion = documento_pipe.get("clasificacion")
        tipo_pipeline = None if clasificacion is None else str(clasificacion["tipo"])
        calidad_pipeline = None if clasificacion is None else str(clasificacion["calidad"])
        confianza_pipeline = None if clasificacion is None else str(clasificacion["confianza"])
        documentos_obs.append(
            DocumentoObservado(
                legajo_id=gt.legajo_id,
                doc_id=documento_gt.doc_id,
                sha256=documento_gt.sha256,
                tipo_gt=documento_gt.tipo,
                calidad_gt=documento_gt.calidad,
                tipo_pipeline=tipo_pipeline,
                calidad_pipeline=calidad_pipeline,
                confianza_clasificacion=confianza_pipeline,
            )
        )
        documento_id_pipe = int(documento_pipe["id"])
        for campo, esperado in gt.campos.get(documento_gt.doc_id, {}).items():
            obtenido: str | None = None
            confianza: str | None = None
            origen: str | None = None
            causa_baja: str | None = None
            candidatos: dict[str, str] | None = None
            if tipo_pipeline == documento_gt.tipo:
                fila = campos_pipeline.get((documento_id_pipe, campo))
                if fila is not None:
                    valor = fila.get("valor")
                    obtenido = None if valor is None else str(valor)
                    confianza = None if fila.get("confianza") is None else str(fila["confianza"])
                    origen = None if fila.get("origen") is None else str(fila["origen"])
                    causa_baja = (
                        None if fila.get("causa_baja") is None else str(fila["causa_baja"])
                    )
                    candidatos_crudo = fila.get("candidatos")
                    candidatos = (
                        {str(k): str(v) for k, v in candidatos_crudo.items()}
                        if isinstance(candidatos_crudo, dict)
                        else None
                    )
            campos_obs.append(
                CampoObservado(
                    legajo_id=gt.legajo_id,
                    doc_id=documento_gt.doc_id,
                    tipo_documento=documento_gt.tipo,
                    campo=campo,
                    esperado=esperado,
                    obtenido=obtenido,
                    confianza=confianza,
                    origen=origen,
                    causa_baja=causa_baja,
                    candidatos=candidatos,
                )
            )
    return documentos_obs, campos_obs


def _observar_legajo(
    client: TestClient,
    gt: GroundTruth,
    archivos: dict[str, bytes],
    *,
    fecha_emision: date,
) -> LegajoObservado:
    latencias: dict[str, float | None] = {}
    inicio_legajo = time.perf_counter()

    multipart = [
        ("archivos", (documento.archivo, archivos[documento.doc_id],
                      _content_type(documento.archivo)))
        for documento in gt.documentos
    ]
    inicio = time.perf_counter()
    subida = client.post(
        "/api/legajos",
        files=multipart,
        data={"fecha_referencia": gt.fecha_referencia},
    )
    latencias["recepcion"] = (time.perf_counter() - inicio) * 1000.0
    if subida.status_code != 201:
        raise ErrorEvaluacion(
            f"No se pudo recibir el legajo {gt.legajo_id}: "
            f"{_codigo_error_respuesta(subida)}."
        )
    cuerpo_subida = subida.json()
    legajo_pipeline_id = str(cuerpo_subida["id"])
    if len(cuerpo_subida.get("documentos", [])) != len(gt.documentos):
        raise ErrorEvaluacion(
            f"La recepción del legajo {gt.legajo_id} registró "
            f"{len(cuerpo_subida.get('documentos', []))} documentos y se esperaban "
            f"{len(gt.documentos)}."
        )

    inicio = time.perf_counter()
    procesar = client.post(f"/api/legajos/{legajo_pipeline_id}/procesar")
    latencias["procesamiento"] = (time.perf_counter() - inicio) * 1000.0
    if procesar.status_code != 200:
        raise ErrorEvaluacion(
            f"No se pudo procesar el legajo {gt.legajo_id}: "
            f"{_codigo_error_respuesta(procesar)}."
        )
    detalle = procesar.json()
    estado_procesamiento = str(detalle["estado"])
    estado_final = estado_procesamiento

    documentos_obs, campos_obs = _observar_documentos_y_campos(gt, detalle)
    hallazgos = [
        HallazgoObservado(
            regla_id=str(hallazgo["regla_id"]),
            resultado=str(hallazgo["resultado"]),
            explicacion=str(hallazgo.get("explicacion", "")),
            valores_comparados=dict(hallazgo.get("valores_comparados") or {}),
        )
        for hallazgo in detalle.get("hallazgos", [])
    ]
    excepciones = list(detalle.get("excepciones", []))
    excepciones_abiertas = sorted(
        {
            str(excepcion["regla_id"])
            for excepcion in excepciones
            if excepcion.get("estado") == "abierta"
        }
    )
    paso_fallido, error_codigo = _paso_fallido(detalle)

    contrato_obs = None
    fuera_de_metrica: str | None = None
    error_aprobacion: str | None = None
    error_contrato: str | None = None
    latencias["aprobacion"] = None
    latencias["generacion"] = None

    if estado_procesamiento == "listo_para_aprobacion":
        inicio = time.perf_counter()
        aprobacion = client.post(f"/api/legajos/{legajo_pipeline_id}/aprobar")
        latencias["aprobacion"] = (time.perf_counter() - inicio) * 1000.0
        if aprobacion.status_code != 200:
            error_aprobacion = (
                f"HTTP {aprobacion.status_code}: {_codigo_error_respuesta(aprobacion)}"
            )
            fuera_de_metrica = "error_aprobacion"
        else:
            detalle_aprobado = aprobacion.json()
            inicio = time.perf_counter()
            generacion = client.post(f"/api/legajos/{legajo_pipeline_id}/contrato")
            if generacion.status_code != 201:
                error_contrato = (
                    f"HTTP {generacion.status_code}: {_codigo_error_respuesta(generacion)}"
                )
                fuera_de_metrica = "error_contrato"
                estado_final = str(detalle_aprobado["estado"])
            else:
                contrato_info = generacion.json()
                version = int(contrato_info["version"])
                descarga_docx = client.get(
                    f"/api/legajos/{legajo_pipeline_id}/contrato/{version}/docx"
                )
                descarga_pdf = client.get(
                    f"/api/legajos/{legajo_pipeline_id}/contrato/{version}/pdf"
                )
                latencias["generacion"] = (time.perf_counter() - inicio) * 1000.0
                if descarga_docx.status_code != 200 or descarga_pdf.status_code != 200:
                    error_contrato = (
                        "descarga de contrato fallida: "
                        f"DOCX HTTP {descarga_docx.status_code}, "
                        f"PDF HTTP {descarga_pdf.status_code}"
                    )
                    fuera_de_metrica = "error_contrato"
                else:
                    try:
                        contrato_obs = comparar_contrato(
                            gt, fecha_emision, descarga_docx.content, descarga_pdf.content
                        )
                        contrato_obs = contrato_obs.model_copy(
                            update={
                                "version": version,
                                "plantilla": str(
                                    contrato_info.get("plantilla", "contrato_locacion@1")
                                ),
                            }
                        )
                    except ValueError as exc:
                        error_contrato = f"golden_incompleto: {exc}"
                        fuera_de_metrica = "golden_incompleto"
                detalle_final = client.get(f"/api/legajos/{legajo_pipeline_id}")
                if detalle_final.status_code == 200:
                    estado_final = str(detalle_final.json()["estado"])
                else:
                    estado_final = "contrato_generado"
    else:
        fuera_de_metrica = estado_procesamiento

    latencias["total"] = (time.perf_counter() - inicio_legajo) * 1000.0
    return LegajoObservado(
        legajo_id=gt.legajo_id,
        fecha_referencia=gt.fecha_referencia,
        estado_procesamiento=estado_procesamiento,
        estado_final=estado_final,
        documentos=documentos_obs,
        campos=campos_obs,
        hallazgos=hallazgos,
        excepciones_abiertas=excepciones_abiertas,
        excepciones_total=len(excepciones),
        intento_verificacion=_intento_verificacion(detalle),
        uso_proveedor=_uso_desde_detalle(detalle),
        latencias_ms=latencias,
        contrato=contrato_obs,
        fuera_de_metrica_contrato=fuera_de_metrica,
        error_aprobacion=error_aprobacion,
        error_contrato=error_contrato,
        paso_fallido=paso_fallido,
        error_codigo=error_codigo,
    )


def _entorno() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "plataforma": platform.platform(),
        "docagent": __version__,
    }


def _resumen_uso_opencode_proveedor(proveedor: Proveedor) -> dict[str, Any] | None:
    """Llama a ``resumen_uso_opencode()`` si el Proveedor lo expone (OpenCode Go)."""
    metodo = getattr(proveedor, "resumen_uso_opencode", None)
    if not callable(metodo):
        return None
    resumen: object = metodo()
    if not isinstance(resumen, dict):
        return None
    return dict(resumen)


def _completar_uso_opencode(
    resumen: dict[str, Any], observaciones: list[LegajoObservado]
) -> dict[str, Any]:
    """Agrega el cotejo del resumen del proveedor contra ``uso_proveedor`` persistido."""
    total = resumen.get("total")
    total_mapa: dict[str, Any] = total if isinstance(total, dict) else {}
    llamadas_uso = sum(observacion.uso_proveedor.llamadas for observacion in observaciones)
    tokens_entrada_uso = sum(
        observacion.uso_proveedor.tokens_entrada for observacion in observaciones
    )
    tokens_salida_uso = sum(
        observacion.uso_proveedor.tokens_salida for observacion in observaciones
    )
    costo_uso = sum(
        (
            Decimal(str(observacion.uso_proveedor.costo_estimado_usd))
            for observacion in observaciones
        ),
        Decimal("0"),
    )
    costo_uso_txt = decimal_canonico(costo_uso)
    list_cost_txt = str(total_mapa.get("list_cost_usd", "0"))
    list_cost = Decimal(list_cost_txt)
    diferencia = list_cost - costo_uso
    diferencia_txt = decimal_canonico(diferencia)
    llamadas_http = int(total_mapa.get("llamadas_http", 0) or 0)
    tokens_entrada = int(total_mapa.get("tokens_entrada", 0) or 0)
    tokens_salida = int(total_mapa.get("tokens_salida", 0) or 0)
    llamadas_coinciden = llamadas_http == llamadas_uso
    entrada_coincide = tokens_entrada == tokens_entrada_uso
    salida_coincide = tokens_salida == tokens_salida_uso
    costo_coincide = diferencia == 0

    diferencias: list[str] = []
    if not llamadas_coinciden:
        diferencias.append(
            f"llamadas HTTP {llamadas_http} vs uso_proveedor {llamadas_uso} "
            "(intentos fallidos o reintentos de JSON no persistidos en uso_proveedor)"
        )
    if not entrada_coincide:
        diferencias.append(
            f"tokens de entrada {tokens_entrada} vs uso_proveedor {tokens_entrada_uso}"
        )
    if not salida_coincide:
        diferencias.append(
            f"tokens de salida {tokens_salida} vs uso_proveedor {tokens_salida_uso}"
        )
    if not costo_coincide:
        diferencias.append(
            f"list_cost USD {list_cost_txt} vs uso_proveedor USD {costo_uso_txt} "
            f"(diferencia {diferencia_txt}; llamadas cobradas en Pasos fallidos no "
            "persistidas en uso_proveedor)"
        )
    if diferencias:
        nota = "Hay diferencias entre usage.opencode y uso_proveedor: " + "; ".join(
            diferencias
        ) + "."
    else:
        nota = (
            "Cotejo exacto: list_cost, tokens y llamadas HTTP de usage.opencode "
            "coinciden con la suma de uso_proveedor."
        )
    resumen["cotejo"] = {
        "llamadas_http": llamadas_http,
        "llamadas_uso_proveedor": llamadas_uso,
        "llamadas_http_coinciden": llamadas_coinciden,
        "tokens_entrada": tokens_entrada,
        "tokens_entrada_uso_proveedor": tokens_entrada_uso,
        "tokens_entrada_coinciden": entrada_coincide,
        "tokens_salida": tokens_salida,
        "tokens_salida_uso_proveedor": tokens_salida_uso,
        "tokens_salida_coinciden": salida_coincide,
        "costo_uso_proveedor_usd": costo_uso_txt,
        "list_cost_usd": list_cost_txt,
        "diferencia_costo_usd": diferencia_txt,
        "costo_coincide": costo_coincide,
        "nota": nota,
    }
    return resumen


def _propiedad_proveedor(objeto: object, nombre: str) -> Any:
    return getattr(objeto, nombre, None)


def _costo_proveedor_txt(proveedor: Proveedor, costo_uso_txt: str) -> str:
    costo = _propiedad_proveedor(proveedor, "costo_corrida_usd")
    if isinstance(costo, Decimal):
        return decimal_canonico(costo)
    return costo_uso_txt


def ejecutar_evaluacion(
    directorio_dataset: str | Path = "data/sintetico/v1",
    *,
    split: str = "eval",
    config_simulador: ConfigSimulador | None = None,
    reloj: Reloj | None = None,
    operador: str = OPERADOR_EVALUACION,
    fecha_corrida: datetime | None = None,
    commit: str | None = None,
    proveedor: Proveedor | None = None,
    ocr: MotorOcr | None = None,
    tipo_corrida: Literal["determinista", "real"] | None = None,
    sesion_opencode: str | None = None,
    presupuesto_usd_corrida: Decimal | None = None,
    presupuesto_usd_legajo: Decimal | None = None,
) -> ResultadoEvaluacion:
    """Ejecuta el arnés completo sobre el split y devuelve el resultado crudo + métricas.

    Sin ``proveedor`` corre la corrida determinista (ProveedorFalso + OcrFalso
    con perturbaciones sembradas). Con un ``proveedor`` real (por ejemplo
    ``ProveedorOpenCodeGo``) corre la corrida real: ``OcrFalso`` se arma con el
    texto derivado del Ground truth **sin perturbaciones** y el simulador queda
    con tasas 0, sin perturbaciones. Los errores del Proveedor se registran por
    Legajo (``error_procesamiento`` con código) y la corrida sigue; si se alcanza
    el tope de presupuesto de corrida, ``corrida_parcial`` lo declara.
    """
    directorio = Path(directorio_dataset)
    manifiesto, legajos_gt, archivos = _cargar_legajos(directorio, split)
    es_real = (
        tipo_corrida == "real"
        if tipo_corrida is not None
        else proveedor is not None and proveedor.nombre != "falso"
    )
    if es_real:
        # En la corrida real el OCR es el oráculo del texto visible: texto del
        # Ground truth sin perturbaciones y sin simulador.
        config = ConfigSimulador(
            tasa_error_clasificacion=0.0,
            tasa_campo_omitido=0.0,
            tasa_valor_erroneo=0.0,
            tasa_error_ocr=0.0,
        )
    else:
        config = config_simulador if config_simulador is not None else ConfigSimulador()
    simulador = Simulador(config)
    simuladas = simulador.construir(legajos_gt)
    proveedor_efectivo: Proveedor = (
        proveedor if proveedor is not None else simuladas.crear_proveedor()
    )
    ocr_efectivo: MotorOcr = ocr if ocr is not None else simuladas.crear_ocr()
    convertidor = ConvertidorPdfFalso()
    reloj_efectivo: Reloj = reloj if reloj is not None else reloj_evaluacion
    fecha_emision = asegurar_utc(reloj_efectivo()).date()
    config_reglas = ConfigReglas()
    momento_corrida = (
        asegurar_utc(fecha_corrida) if fecha_corrida is not None else datetime.now(UTC)
    )
    commit_efectivo = commit if commit is not None else _commit_git()

    presupuesto_legajo_efectivo = (
        presupuesto_usd_legajo if presupuesto_usd_legajo is not None else Decimal("0.25")
    )
    presupuesto_corrida_efectivo = presupuesto_usd_corrida
    if presupuesto_corrida_efectivo is None:
        valor_proveedor = _propiedad_proveedor(proveedor_efectivo, "presupuesto_usd_corrida")
        presupuesto_corrida_efectivo = (
            valor_proveedor if isinstance(valor_proveedor, Decimal) else Decimal("3.00")
        )
    if presupuesto_legajo_efectivo > presupuesto_corrida_efectivo:
        raise ErrorEvaluacion(
            "El presupuesto por legajo no puede superar el presupuesto de corrida."
        )
    sesion_efectiva = sesion_opencode
    if sesion_efectiva is None:
        sesion_proveedor = _propiedad_proveedor(proveedor_efectivo, "sesion_id")
        if isinstance(sesion_proveedor, str):
            sesion_efectiva = sesion_proveedor

    composicion = _composicion_dataset(manifiesto, legajos_gt, archivos, split)

    with tempfile.TemporaryDirectory(prefix="docagent-eval-") as temporal:
        base = Path(temporal)
        opciones_settings: dict[str, Any] = {
            "db_url": f"sqlite:///{(base / 'eval.db').as_posix()}",
            "data_dir": base / "datos",
            "proveedor": "opencode-go" if es_real else "falso",
            "ocr": "falso",
            "operador": operador,
            "presupuesto_usd_legajo": presupuesto_legajo_efectivo,
            "presupuesto_usd_corrida": presupuesto_corrida_efectivo,
        }
        if es_real:
            opciones_settings["modelo_clasificacion"] = proveedor_efectivo.modelo_clasificacion
            opciones_settings["modelo_extraccion"] = proveedor_efectivo.modelo_extraccion
        # ``_env_file`` es un argumento válido de pydantic-settings en runtime que
        # mypy no ve en la firma generada de ``Settings``.
        settings = Settings(
            _env_file=None,  # type: ignore[call-arg]
            **opciones_settings,
        )
        app = create_app(
            settings,
            reloj=reloj_efectivo,
            proveedor=proveedor_efectivo,
            ocr=ocr_efectivo,
            config_reglas=config_reglas,
            convertidor_pdf=convertidor,
        )
        observaciones: list[LegajoObservado] = []
        with TestClient(app) as client:
            for gt in legajos_gt:
                observaciones.append(
                    _observar_legajo(
                        client,
                        gt,
                        archivos[gt.legajo_id],
                        fecha_emision=fecha_emision,
                    )
                )
        llamadas_http_proveedor = _propiedad_proveedor(proveedor_efectivo, "llamadas_http")
        if isinstance(llamadas_http_proveedor, int):
            llamadas_proveedor = llamadas_http_proveedor
        else:
            total_llamadas = _propiedad_proveedor(proveedor_efectivo, "total_llamadas")
            llamadas_proveedor = total_llamadas if isinstance(total_llamadas, int) else 0
        total_llamadas_ocr = _propiedad_proveedor(ocr_efectivo, "total_llamadas")
        llamadas_ocr = total_llamadas_ocr if isinstance(total_llamadas_ocr, int) else 0

    metricas = calcular_metricas(
        legajos_gt,
        observaciones,
        simuladas.perturbaciones,
        fecha_emision=fecha_emision,
        llamadas_adaptador_proveedor=llamadas_proveedor,
        llamadas_adaptador_ocr=llamadas_ocr,
        es_real=es_real,
    )

    uso_opencode: dict[str, Any] | None = None
    corrida_parcial: CorridaParcial | None = None
    if es_real:
        resumen_opencode = _resumen_uso_opencode_proveedor(proveedor_efectivo)
        if resumen_opencode is not None:
            uso_opencode = _completar_uso_opencode(resumen_opencode, observaciones)
        error_obs = [
            observacion
            for observacion in observaciones
            if observacion.estado_procesamiento == "error_procesamiento"
        ]
        presupuesto_obs = [
            observacion
            for observacion in error_obs
            if observacion.error_codigo == "presupuesto_excedido"
        ]
        parcial = bool(presupuesto_obs)
        costo_uso_txt = str(metricas["costo_latencia"]["total"]["costo_estimado_usd"])
        costo_total_txt = _costo_proveedor_txt(proveedor_efectivo, costo_uso_txt)
        list_cost_total_txt: str | None = None
        if uso_opencode is not None:
            total_opencode = uso_opencode.get("total")
            if isinstance(total_opencode, dict):
                list_cost_total_txt = str(total_opencode.get("list_cost_usd", "0"))
        corrida_parcial = CorridaParcial(
            parcial=parcial,
            motivo="presupuesto_excedido" if parcial else None,
            legajos_completados=len(observaciones) - len(error_obs),
            legajos_totales=len(observaciones),
            legajos_error_procesamiento=len(error_obs),
            legajos_presupuesto_excedido=len(presupuesto_obs),
            costo_total_usd=costo_total_txt,
            costo_uso_proveedor_usd=costo_uso_txt,
            list_cost_total_usd=list_cost_total_txt,
            presupuesto_usd_corrida=decimal_canonico(presupuesto_corrida_efectivo),
        )

    condiciones = CondicionesEvaluacion(
        fecha_corrida=_formatear_fecha_hora(momento_corrida),
        commit=commit_efectivo,
        tipo_corrida="real" if es_real else "determinista",
        proveedor=proveedor_efectivo.nombre,
        modelo_clasificacion=proveedor_efectivo.modelo_clasificacion,
        modelo_extraccion=proveedor_efectivo.modelo_extraccion,
        ocr=ocr_efectivo.version,
        convertidor_pdf=convertidor.nombre,
        versiones_prompt={
            "clasificacion": proveedor_efectivo.version_prompt_clasificacion,
            "extraccion": proveedor_efectivo.version_prompt_extraccion,
        },
        catalogo_campos=VERSION_CATALOGO_CAMPOS,
        reglas={
            "version": config_reglas.version,
            "parametros": config_reglas.parametros_canonicos(),
        },
        reloj_evaluacion=RELOJ_EVALUACION,
        operador_evaluacion=operador,
        entorno=_entorno(),
        dataset={
            "directorio": directorio.as_posix(),
            "version": manifiesto.version,
            "split": split,
            "hash_manifiesto": manifiesto.hash_manifiesto,
        },
        sesion_opencode=sesion_efectiva if es_real else None,
        presupuesto_usd_corrida=(
            decimal_canonico(presupuesto_corrida_efectivo) if es_real else None
        ),
        presupuesto_usd_legajo=(
            decimal_canonico(presupuesto_legajo_efectivo) if es_real else None
        ),
        ocr_condicion=(
            "OcrFalso con texto derivado del Ground truth sin perturbaciones "
            "(oráculo determinista del texto visible)"
            if es_real
            else None
        ),
    )
    return ResultadoEvaluacion(
        condiciones=condiciones,
        dataset=composicion,
        simulador=SimuladorResumen(
            config=config,
            conteos=simuladas.conteos_perturbaciones,
            perturbaciones=list(simuladas.perturbaciones),
        ),
        legajos=observaciones,
        metricas=metricas,
        uso_opencode=uso_opencode,
        corrida_parcial=corrida_parcial,
    )


def serializar_json(resultado: ResultadoEvaluacion) -> str:
    """JSON crudo versionable: indentado, claves ordenadas, UTF-8 sin escapar.

    En la corrida determinista omite los campos opcionales nulos
    (``uso_opencode``, ``corrida_parcial`` y condiciones exclusivas de la real)
    para conservar el formato versionado de ``docs/eval/determinista.json``.
    """
    datos = resultado.model_dump(mode="json")
    if resultado.uso_opencode is None:
        datos.pop("uso_opencode", None)
    if resultado.corrida_parcial is None:
        datos.pop("corrida_parcial", None)
    condiciones = datos.get("condiciones")
    if isinstance(condiciones, dict):
        for clave in (
            "sesion_opencode",
            "presupuesto_usd_corrida",
            "presupuesto_usd_legajo",
            "ocr_condicion",
        ):
            if condiciones.get(clave) is None:
                condiciones.pop(clave, None)
    return json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def escribir_json(resultado: ResultadoEvaluacion, ruta: str | Path) -> Path:
    """Escribe el JSON crudo en ``ruta`` creando directorios si faltan."""
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(serializar_json(resultado), encoding="utf-8")
    return destino


def cargar_resultado_json(ruta: str | Path) -> dict[str, Any]:
    """Lee el JSON crudo como dict (para regenerar el reporte sin correr el arnés)."""
    datos: Any = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if not isinstance(datos, dict):
        raise ValueError("El JSON de evaluación debe ser un objeto.")
    return datos


__all__ = [
    "OPERADOR_EVALUACION",
    "RELOJ_EVALUACION",
    "SCHEMA_EVALUACION",
    "ComposicionDataset",
    "CondicionesEvaluacion",
    "CorridaParcial",
    "ErrorEvaluacion",
    "ResultadoEvaluacion",
    "SimuladorResumen",
    "cargar_resultado_json",
    "ejecutar_evaluacion",
    "escribir_json",
    "reloj_evaluacion",
    "serializar_json",
]
