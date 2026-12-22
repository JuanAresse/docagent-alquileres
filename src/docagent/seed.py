"""Seed de demo de DocAgent: fixtures JSON y Legajos semilla sintéticos.

``docagent seed`` (o ``make seed`` contra el stack) crea en la base configurada
un conjunto de **Legajos** de demostración a partir del Dataset sintético
versionado (``data/sintetico/v1``) usando solo ``ProveedorFalso``/``OcrFalso``
(sin red ni clave) y escribe los fixtures JSON que la app en ejecución lee
(``DOCAGENT_FIXTURES_FALSO``/``DOCAGENT_FIXTURES_OCR``; por defecto
``<DOCAGENT_DATA_DIR>/demo/fixtures_falso.json`` y
``fixtures_ocr.json``):

- ``demo-limpio`` (origen ``dev-001``): limpio, termina
  ``listo_para_aprobacion``.
- ``demo-discrepancia`` (origen ``dev-002``): el fixture del Proveedor altera
  ``ingreso_neto`` del recibo (+2 %) mientras el OCR conserva el valor del
  Ground truth; termina ``requiere_revision`` con una Excepción
  ``R10_confianza_minima`` de causa ``discrepancia_fuentes`` y candidatos.
- ``demo-regla-negocio`` (origen ``dev-019``): extraído fielmente del Ground
  truth, cuyas inconsistencias inyectadas (``R02``, ``R04`` y ``R05``) abren
  Excepciones; termina ``requiere_revision``.
- ``demo-documento-otro`` (origen ``dev-017``): incluye un documento extra
  ``otro`` (``C03_documento_fuera_de_paquete``) y las inconsistencias
  inyectadas en su Ground truth; termina ``requiere_revision``.

Los fixtures se generan para **todos** los legajos ``dev`` del dataset (no solo
los semilla): clasificación con tipo/calidad/confianza alta, extracción con los
campos canónicos del Ground truth y su Evidencia ``{pagina, fragmento}``, y
texto OCR por página con etiquetas que los parsers existentes leen. Además
``dev-002`` y ``dev-003`` llevan la alteración de ingreso descrita (``dev-003``
es el legajo que sube el smoke E2E; ``dev-004`` queda limpio para el smoke).

Idempotencia: los Legajos semilla usan identificadores deterministas; si ya
existen no se vuelven a recibir (y si quedaron a medio procesar se reanuda su
pipeline). Los JSON se escriben de forma atómica y con contenido determinista
(claves ordenadas), así que correr ``docagent seed`` dos veces no duplica
Legajos ni archivos ni cambia los fixtures.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from docagent.auditoria import Auditoria
from docagent.config import Settings
from docagent.dataset import SALIDA_POR_DEFECTO, GroundTruth, cargar_ground_truth
from docagent.db import BaseDatos, crear_base_datos
from docagent.dominio import (
    ErrorNoEncontrado,
    EstadoLegajo,
    TipoDocumento,
)
from docagent.extraccion.campos import campos_de_tipo
from docagent.ingreso import (
    ArchivoEntrante,
    obtener_legajo,
    recibir_legajo,
)
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.proveedores import ProveedorFalso
from docagent.reloj import Reloj, reloj_utc
from docagent.verificacion.repositorio import obtener_excepciones_abiertas

DATASET_POR_DEFECTO = Path(SALIDA_POR_DEFECTO)
CARPETA_FIXTURES = "demo"
NOMBRE_FIXTURES_FALSO = "fixtures_falso.json"
NOMBRE_FIXTURES_OCR = "fixtures_ocr.json"

FACTOR_DISCREPANCIA_INGRESO = Decimal("1.02")

# Etiquetas visibles por tipo de campo; los parsers OCR las pliegan sin acentos
# ni mayúsculas y leen ``Etiqueta: valor visible``.
ETIQUETAS_OCR: dict[TipoDocumento, dict[str, str]] = {
    TipoDocumento.DNI: {
        "numero_dni": "N° de documento",
        "apellidos": "Apellidos",
        "nombres": "Nombres",
        "fecha_nacimiento": "Fecha de nacimiento",
        "fecha_vencimiento": "Fecha de vencimiento",
        "domicilio": "Domicilio",
    },
    TipoDocumento.RECIBO_SUELDO: {
        "empleador": "Empleador",
        "trabajador_nombre": "Trabajador",
        "trabajador_cuil": "CUIL",
        "fecha_ingreso": "Fecha de ingreso",
        "fecha_emision": "Fecha de emisión",
        "ingreso_neto": "Ingreso neto",
    },
    TipoDocumento.CONTRATO_ALQUILER: {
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
    TipoDocumento.OTRO: {},
}


@dataclass(frozen=True)
class CasoDemo:
    """Legajo semilla de demo derivado de un legajo del split ``dev``."""

    legajo_id: str
    origen: str
    descripcion: str


CASOS_DEMO: tuple[CasoDemo, ...] = (
    CasoDemo(
        legajo_id="demo-limpio",
        origen="dev-001",
        descripcion="Legajo limpio: queda listo_para_aprobacion, sin Excepciones.",
    ),
    CasoDemo(
        legajo_id="demo-discrepancia",
        origen="dev-002",
        descripcion=(
            "Discrepancia de fuentes (R10_confianza_minima, discrepancia_fuentes): "
            "el ProveedorFalso lee ingreso_neto +2 % y el OCR conserva el Ground truth."
        ),
    ),
    CasoDemo(
        legajo_id="demo-regla-negocio",
        origen="dev-019",
        descripcion=(
            "Reglas de negocio inyectadas en el Ground truth (R02, R04, R05): "
            "requiere_revision."
        ),
    ),
    CasoDemo(
        legajo_id="demo-documento-otro",
        origen="dev-017",
        descripcion=(
            "Documento extra otro (C03_documento_fuera_de_paquete) y reglas de negocio "
            "inyectadas en el Ground truth: requiere_revision."
        ),
    ),
)

# Legajos del dataset que el smoke E2E sube por API (fixtures ya generados):
# dev-003 tiene la discrepancia de ingreso y dev-004 es limpio.
LEGAJOS_SMOKE: tuple[str, ...] = ("dev-003", "dev-004")

_FACTORES_DISCREPANCIA: dict[str, Decimal] = {
    "dev-002": FACTOR_DISCREPANCIA_INGRESO,
    "dev-003": FACTOR_DISCREPANCIA_INGRESO,
}

_ESTADOS_A_PROCESAR: frozenset[EstadoLegajo] = frozenset(
    {
        EstadoLegajo.INGRESADO,
        EstadoLegajo.EN_PROCESAMIENTO,
        EstadoLegajo.ERROR_PROCESAMIENTO,
    }
)


@dataclass(frozen=True)
class FixturesDemo:
    """Fixtures listos para ``ProveedorFalso`` y ``OcrFalso`` (clave SHA-256)."""

    proveedor: dict[str, dict[str, Any]]
    ocr: dict[str, dict[str, Any]]

    @property
    def documentos(self) -> int:
        return len(self.proveedor)


@dataclass(frozen=True)
class LegajoDemo:
    """Resultado del seed para un Legajo semilla."""

    legajo_id: str
    origen: str
    estado: EstadoLegajo
    excepciones_abiertas: int
    creado: bool
    descripcion: str

    def como_dict(self) -> dict[str, Any]:
        return {
            "id": self.legajo_id,
            "origen": self.origen,
            "estado": self.estado.value,
            "excepciones_abiertas": self.excepciones_abiertas,
            "creado": self.creado,
            "descripcion": self.descripcion,
        }


@dataclass(frozen=True)
class ResultadoSeed:
    """Resumen JSON-serializable de ``sembrar_demo``."""

    dataset: str
    fixtures_falso: Path
    fixtures_ocr: Path
    documentos_con_fixture: int
    legajos: tuple[LegajoDemo, ...]

    def como_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "fixtures_falso": str(self.fixtures_falso),
            "fixtures_ocr": str(self.fixtures_ocr),
            "documentos_con_fixture": self.documentos_con_fixture,
            "legajos": [legajo.como_dict() for legajo in self.legajos],
        }


def _leer_gt(dataset_dir: Path, origen: str) -> GroundTruth:
    ruta = dataset_dir / "dev" / origen / "ground_truth.json"
    if not ruta.is_file():
        raise FileNotFoundError(
            f"No se encontró el Ground truth de '{origen}' en '{ruta}'. "
            "Verificá el dataset sintético versionado (data/sintetico/v1)."
        )
    return cargar_ground_truth(ruta)


def _alteraciones_para(origen: str, gt: GroundTruth) -> dict[tuple[str, str], str]:
    factor = _FACTORES_DISCREPANCIA.get(origen)
    if factor is None:
        return {}
    campos_recibo = gt.campos.get("recibo", {})
    if "ingreso_neto" not in campos_recibo:
        raise ValueError(f"El legajo {origen} no tiene ingreso_neto de recibo para alterar.")
    original = Decimal(str(campos_recibo["ingreso_neto"]))
    alterado = (original * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if alterado == original:
        raise ValueError(f"La alteración de ingreso de {origen} no cambió el valor.")
    return {("recibo", "ingreso_neto"): f"{alterado:.2f}"}


def _fixtures_de_gt(
    gt: GroundTruth, *, alteraciones: Mapping[tuple[str, str], str]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Deriva fixture de ProveedorFalso y de OcrFalso desde un Ground truth."""
    proveedor: dict[str, dict[str, Any]] = {}
    ocr: dict[str, dict[str, Any]] = {}
    for doc in gt.documentos:
        sha = doc.sha256
        doc_id = doc.doc_id
        tipo = TipoDocumento(doc.tipo)
        fixture: dict[str, Any] = {
            "clasificacion": {
                "tipo": tipo.value,
                "calidad": doc.calidad,
                "confianza": "alta",
            }
        }
        texto = ""
        if tipo is not TipoDocumento.OTRO:
            campos_gt: dict[str, str] = dict(gt.campos.get(doc_id, {}))
            evidencias_gt = gt.evidencias.get(doc_id, {})
            etiquetas = ETIQUETAS_OCR[tipo]
            campos_fixture: dict[str, dict[str, Any]] = {}
            lineas: list[str] = []
            for campo in campos_de_tipo(tipo):
                if campo not in campos_gt:
                    continue
                evidencia_gt = evidencias_gt.get(campo)
                if evidencia_gt is None:
                    pagina = 1
                    fragmento = campos_gt[campo]
                else:
                    pagina = evidencia_gt.pagina
                    fragmento = evidencia_gt.fragmento
                valor = alteraciones.get((doc_id, campo), campos_gt[campo])
                campos_fixture[campo] = {
                    "valor": valor,
                    "evidencia": {"pagina": pagina, "fragmento": fragmento},
                }
                etiqueta = etiquetas[campo]
                lineas.append(f"{etiqueta}: {fragmento}")
            fixture["extraccion"] = {"campos": campos_fixture}
            texto = "\n".join(lineas)
        proveedor[sha] = fixture
        ocr[sha] = {
            "paginas": [
                {"numero": 1, "texto": texto, "ancho": 800, "alto": 1130},
            ]
        }
    return proveedor, ocr


def construir_fixtures(dataset_dir: Path) -> FixturesDemo:
    """Genera fixtures de ProveedorFalso y OcrFalso para todos los legajos ``dev``."""
    dev_dir = dataset_dir / "dev"
    rutas_gt = sorted(dev_dir.glob("*/ground_truth.json")) if dev_dir.is_dir() else []
    if not rutas_gt:
        raise FileNotFoundError(
            f"No se encontró el split 'dev' del Dataset sintético en '{dev_dir}'."
        )
    proveedor: dict[str, dict[str, Any]] = {}
    ocr: dict[str, dict[str, Any]] = {}
    for ruta in rutas_gt:
        gt = _leer_gt(dataset_dir, ruta.parent.name)
        origen = gt.legajo_id
        if origen != ruta.parent.name:
            raise ValueError(
                f"El Ground truth de '{ruta.parent.name}' declara legajo_id '{origen}'."
            )
        if gt.split != "dev":
            raise ValueError(f"El legajo '{origen}' no pertenece al split dev.")
        prov_legajo, ocr_legajo = _fixtures_de_gt(
            gt, alteraciones=_alteraciones_para(origen, gt)
        )
        for sha, fixture in prov_legajo.items():
            existente = proveedor.get(sha)
            if existente is not None and existente != fixture:
                raise ValueError(
                    f"El documento {sha[:12]}… tiene fixtures en conflicto entre legajos dev."
                )
            proveedor[sha] = fixture
        for sha, texto_ocr in ocr_legajo.items():
            existente_ocr = ocr.get(sha)
            if existente_ocr is not None and existente_ocr != texto_ocr:
                raise ValueError(
                    f"El documento {sha[:12]}… tiene fixtures OCR en conflicto entre "
                    "legajos dev."
                )
            ocr[sha] = texto_ocr
    return FixturesDemo(proveedor=proveedor, ocr=ocr)


def rutas_fixtures(settings: Settings) -> tuple[Path, Path]:
    """Rutas de los JSON de fixtures: las configuradas o ``<DATA_DIR>/demo/...``."""
    ruta_falso = (
        Path(settings.fixtures_falso)
        if settings.fixtures_falso is not None
        else Path(settings.data_dir) / CARPETA_FIXTURES / NOMBRE_FIXTURES_FALSO
    )
    ruta_ocr = (
        Path(settings.fixtures_ocr)
        if settings.fixtures_ocr is not None
        else Path(settings.data_dir) / CARPETA_FIXTURES / NOMBRE_FIXTURES_OCR
    )
    return ruta_falso, ruta_ocr


def _escribir_json_atomico(ruta: Path, datos: Mapping[str, Any]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = json.dumps(datos, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    descriptor, ruta_temporal = tempfile.mkstemp(
        prefix=f".{ruta.name}.", suffix=".tmp", dir=ruta.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as archivo:
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(ruta_temporal, ruta)
    except BaseException:
        with suppress(OSError):
            os.unlink(ruta_temporal)
        raise


def _sembrar_legajo(
    *,
    caso: CasoDemo,
    dataset_dir: Path,
    gt: GroundTruth,
    settings: Settings,
    db: BaseDatos,
    auditoria: Auditoria,
    procesador: Procesador,
    reloj: Reloj,
) -> LegajoDemo:
    creado = False
    try:
        legajo = obtener_legajo(db, caso.legajo_id)
    except ErrorNoEncontrado:
        archivos = [
            ArchivoEntrante(
                nombre=doc.archivo,
                contenido=(dataset_dir / "dev" / caso.origen / doc.archivo).read_bytes(),
            )
            for doc in gt.documentos
        ]
        recibir_legajo(
            archivos,
            fecha_referencia=date.fromisoformat(gt.fecha_referencia),
            operador=settings.operador,
            db=db,
            auditoria=auditoria,
            reloj=reloj,
            data_dir=settings.data_dir,
            max_tamano_archivo_mb=settings.max_tamano_archivo_mb,
            legajo_id=caso.legajo_id,
        )
        legajo = obtener_legajo(db, caso.legajo_id)
        creado = True
    if legajo.estado in _ESTADOS_A_PROCESAR:
        procesador.procesar(caso.legajo_id)
        legajo = obtener_legajo(db, caso.legajo_id)
    abiertas = obtener_excepciones_abiertas(db, caso.legajo_id)
    return LegajoDemo(
        legajo_id=caso.legajo_id,
        origen=caso.origen,
        estado=legajo.estado,
        excepciones_abiertas=len(abiertas),
        creado=creado,
        descripcion=caso.descripcion,
    )


def sembrar_demo(
    settings: Settings,
    *,
    dataset_dir: Path | None = None,
    reloj: Reloj | None = None,
) -> ResultadoSeed:
    """Crea los fixtures JSON y los Legajos semilla en la base configurada."""
    directorio = Path(dataset_dir) if dataset_dir is not None else DATASET_POR_DEFECTO
    if not directorio.is_dir():
        raise FileNotFoundError(
            f"No se encontró el Dataset sintético versionado en '{directorio}'."
        )
    reloj_efectivo: Reloj = reloj if reloj is not None else reloj_utc
    fixtures = construir_fixtures(directorio)
    ruta_falso, ruta_ocr = rutas_fixtures(settings)
    _escribir_json_atomico(ruta_falso, fixtures.proveedor)
    _escribir_json_atomico(ruta_ocr, fixtures.ocr)

    db = crear_base_datos(settings.db_url)
    db.aplicar_migraciones(reloj=reloj_efectivo)
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    auditoria = Auditoria(db, reloj=reloj_efectivo)
    proveedor = ProveedorFalso(
        fixtures=fixtures.proveedor,
        modelo_clasificacion=settings.modelo_clasificacion,
        modelo_extraccion=settings.modelo_extraccion,
    )
    ocr = OcrFalso(fixtures=fixtures.ocr)
    procesador = Procesador(
        db=db,
        auditoria=auditoria,
        proveedor=proveedor,
        reloj=reloj_efectivo,
        data_dir=settings.data_dir,
        operador=settings.operador,
        ocr=ocr,
        config_reglas=settings.config_reglas(),
        presupuesto_usd_legajo=settings.presupuesto_usd_legajo,
    )
    legajos: list[LegajoDemo] = []
    for caso in CASOS_DEMO:
        gt = _leer_gt(directorio, caso.origen)
        legajos.append(
            _sembrar_legajo(
                caso=caso,
                dataset_dir=directorio,
                gt=gt,
                settings=settings,
                db=db,
                auditoria=auditoria,
                procesador=procesador,
                reloj=reloj_efectivo,
            )
        )
    return ResultadoSeed(
        dataset=str(directorio),
        fixtures_falso=ruta_falso,
        fixtures_ocr=ruta_ocr,
        documentos_con_fixture=fixtures.documentos,
        legajos=tuple(legajos),
    )


__all__ = [
    "CARPETA_FIXTURES",
    "CASOS_DEMO",
    "DATASET_POR_DEFECTO",
    "ETIQUETAS_OCR",
    "FACTOR_DISCREPANCIA_INGRESO",
    "LEGAJOS_SMOKE",
    "NOMBRE_FIXTURES_FALSO",
    "NOMBRE_FIXTURES_OCR",
    "CasoDemo",
    "FixturesDemo",
    "LegajoDemo",
    "ResultadoSeed",
    "construir_fixtures",
    "rutas_fixtures",
    "sembrar_demo",
]
