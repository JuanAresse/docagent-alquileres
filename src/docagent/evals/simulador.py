"""Simulador determinista de la Evaluación (ProveedorFalso + OcrFalso en modo evaluación).

A partir del Ground truth de cada legajo construye:

- ``fixtures`` de ``ProveedorFalso`` (clave = SHA-256 de cada Documento):
  clasificación con el tipo/calidad del GT y confianza ``alta``, perturbada con
  probabilidad ``tasa_error_clasificacion`` (cambia el tipo, la calidad o baja
  la confianza); extracción con los campos canónicos del GT y su Evidencia
  ``{pagina, fragmento}`` tomada de ``evidencias[doc_id][campo]``. Cada campo
  puede omitirse (``tasa_campo_omitido``) o, si no se omitió, alterarse de
  forma determinista conservando la Evidencia GT (``tasa_valor_erroneo``). Los
  documentos ``otro`` no tienen extracción (``extraccion=None``).
- ``fixtures`` de ``OcrFalso``: texto OCR por página con las mismas etiquetas
  visibles que leen los parsers del pipeline y los fragmentos visibles del GT;
  cada campo puede corromperse con probabilidad ``tasa_error_ocr`` (se cambia
  un dígito o una letra del texto visible de forma normalizable y distinta del
  GT) para provocar discrepancia o evidencia no verificable en el Cruce.

Cada decisión usa un ``random.Random`` derivado de SHA-256 de
``(semilla, sha256, etiqueta)``, así que es reproducible con la misma semilla e
independiente del orden de entrada y de las demás decisiones. Cada
perturbación aplicada queda registrada en ``perturbaciones`` para el análisis
de fallas y se declara en el reporte.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from docagent.dataset import GroundTruth
from docagent.dominio import CalidadDocumento, Confianza, TipoDocumento
from docagent.extraccion.campos import CAMPOS_TEXTO, campos_de_tipo, normalizar_valor
from docagent.ocr import OcrFalso, PaginaOcr, TextoPorPagina
from docagent.proveedores import (
    CampoPropuesto,
    EvidenciaPropuesta,
    FixtureDocumento,
    PropuestaClasificacion,
    PropuestaExtraccion,
    ProveedorFalso,
)

VERSION_SIMULADOR = "simulador@1"
SEMILLA_POR_DEFECTO = 20261222
TASA_ERROR_CLASIFICACION_POR_DEFECTO = 0.05
TASA_CAMPO_OMITIDO_POR_DEFECTO = 0.05
TASA_VALOR_ERRONEO_POR_DEFECTO = 0.05
TASA_ERROR_OCR_POR_DEFECTO = 0.05

TIPOS_DOCUMENTO: tuple[str, ...] = tuple(tipo.value for tipo in TipoDocumento)
CALIDADES_DOCUMENTO: tuple[str, ...] = tuple(calidad.value for calidad in CalidadDocumento)

TipoPerturbacion = Literal[
    "clasificacion_tipo",
    "clasificacion_calidad",
    "clasificacion_confianza_baja",
    "campo_omitido",
    "valor_erroneo",
    "error_ocr",
]

TIPOS_PERTURBACION: tuple[TipoPerturbacion, ...] = (
    "clasificacion_tipo",
    "clasificacion_calidad",
    "clasificacion_confianza_baja",
    "campo_omitido",
    "valor_erroneo",
    "error_ocr",
)

# Etiquetas visibles que leen los parsers OCR del pipeline
# (``docagent.extraccion.parsers_ocr``), alineadas con ``dataset/pdf.py``.
ETIQUETAS_OCR: dict[str, str] = {
    "numero_dni": "N° DE DOCUMENTO",
    "apellidos": "APELLIDOS",
    "nombres": "NOMBRES",
    "fecha_nacimiento": "FECHA DE NACIMIENTO",
    "fecha_vencimiento": "FECHA DE VENCIMIENTO",
    "domicilio": "DOMICILIO",
    "empleador": "EMPLEADOR",
    "trabajador_nombre": "TRABAJADOR",
    "trabajador_cuil": "CUIL",
    "fecha_ingreso": "FECHA DE INGRESO",
    "fecha_emision": "FECHA DE EMISIÓN",
    "ingreso_neto": "INGRESO NETO",
    "locador_nombre": "LOCADOR",
    "locatario_nombre": "LOCATARIO",
    "inmueble_domicilio": "DOMICILIO DEL INMUEBLE",
    "monto_alquiler": "MONTO DEL ALQUILER",
    "moneda": "MONEDA",
    "fecha_inicio": "FECHA DE INICIO",
    "fecha_fin": "FECHA DE FIN",
    "fecha_firma": "FECHA DE FIRMA",
    "ingreso_declarado": "INGRESO DECLARADO",
}

TITULOS_OCR: dict[str, str] = {
    "dni": "DOCUMENTO NACIONAL DE IDENTIDAD",
    "recibo_sueldo": "RECIBO DE SUELDO",
    "contrato_alquiler": "CONTRATO DE ALQUILER",
    "otro": "DOCUMENTO EXTRA",
}

CAMPOS_FECHA: frozenset[str] = frozenset(
    {
        "fecha_nacimiento",
        "fecha_vencimiento",
        "fecha_ingreso",
        "fecha_emision",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
    }
)
CAMPOS_MONTO: frozenset[str] = frozenset(
    {"ingreso_neto", "monto_alquiler", "ingreso_declarado"}
)
CAMPOS_DIGITOS: frozenset[str] = frozenset({"numero_dni", "trabajador_cuil"})

_INCREMENTO_MONTO = Decimal("111.11")


class ConfigSimulador(BaseModel):
    """Configuración versionada del simulador determinista de evaluación.

    Defaults documentados: semilla fija ``20261222`` y tasas moderadas del 5 %
    por decisión. La semilla y las tasas se registran en el JSON crudo y en el
    reporte.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = VERSION_SIMULADOR
    semilla: int = SEMILLA_POR_DEFECTO
    tasa_error_clasificacion: float = Field(
        default=TASA_ERROR_CLASIFICACION_POR_DEFECTO, ge=0.0, le=1.0, allow_inf_nan=False
    )
    tasa_campo_omitido: float = Field(
        default=TASA_CAMPO_OMITIDO_POR_DEFECTO, ge=0.0, le=1.0, allow_inf_nan=False
    )
    tasa_valor_erroneo: float = Field(
        default=TASA_VALOR_ERRONEO_POR_DEFECTO, ge=0.0, le=1.0, allow_inf_nan=False
    )
    tasa_error_ocr: float = Field(
        default=TASA_ERROR_OCR_POR_DEFECTO, ge=0.0, le=1.0, allow_inf_nan=False
    )


class PerturbacionSimulador(BaseModel):
    """Perturbación sembrada aplicada a un Documento o campo (trazabilidad)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    doc_id: str
    sha256: str
    tipo: TipoPerturbacion
    campo: str | None = None
    detalle: str


class FixturesSimuladas(BaseModel):
    """Fixtures generados para el ProveedorFalso y el OcrFalso de una corrida."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    config: ConfigSimulador
    proveedor: dict[str, FixtureDocumento]
    ocr: dict[str, TextoPorPagina]
    perturbaciones: list[PerturbacionSimulador]

    @property
    def conteos_perturbaciones(self) -> dict[str, int]:
        """Cantidad de perturbaciones por tipo (incluye los tipos con 0)."""
        conteo = Counter(perturbacion.tipo for perturbacion in self.perturbaciones)
        return {tipo: conteo.get(tipo, 0) for tipo in TIPOS_PERTURBACION}

    def crear_proveedor(self) -> ProveedorFalso:
        return ProveedorFalso(fixtures=self.proveedor)

    def crear_ocr(self) -> OcrFalso:
        return OcrFalso(fixtures=self.ocr)


def _rng(semilla: int, *partes: str) -> random.Random:
    material = ":".join([str(semilla), *partes]).encode("utf-8")
    return random.Random(int.from_bytes(hashlib.sha256(material).digest(), "big"))


def _campos_ordenados(tipo: TipoDocumento, presentes: Sequence[str]) -> list[str]:
    catalogo = campos_de_tipo(tipo)
    conjunto = set(presentes)
    ordenados = [campo for campo in catalogo if campo in conjunto]
    # Cualquier campo fuera del catálogo (no ocurre en el dataset) va ordenado al final.
    ordenados.extend(sorted(conjunto - set(catalogo)))
    return ordenados


def construir_texto_ocr(
    gt: GroundTruth,
    doc_id: str,
    fragmentos: Mapping[str, str] | None = None,
) -> str:
    """Texto OCR legible por ``parsers_ocr`` para un Documento del Ground truth.

    Usa una línea de título y una línea ``ETIQUETA: fragmento visible`` por
    campo presente en ``gt.campos[doc_id]`` (el fragmento del GT o el indicado
    en ``fragmentos``). Los documentos ``otro`` solo llevan el título.
    """
    documento = next((doc for doc in gt.documentos if doc.doc_id == doc_id), None)
    if documento is None:
        raise ValueError(f"El documento {doc_id!r} no existe en el legajo {gt.legajo_id!r}.")
    tipo = TipoDocumento(documento.tipo)
    lineas = [f"{TITULOS_OCR[tipo.value]} — MUESTRA SINTÉTICA — SIN VALIDEZ"]
    if tipo is TipoDocumento.OTRO:
        return "\n".join(lineas)
    campos = gt.campos.get(doc_id, {})
    evidencias = gt.evidencias.get(doc_id, {})
    for campo in _campos_ordenados(tipo, list(campos)):
        if fragmentos is not None and campo in fragmentos:
            visible = fragmentos[campo]
        elif campo in evidencias:
            visible = evidencias[campo].fragmento
        else:
            visible = campos[campo]
        lineas.append(f"{ETIQUETAS_OCR[campo]}: {visible}")
    return "\n".join(lineas)


def perturbar_valor(campo: str, valor: str) -> str:
    """Altera un valor canónico de forma determinista y normalizable."""
    if campo in CAMPOS_DIGITOS:
        digitos = list(valor)
        digitos[0] = str((int(digitos[0]) + 1) % 10)
        return "".join(digitos)
    if campo in CAMPOS_FECHA:
        fecha = date.fromisoformat(valor) + timedelta(days=1)
        return fecha.isoformat()
    if campo in CAMPOS_MONTO:
        monto = (Decimal(valor) + _INCREMENTO_MONTO).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return f"{monto:.2f}"
    if campo == "moneda":
        return "USD" if valor != "USD" else "EUR"
    if campo in CAMPOS_TEXTO:
        return f"{valor} Equivocado"
    # Campo futuro fuera del catálogo: si tiene dígitos se cambia uno.
    for indice, caracter in enumerate(valor):
        if caracter.isdigit():
            return valor[:indice] + str((int(caracter) + 1) % 10) + valor[indice + 1 :]
    return f"{valor} X"


def corromper_fragmento(campo: str, fragmento: str) -> str:
    """Corrompe de forma determinista el texto visible de un campo.

    Intenta cambiar un dígito (de izquierda a derecha) por el siguiente módulo
    10; si el resultado no normaliza o no difiere del original, prueba cambiar
    una letra por ``X`` (o ``Z`` si ya era ``X``) conservando mayúsculas. Lanza
    ``ValueError`` si no encuentra una corrupción normalizable y distinta.
    """
    original = normalizar_valor(campo, fragmento)
    for indice, caracter in enumerate(fragmento):
        if not caracter.isdigit():
            continue
        reemplazo = str((int(caracter) + 1) % 10)
        candidato = fragmento[:indice] + reemplazo + fragmento[indice + 1 :]
        normalizado = normalizar_valor(campo, candidato)
        if normalizado is not None and (original is None or normalizado != original):
            return candidato
    for indice, caracter in enumerate(fragmento):
        if not caracter.isalpha():
            continue
        base = "X" if caracter.lower() != "x" else "Z"
        reemplazo = base.upper() if caracter.isupper() else base.lower()
        candidato = fragmento[:indice] + reemplazo + fragmento[indice + 1 :]
        normalizado = normalizar_valor(campo, candidato)
        if normalizado is not None and (original is None or normalizado != original):
            return candidato
    raise ValueError(
        f"No se pudo corromper de forma normalizable el fragmento del campo {campo!r}."
    )


class Simulador:
    """Construye fixtures y perturbaciones sembradas a partir de Ground truths."""

    def __init__(self, config: ConfigSimulador | None = None) -> None:
        self._config = config if config is not None else ConfigSimulador()

    @property
    def config(self) -> ConfigSimulador:
        return self._config

    def construir(self, legajos: Sequence[GroundTruth]) -> FixturesSimuladas:
        config = self._config
        proveedor: dict[str, FixtureDocumento] = {}
        ocr: dict[str, TextoPorPagina] = {}
        perturbaciones: list[PerturbacionSimulador] = []
        legajos_vistos: set[str] = set()

        for gt in sorted(legajos, key=lambda item: item.legajo_id):
            if gt.legajo_id in legajos_vistos:
                raise ValueError(f"Legajo duplicado en la entrada del simulador: {gt.legajo_id!r}.")
            legajos_vistos.add(gt.legajo_id)
            for documento in sorted(gt.documentos, key=lambda item: item.doc_id):
                fixture, texto, nuevas = self._simular_documento(gt, documento)
                existente = proveedor.get(documento.sha256)
                if existente is not None and (
                    existente != fixture or ocr[documento.sha256] != texto
                ):
                    raise ValueError(
                        "Dos legajos comparten el mismo SHA-256 con Ground truth incompatible: "
                        f"{documento.sha256}."
                    )
                proveedor[documento.sha256] = fixture
                ocr[documento.sha256] = texto
                perturbaciones.extend(nuevas)

        perturbaciones.sort(
            key=lambda item: (item.legajo_id, item.doc_id, item.tipo, item.campo or "")
        )
        return FixturesSimuladas(
            config=config,
            proveedor=proveedor,
            ocr=ocr,
            perturbaciones=perturbaciones,
        )

    # ------------------------------------------------------------- internos

    def _simular_documento(
        self, gt: GroundTruth, documento: object
    ) -> tuple[FixtureDocumento, TextoPorPagina, list[PerturbacionSimulador]]:
        from docagent.dataset.modelos import DocumentoGT

        if not isinstance(documento, DocumentoGT):  # pragma: no cover - defensivo
            raise TypeError("documento debe ser DocumentoGT")
        config = self._config
        sha = documento.sha256
        doc_id = documento.doc_id
        legajo_id = gt.legajo_id
        tipo_gt = TipoDocumento(documento.tipo)
        perturbaciones: list[PerturbacionSimulador] = []

        # 1) Clasificación.
        tipo: str = documento.tipo
        calidad: str = documento.calidad
        confianza = Confianza.ALTA
        rng_cls = _rng(config.semilla, sha, "clasificacion")
        if rng_cls.random() < config.tasa_error_clasificacion:
            variante = rng_cls.choice(("tipo", "calidad", "confianza_baja"))
            if variante == "tipo":
                alternativas = [candidato for candidato in TIPOS_DOCUMENTO if candidato != tipo]
                nuevo_tipo = rng_cls.choice(alternativas)
                perturbaciones.append(
                    PerturbacionSimulador(
                        legajo_id=legajo_id,
                        doc_id=doc_id,
                        sha256=sha,
                        tipo="clasificacion_tipo",
                        detalle=f"tipo {tipo} -> {nuevo_tipo}",
                    )
                )
                tipo = nuevo_tipo
            elif variante == "calidad":
                alternativas = [
                    candidato for candidato in CALIDADES_DOCUMENTO if candidato != calidad
                ]
                nueva_calidad = rng_cls.choice(alternativas)
                perturbaciones.append(
                    PerturbacionSimulador(
                        legajo_id=legajo_id,
                        doc_id=doc_id,
                        sha256=sha,
                        tipo="clasificacion_calidad",
                        detalle=f"calidad {calidad} -> {nueva_calidad}",
                    )
                )
                calidad = nueva_calidad
            else:
                confianza = Confianza.BAJA
                perturbaciones.append(
                    PerturbacionSimulador(
                        legajo_id=legajo_id,
                        doc_id=doc_id,
                        sha256=sha,
                        tipo="clasificacion_confianza_baja",
                        detalle="confianza alta -> baja",
                    )
                )

        # 2) Extracción y texto OCR por campo (los documentos otro no tienen extracción).
        extraccion: PropuestaExtraccion | None = None
        fragmentos_ocr: dict[str, str] = {}
        if tipo_gt is not TipoDocumento.OTRO:
            campos_gt = gt.campos.get(doc_id, {})
            evidencias_gt = gt.evidencias.get(doc_id, {})
            campos_propuestos: dict[str, CampoPropuesto] = {}
            for campo in _campos_ordenados(tipo_gt, list(campos_gt)):
                valor_gt = campos_gt[campo]
                evidencia_gt = evidencias_gt.get(campo)
                pagina = evidencia_gt.pagina if evidencia_gt is not None else 1
                fragmento_gt = (
                    evidencia_gt.fragmento
                    if evidencia_gt is not None
                    else valor_gt
                )
                rng_campo = _rng(config.semilla, sha, "campo", campo)
                omitido = rng_campo.random() < config.tasa_campo_omitido
                if omitido:
                    perturbaciones.append(
                        PerturbacionSimulador(
                            legajo_id=legajo_id,
                            doc_id=doc_id,
                            sha256=sha,
                            tipo="campo_omitido",
                            campo=campo,
                            detalle=(
                                f"campo {campo} omitido de la extracción del Proveedor "
                                "(el OCR conserva el valor salvo error_ocr)"
                            ),
                        )
                    )
                else:
                    valor = valor_gt
                    if rng_campo.random() < config.tasa_valor_erroneo:
                        valor = perturbar_valor(campo, valor_gt)
                        perturbaciones.append(
                            PerturbacionSimulador(
                                legajo_id=legajo_id,
                                doc_id=doc_id,
                                sha256=sha,
                                tipo="valor_erroneo",
                                campo=campo,
                                detalle=(
                                    f"campo {campo}: valor {valor_gt} -> {valor} "
                                    "(evidencia GT conservada)"
                                ),
                            )
                        )
                    campos_propuestos[campo] = CampoPropuesto(
                        valor=valor,
                        evidencia=EvidenciaPropuesta(
                            pagina=pagina,
                            fragmento=fragmento_gt,
                        ),
                    )

                visible = fragmento_gt
                rng_ocr = _rng(config.semilla, sha, "ocr", campo)
                if rng_ocr.random() < config.tasa_error_ocr:
                    visible = corromper_fragmento(campo, fragmento_gt)
                    perturbaciones.append(
                        PerturbacionSimulador(
                            legajo_id=legajo_id,
                            doc_id=doc_id,
                            sha256=sha,
                            tipo="error_ocr",
                            campo=campo,
                            detalle=f"campo {campo}: texto OCR {fragmento_gt} -> {visible}",
                        )
                    )
                fragmentos_ocr[campo] = visible
            extraccion = PropuestaExtraccion(campos=campos_propuestos)

        fixture = FixtureDocumento(
            clasificacion=PropuestaClasificacion(
                tipo=TipoDocumento(tipo),
                calidad=CalidadDocumento(calidad),
                confianza=confianza,
            ),
            extraccion=extraccion,
        )
        texto = construir_texto_ocr(
            gt,
            doc_id,
            fragmentos_ocr if tipo_gt is not TipoDocumento.OTRO else None,
        )
        texto_por_pagina = TextoPorPagina(paginas=[PaginaOcr(numero=1, texto=texto)])
        return fixture, texto_por_pagina, perturbaciones


def construir_fixtures(
    legajos: Sequence[GroundTruth], config: ConfigSimulador | None = None
) -> FixturesSimuladas:
    """Atajo: ``Simulador(config).construir(legajos)``."""
    return Simulador(config).construir(legajos)


__all__ = [
    "CALIDADES_DOCUMENTO",
    "ETIQUETAS_OCR",
    "SEMILLA_POR_DEFECTO",
    "TASA_CAMPO_OMITIDO_POR_DEFECTO",
    "TASA_ERROR_CLASIFICACION_POR_DEFECTO",
    "TASA_ERROR_OCR_POR_DEFECTO",
    "TASA_VALOR_ERRONEO_POR_DEFECTO",
    "TIPOS_DOCUMENTO",
    "TIPOS_PERTURBACION",
    "TITULOS_OCR",
    "VERSION_SIMULADOR",
    "ConfigSimulador",
    "FixturesSimuladas",
    "PerturbacionSimulador",
    "Simulador",
    "construir_fixtures",
    "construir_texto_ocr",
    "corromper_fragmento",
    "perturbar_valor",
]
