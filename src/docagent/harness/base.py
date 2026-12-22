"""Infraestructura compartida del harness: reloj, esquemas PG, app/worker y resúmenes.

Todo el harness usa las clases reales de DocAgent con inyección de dependencias
(``ProveedorFalso`` con costos sintéticos, ``OcrFalso``,
``ConvertidorPdfFalso``, reloj y trazador). No hay hooks de test en ``src``:
las pausas y fallas se implementan con subclases/wrappers del harness.
"""

from __future__ import annotations

import json
import logging
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote, urlsplit, urlunsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider

from docagent.api import create_app
from docagent.api.dependencias import Servicios
from docagent.config import Settings
from docagent.contrato import (
    ConvertidorPdf,
    ConvertidorPdfFalso,
    GeneradorContrato,
)
from docagent.db import BaseDatos, crear_base_datos
from docagent.dominio import TipoDocumento
from docagent.durable import ResultadoTrabajo, Worker
from docagent.durable.modelos import TipoTarea
from docagent.durable.reintentos import PoliticaReintentos, Uniform
from docagent.harness.config import (
    MOMENTO_FIJO,
    OPERADOR_HARNESS,
)
from docagent.observabilidad import TrazadorOTel, trazador_desde_provider
from docagent.pipeline import Procesador
from docagent.proveedores import (
    DocumentoEntrada,
    FixtureDocumento,
    ProveedorFalso,
    Resultado,
)
from docagent.proveedores.modelos import PropuestaClasificacion, PropuestaExtraccion
from docagent.reloj import Reloj, asegurar_utc

TIPOS_CONTENIDO: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


# ------------------------------------------------------------------ utilidades


def _settings(**kwargs: Any) -> Settings:
    # ``_env_file`` es válido en runtime para pydantic-settings pero mypy no lo
    # ve en la firma generada.
    return Settings(_env_file=None, **kwargs)  # type: ignore[call-arg]


def silenciar_docagent() -> None:
    """Baja el logger ``docagent`` a WARNING tras ``create_app`` (ruido de harness)."""
    logging.getLogger("docagent").setLevel(logging.WARNING)


@contextmanager
def logs_silenciosos() -> Iterator[None]:
    """Silencia logs INFO de ``docagent`` y restaura el estado al salir."""
    logger = logging.getLogger("docagent")
    nivel_previo = logger.level
    handlers_previos = list(logger.handlers)
    propagate_previo = logger.propagate
    try:
        logger.setLevel(logging.WARNING)
        yield
    finally:
        logger.setLevel(nivel_previo)
        logger.handlers[:] = handlers_previos
        logger.propagate = propagate_previo


def uniform_mitad(a: float, b: float) -> float:
    """Azar determinista del harness: punto medio del intervalo."""
    return (a + b) / 2.0


class RelojControlable:
    """Reloj inyectable con avance explícito (sin sleeps para simular plazos)."""

    def __init__(self, momento: datetime = MOMENTO_FIJO) -> None:
        self._momento = momento.astimezone(UTC)
        self._lock = threading.Lock()

    def __call__(self) -> datetime:
        with self._lock:
            return self._momento

    def avanzar(self, segundos: float) -> datetime:
        with self._lock:
            self._momento = self._momento + timedelta(seconds=segundos)
            return self._momento

    @property
    def momento(self) -> datetime:
        with self._lock:
            return self._momento


def raiz_repo() -> Path:
    """Raíz del repo/worktree (busca ``pyproject.toml`` subiendo desde el módulo)."""
    actual = Path(__file__).resolve()
    for padre in actual.parents:
        if (padre / "pyproject.toml").is_file() and (padre / "src" / "docagent").is_dir():
            return padre
    return Path.cwd()


def directorio_dataset_por_defecto() -> Path:
    """Resuelve el dataset versionado aunque el cwd sea temporal (tests/Docker)."""
    candidatos = [
        Path.cwd() / "data" / "sintetico" / "v1",
        raiz_repo() / "data" / "sintetico" / "v1",
    ]
    for candidato in candidatos:
        if (candidato / "manifiesto.json").is_file():
            return candidato
    return candidatos[0]


def url_sin_credenciales(url: str) -> str:
    """URL PG/SQLite sin contraseña para el reporte."""
    partes = urlsplit(url)
    if partes.scheme.startswith("sqlite"):
        return url
    host = partes.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    puerto = f":{partes.port}" if partes.port else ""
    usuario = f"{partes.username}@" if partes.username else ""
    return urlunsplit(
        (partes.scheme, f"{usuario}{host}{puerto}", partes.path, partes.query, partes.fragment)
    )


@contextmanager
def esquema_postgres(pg_url: str, prefijo: str = "harness") -> Iterator[str]:
    """Crea un schema vacío por ejecución y lo elimina (CASCADE) siempre."""
    import psycopg

    base = pg_url.split("?", 1)[0]
    esquema = f"{prefijo}_{uuid.uuid4().hex[:12]}"
    admin = psycopg.connect(base, autocommit=True)
    try:
        admin.execute(f'CREATE SCHEMA "{esquema}"')
        partes = urlsplit(base)
        opciones = f"-csearch_path={esquema}"
        query = partes.query + ("&" if partes.query else "") + "options=" + quote(opciones, safe="")
        url = urlunsplit((partes.scheme, partes.netloc, partes.path, query, partes.fragment))
        yield url
    finally:
        try:
            admin.execute(f'DROP SCHEMA IF EXISTS "{esquema}" CASCADE')
        finally:
            admin.close()


# --------------------------------------------------------- dataset / fixtures


def cargar_gt_crudo(directorio_dataset: Path, split: str, legajo_id: str) -> dict[str, Any]:
    """Lee el ``ground_truth.json`` crudo de un legajo sintético."""
    ruta = Path(directorio_dataset) / split / legajo_id / "ground_truth.json"
    datos: Any = json.loads(ruta.read_text(encoding="utf-8"))
    if not isinstance(datos, dict):
        raise ValueError(f"Ground truth inválido en {ruta}.")
    return datos


def archivos_de_gt(directorio_dataset: Path, split: str, gt: Mapping[str, Any]) -> dict[str, bytes]:
    """Bytes de los Documentos de un Ground truth crudo (clave ``archivo``)."""
    carpeta = Path(directorio_dataset) / split / str(gt["legajo_id"])
    return {
        str(documento["archivo"]): (carpeta / str(documento["archivo"])).read_bytes()
        for documento in gt["documentos"]
    }


def documentos_para_subir(
    gt: Mapping[str, Any], archivos: Mapping[str, bytes]
) -> list[tuple[str, bytes, str]]:
    """Tuplas ``(nombre, bytes, content_type)`` para ``POST /api/legajos``."""
    resultado: list[tuple[str, bytes, str]] = []
    for documento in gt["documentos"]:
        archivo = str(documento["archivo"])
        extension = Path(archivo).suffix.lower()
        resultado.append(
            (archivo, archivos[archivo], TIPOS_CONTENIDO.get(extension, "application/octet-stream"))
        )
    return resultado


def fixtures_para_gt_crudo(
    gt: Mapping[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fixtures crudos de ``ProveedorFalso`` y ``OcrFalso`` derivados del GT."""
    fixtures_proveedor: dict[str, dict[str, Any]] = {}
    fixtures_ocr: dict[str, dict[str, Any]] = {}
    for documento in gt["documentos"]:
        sha = str(documento["sha256"])
        doc_id = str(documento["doc_id"])
        tipo = str(documento["tipo"])
        calidad = str(documento["calidad"])
        confianza = str(documento.get("confianza_clasificacion", "alta"))
        fixture: dict[str, Any] = {
            "clasificacion": {"tipo": tipo, "calidad": calidad, "confianza": confianza}
        }
        texto = ""
        if tipo != "otro":
            campos_gt = dict(gt["campos"].get(doc_id, {}))
            evidencias_gt = dict(gt["evidencias"].get(doc_id, {}))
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
                fragmentos.append(fragmento)
            fixture["extraccion"] = {"campos": campos_fixture}
            texto = "\n".join(fragmentos) if fragmentos else "SIN TEXTO OCR"
        fixtures_proveedor[sha] = fixture
        fixtures_ocr[sha] = {"paginas": [{"numero": 1, "texto": texto, "ancho": 800, "alto": 1130}]}
    return fixtures_proveedor, fixtures_ocr


def valores_personales_sinteticos(gt: Mapping[str, Any]) -> list[str]:
    """Valores sintéticos que nunca deben aparecer en logs/trazas/ejecución."""
    valores: set[str] = set()
    for campos in gt["campos"].values():
        for campo in (
            "apellidos",
            "nombres",
            "trabajador_nombre",
            "empleador",
            "inmueble_domicilio",
            "trabajador_cuil",
            "numero_dni",
            "domicilio",
        ):
            valor = campos.get(campo)
            if valor:
                valores.add(str(valor))
    return sorted(valores)


# -------------------------------------------------------- proveedor / conversor


class ProveedorFalsoControlado(ProveedorFalso):
    """``ProveedorFalso`` con contadores por operación y hooks de pausa/falla."""

    def __init__(
        self,
        *,
        fixtures: Mapping[str, FixtureDocumento | Mapping[str, Any]] | str | Path | None = None,
        al_estimar: Callable[[str, str], None] | None = None,
        al_clasificar: Callable[[str, str], None] | None = None,
        al_extraer: Callable[[str, str], None] | None = None,
        al_extraer_despues: Callable[[str, str], None] | None = None,
        **opciones: Any,
    ) -> None:
        super().__init__(fixtures=fixtures, **opciones)
        self._al_estimar = al_estimar
        self._al_clasificar = al_clasificar
        self._al_extraer = al_extraer
        self._al_extraer_despues = al_extraer_despues
        self._llamadas_por_operacion: dict[tuple[str, str], int] = {}
        self._lock_operacion = threading.Lock()

    def _registrar_operacion(self, operacion: str, sha256: str) -> int:
        with self._lock_operacion:
            clave = (operacion, sha256)
            self._llamadas_por_operacion[clave] = self._llamadas_por_operacion.get(clave, 0) + 1
            return self._llamadas_por_operacion[clave]

    def estimar_costo_maximo(
        self,
        operacion: str,
        documento: DocumentoEntrada,
        tipo: TipoDocumento | None = None,
    ) -> Decimal:
        if self._al_estimar is not None:
            self._al_estimar(operacion, str(documento.sha256))
        return super().estimar_costo_maximo(operacion, documento, tipo)

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        self._registrar_operacion("clasificar", str(documento.sha256))
        if self._al_clasificar is not None:
            self._al_clasificar("clasificar", str(documento.sha256))
        return super().clasificar(documento)

    def extraer(
        self, documento: DocumentoEntrada, tipo: TipoDocumento
    ) -> Resultado[PropuestaExtraccion]:
        self._registrar_operacion("extraer", str(documento.sha256))
        if self._al_extraer is not None:
            self._al_extraer("extraer", str(documento.sha256))
        resultado = super().extraer(documento, tipo)
        if self._al_extraer_despues is not None:
            self._al_extraer_despues("extraer", str(documento.sha256))
        return resultado

    @property
    def llamadas_por_operacion(self) -> dict[tuple[str, str], int]:
        with self._lock_operacion:
            return dict(self._llamadas_por_operacion)

    @property
    def llamadas_operacion_totales(self) -> dict[str, int]:
        with self._lock_operacion:
            resultado: dict[str, int] = {}
            for (operacion, _sha), cantidad in self._llamadas_por_operacion.items():
                resultado[operacion] = resultado.get(operacion, 0) + cantidad
            return resultado


class ConvertidorPdfPausable(ConvertidorPdfFalso):
    """Conversor falso que opcionalmente pausa/falla en la primera conversión."""

    def __init__(
        self,
        *,
        pausar_en_primera: bool = False,
        fallar_en_primera: bool = False,
        demora_reloj: RelojControlable | None = None,
        demora_segundos: float = 0.0,
    ) -> None:
        super().__init__()
        self._pausar = pausar_en_primera
        self._fallar_primera = fallar_en_primera
        self._reloj = demora_reloj
        self._demora_segundos = demora_segundos
        self._lock = threading.Lock()
        self._veces = 0
        self.primera_entrada = threading.Event()
        self.liberar_primera = threading.Event()

    def convertir(self, docx: bytes) -> bytes:
        with self._lock:
            self._veces += 1
            vez = self._veces
        if vez == 1 and self._pausar:
            self.primera_entrada.set()
            if not self.liberar_primera.wait(timeout=40):
                raise TimeoutError("El test no liberó el conversor PDF pausado.")
        if vez == 1 and self._fallar_primera:
            raise RuntimeError("Fallo sintético de conversión PDF.")
        if self._reloj is not None and self._demora_segundos:
            self._reloj.avanzar(self._demora_segundos)
        return super().convertir(docx)


# -------------------------------------------------------------- app y worker


def crear_settings_durable(
    pg_url: str,
    data_dir: Path,
    *,
    arriendo_segundos: float = 30.0,
    heartbeat_segundos: float = 10.0,
    espera_segundos: float = 20.0,
    espera_intervalo_segundos: float = 0.005,
    max_intentos_paso: int = 3,
    backoff_base_segundos: float = 4.0,
    backoff_tope_segundos: float = 60.0,
    presupuesto_usd_legajo: str = "0.25",
    presupuesto_usd_corrida: str = "3.00",
    operador: str = OPERADOR_HARNESS,
    sondeo_segundos: float = 0.01,
) -> Settings:
    return _settings(
        ejecucion="durable",
        db_url=pg_url,
        data_dir=Path(data_dir),
        operador=operador,
        durable_arriendo_segundos=arriendo_segundos,
        durable_heartbeat_segundos=heartbeat_segundos,
        durable_sondeo_segundos=sondeo_segundos,
        durable_espera_segundos=espera_segundos,
        durable_espera_intervalo_segundos=espera_intervalo_segundos,
        durable_max_intentos_paso=max_intentos_paso,
        durable_backoff_base_segundos=backoff_base_segundos,
        durable_backoff_tope_segundos=backoff_tope_segundos,
        presupuesto_usd_legajo=presupuesto_usd_legajo,
        presupuesto_usd_corrida=presupuesto_usd_corrida,
        proveedor="falso",
        ocr="falso",
    )


def crear_settings_en_proceso(
    db_url: str,
    data_dir: Path,
    *,
    operador: str = OPERADOR_HARNESS,
    presupuesto_usd_legajo: str = "0.25",
    presupuesto_usd_corrida: str = "3.00",
) -> Settings:
    return _settings(
        ejecucion="en_proceso",
        db_url=db_url,
        data_dir=Path(data_dir),
        operador=operador,
        presupuesto_usd_legajo=presupuesto_usd_legajo,
        presupuesto_usd_corrida=presupuesto_usd_corrida,
        proveedor="falso",
        ocr="falso",
    )


def crear_app_harness(
    settings: Settings,
    *,
    reloj: Reloj,
    db: BaseDatos | None = None,
    proveedor: Any = None,
    ocr: Any = None,
    convertidor_pdf: ConvertidorPdf | None = None,
    tracer_provider: TracerProvider | None = None,
) -> FastAPI:
    app = create_app(
        settings,
        reloj=reloj,
        db=db,
        proveedor=proveedor,
        ocr=ocr,
        convertidor_pdf=convertidor_pdf if convertidor_pdf is not None else ConvertidorPdfFalso(),
        tracer_provider=tracer_provider,
    )
    silenciar_docagent()
    return app


def crear_procesador_harness(
    servicios: Servicios,
    *,
    reloj: Reloj,
    clase: type[Procesador] = Procesador,
    proveedor: Any = None,
    ocr: Any = None,
) -> Procesador:
    return clase(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=servicios.proveedor if proveedor is None else proveedor,
        reloj=reloj,
        data_dir=servicios.settings.data_dir,
        operador=servicios.settings.operador,
        ocr=servicios.ocr if ocr is None else ocr,
        config_reglas=servicios.config_reglas,
        presupuesto_usd_legajo=servicios.settings.presupuesto_usd_legajo,
    )


def crear_generador_harness(servicios: Servicios, *, reloj: Reloj) -> GeneradorContrato:
    return GeneradorContrato(
        db=servicios.db,
        auditoria=servicios.auditoria,
        reloj=reloj,
        operador=servicios.settings.operador,
        data_dir=servicios.settings.data_dir,
        convertidor_pdf=servicios.convertidor_pdf,
    )


def crear_worker_harness(
    app: FastAPI,
    *,
    reloj: Reloj,
    dueno: str = "worker-harness",
    arriendo_segundos: float = 30.0,
    heartbeat_segundos: float | None = None,
    heartbeat_automatico: bool = False,
    max_intentos: int = 3,
    backoff_base_segundos: float = 4.0,
    backoff_tope_segundos: float = 60.0,
    uniform: Uniform = uniform_mitad,
    trazador: TrazadorOTel | None = None,
    tracer_provider: TracerProvider | None = None,
    procesador: Procesador | None = None,
    generador: GeneradorContrato | None = None,
    clase_procesador: type[Procesador] = Procesador,
    tipo: TipoTarea | None = None,
) -> Worker:
    servicios: Servicios = app.state.servicios
    proc = (
        procesador
        if procesador is not None
        else crear_procesador_harness(servicios, reloj=reloj, clase=clase_procesador)
    )
    gen = generador if generador is not None else crear_generador_harness(servicios, reloj=reloj)
    if trazador is not None:
        trazador_efectivo: TrazadorOTel | None = trazador
    elif tracer_provider is not None:
        trazador_efectivo = trazador_desde_provider(tracer_provider, servicio="docagent-worker")
    else:
        trazador_efectivo = servicios.trazador
    kwargs: dict[str, Any] = {}
    if trazador_efectivo is not None:
        kwargs["trazador"] = trazador_efectivo
    return Worker(
        db=servicios.db,
        procesador=proc,
        generador=gen,
        reloj=reloj,
        dueno=dueno,
        arriendo_segundos=arriendo_segundos,
        heartbeat_segundos=(
            arriendo_segundos / 3.0 if heartbeat_segundos is None else heartbeat_segundos
        ),
        heartbeat_automatico=heartbeat_automatico,
        tipo=tipo,
        politica_reintentos=PoliticaReintentos(
            max_intentos=max_intentos,
            base_segundos=backoff_base_segundos,
            tope_segundos=backoff_tope_segundos,
            uniform=uniform,
        ),
        **kwargs,
    )


class WorkerEnHilo:
    """Corre ``Worker.trabajar_una_vez`` en un hilo hasta ``detener``."""

    def __init__(self, worker: Worker, *, intervalo: float = 0.005) -> None:
        self.worker = worker
        self.resultados: list[ResultadoTrabajo] = []
        self.errores: list[BaseException] = []
        self._intervalo = intervalo
        self._parar = threading.Event()
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        def _bucle() -> None:
            try:
                while not self._parar.is_set():
                    resultado = self.worker.trabajar_una_vez()
                    if resultado is None:
                        self._parar.wait(self._intervalo)
                        continue
                    self.resultados.append(resultado)
            except BaseException as exc:
                self.errores.append(exc)
                self._parar.set()

        self._hilo = threading.Thread(target=_bucle, daemon=True)
        self._hilo.start()

    def detener(self) -> None:
        self._parar.set()
        if self._hilo is not None:
            self._hilo.join(timeout=20)

    def detener_verificado(self) -> None:
        self.detener()
        self.verificar()

    def verificar(self) -> None:
        if self.errores:
            raise AssertionError(f"El worker en hilo falló: {self.errores[0]!r}") from self.errores[
                0
            ]

    def __enter__(self) -> WorkerEnHilo:
        self.iniciar()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.detener()
        self.verificar()


def esperar_hasta(
    condicion: Callable[[], bool],
    *,
    timeout: float = 15.0,
    intervalo: float = 0.005,
    descripcion: str = "condición",
) -> None:
    """Espera real acotada a una condición de sincronización (no simula plazos)."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if condicion():
            return
        time.sleep(intervalo)
    raise AssertionError(f"No se cumplió {descripcion} en {timeout} s.")


@contextmanager
def legajo_temporal(pg_url: str, *, prefijo: str = "harness") -> Iterator[tuple[str, Path]]:
    """Schema PG y directorio temporal aislados por ejecución; limpia siempre."""
    with (
        esquema_postgres(pg_url, prefijo) as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-harness-") as temporal,
    ):
        yield schema_url, Path(temporal)


def subir_legajo(
    client: TestClient,
    gt: Mapping[str, Any],
    archivos: Mapping[str, bytes],
    *,
    extra: Sequence[tuple[str, bytes, str]] = (),
) -> str:
    documentos = documentos_para_subir(gt, archivos)
    documentos.extend(extra)
    respuesta = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in documentos],
        data={"fecha_referencia": str(gt["fecha_referencia"])},
    )
    if respuesta.status_code != 201:
        raise AssertionError(f"No se pudo subir el legajo: HTTP {respuesta.status_code}")
    return str(respuesta.json()["id"])


@dataclass
class ResumenLegajo:
    """Resumen crudo de una ejecución durable leído de PostgreSQL y del Proveedor."""

    tareas: list[dict[str, Any]] = field(default_factory=list)
    intentos: list[dict[str, Any]] = field(default_factory=list)
    pasos: list[dict[str, Any]] = field(default_factory=list)
    llamadas_proveedor: int = 0
    llamadas_por_operacion: dict[str, int] = field(default_factory=dict)
    liquidado_usd: str = "0.000000"
    no_liquidado_usd: str = "0.000000"
    liberado_usd: str = "0.000000"
    abierto_usd: str = "0.000000"
    reservas_total: int = 0
    reservas_abiertas: int = 0
    reservas_estados: dict[str, int] = field(default_factory=dict)
    limite_usd: str | None = None
    invariante_presupuesto: bool = True
    snapshots: int = 0
    snapshot_hash: str | None = None
    contratos: int = 0
    contrato_docx_sha256: str | None = None
    contrato_pdf_sha256: str | None = None
    trace_ids: list[str] = field(default_factory=list)
    auditoria_valida: bool = True
    eventos_auditoria: int = 0


def _dec(valor: Any) -> Decimal:
    if valor is None:
        return Decimal("0")
    return valor if isinstance(valor, Decimal) else Decimal(str(valor))


def resumir_legajo(
    app: FastAPI,
    legajo_id: str,
    *,
    proveedor: Any = None,
) -> ResumenLegajo:
    """Lee tareas, intentos, pasos, ledger, snapshots, contratos y trazas del Legajo."""
    servicios: Servicios = app.state.servicios
    db = servicios.db
    resumen = ResumenLegajo()
    with db.lectura() as con:
        filas_tareas = con.execute(
            "SELECT id, tipo, estado, epoca, limite_presupuesto_usd, causa "
            "FROM tareas_durables WHERE legajo_id = ? ORDER BY id ASC",
            (legajo_id,),
        ).fetchall()
        resumen.tareas = [dict(fila) for fila in filas_tareas]
        filas_intentos = con.execute(
            "SELECT i.id, i.tarea_id, i.numero, i.dueno, i.epoca, i.estado, i.trace_id, "
            "i.span_id, i.resultado, i.paso, i.codigo_error, i.disponible_en "
            "FROM intentos_tarea i JOIN tareas_durables t ON t.id = i.tarea_id "
            "WHERE t.legajo_id = ? ORDER BY i.id ASC",
            (legajo_id,),
        ).fetchall()
        resumen.intentos = [dict(fila) for fila in filas_intentos]
        filas_pasos = con.execute(
            "SELECT paso, estado, version_paso, hash_entradas, intento, error_json "
            "FROM pasos WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchall()
        resumen.pasos = [dict(fila) for fila in filas_pasos]
        filas_reservas = con.execute(
            "SELECT estado, estimado_usd, costo_real_usd, liberado_usd, anomalia_contrato "
            "FROM reservas_presupuesto WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchall()
        snapshots = con.execute(
            "SELECT hash_contenido FROM snapshots_aprobados WHERE legajo_id = ? ORDER BY id",
            (legajo_id,),
        ).fetchall()
        contratos = con.execute(
            "SELECT docx_sha256, pdf_sha256 FROM contratos_generados "
            "WHERE legajo_id = ? ORDER BY id",
            (legajo_id,),
        ).fetchall()
        eventos = con.execute(
            "SELECT payload_json FROM eventos_auditoria WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchall()
        usos = con.execute(
            "SELECT trace_id FROM uso_proveedor WHERE legajo_id = ? AND trace_id IS NOT NULL",
            (legajo_id,),
        ).fetchall()

    liquidado = Decimal("0")
    no_liquidado = Decimal("0")
    liberado = Decimal("0")
    abierto = Decimal("0")
    estados: dict[str, int] = {}
    for fila in filas_reservas:
        estado = str(fila["estado"])
        estados[estado] = estados.get(estado, 0) + 1
        estimado = _dec(fila["estimado_usd"])
        liberado += _dec(fila["liberado_usd"])
        if estado == "liquidada":
            liquidado += _dec(fila["costo_real_usd"])
        elif estado == "abierta":
            abierto += estimado
        elif estado == "no_liquidada":
            no_liquidado += estimado
    resumen.liquidado_usd = f"{liquidado:.6f}"
    resumen.no_liquidado_usd = f"{no_liquidado:.6f}"
    resumen.liberado_usd = f"{liberado:.6f}"
    resumen.abierto_usd = f"{abierto:.6f}"
    resumen.reservas_total = len(filas_reservas)
    resumen.reservas_abiertas = estados.get("abierta", 0)
    resumen.reservas_estados = estados
    limites = [
        fila["limite_presupuesto_usd"]
        for fila in filas_tareas
        if fila["limite_presupuesto_usd"] is not None
    ]
    if limites:
        limite = _dec(limites[-1])
        resumen.limite_usd = f"{limite:.6f}"
        resumen.invariante_presupuesto = liquidado + abierto + no_liquidado <= limite
    resumen.snapshots = len(snapshots)
    resumen.snapshot_hash = str(snapshots[-1]["hash_contenido"]) if snapshots else None
    resumen.contratos = len(contratos)
    if contratos:
        resumen.contrato_docx_sha256 = str(contratos[-1]["docx_sha256"])
        resumen.contrato_pdf_sha256 = str(contratos[-1]["pdf_sha256"])

    traces: set[str] = {str(fila["trace_id"]) for fila in filas_intentos}
    traces.update(str(fila["trace_id"]) for fila in usos)
    for fila in eventos:
        try:
            payload: Any = json.loads(str(fila["payload_json"]))
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict):
            trace = payload.get("trace_id")
            if isinstance(trace, str) and trace:
                traces.add(trace)
    resumen.trace_ids = sorted(traces)
    resumen.eventos_auditoria = len(eventos)
    resumen.auditoria_valida = servicios.auditoria.verificar_integridad(legajo_id).valido

    if proveedor is not None:
        resumen.llamadas_proveedor = int(getattr(proveedor, "total_llamadas", 0))
        totales_op = getattr(proveedor, "llamadas_operacion_totales", None)
        if isinstance(totales_op, dict):
            resumen.llamadas_por_operacion = {str(k): int(v) for k, v in totales_op.items()}
    return resumen


def json_seguro(valor: Any) -> Any:
    """Convierte valores de dominio (Decimal, datetime, dataclass, Enum) a JSON."""
    import dataclasses
    import enum

    if valor is None or isinstance(valor, (str, int, float, bool)):
        return valor
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, datetime):
        return asegurar_utc(valor).isoformat().replace("+00:00", "Z")
    if isinstance(valor, enum.Enum):
        return json_seguro(valor.value)
    if isinstance(valor, Mapping):
        return {str(clave): json_seguro(contenido) for clave, contenido in valor.items()}
    if isinstance(valor, (list, tuple, set)):
        return [json_seguro(item) for item in valor]
    if dataclasses.is_dataclass(valor) and not isinstance(valor, type):
        return json_seguro(dataclasses.asdict(valor))
    return str(valor)


def resumen_como_dict(resumen: ResumenLegajo) -> dict[str, Any]:
    return cast(
        dict[str, Any],
        json_seguro(
            {
                "tareas": resumen.tareas,
                "intentos": resumen.intentos,
                "pasos": resumen.pasos,
                "llamadas_proveedor": resumen.llamadas_proveedor,
                "llamadas_por_operacion": resumen.llamadas_por_operacion,
                "costo_liquidado_usd": resumen.liquidado_usd,
                "costo_no_liquidado_usd": resumen.no_liquidado_usd,
                "costo_liberado_usd": resumen.liberado_usd,
                "costo_abierto_usd": resumen.abierto_usd,
                "reservas_total": resumen.reservas_total,
                "reservas_abiertas": resumen.reservas_abiertas,
                "reservas_estados": resumen.reservas_estados,
                "limite_usd": resumen.limite_usd,
                "invariante_presupuesto": resumen.invariante_presupuesto,
                "snapshots": resumen.snapshots,
                "snapshot_hash": resumen.snapshot_hash,
                "contratos": resumen.contratos,
                "contrato_docx_sha256": resumen.contrato_docx_sha256,
                "contrato_pdf_sha256": resumen.contrato_pdf_sha256,
                "trace_ids": resumen.trace_ids,
                "auditoria_valida": resumen.auditoria_valida,
                "eventos_auditoria": resumen.eventos_auditoria,
            }
        ),
    )


def contar_tabla(db: BaseDatos, tabla: str, legajo_id: str | None = None) -> int:
    """Cuenta filas de una tabla existente (o 0 si la migración no la creó)."""
    try:
        with db.lectura() as con:
            if legajo_id is None:
                fila = con.execute(f"SELECT COUNT(*) AS total FROM {tabla}").fetchone()
            else:
                fila = con.execute(
                    f"SELECT COUNT(*) AS total FROM {tabla} WHERE legajo_id = ?",
                    (legajo_id,),
                ).fetchone()
    except Exception:
        return 0
    return 0 if fila is None else int(fila["total"])


def snapshot_tablas(db: BaseDatos, tablas: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
    """Contenido íntegro de tablas para verificar que un worker fenced no escribe."""
    resultado: dict[str, list[dict[str, Any]]] = {}
    with db.lectura() as con:
        for tabla in tablas:
            filas = con.execute(f"SELECT * FROM {tabla}").fetchall()
            resultado[tabla] = [dict(fila) for fila in filas]
    return resultado


def ejecutar_accion_en_hilo(
    accion: Callable[[], Any],
    *,
    nombre: str = "accion",
) -> tuple[threading.Thread, list[Any]]:
    salida: list[Any] = []

    def _correr() -> None:
        try:
            salida.append(accion())
        except BaseException as exc:
            salida.append(exc)

    hilo = threading.Thread(target=_correr, name=nombre)
    hilo.start()
    return hilo, salida


def unir_y_resultado(hilo: threading.Thread, salida: list[Any], *, timeout: float = 30.0) -> Any:
    hilo.join(timeout=timeout)
    if hilo.is_alive():
        raise AssertionError("La acción en hilo no terminó a tiempo.")
    if not salida:
        raise AssertionError("La acción en hilo no devolvió resultado.")
    resultado = salida[0]
    if isinstance(resultado, BaseException):
        raise resultado
    return resultado


def crear_db_pg(pg_url: str) -> BaseDatos:
    return crear_base_datos(pg_url)
