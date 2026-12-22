"""Métricas puras de la Evaluación de DocAgent (sin I/O, sin reloj, sin red).

Incluye:
- ``wilson_interval(k, n)``: intervalo de confianza Wilson del 95 % (z =
  1.959963984540054, cuantil normal estándar bilateral).
- ``percentil(valores, p)``: percentil por interpolación lineal entre rangos
  ordenados (Hyndman-Fan tipo 7: ``h = (n - 1) * p / 100``).
- Normalización de texto y F1 de tokens para campos de texto.
- Oráculo por legajo: Hallazgos no conformes que el Verificador puro produce
  sobre el Ground truth.
- Resúmenes de exactitud por campo, clasificación/calidad, detección de
  inconsistencias, flujo humano, documento generado, costo/latencia y análisis
  de fallas.
- Golden del contrato derivado de la plantilla ``contrato_locacion@1`` y del
  Ground truth (independiente del Snapshot del pipeline).
"""

from __future__ import annotations

import math
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from docagent.canonico import sha256_hex
from docagent.contrato.documentos import extraer_texto_docx, extraer_texto_pdf
from docagent.contrato.plantilla import MARCADORES_PLANTILLA, PLANTILLA, normalizar_texto
from docagent.dataset.modelos import GroundTruth
from docagent.dominio import CalidadDocumento, Confianza, TipoDocumento
from docagent.evals.simulador import PerturbacionSimulador
from docagent.extraccion.campos import (
    CAMPOS_CONTRATO,
    CAMPOS_DNI,
    CAMPOS_RECIBO,
    CAMPOS_TEXTO,
)
from docagent.verificacion.config import ConfigReglas, decimal_canonico
from docagent.verificacion.modelos import (
    CampoHecho,
    DocumentoHecho,
    Hechos,
)
from docagent.verificacion.verificador import REGLAS_CATALOGO, verificar

Z_WILSON_95 = 1.959963984540054

CLASES_TIPO: tuple[str, ...] = ("dni", "recibo_sueldo", "contrato_alquiler", "otro")
CLASES_CALIDAD: tuple[str, ...] = ("legible", "rotado", "borroso", "ilegible")
PASOS_CANONICOS: tuple[str, ...] = (
    "recepcion",
    "clasificacion",
    "extraccion",
    "verificacion",
    "generacion",
)
_ORDEN_CAMPOS: tuple[str, ...] = (*CAMPOS_DNI, *CAMPOS_RECIBO, *CAMPOS_CONTRATO)
_ORDEN_TIPOS_DOCUMENTO: tuple[str, ...] = ("dni", "recibo_sueldo", "contrato_alquiler")
_PATRON_MARCADOR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_FUENTE_MARCADOR: dict[str, tuple[str, str]] = {
    "locador_nombre": ("contrato", "locador_nombre"),
    "locatario_nombre": ("contrato", "locatario_nombre"),
    "numero_dni": ("dni_frente", "numero_dni"),
    "inmueble_domicilio": ("contrato", "inmueble_domicilio"),
    "monto_alquiler": ("contrato", "monto_alquiler"),
    "moneda": ("contrato", "moneda"),
    "fecha_inicio": ("contrato", "fecha_inicio"),
    "fecha_fin": ("contrato", "fecha_fin"),
    "fecha_firma": ("contrato", "fecha_firma"),
    "ingreso_neto": ("recibo", "ingreso_neto"),
    "empleador": ("recibo", "empleador"),
    "ingreso_declarado": ("contrato", "ingreso_declarado"),
}
_MARCADORES_FECHA: frozenset[str] = frozenset({"fecha_inicio", "fecha_fin", "fecha_firma"})
_MARCADORES_MONTO: frozenset[str] = frozenset(
    {"monto_alquiler", "ingreso_neto", "ingreso_declarado"}
)


# ------------------------------------------------------------------ básicos


def wilson_interval(k: int, n: int, z: float = Z_WILSON_95) -> tuple[float, float]:
    """Intervalo de Wilson al nivel dado (por defecto 95 %) para ``k`` de ``n``.

    Fórmula::

        p = k / n; den = 1 + z²/n
        centro = (p + z²/(2n)) / den
        radio = z * sqrt(p(1-p)/n + z²/(4n²)) / den

    Devuelve ``(max(0, centro - radio), min(1, centro + radio))``. Lanza
    ``ValueError`` si ``n <= 0`` o ``k`` está fuera de ``[0, n]``.
    """
    if n <= 0:
        raise ValueError("n debe ser un entero positivo.")
    if k < 0 or k > n:
        raise ValueError("k debe estar entre 0 y n.")
    p = k / n
    denominador = 1.0 + (z * z) / n
    centro = (p + (z * z) / (2.0 * n)) / denominador
    termino = (p * (1.0 - p)) / n + (z * z) / (4.0 * n * n)
    radio = z * math.sqrt(termino) / denominador
    return (max(0.0, centro - radio), min(1.0, centro + radio))


def _proporcion(k: int, n: int) -> dict[str, Any]:
    """Proporción uniforme ``{k, n, valor, ic95}``; con ``n == 0`` queda ``None``."""
    if n <= 0:
        return {"k": 0, "n": 0, "valor": None, "ic95": None}
    if k < 0 or k > n:
        raise ValueError("k debe estar entre 0 y n.")
    limite_inferior, limite_superior = wilson_interval(k, n)
    return {
        "k": k,
        "n": n,
        "valor": k / n,
        "ic95": [limite_inferior, limite_superior],
    }


def percentil(valores: Sequence[float], p: float) -> float | None:
    """Percentil ``p`` en ``[0, 100]`` por interpolación lineal (tipo 7).

    Con ``n`` valores ordenados ``x[0..n-1]``, ``h = (n - 1) * p / 100``:
    ``x[floor(h)] + (h - floor(h)) * (x[ceil(h)] - x[floor(h)])``. Con la lista
    vacía devuelve ``None``. Lanza ``ValueError`` si ``p`` no está en ``[0, 100]``.
    """
    if not 0.0 <= p <= 100.0:
        raise ValueError("El percentil debe estar entre 0 y 100.")
    if not valores:
        return None
    ordenados = sorted(float(valor) for valor in valores)
    if len(ordenados) == 1:
        return ordenados[0]
    h = (len(ordenados) - 1) * (p / 100.0)
    inferior = math.floor(h)
    superior = math.ceil(h)
    if inferior == superior:
        return ordenados[inferior]
    fraccion = h - inferior
    return ordenados[inferior] + fraccion * (ordenados[superior] - ordenados[inferior])


def normalizar_texto_campo(texto: str) -> str:
    """Normaliza texto de campos: sin acentos, minúsculas y espacios colapsados."""
    descompuesto = unicodedata.normalize("NFKD", texto)
    sin_acentos = "".join(c for c in descompuesto if not unicodedata.combining(c))
    return " ".join(sin_acentos.casefold().split())


_RE_TOKENS = re.compile(r"[^a-z0-9]+")


def tokens_texto(texto: str) -> list[str]:
    """Tokens normalizados (minúsculas, sin acentos, alfanuméricos) en orden."""
    return [token for token in _RE_TOKENS.split(normalizar_texto_campo(texto)) if token]


def f1_tokens_texto(esperado: str, obtenido: str | None) -> dict[str, Any]:
    """Precisión, recall y F1 de tokens normalizados (multiconjunto) de un campo de texto.

    ``TP`` = intersección de multiconjuntos ``Counter(obtenido)`` y
    ``Counter(esperado)``; ``FP`` = tokens de más en ``obtenido``; ``FN`` =
    tokens faltantes. Con ``obtenido is None`` (campo ausente), todo es ``FN``.
    Si ambas listas están vacías, F1 = 0.0.
    """
    tokens_esperados = Counter(tokens_texto(esperado))
    tokens_obtenidos = Counter(tokens_texto(obtenido)) if obtenido is not None else Counter()
    tp = sum((tokens_esperados & tokens_obtenidos).values())
    fp = sum((tokens_obtenidos - tokens_esperados).values())
    fn = sum((tokens_esperados - tokens_obtenidos).values())
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (
        2.0 * precision * recall / (precision + recall)
        if (precision + recall) > 0
        else 0.0
    )
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
    }


def _f1_desde_conteos(tp: int, fp: int, fn: int) -> float:
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    if precision + recall == 0:
        return 0.0
    return 2.0 * precision * recall / (precision + recall)


# ------------------------------------------------------------- modelos de eval


class DocumentoObservado(BaseModel):
    """Resultado de Clasificación de un Documento frente a su Ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    doc_id: str
    sha256: str
    tipo_gt: str
    calidad_gt: str
    tipo_pipeline: str | None = None
    calidad_pipeline: str | None = None
    confianza_clasificacion: str | None = None


class CampoObservado(BaseModel):
    """Campo esperado del Ground truth con el valor canónico final del pipeline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    doc_id: str
    tipo_documento: str
    campo: str
    esperado: str
    obtenido: str | None = None
    confianza: str | None = None
    origen: str | None = None
    causa_baja: str | None = None
    candidatos: dict[str, str] | None = None


class HallazgoObservado(BaseModel):
    """Hallazgo del último intento de Verificación (pipeline)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    regla_id: str
    resultado: str
    explicacion: str = ""
    valores_comparados: dict[str, Any] = Field(default_factory=dict)


class UsoPasoObservado(BaseModel):
    """Uso del Proveedor acumulado en un Paso para un Legajo."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: str
    llamadas: int = 0
    tokens_entrada: int = 0
    tokens_salida: int = 0
    costo_estimado_usd: str = "0"
    latencia_ms: int = 0


class UsoObservado(BaseModel):
    """Uso del Proveedor acumulado de un Legajo (``uso_proveedor`` del detalle)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    llamadas: int = 0
    tokens_entrada: int = 0
    tokens_salida: int = 0
    costo_estimado_usd: str = "0"
    latencia_ms: int = 0
    por_paso: list[UsoPasoObservado] = Field(default_factory=list)


class LlamadaObservada(BaseModel):
    """Latencia de una llamada lógica al Proveedor registrada en ``uso_proveedor``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paso: str
    latencia_ms: int = 0


class ContratoObservado(BaseModel):
    """Comparación del Contrato generado (DOCX/PDF) contra el golden derivado del GT."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    docx_exacto: bool
    pdf_exacto: bool
    docx_campos_correctos: int
    pdf_campos_correctos: int
    campos_total: int
    docx_campos_faltantes: list[str] = Field(default_factory=list)
    docx_campos_incorrectos: list[str] = Field(default_factory=list)
    docx_tokens_de_mas: list[str] = Field(default_factory=list)
    pdf_campos_faltantes: list[str] = Field(default_factory=list)
    pdf_campos_incorrectos: list[str] = Field(default_factory=list)
    pdf_tokens_de_mas: list[str] = Field(default_factory=list)
    golden_sha256: str = ""
    version: int = 1
    plantilla: str = "contrato_locacion@1"


class LegajoObservado(BaseModel):
    """Observación completa de un Legajo de evaluación tras la corrida real del pipeline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    fecha_referencia: str
    estado_procesamiento: str
    estado_final: str
    documentos: list[DocumentoObservado] = Field(default_factory=list)
    campos: list[CampoObservado] = Field(default_factory=list)
    hallazgos: list[HallazgoObservado] = Field(default_factory=list)
    excepciones_abiertas: list[str] = Field(default_factory=list)
    excepciones_total: int = 0
    intento_verificacion: int | None = None
    uso_proveedor: UsoObservado = Field(default_factory=UsoObservado)
    llamadas_proveedor: list[LlamadaObservada] = Field(default_factory=list)
    latencias_ms: dict[str, float | None] = Field(default_factory=dict)
    contrato: ContratoObservado | None = None
    fuera_de_metrica_contrato: str | None = None
    error_aprobacion: str | None = None
    error_contrato: str | None = None
    paso_fallido: str | None = None
    error_codigo: str | None = None


# ------------------------------------------------------------------ oráculo


def hechos_desde_ground_truth(gt: GroundTruth) -> Hechos:
    """``Hechos`` puros del Verificador armados desde el Ground truth.

    Documentos con el tipo y la calidad del GT y confianza de clasificación
    ``alta``; campos del GT con confianza ``alta`` y sin evidencia (el
    Verificador no la usa). Sin waivers.
    """
    documentos: list[DocumentoHecho] = []
    for indice, documento in enumerate(gt.documentos, start=1):
        campos = {
            campo: CampoHecho(valor=valor, confianza=Confianza.ALTA)
            for campo, valor in gt.campos.get(documento.doc_id, {}).items()
        }
        documentos.append(
            DocumentoHecho(
                id=indice,
                tipo=TipoDocumento(documento.tipo),
                calidad=CalidadDocumento(documento.calidad),
                confianza_clasificacion=Confianza.ALTA,
                campos=campos,
            )
        )
    return Hechos(documentos=documentos)


def oraculo_legajo(
    gt: GroundTruth, config_reglas: ConfigReglas | None = None
) -> dict[str, Any]:
    """Hallazgos no conformes del Verificador puro sobre el Ground truth del Legajo.

    Devuelve ``no_conformes`` (``discrepancia`` o ``no_verificable``),
    ``discrepancias``, ``no_verificables``, ``por_regla`` y los ``hallazgos``
    (regla, resultado, explicación y valores comparados).
    """
    config = config_reglas if config_reglas is not None else ConfigReglas()
    fecha_referencia = date.fromisoformat(gt.fecha_referencia)
    hallazgos = verificar(hechos_desde_ground_truth(gt), config, fecha_referencia, ())
    no_conformes: list[str] = []
    discrepancias: list[str] = []
    no_verificables: list[str] = []
    por_regla: dict[str, str] = {}
    detalle: list[dict[str, Any]] = []
    for hallazgo in hallazgos:
        resultado = hallazgo.resultado.value
        por_regla[hallazgo.regla_id] = resultado
        if resultado == "conforme":
            continue
        no_conformes.append(hallazgo.regla_id)
        if resultado == "discrepancia":
            discrepancias.append(hallazgo.regla_id)
        else:
            no_verificables.append(hallazgo.regla_id)
        detalle.append(
            {
                "regla_id": hallazgo.regla_id,
                "resultado": resultado,
                "explicacion": hallazgo.explicacion,
                "valores_comparados": hallazgo.valores_comparados,
            }
        )
    return {
        "legajo_id": gt.legajo_id,
        "no_conformes": sorted(no_conformes),
        "discrepancias": sorted(discrepancias),
        "no_verificables": sorted(no_verificables),
        "por_regla": por_regla,
        "hallazgos": detalle,
    }


def _oraculo_set(oraculo: Any) -> set[str]:
    if isinstance(oraculo, Mapping):
        return set(oraculo.get("no_conformes", []))
    return set(oraculo)


def pares_inyectados(legajos_gt: Sequence[GroundTruth]) -> set[tuple[str, str]]:
    """Pares únicos ``(legajo_id, regla_id)`` de ``inconsistencias_inyectadas``."""
    return {
        (gt.legajo_id, entrada.regla_id)
        for gt in legajos_gt
        for entrada in gt.inconsistencias_inyectadas
    }


def metricas_oraculo(
    legajos_gt: Sequence[GroundTruth],
    oraculos: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resumen del oráculo y su acuerdo con las ``inconsistencias_inyectadas``."""
    por_legajo_oraculo: dict[str, Mapping[str, Any]] = {}
    for gt in legajos_gt:
        if oraculos is not None and gt.legajo_id in oraculos:
            por_legajo_oraculo[gt.legajo_id] = oraculos[gt.legajo_id]
        else:
            por_legajo_oraculo[gt.legajo_id] = oraculo_legajo(gt)
    inyectadas = pares_inyectados(legajos_gt)
    inyectadas_por_regla = Counter(regla for _, regla in inyectadas)
    limpios = [gt for gt in legajos_gt if not gt.inconsistencias_inyectadas]
    limpios_sin_no_conformes = sum(
        1 for gt in limpios if not por_legajo_oraculo[gt.legajo_id]["no_conformes"]
    )
    discrepancias_igualan = all(
        set(por_legajo_oraculo[gt.legajo_id]["discrepancias"])
        == {entrada.regla_id for entrada in gt.inconsistencias_inyectadas}
        for gt in legajos_gt
    )
    pares_oraculo = 0
    derivados = 0
    for gt in legajos_gt:
        oraculo = por_legajo_oraculo[gt.legajo_id]
        pares_oraculo += len(oraculo["no_conformes"])
        derivados += len(set(oraculo["no_verificables"]) - set(oraculo["discrepancias"]))

    reglas = list(REGLAS_CATALOGO) + sorted(
        {regla for o in por_legajo_oraculo.values() for regla in o["no_conformes"]}
        - set(REGLAS_CATALOGO)
    )
    por_regla: dict[str, dict[str, int]] = {}
    for regla in reglas:
        por_regla[regla] = {
            "oraculo_positivos": sum(
                1
                for o in por_legajo_oraculo.values()
                if regla in o["no_conformes"]
            ),
            "discrepancias": sum(
                1
                for o in por_legajo_oraculo.values()
                if regla in o["discrepancias"]
            ),
            "no_verificables": sum(
                1
                for o in por_legajo_oraculo.values()
                if regla in o["no_verificables"]
            ),
            "inyectadas": inyectadas_por_regla.get(regla, 0),
        }
    return {
        "legajos_limpios": len(limpios),
        "legajos_limpios_sin_no_conformes": limpios_sin_no_conformes,
        "pares_inyectados": len(inyectadas),
        "pares_oraculo": pares_oraculo,
        "pares_no_verificable_derivados": derivados,
        "discrepancias_igualan_inyectadas": discrepancias_igualan,
        "por_regla": por_regla,
        "por_legajo": {
            legajo_id: {
                "no_conformes": list(oraculo["no_conformes"]),
                "discrepancias": list(oraculo["discrepancias"]),
                "no_verificables": list(oraculo["no_verificables"]),
            }
            for legajo_id, oraculo in sorted(por_legajo_oraculo.items())
        },
    }


# ------------------------------------------------------------ clasificación


def matriz_confusion(
    pares: Sequence[tuple[str | None, str | None]],
    clases: Sequence[str],
) -> dict[str, Any]:
    """Matriz de confusión ``filas = esperado``, ``columnas = predicho``.

    ``pares`` es una secuencia de ``(esperado, predicho)``; ``predicho=None``
    (Documento sin Clasificación) cuenta en ``sin_clasificar`` y no en la
    matriz. Lanza ``ValueError`` si un valor no pertenece a ``clases``.
    """
    indice = {clase: posicion for posicion, clase in enumerate(clases)}
    filas = [[0 for _ in clases] for _ in clases]
    sin_clasificar = 0
    for esperado, predicho in pares:
        if esperado not in indice:
            raise ValueError(f"Clase esperada desconocida: {esperado!r}")
        if predicho is None:
            sin_clasificar += 1
            continue
        if predicho not in indice:
            raise ValueError(f"Clase predicha desconocida: {predicho!r}")
        filas[indice[esperado]][indice[predicho]] += 1
    return {"clases": list(clases), "filas": filas, "sin_clasificar": sin_clasificar}


def resumen_clasificacion(documentos: Sequence[DocumentoObservado]) -> dict[str, Any]:
    """Accuracy y matriz de confusión 4x4 de tipo y de calidad (N = documentos)."""
    total = len(documentos)
    aciertos_tipo = sum(
        1 for documento in documentos if documento.tipo_pipeline == documento.tipo_gt
    )
    aciertos_calidad = sum(
        1
        for documento in documentos
        if documento.calidad_pipeline == documento.calidad_gt
    )
    matriz_tipo = matriz_confusion(
        [(documento.tipo_gt, documento.tipo_pipeline) for documento in documentos],
        CLASES_TIPO,
    )
    matriz_calidad = matriz_confusion(
        [(documento.calidad_gt, documento.calidad_pipeline) for documento in documentos],
        CLASES_CALIDAD,
    )
    return {
        "n": total,
        "tipo": {
            "accuracy": _proporcion(aciertos_tipo, total),
            "matriz_confusion": matriz_tipo,
            "sin_clasificar": matriz_tipo["sin_clasificar"],
        },
        "calidad": {
            "accuracy": _proporcion(aciertos_calidad, total),
            "matriz_confusion": matriz_calidad,
            "sin_clasificar": matriz_calidad["sin_clasificar"],
        },
    }


# --------------------------------------------------------------- extracción


def _campo_es_texto(campo: str) -> bool:
    return campo in CAMPOS_TEXTO


def _campo_acierto(campo: CampoObservado) -> bool:
    if campo.obtenido is None:
        return False
    if _campo_es_texto(campo.campo):
        return normalizar_texto_campo(campo.obtenido) == normalizar_texto_campo(campo.esperado)
    return campo.obtenido == campo.esperado


def _resumen_tokens(estadisticas: Sequence[dict[str, Any]]) -> dict[str, Any]:
    tp = sum(int(estadistica["tp"]) for estadistica in estadisticas)
    fp = sum(int(estadistica["fp"]) for estadistica in estadisticas)
    fn = sum(int(estadistica["fn"]) for estadistica in estadisticas)
    return {
        "n_campos": len(estadisticas),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": _proporcion(tp, tp + fp),
        "recall": _proporcion(tp, tp + fn),
        "f1": _f1_desde_conteos(tp, fp, fn),
    }


def _orden_campo(campo: str) -> tuple[int, str]:
    try:
        return (_ORDEN_CAMPOS.index(campo), campo)
    except ValueError:
        return (len(_ORDEN_CAMPOS), campo)


def resumen_extraccion(campos: Sequence[CampoObservado]) -> dict[str, Any]:
    """Exactitud por campo, por tipo de documento y global (micro/macro) + F1 texto."""
    por_campo_stats: dict[str, list[CampoObservado]] = {}
    for campo in campos:
        por_campo_stats.setdefault(campo.campo, []).append(campo)

    por_campo: dict[str, dict[str, Any]] = {}
    for nombre in sorted(por_campo_stats, key=_orden_campo):
        instancias = por_campo_stats[nombre]
        es_texto = _campo_es_texto(nombre)
        aciertos = sum(1 for instancia in instancias if _campo_acierto(instancia))
        entrada: dict[str, Any] = {
            "campo": nombre,
            "tipo_documento": instancias[0].tipo_documento,
            "doc_ids": sorted({instancia.doc_id for instancia in instancias}),
            "categoria": "texto" if es_texto else "exacto",
            "n": len(instancias),
            "aciertos": aciertos,
            "exactitud": _proporcion(aciertos, len(instancias)),
        }
        if es_texto:
            tokens = [
                f1_tokens_texto(instancia.esperado, instancia.obtenido)
                for instancia in instancias
            ]
            tp = sum(int(t["tp"]) for t in tokens)
            fp = sum(int(t["fp"]) for t in tokens)
            fn = sum(int(t["fn"]) for t in tokens)
            entrada["tokens"] = {
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "precision": _proporcion(tp, tp + fp),
                "recall": _proporcion(tp, tp + fn),
                "f1": _f1_desde_conteos(tp, fp, fn),
            }
        por_campo[nombre] = entrada

    # Por tipo de documento.
    tipos_presentes = {campo.tipo_documento for campo in campos}
    tipos = [tipo for tipo in _ORDEN_TIPOS_DOCUMENTO if tipo in tipos_presentes]
    tipos.extend(sorted(tipos_presentes - set(tipos)))
    por_tipo: dict[str, dict[str, Any]] = {}
    for tipo in tipos:
        instancias = [campo for campo in campos if campo.tipo_documento == tipo]
        aciertos = sum(1 for instancia in instancias if _campo_acierto(instancia))
        texto_instancias = [
            instancia for instancia in instancias if _campo_es_texto(instancia.campo)
        ]
        tokens_tipo = _resumen_tokens(
            [
                f1_tokens_texto(instancia.esperado, instancia.obtenido)
                for instancia in texto_instancias
            ]
        )
        por_tipo[tipo] = {
            "n": len(instancias),
            "aciertos": aciertos,
            "exactitud": _proporcion(aciertos, len(instancias)),
            "campos": sorted({instancia.campo for instancia in instancias}, key=_orden_campo),
            "texto": tokens_tipo,
        }

    # Global micro y macro.
    total = len(campos)
    aciertos_total = sum(1 for campo in campos if _campo_acierto(campo))
    exactitudes_por_campo = [
        datos["exactitud"]["valor"]
        for datos in por_campo.values()
        if datos["exactitud"]["valor"] is not None
    ]
    macro_exactitud = (
        sum(exactitudes_por_campo) / len(exactitudes_por_campo)
        if exactitudes_por_campo
        else None
    )
    exactitudes_por_tipo = [
        datos["exactitud"]["valor"]
        for datos in por_tipo.values()
        if datos["exactitud"]["valor"] is not None
    ]
    macro_por_tipo = (
        sum(exactitudes_por_tipo) / len(exactitudes_por_tipo)
        if exactitudes_por_tipo
        else None
    )
    texto_campos = [campo for campo in campos if _campo_es_texto(campo.campo)]
    texto_global = _resumen_tokens(
        [f1_tokens_texto(campo.esperado, campo.obtenido) for campo in texto_campos]
    )
    f1_por_campo_texto = [
        datos["tokens"]["f1"]
        for datos in por_campo.values()
        if "tokens" in datos and datos["n"] > 0
    ]
    texto_global["f1_macro"] = {
        "valor": (
            sum(f1_por_campo_texto) / len(f1_por_campo_texto)
            if f1_por_campo_texto
            else None
        ),
        "n_campos": len(f1_por_campo_texto),
    }
    return {
        "global": {
            "n": total,
            "aciertos": aciertos_total,
            "exactitud": _proporcion(aciertos_total, total),
            "macro_exactitud": {
                "valor": macro_exactitud,
                "n_campos": len(exactitudes_por_campo),
            },
            "macro_exactitud_por_tipo": {
                "valor": macro_por_tipo,
                "n_tipos": len(exactitudes_por_tipo),
            },
            "texto": texto_global,
        },
        "por_tipo_documento": por_tipo,
        "por_campo": por_campo,
    }


# --------------------------------------------------------- detección reglas


def comparar_deteccion(
    esperados: set[tuple[str, str]],
    emitidos: set[tuple[str, str]],
    reglas: Sequence[str] = REGLAS_CATALOGO,
) -> dict[str, Any]:
    """Compara pares ``(legajo, regla)`` esperados (oráculo) contra emitidos (pipeline).

    TP/FP/FN por regla y globales micro (todos los pares) y macro. El macro se
    calcula solo sobre las reglas con al menos un positivo del oráculo; en el
    macro, una regla con positivos del oráculo pero sin ninguna Excepción
    emitida cuenta precisión 0 (no hay proporción definida y se documenta).
    """
    esperados_set = {(legajo, regla) for legajo, regla in esperados}
    emitidos_set = {(legajo, regla) for legajo, regla in emitidos}
    tp = esperados_set & emitidos_set
    fp = emitidos_set - esperados_set
    fn = esperados_set - emitidos_set

    tp_por_regla = Counter(regla for _, regla in tp)
    fp_por_regla = Counter(regla for _, regla in fp)
    fn_por_regla = Counter(regla for _, regla in fn)
    esperados_por_regla = Counter(regla for _, regla in esperados_set)
    emitidos_por_regla = Counter(regla for _, regla in emitidos_set)

    todas = list(reglas) + sorted(
        {regla for _, regla in (esperados_set | emitidos_set)} - set(reglas)
    )
    por_regla: dict[str, dict[str, Any]] = {}
    for regla in todas:
        tp_r = tp_por_regla.get(regla, 0)
        fp_r = fp_por_regla.get(regla, 0)
        fn_r = fn_por_regla.get(regla, 0)
        por_regla[regla] = {
            "esperados": esperados_por_regla.get(regla, 0),
            "emitidos": emitidos_por_regla.get(regla, 0),
            "tp": tp_r,
            "fp": fp_r,
            "fn": fn_r,
            "precision": _proporcion(tp_r, tp_r + fp_r),
            "recall": _proporcion(tp_r, tp_r + fn_r),
        }

    reglas_macro = [regla for regla in todas if esperados_por_regla.get(regla, 0) > 0]
    precisiones_macro: list[float] = []
    recalls_macro: list[float] = []
    for regla in reglas_macro:
        datos = por_regla[regla]
        precisiones_macro.append(
            datos["precision"]["valor"] if datos["precision"]["valor"] is not None else 0.0
        )
        recalls_macro.append(datos["recall"]["valor"] or 0.0)

    tp_total, fp_total, fn_total = len(tp), len(fp), len(fn)
    return {
        "micro": {
            "tp": tp_total,
            "fp": fp_total,
            "fn": fn_total,
            "precision": _proporcion(tp_total, tp_total + fp_total),
            "recall": _proporcion(tp_total, tp_total + fn_total),
        },
        "macro_precision": {
            "valor": (
                sum(precisiones_macro) / len(precisiones_macro)
                if precisiones_macro
                else None
            ),
            "n_reglas": len(reglas_macro),
        },
        "macro_recall": {
            "valor": (
                sum(recalls_macro) / len(recalls_macro) if recalls_macro else None
            ),
            "n_reglas": len(reglas_macro),
        },
        "reglas_macro": reglas_macro,
        "por_regla": por_regla,
        "falsos_positivos": [
            {"legajo_id": legajo, "regla_id": regla} for legajo, regla in sorted(fp)
        ],
        "falsos_negativos": [
            {"legajo_id": legajo, "regla_id": regla} for legajo, regla in sorted(fn)
        ],
    }


def metricas_deteccion(
    legajos_gt: Sequence[GroundTruth],
    oraculos: Mapping[str, Mapping[str, Any]],
    observaciones: Sequence[LegajoObservado],
) -> dict[str, Any]:
    """Métricas de detección de inconsistencias contra el oráculo y lo inyectado."""
    esperados = {
        (gt.legajo_id, regla)
        for gt in legajos_gt
        for regla in _oraculo_set(oraculos[gt.legajo_id])
    }
    emitidos = {
        (observacion.legajo_id, regla)
        for observacion in observaciones
        for regla in observacion.excepciones_abiertas
    }
    resultado = comparar_deteccion(esperados, emitidos)
    inyectadas = pares_inyectados(legajos_gt)
    detectadas = inyectadas & emitidos
    inyectadas_por_regla = Counter(regla for _, regla in inyectadas)
    detectadas_por_regla = Counter(regla for _, regla in detectadas)
    por_regla: dict[str, dict[str, Any]] = resultado["por_regla"]
    for regla in sorted(set(inyectadas_por_regla) - set(por_regla)):
        por_regla[regla] = {}
    for regla, datos in por_regla.items():
        total_r = inyectadas_por_regla.get(regla, 0)
        detectadas_r = detectadas_por_regla.get(regla, 0)
        datos["inyectadas"] = total_r
        datos["detectadas_inyectadas"] = detectadas_r
        datos["recall_inyectadas"] = _proporcion(detectadas_r, total_r)
    resultado["instancias_inyectadas"] = {
        "total": len(inyectadas),
        "detectadas": len(detectadas),
        "recall": _proporcion(len(detectadas), len(inyectadas)),
    }
    return resultado


# ------------------------------------------------------------------- flujo


def resumen_flujo(
    estados_por_legajo: Mapping[str, str],
    excepciones_abiertas_por_legajo: Mapping[str, Sequence[str]],
    oraculos_por_legajo: Mapping[str, Any],
    pares_inyectados_: set[tuple[str, str]],
) -> dict[str, Any]:
    """Tasa straight-through, estados, Excepciones y tasa de fugas (N = legajos)."""
    total = len(estados_por_legajo)
    estados_lista = list(estados_por_legajo.values())
    canonicos = ("listo_para_aprobacion", "requiere_revision", "error_procesamiento")
    extras = sorted(set(estados_lista) - set(canonicos))
    estados: dict[str, dict[str, Any]] = {}
    for estado in (*canonicos, *extras):
        conteo = estados_lista.count(estado)
        estados[estado] = {
            "conteo": conteo,
            "proporcion": _proporcion(conteo, total),
        }
    straight_through = _proporcion(
        estados_lista.count("listo_para_aprobacion"), total
    )

    conteos_excepciones = [
        len(excepciones_abiertas_por_legajo.get(legajo_id, ()))
        for legajo_id in estados_por_legajo
    ]
    distribucion = Counter(conteos_excepciones)
    excepciones = {
        "n_legajos": total,
        "total": sum(conteos_excepciones),
        "media": (sum(conteos_excepciones) / total) if total else 0.0,
        "mediana": float(statistics.median(conteos_excepciones)) if conteos_excepciones else 0.0,
        "max": max(conteos_excepciones, default=0),
        "distribucion": {str(clave): distribucion[clave] for clave in sorted(distribucion)},
    }
    reglas = list(REGLAS_CATALOGO) + sorted(
        {
            regla
            for reglas_legajo in excepciones_abiertas_por_legajo.values()
            for regla in reglas_legajo
        }
        - set(REGLAS_CATALOGO)
    )
    excepciones_por_regla: dict[str, dict[str, int]] = {}
    for regla in reglas:
        legajos = sum(
            1
            for reglas_legajo in excepciones_abiertas_por_legajo.values()
            if regla in reglas_legajo
        )
        total_regla = sum(
            1
            for reglas_legajo in excepciones_abiertas_por_legajo.values()
            for item in reglas_legajo
            if item == regla
        )
        excepciones_por_regla[regla] = {"legajos": legajos, "total": total_regla}

    pares = {(legajo, regla) for legajo, regla in pares_inyectados_}
    detectados = sum(
        1
        for legajo, regla in pares
        if regla in excepciones_abiertas_por_legajo.get(legajo, ())
    )
    inyectadas_excepcion = _proporcion(detectados, len(pares))

    legajos_con_oraculo = sorted(
        legajo_id
        for legajo_id in estados_por_legajo
        if _oraculo_set(oraculos_por_legajo.get(legajo_id, ()))
    )
    fugas = [
        legajo_id
        for legajo_id in legajos_con_oraculo
        if estados_por_legajo[legajo_id] == "listo_para_aprobacion"
    ]
    tasa_fugas = {
        **_proporcion(len(fugas), len(legajos_con_oraculo)),
        "legajos": fugas,
        "objetivo": 0,
    }
    return {
        "estados": estados,
        "tasa_straight_through": straight_through,
        "excepciones_abiertas_por_legajo": excepciones,
        "excepciones_por_regla": excepciones_por_regla,
        "inconsistencias_inyectadas_que_llegan_a_excepcion": inyectadas_excepcion,
        "tasa_fugas": tasa_fugas,
    }


# -------------------------------------------------------- documento generado


def _formatear_fecha_contrato(valor: str | date) -> str:
    fecha = valor if isinstance(valor, date) else date.fromisoformat(valor)
    return f"{fecha.day:02d}/{fecha.month:02d}/{fecha.year:04d}"


def _formatear_monto_contrato(valor: str) -> str:
    monto = Decimal(valor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    signo = "-" if monto < 0 else ""
    entero, decimales = f"{abs(monto):.2f}".split(".")
    entero_agrupado = f"{int(entero):,}".replace(",", ".")
    return f"{signo}$ {entero_agrupado},{decimales}"


def construir_golden_contrato(
    gt: GroundTruth, fecha_emision: date
) -> dict[str, Any]:
    """Golden del contrato ``contrato_locacion@1`` desde la plantilla y el Ground truth.

    Los valores visibles se formatean de forma independiente del Snapshot del
    pipeline: fechas ``dd/mm/yyyy``, montos ``$ 1.234.567,89``, textos
    canónicos del GT y ``fecha_emision`` = fecha del reloj fijo de evaluación.
    """
    valores: dict[str, str] = {}
    for marcador in MARCADORES_PLANTILLA:
        if marcador == "fecha_emision":
            valores[marcador] = _formatear_fecha_contrato(fecha_emision)
            continue
        doc_id, campo = _FUENTE_MARCADOR[marcador]
        crudo = gt.campos.get(doc_id, {}).get(campo)
        if crudo is None or not crudo.strip():
            raise ValueError(
                f"El Ground truth de {gt.legajo_id} no tiene {doc_id}.{campo} "
                "para construir el golden del contrato."
            )
        if marcador in _MARCADORES_FECHA:
            visible = _formatear_fecha_contrato(crudo)
        elif marcador in _MARCADORES_MONTO:
            visible = _formatear_monto_contrato(crudo)
        else:
            visible = crudo.strip()
        valores[marcador] = visible

    def _sustituir(texto: str) -> str:
        def _reemplazo(coincidencia: re.Match[str]) -> str:
            nombre = coincidencia.group(1)
            if nombre not in valores:
                raise ValueError(f"Marcador de plantilla sin valor en el golden: {nombre!r}")
            return valores[nombre]

        return _PATRON_MARCADOR.sub(_reemplazo, texto)

    parrafos = [_sustituir(bloque.texto) for bloque in PLANTILLA]
    texto_normalizado = normalizar_texto(" ".join(parrafos))
    return {
        "parrafos": parrafos,
        "texto_normalizado": texto_normalizado,
        "valores_visibles": valores,
        "marcadores": list(MARCADORES_PLANTILLA),
    }


def _patron_bloque(texto: str) -> tuple[re.Pattern[str], list[tuple[str, str]]]:
    """Regex de un bloque de plantilla con grupos nombrados por marcador.

    Exige que el bloque termine en un límite de palabra/espacio o fin de texto
    para que los grupos no codiciosos no corten en puntos internos de un valor
    (por ejemplo un monto ``$ 3.828.000,00.``) y para no depender de que el
    bloque siguiente exista (diagnóstico de marcadores faltantes).
    """
    partes: list[str] = []
    capturas: list[tuple[str, str]] = []
    posicion = 0
    for contador, coincidencia in enumerate(_PATRON_MARCADOR.finditer(texto)):
        partes.append(re.escape(texto[posicion : coincidencia.start()]))
        nombre_grupo = f"g{contador}"
        partes.append(f"(?P<{nombre_grupo}>.+?)")
        capturas.append((coincidencia.group(1), nombre_grupo))
        posicion = coincidencia.end()
    resto = texto[posicion:]
    partes.append(re.escape(resto))
    patron = "".join(partes) + r"(?=\s|$)"
    return re.compile(patron), capturas


def _evaluar_marcadores(actual: str, golden: Mapping[str, Any]) -> dict[str, Any]:
    """Evalúa cada marcador único en el texto normalizado del contrato."""
    actual_normalizado = normalizar_texto(actual)
    valores_esperados: Mapping[str, str] = golden["valores_visibles"]
    estados_por_marcador: dict[str, list[str]] = {
        marcador: [] for marcador in MARCADORES_PLANTILLA
    }
    bloques = list(PLANTILLA)
    for bloque in bloques:
        if _PATRON_MARCADOR.search(bloque.texto) is None:
            continue
        patron, capturas = _patron_bloque(bloque.texto)
        coincidencia = patron.search(actual_normalizado)
        if coincidencia is None:
            for nombre, _grupo in capturas:
                estados_por_marcador[nombre].append("faltante")
            continue
        for nombre, grupo in capturas:
            capturado = coincidencia.group(grupo).strip()
            estado = "correcto" if capturado == valores_esperados[nombre] else "incorrecto"
            estados_por_marcador[nombre].append(estado)

    correctos: list[str] = []
    incorrectos: list[str] = []
    faltantes: list[str] = []
    for marcador in MARCADORES_PLANTILLA:
        estados = estados_por_marcador[marcador]
        if estados and all(estado == "correcto" for estado in estados):
            correctos.append(marcador)
        elif any(estado == "incorrecto" for estado in estados):
            incorrectos.append(marcador)
        else:
            faltantes.append(marcador)

    tokens_actual = Counter(actual_normalizado.split())
    tokens_golden = Counter(str(golden["texto_normalizado"]).split())
    tokens_de_mas = sorted((tokens_actual - tokens_golden).keys())
    return {
        "campos_correctos": len(correctos),
        "campos_total": len(MARCADORES_PLANTILLA),
        "correctos": correctos,
        "incorrectos": incorrectos,
        "faltantes": faltantes,
        "tokens_de_mas": tokens_de_mas,
    }


def evaluar_texto_contrato(
    gt: GroundTruth,
    fecha_emision: date,
    texto_docx: str,
    texto_pdf: str,
) -> ContratoObservado:
    """Compara los textos DOCX y PDF contra el golden derivado de plantilla + GT."""
    golden = construir_golden_contrato(gt, fecha_emision)
    texto_golden = str(golden["texto_normalizado"])
    docx_normalizado = normalizar_texto(texto_docx)
    pdf_normalizado = normalizar_texto(texto_pdf)
    evaluacion_docx = _evaluar_marcadores(docx_normalizado, golden)
    evaluacion_pdf = _evaluar_marcadores(pdf_normalizado, golden)
    return ContratoObservado(
        docx_exacto=docx_normalizado == texto_golden,
        pdf_exacto=pdf_normalizado == texto_golden,
        docx_campos_correctos=int(evaluacion_docx["campos_correctos"]),
        pdf_campos_correctos=int(evaluacion_pdf["campos_correctos"]),
        campos_total=len(MARCADORES_PLANTILLA),
        docx_campos_faltantes=list(evaluacion_docx["faltantes"]),
        docx_campos_incorrectos=list(evaluacion_docx["incorrectos"]),
        docx_tokens_de_mas=list(evaluacion_docx["tokens_de_mas"]),
        pdf_campos_faltantes=list(evaluacion_pdf["faltantes"]),
        pdf_campos_incorrectos=list(evaluacion_pdf["incorrectos"]),
        pdf_tokens_de_mas=list(evaluacion_pdf["tokens_de_mas"]),
        golden_sha256=sha256_hex(texto_golden.encode("utf-8")),
    )


def comparar_contrato(
    gt: GroundTruth,
    fecha_emision: date,
    docx_bytes: bytes,
    pdf_bytes: bytes,
) -> ContratoObservado:
    """Extrae el texto de DOCX/PDF reales (python-docx/pypdf) y lo compara al golden."""
    return evaluar_texto_contrato(
        gt,
        fecha_emision,
        extraer_texto_docx(docx_bytes),
        extraer_texto_pdf(pdf_bytes),
    )


def _stats_formato_contrato(
    contratos: Sequence[ContratoObservado],
    *,
    exacto_attr: str,
    correctos_attr: str,
    faltantes_attr: str,
    incorrectos_attr: str,
    tokens_attr: str,
) -> dict[str, Any]:
    total = len(contratos)
    exactos = sum(1 for contrato in contratos if getattr(contrato, exacto_attr))
    correctos = sum(int(getattr(contrato, correctos_attr)) for contrato in contratos)
    campos_total = sum(contrato.campos_total for contrato in contratos)
    faltantes = Counter(
        marcador
        for contrato in contratos
        for marcador in getattr(contrato, faltantes_attr)
    )
    incorrectos = Counter(
        marcador
        for contrato in contratos
        for marcador in getattr(contrato, incorrectos_attr)
    )
    tokens_de_mas = sorted(
        {
            token
            for contrato in contratos
            for token in getattr(contrato, tokens_attr)
        }
    )
    return {
        "texto_exacto": _proporcion(exactos, total),
        "campos_correctos": _proporcion(correctos, campos_total),
        "faltantes_por_marcador": {clave: faltantes[clave] for clave in sorted(faltantes)},
        "incorrectos_por_marcador": {
            clave: incorrectos[clave] for clave in sorted(incorrectos)
        },
        "tokens_de_mas": tokens_de_mas,
        "tokens_de_mas_total": sum(
            len(getattr(contrato, tokens_attr)) for contrato in contratos
        ),
    }


def _motivo_fuera_contrato(observacion: LegajoObservado) -> str:
    if observacion.fuera_de_metrica_contrato:
        return observacion.fuera_de_metrica_contrato
    if observacion.error_aprobacion:
        return "error_aprobacion"
    if observacion.error_contrato:
        return "error_contrato"
    if observacion.estado_procesamiento == "requiere_revision":
        return "requiere_revision"
    if observacion.estado_procesamiento == "error_procesamiento":
        return "error_procesamiento"
    return "otro"


def resumen_documento_generado(
    observaciones: Sequence[LegajoObservado],
    fecha_emision: date,
) -> dict[str, Any]:
    """Exact-match de texto y campos del Contrato generado contra el golden."""
    con_contrato = [
        observacion for observacion in observaciones if observacion.contrato is not None
    ]
    sin_contrato = [observacion for observacion in observaciones if observacion.contrato is None]
    contratos = [observacion.contrato for observacion in con_contrato if observacion.contrato]
    motivos = []
    for observacion in sin_contrato:
        motivos.append(
            {
                "legajo_id": observacion.legajo_id,
                "estado_procesamiento": observacion.estado_procesamiento,
                "motivo": _motivo_fuera_contrato(observacion),
                "paso_fallido": observacion.paso_fallido,
                "error_codigo": observacion.error_codigo,
            }
        )
    por_motivo = Counter(str(item["motivo"]) for item in motivos)
    return {
        "evaluados": len(contratos),
        "fuera_de_metrica": {
            "total": len(sin_contrato),
            "requiere_revision": por_motivo.get("requiere_revision", 0),
            "error_procesamiento": por_motivo.get("error_procesamiento", 0),
            "otros": len(sin_contrato)
            - por_motivo.get("requiere_revision", 0)
            - por_motivo.get("error_procesamiento", 0),
            "por_motivo": {clave: por_motivo[clave] for clave in sorted(por_motivo)},
            "motivos": motivos,
        },
        "docx": _stats_formato_contrato(
            contratos,
            exacto_attr="docx_exacto",
            correctos_attr="docx_campos_correctos",
            faltantes_attr="docx_campos_faltantes",
            incorrectos_attr="docx_campos_incorrectos",
            tokens_attr="docx_tokens_de_mas",
        ),
        "pdf": _stats_formato_contrato(
            contratos,
            exacto_attr="pdf_exacto",
            correctos_attr="pdf_campos_correctos",
            faltantes_attr="pdf_campos_faltantes",
            incorrectos_attr="pdf_campos_incorrectos",
            tokens_attr="pdf_tokens_de_mas",
        ),
        "golden": {
            "plantilla": "contrato_locacion@1",
            "fecha_emision": _formatear_fecha_contrato(fecha_emision),
            "marcadores": list(MARCADORES_PLANTILLA),
            "marcadores_total": len(MARCADORES_PLANTILLA),
        },
    }


# ---------------------------------------------------------- costo y latencia


def _percentil_decimal(valores: Sequence[str], p: float) -> str | None:
    """Percentil tipo 7 sobre montos decimales; devuelve texto canónico a micro-USD."""
    if not valores:
        return None
    ordenados = sorted(Decimal(str(valor)) for valor in valores)
    if len(ordenados) == 1:
        return decimal_canonico(ordenados[0])
    h = (len(ordenados) - 1) * (p / 100.0)
    inferior = math.floor(h)
    superior = math.ceil(h)
    if inferior == superior:
        valor = ordenados[inferior]
    else:
        fraccion = Decimal(str(h - inferior))
        valor = ordenados[inferior] + fraccion * (ordenados[superior] - ordenados[inferior])
    return decimal_canonico(valor.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))


def _decimal_total(valores: Sequence[str]) -> str:
    total = sum((Decimal(str(valor)) for valor in valores), Decimal("0"))
    return decimal_canonico(total)


def resumen_costo_latencia(
    observaciones: Sequence[LegajoObservado],
    *,
    llamadas_adaptador_proveedor: int = 0,
    llamadas_adaptador_ocr: int = 0,
    es_real: bool = False,
) -> dict[str, Any]:
    """Uso del Proveedor desde ``uso_proveedor`` y latencia de pared por fase.

    La latencia de pared se mide con ``time.perf_counter`` alrededor de cada
    llamada del arnés (fase) y no es determinista. Los percentiles usan
    interpolación lineal tipo 7 (ver ``percentil``).
    """
    fases = ("recepcion", "procesamiento", "aprobacion", "generacion", "total")
    latencia_pared: dict[str, dict[str, Any]] = {}
    for fase in fases:
        valores = [
            float(valor)
            for observacion in observaciones
            if (valor := observacion.latencias_ms.get(fase)) is not None
        ]
        latencia_pared[fase] = {
            "n": len(valores),
            "p50_ms": percentil(valores, 50),
            "p95_ms": percentil(valores, 95),
            "total_ms": sum(valores),
        }

    # Totales del Proveedor.
    total_llamadas = sum(observacion.uso_proveedor.llamadas for observacion in observaciones)
    total_tokens_entrada = sum(
        observacion.uso_proveedor.tokens_entrada for observacion in observaciones
    )
    total_tokens_salida = sum(
        observacion.uso_proveedor.tokens_salida for observacion in observaciones
    )
    total_costo = _decimal_total(
        [observacion.uso_proveedor.costo_estimado_usd for observacion in observaciones]
    )
    total_latencia_proveedor = sum(
        observacion.uso_proveedor.latencia_ms for observacion in observaciones
    )

    # Latencias individuales por llamada lógica (filas de uso_proveedor).
    latencias_por_llamada: list[float] = []
    latencias_llamada_por_paso: dict[str, list[float]] = {}
    for observacion in observaciones:
        for llamada in observacion.llamadas_proveedor:
            latencias_por_llamada.append(float(llamada.latencia_ms))
            latencias_llamada_por_paso.setdefault(llamada.paso, []).append(
                float(llamada.latencia_ms)
            )
    orden_pasos_llamada = list(PASOS_CANONICOS) + sorted(
        set(latencias_llamada_por_paso) - set(PASOS_CANONICOS)
    )
    por_llamada_paso: dict[str, dict[str, Any]] = {}
    for paso in orden_pasos_llamada:
        valores_llamada = latencias_llamada_por_paso.get(paso)
        if not valores_llamada:
            continue
        por_llamada_paso[paso] = {
            "n": len(valores_llamada),
            "latencia_proveedor_ms_p50": percentil(valores_llamada, 50),
            "latencia_proveedor_ms_p95": percentil(valores_llamada, 95),
            "latencia_proveedor_ms_total": sum(valores_llamada),
        }
    por_llamada: dict[str, Any] = {
        "n": len(latencias_por_llamada),
        "latencia_proveedor_ms_p50": percentil(latencias_por_llamada, 50),
        "latencia_proveedor_ms_p95": percentil(latencias_por_llamada, 95),
        "latencia_proveedor_ms_total": sum(latencias_por_llamada),
        "por_paso": por_llamada_paso,
    }

    # Por Paso según uso_proveedor.por_paso.
    pasos_observados: dict[str, list[tuple[int, int, int, str, int]]] = {}
    for observacion in observaciones:
        for uso_paso in observacion.uso_proveedor.por_paso:
            pasos_observados.setdefault(uso_paso.paso, []).append(
                (
                    uso_paso.llamadas,
                    uso_paso.tokens_entrada,
                    uso_paso.tokens_salida,
                    uso_paso.costo_estimado_usd,
                    uso_paso.latencia_ms,
                )
            )
    orden_pasos = list(PASOS_CANONICOS) + sorted(set(pasos_observados) - set(PASOS_CANONICOS))
    por_paso: dict[str, dict[str, Any]] = {}
    for paso in orden_pasos:
        filas = pasos_observados.get(paso)
        if not filas:
            continue
        llamadas = [fila[0] for fila in filas]
        tokens_entrada = [fila[1] for fila in filas]
        tokens_salida = [fila[2] for fila in filas]
        costos = [fila[3] for fila in filas]
        latencias = [fila[4] for fila in filas]
        datos_paso: dict[str, Any] = {
            "n_legajos": len(filas),
            "llamadas_total": sum(llamadas),
            "llamadas_por_legajo_p50": percentil(llamadas, 50),
            "llamadas_por_legajo_p95": percentil(llamadas, 95),
            "tokens_entrada_total": sum(tokens_entrada),
            "tokens_salida_total": sum(tokens_salida),
            "costo_estimado_usd_total": _decimal_total(costos),
            "latencia_proveedor_ms_total": sum(latencias),
            "latencia_proveedor_ms_p50": percentil([float(x) for x in latencias], 50),
            "latencia_proveedor_ms_p95": percentil([float(x) for x in latencias], 95),
        }
        if es_real:
            errores_paso = sum(
                1 for observacion in observaciones if observacion.paso_fallido == paso
            )
            datos_paso.update(
                {
                    "tokens_entrada_por_legajo_p50": percentil(
                        [float(x) for x in tokens_entrada], 50
                    ),
                    "tokens_entrada_por_legajo_p95": percentil(
                        [float(x) for x in tokens_entrada], 95
                    ),
                    "tokens_salida_por_legajo_p50": percentil(
                        [float(x) for x in tokens_salida], 50
                    ),
                    "tokens_salida_por_legajo_p95": percentil(
                        [float(x) for x in tokens_salida], 95
                    ),
                    "costo_estimado_usd_por_legajo_p50": _percentil_decimal(costos, 50),
                    "costo_estimado_usd_por_legajo_p95": _percentil_decimal(costos, 95),
                    "errores_legajos": errores_paso,
                    "tasa_error": _proporcion(errores_paso, len(observaciones)),
                }
            )
        por_paso[paso] = datos_paso

    # Distribución por Legajo.
    latencias_totales_legajo = [
        float(valor)
        for observacion in observaciones
        if (valor := observacion.latencias_ms.get("total")) is not None
    ]
    llamadas_legajo = [observacion.uso_proveedor.llamadas for observacion in observaciones]
    tokens_entrada_legajo = [
        observacion.uso_proveedor.tokens_entrada for observacion in observaciones
    ]
    tokens_salida_legajo = [
        observacion.uso_proveedor.tokens_salida for observacion in observaciones
    ]
    latencia_proveedor_legajo = [
        float(observacion.uso_proveedor.latencia_ms) for observacion in observaciones
    ]
    costos_legajo = [
        observacion.uso_proveedor.costo_estimado_usd for observacion in observaciones
    ]
    resumen_total: dict[str, Any] = {
        "llamadas_uso_proveedor": total_llamadas,
        "llamadas_adaptador_proveedor": llamadas_adaptador_proveedor,
        "llamadas_adaptador_ocr": llamadas_adaptador_ocr,
        "tokens_entrada": total_tokens_entrada,
        "tokens_salida": total_tokens_salida,
        "costo_estimado_usd": total_costo,
        "latencia_proveedor_ms": total_latencia_proveedor,
    }
    resumen_legajo: dict[str, Any] = {
        "n": len(observaciones),
        "latencia_total_ms_p50": percentil(latencias_totales_legajo, 50),
        "latencia_total_ms_p95": percentil(latencias_totales_legajo, 95),
        "llamadas_p50": percentil(llamadas_legajo, 50),
        "llamadas_p95": percentil(llamadas_legajo, 95),
        "tokens_entrada_total": sum(tokens_entrada_legajo),
        "tokens_salida_total": sum(tokens_salida_legajo),
        "costo_estimado_usd_total": _decimal_total(
            [observacion.uso_proveedor.costo_estimado_usd for observacion in observaciones]
        ),
        "latencia_proveedor_ms_p50": percentil(latencia_proveedor_legajo, 50),
        "latencia_proveedor_ms_p95": percentil(latencia_proveedor_legajo, 95),
    }
    if es_real:
        errores_total = sum(
            1
            for observacion in observaciones
            if observacion.estado_procesamiento == "error_procesamiento"
        )
        resumen_total.update(
            {
                "legajos_error_procesamiento": errores_total,
                "tasa_error_procesamiento": _proporcion(errores_total, len(observaciones)),
                "llamadas_p50": percentil(llamadas_legajo, 50),
                "llamadas_p95": percentil(llamadas_legajo, 95),
                "tokens_entrada_p50": percentil([float(x) for x in tokens_entrada_legajo], 50),
                "tokens_entrada_p95": percentil([float(x) for x in tokens_entrada_legajo], 95),
                "tokens_salida_p50": percentil([float(x) for x in tokens_salida_legajo], 50),
                "tokens_salida_p95": percentil([float(x) for x in tokens_salida_legajo], 95),
                "costo_estimado_usd_p50": _percentil_decimal(costos_legajo, 50),
                "costo_estimado_usd_p95": _percentil_decimal(costos_legajo, 95),
                "latencia_proveedor_ms_p50": percentil(latencia_proveedor_legajo, 50),
                "latencia_proveedor_ms_p95": percentil(latencia_proveedor_legajo, 95),
            }
        )
        resumen_legajo.update(
            {
                "tokens_entrada_p50": percentil([float(x) for x in tokens_entrada_legajo], 50),
                "tokens_entrada_p95": percentil([float(x) for x in tokens_entrada_legajo], 95),
                "tokens_salida_p50": percentil([float(x) for x in tokens_salida_legajo], 50),
                "tokens_salida_p95": percentil([float(x) for x in tokens_salida_legajo], 95),
                "costo_estimado_usd_p50": _percentil_decimal(costos_legajo, 50),
                "costo_estimado_usd_p95": _percentil_decimal(costos_legajo, 95),
            }
        )
    nota = (
        "Con ProveedorOpenCodeGo se reportan el costo y la latencia medidos por el "
        "adaptador (uso_proveedor) y la latencia de pared del arnés; la latencia de "
        "pared incluye red y modelo, no es determinista y depende del host."
        if es_real
        else (
            "Con ProveedorFalso/OcrFalso el uso es simbólico (tokens, costo y latencia "
            "del Proveedor = 0): no aplica costo ni latencia de modelo. Lo medido es el "
            "overhead de pared del pipeline y del arnés sobre TestClient en el host."
        )
    )
    return {
        "metodo_percentil": (
            "interpolación lineal tipo 7: h = (n - 1) * p / 100 sobre valores ordenados"
        ),
        "nota": nota,
        "latencia_pared_por_fase": latencia_pared,
        "total": resumen_total,
        "por_paso": por_paso,
        "por_llamada": por_llamada,
        "por_legajo": resumen_legajo,
    }


# ----------------------------------------------------------- análisis fallas


def _resumen_perturbaciones(
    perturbaciones: Sequence[PerturbacionSimulador | Mapping[str, Any]]
) -> str:
    partes: list[str] = []
    for perturbacion in perturbaciones:
        if isinstance(perturbacion, Mapping):
            tipo = str(perturbacion.get("tipo", ""))
            doc_id = str(perturbacion.get("doc_id", ""))
            campo = perturbacion.get("campo")
            detalle = str(perturbacion.get("detalle", ""))
        else:
            tipo = perturbacion.tipo
            doc_id = perturbacion.doc_id
            campo = perturbacion.campo
            detalle = perturbacion.detalle
        ubicacion = f"{doc_id}.{campo}" if campo else doc_id
        partes.append(f"{tipo} en {ubicacion}: {detalle}")
    return "; ".join(partes)


def generar_analisis_fallas(
    legajos_gt: Sequence[GroundTruth],
    oraculos: Mapping[str, Mapping[str, Any]],
    observaciones: Sequence[LegajoObservado],
    perturbaciones: Sequence[PerturbacionSimulador],
    *,
    es_real: bool = False,
) -> dict[str, Any]:
    """Peores campos/reglas, falsos positivos frecuentes y ejemplos con causa sembrada."""
    campos_todos = [campo for observacion in observaciones for campo in observacion.campos]
    extraccion = resumen_extraccion(campos_todos)
    deteccion = metricas_deteccion(legajos_gt, oraculos, observaciones)

    por_legajo: dict[str, list[PerturbacionSimulador]] = {}
    por_legajo_doc: dict[tuple[str, str], list[PerturbacionSimulador]] = {}
    por_legajo_campo: dict[tuple[str, str, str], list[PerturbacionSimulador]] = {}
    for perturbacion in perturbaciones:
        por_legajo.setdefault(perturbacion.legajo_id, []).append(perturbacion)
        por_legajo_doc.setdefault(
            (perturbacion.legajo_id, perturbacion.doc_id), []
        ).append(perturbacion)
        if perturbacion.campo:
            por_legajo_campo.setdefault(
                (perturbacion.legajo_id, perturbacion.doc_id, perturbacion.campo), []
            ).append(perturbacion)

    # Ejemplos de campos con error.
    ejemplos_campos: list[dict[str, Any]] = []
    for observacion in observaciones:
        docs_obs = {documento.doc_id: documento for documento in observacion.documentos}
        for campo in observacion.campos:
            if _campo_acierto(campo):
                continue
            causas: list[str] = []
            documento = docs_obs.get(campo.doc_id)
            if documento is not None and documento.tipo_pipeline != documento.tipo_gt:
                causas.append(
                    "clasificación errónea simulada: tipo "
                    f"{documento.tipo_gt} -> {documento.tipo_pipeline}"
                )
            for perturbacion in por_legajo_campo.get(
                (campo.legajo_id, campo.doc_id, campo.campo), []
            ):
                causas.append(f"{perturbacion.tipo}: {perturbacion.detalle}")
            if not causas:
                causas.append(
                    "error de extracción del modelo o del Cruce/Confianza "
                    "(corrida real, sin perturbaciones simuladas)"
                    if es_real
                    else "sin perturbación simulada asociada "
                    "(posible causa: Cruce/Extracción del pipeline)"
                )
            ejemplos_campos.append(
                {
                    "legajo_id": campo.legajo_id,
                    "doc_id": campo.doc_id,
                    "campo": campo.campo,
                    "tipo_documento": campo.tipo_documento,
                    "esperado": campo.esperado,
                    "obtenido": campo.obtenido,
                    "confianza": campo.confianza,
                    "origen": campo.origen,
                    "causa_baja": campo.causa_baja,
                    "candidatos": campo.candidatos,
                    "causa": "; ".join(causas),
                }
            )
    ejemplos_campos_total = len(ejemplos_campos)

    # Ejemplos de clasificación incorrecta (tipo o calidad).
    ejemplos_clasificacion: list[dict[str, Any]] = []
    for observacion in observaciones:
        for documento in observacion.documentos:
            if (
                documento.tipo_pipeline == documento.tipo_gt
                and documento.calidad_pipeline == documento.calidad_gt
            ):
                continue
            causas = [
                f"{perturbacion.tipo}: {perturbacion.detalle}"
                for perturbacion in por_legajo_doc.get(
                    (documento.legajo_id, documento.doc_id), []
                )
                if perturbacion.tipo.startswith("clasificacion")
            ]
            ejemplos_clasificacion.append(
                {
                    "legajo_id": documento.legajo_id,
                    "doc_id": documento.doc_id,
                    "tipo_esperado": documento.tipo_gt,
                    "tipo_obtenido": documento.tipo_pipeline,
                    "calidad_esperada": documento.calidad_gt,
                    "calidad_obtenida": documento.calidad_pipeline,
                    "causa": "; ".join(causas)
                    or (
                        "error de clasificación del modelo "
                        "(corrida real, sin perturbaciones simuladas)"
                        if es_real
                        else "sin perturbación de clasificación simulada asociada"
                    ),
                }
            )

    # Ejemplos de reglas: FN y FP contra el oráculo.
    obs_por_legajo = {observacion.legajo_id: observacion for observacion in observaciones}
    ejemplos_fn: list[dict[str, Any]] = []
    for item in deteccion["falsos_negativos"]:
        legajo_id = str(item["legajo_id"])
        regla_id = str(item["regla_id"])
        oraculo = oraculos.get(legajo_id, {})
        explicacion = ""
        for hallazgo in oraculo.get("hallazgos", []):
            if hallazgo.get("regla_id") == regla_id:
                explicacion = str(hallazgo.get("explicacion", ""))
                break
        resumen = _resumen_perturbaciones(por_legajo.get(legajo_id, []))
        ejemplos_fn.append(
            {
                "legajo_id": legajo_id,
                "regla_id": regla_id,
                "esperado": f"Hallazgo no conforme del oráculo: {explicacion}",
                "obtenido": "sin Excepción abierta en el pipeline",
                "causa": resumen
                or (
                    "salida del modelo y reglas del pipeline "
                    "(corrida real, sin perturbaciones simuladas)"
                    if es_real
                    else "sin perturbaciones simuladas en el legajo"
                ),
            }
        )
    ejemplos_fp: list[dict[str, Any]] = []
    for item in deteccion["falsos_positivos"]:
        legajo_id = str(item["legajo_id"])
        regla_id = str(item["regla_id"])
        obs_legajo = obs_por_legajo.get(legajo_id)
        explicacion = ""
        if obs_legajo is not None:
            for hallazgo in obs_legajo.hallazgos:
                if hallazgo.regla_id == regla_id:
                    explicacion = hallazgo.explicacion
                    break
        resumen = _resumen_perturbaciones(por_legajo.get(legajo_id, []))
        ejemplos_fp.append(
            {
                "legajo_id": legajo_id,
                "regla_id": regla_id,
                "esperado": "sin Hallazgo no conforme del oráculo",
                "obtenido": f"Excepción abierta: {explicacion}",
                "causa": resumen
                or (
                    "salida del modelo y reglas del pipeline "
                    "(corrida real, sin perturbaciones simuladas)"
                    if es_real
                    else "sin perturbaciones simuladas en el legajo"
                ),
            }
        )

    errores_procesamiento = [
        {
            "legajo_id": observacion.legajo_id,
            "paso_fallido": observacion.paso_fallido,
            "error_codigo": observacion.error_codigo,
            "causa": _resumen_perturbaciones(por_legajo.get(observacion.legajo_id, []))
            or (
                "error del Proveedor o del pipeline "
                "(corrida real, sin perturbaciones simuladas)"
                if es_real
                else "sin perturbaciones simuladas en el legajo"
            ),
        }
        for observacion in observaciones
        if observacion.estado_procesamiento == "error_procesamiento"
    ]

    # Peores campos (con errores) y peores reglas (con FN o FP).
    peores_campos = []
    for nombre, datos in extraccion["por_campo"].items():
        if datos["aciertos"] >= datos["n"]:
            continue
        peores_campos.append(
            {
                "campo": nombre,
                "tipo_documento": datos["tipo_documento"],
                "n": datos["n"],
                "aciertos": datos["aciertos"],
                "errores": datos["n"] - datos["aciertos"],
                "exactitud": datos["exactitud"],
            }
        )
    peores_campos.sort(
        key=lambda item: (
            item["exactitud"]["valor"] if item["exactitud"]["valor"] is not None else 1.0,
            -int(item["n"]),
            str(item["campo"]),
        )
    )

    peores_reglas = []
    for regla, datos in deteccion["por_regla"].items():
        if datos["fp"] == 0 and datos["fn"] == 0:
            continue
        peores_reglas.append(
            {
                "regla_id": regla,
                "tp": datos["tp"],
                "fp": datos["fp"],
                "fn": datos["fn"],
                "oraculo_positivos": datos["recall"]["n"],
                "precision": datos["precision"],
                "recall": datos["recall"],
            }
        )
    peores_reglas.sort(
        key=lambda item: (
            item["recall"]["valor"] if item["recall"]["valor"] is not None else 2.0,
            -int(item["fp"]),
            str(item["regla_id"]),
        )
    )
    falsos_positivos_frecuentes = sorted(
        (
            {"regla_id": regla, "fp": datos["fp"]}
            for regla, datos in deteccion["por_regla"].items()
            if datos["fp"] > 0
        ),
        key=lambda item: (-int(item["fp"]), str(item["regla_id"])),
    )

    conteo_perturbaciones = Counter(perturbacion.tipo for perturbacion in perturbaciones)
    return {
        "resumen_perturbaciones": {
            "total": len(perturbaciones),
            "por_tipo": {
                tipo: conteo_perturbaciones.get(tipo, 0)
                for tipo in (
                    "clasificacion_tipo",
                    "clasificacion_calidad",
                    "clasificacion_confianza_baja",
                    "campo_omitido",
                    "valor_erroneo",
                    "error_ocr",
                )
            },
        },
        "peores_campos": peores_campos,
        "peores_reglas": peores_reglas,
        "falsos_positivos_frecuentes": falsos_positivos_frecuentes,
        "ejemplos_campos": ejemplos_campos[:20],
        "ejemplos_campos_total": ejemplos_campos_total,
        "ejemplos_clasificacion": ejemplos_clasificacion[:20],
        "ejemplos_reglas_fn": ejemplos_fn[:20],
        "ejemplos_reglas_fp": ejemplos_fp[:20],
        "legajos_error_procesamiento": errores_procesamiento,
    }


# ----------------------------------------------------------- fachada métricas


def calcular_metricas(
    legajos_gt: Sequence[GroundTruth],
    observaciones: Sequence[LegajoObservado],
    perturbaciones: Sequence[PerturbacionSimulador],
    *,
    fecha_emision: date,
    llamadas_adaptador_proveedor: int = 0,
    llamadas_adaptador_ocr: int = 0,
    es_real: bool = False,
) -> dict[str, Any]:
    """Calcula el bloque completo de métricas a partir de Ground truths y observaciones."""
    legajos_ordenados = sorted(legajos_gt, key=lambda gt: gt.legajo_id)
    obs_ordenadas = sorted(observaciones, key=lambda observacion: observacion.legajo_id)
    oraculos = {gt.legajo_id: oraculo_legajo(gt) for gt in legajos_ordenados}

    documentos = [
        documento for observacion in obs_ordenadas for documento in observacion.documentos
    ]
    campos = [campo for observacion in obs_ordenadas for campo in observacion.campos]
    return {
        "oraculo": metricas_oraculo(legajos_ordenados, oraculos),
        "extraccion": resumen_extraccion(campos),
        "clasificacion": resumen_clasificacion(documentos),
        "deteccion": metricas_deteccion(legajos_ordenados, oraculos, obs_ordenadas),
        "flujo": resumen_flujo(
            {o.legajo_id: o.estado_procesamiento for o in obs_ordenadas},
            {o.legajo_id: o.excepciones_abiertas for o in obs_ordenadas},
            {legajo_id: set(oraculo["no_conformes"]) for legajo_id, oraculo in oraculos.items()},
            pares_inyectados(legajos_ordenados),
        ),
        "documento_generado": resumen_documento_generado(obs_ordenadas, fecha_emision),
        "costo_latencia": resumen_costo_latencia(
            obs_ordenadas,
            llamadas_adaptador_proveedor=llamadas_adaptador_proveedor,
            llamadas_adaptador_ocr=llamadas_adaptador_ocr,
            es_real=es_real,
        ),
        "analisis_fallas": generar_analisis_fallas(
            legajos_ordenados, oraculos, obs_ordenadas, perturbaciones, es_real=es_real
        ),
    }


__all__ = [
    "CLASES_CALIDAD",
    "CLASES_TIPO",
    "PASOS_CANONICOS",
    "Z_WILSON_95",
    "CampoObservado",
    "ContratoObservado",
    "DocumentoObservado",
    "HallazgoObservado",
    "LegajoObservado",
    "LlamadaObservada",
    "UsoObservado",
    "UsoPasoObservado",
    "calcular_metricas",
    "comparar_contrato",
    "comparar_deteccion",
    "construir_golden_contrato",
    "evaluar_texto_contrato",
    "f1_tokens_texto",
    "generar_analisis_fallas",
    "hechos_desde_ground_truth",
    "matriz_confusion",
    "metricas_deteccion",
    "metricas_oraculo",
    "normalizar_texto_campo",
    "oraculo_legajo",
    "pares_inyectados",
    "percentil",
    "resumen_clasificacion",
    "resumen_costo_latencia",
    "resumen_documento_generado",
    "resumen_extraccion",
    "resumen_flujo",
    "tokens_texto",
    "wilson_interval",
]
