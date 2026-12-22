"""Observación y comparación funcional P3 (en proceso) vs P6 (durable).

Produce una representación canónica por legajo sin volátiles (timestamps, IDs
internos, trace_ids, latencias, hashes de auditoría) y compara campo a campo.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from docagent.canonico import sha256_hex
from docagent.contrato import (
    ConvertidorPdfFalso,
    extraer_texto_docx,
    extraer_texto_pdf,
    normalizar_texto,
)
from docagent.dataset import GroundTruth, Manifiesto, cargar_ground_truth, cargar_manifiesto
from docagent.db import crear_base_datos
from docagent.evals.simulador import ConfigSimulador, Simulador
from docagent.harness.base import (
    TIPOS_CONTENIDO,
    WorkerEnHilo,
    crear_app_harness,
    crear_settings_durable,
    crear_settings_en_proceso,
    crear_worker_harness,
    esquema_postgres,
    logs_silenciosos,
    uniform_mitad,
)
from docagent.harness.config import MOMENTO_FIJO, OPERADOR_HARNESS
from docagent.reloj import Reloj
from docagent.verificacion.config import decimal_canonico

SIN_PERTURBACIONES = ConfigSimulador(
    tasa_error_clasificacion=0.0,
    tasa_campo_omitido=0.0,
    tasa_valor_erroneo=0.0,
    tasa_error_ocr=0.0,
)

ORDEN_PASOS: tuple[str, ...] = (
    "recepcion",
    "clasificacion",
    "extraccion",
    "verificacion",
    "generacion",
)

_RELOJ_FIJO = MOMENTO_FIJO


class ErrorDatasetIncompleto(ValueError):
    """El dataset no coincide con el manifiesto completo del split."""


def cargar_split(
    directorio: str | Path, split: str = "eval"
) -> tuple[Manifiesto, list[GroundTruth], dict[str, dict[str, bytes]]]:
    """Carga manifiesto, Ground truths y bytes de un split validando completitud y SHA-256.

    El split debe coincidir con el manifiesto completo: todos los archivos
    declarados deben existir, los Ground truths deben estar presentes y para
    ``eval`` deben ser exactamente los 30 legajos ``eval-001..eval-030``. Un
    legajo o archivo faltante falla con ``ErrorDatasetIncompleto`` antes de
    procesar o comparar nada.
    """
    raiz = Path(directorio)
    if split not in {"eval", "dev"}:
        raise ValueError(f"Split inválido: {split!r}.")
    carpeta = raiz / split
    if not carpeta.is_dir():
        raise FileNotFoundError(f"No existe el split {split!r} en {raiz}.")
    manifiesto = cargar_manifiesto(raiz)
    rutas_split = [
        archivo.ruta.replace("\\", "/")
        for archivo in manifiesto.archivos
        if archivo.ruta.replace("\\", "/").startswith(f"{split}/")
    ]
    rutas_gt = sorted(
        ruta for ruta in rutas_split if ruta.count("/") == 2 and ruta.endswith("/ground_truth.json")
    )
    ids_esperados = sorted(ruta.split("/")[1] for ruta in rutas_gt)
    if not ids_esperados:
        raise ErrorDatasetIncompleto(f"El manifiesto no declara legajos para el split {split!r}.")
    conteos = manifiesto.conteos.get("legajos_por_split")
    if isinstance(conteos, dict):
        conteo_manifiesto = conteos.get(split)
        if isinstance(conteo_manifiesto, int) and conteo_manifiesto != len(ids_esperados):
            raise ErrorDatasetIncompleto(
                f"Manifiesto inconsistente para {split}: declara {conteo_manifiesto} "
                f"legajos y {len(ids_esperados)} ground_truth.json en archivos."
            )
    if split == "eval":
        esperados_eval = [f"eval-{numero:03d}" for numero in range(1, 31)]
        if ids_esperados != esperados_eval:
            faltan = sorted(set(esperados_eval) - set(ids_esperados))
            sobran = sorted(set(ids_esperados) - set(esperados_eval))
            detalle = []
            if faltan:
                detalle.append(f"faltan {', '.join(faltan[:10])}")
            if sobran:
                detalle.append(f"sobran {', '.join(sobran[:10])}")
            raise ErrorDatasetIncompleto(
                "El split eval debe tener exactamente los 30 legajos eval-001..eval-030 "
                f"declarados en el manifiesto ({'; '.join(detalle) or 'conteo incorrecto'})."
            )
    faltantes = [ruta for ruta in rutas_split if not (raiz / ruta).is_file()]
    if faltantes:
        legajos_faltantes = sorted(
            {
                ruta.split("/")[1]
                for ruta in faltantes
                if ruta.count("/") >= 2 and ruta.split("/")[1]
            }
        )
        muestra = ", ".join(faltantes[:8])
        sufijo = "…" if len(faltantes) > 8 else ""
        raise ErrorDatasetIncompleto(
            f"Faltan {len(faltantes)} archivos del split {split} declarados en el "
            f"manifiesto (legajos: {', '.join(legajos_faltantes)}): {muestra}{sufijo}."
        )
    declarados = set(ids_esperados)
    for ruta_dir in sorted(carpeta.iterdir()):
        if (
            ruta_dir.is_dir()
            and (ruta_dir / "ground_truth.json").is_file()
            and ruta_dir.name not in declarados
        ):
            raise ErrorDatasetIncompleto(
                f"El legajo {ruta_dir.name!r} del split {split} no está declarado en el manifiesto."
            )
    legajos: list[GroundTruth] = []
    archivos: dict[str, dict[str, bytes]] = {}
    for legajo_id in ids_esperados:
        ruta = carpeta / legajo_id
        try:
            gt = cargar_ground_truth(ruta)
        except FileNotFoundError as exc:
            raise ErrorDatasetIncompleto(
                f"Falta ground_truth.json del legajo {legajo_id} del split {split}."
            ) from exc
        if gt.legajo_id != legajo_id:
            raise ErrorDatasetIncompleto(
                f"El Ground truth en {legajo_id} declara legajo_id {gt.legajo_id!r}."
            )
        if gt.split != split:
            raise ErrorDatasetIncompleto(
                f"El Ground truth de {gt.legajo_id} no pertenece al split {split}."
            )
        datos_legajo: dict[str, bytes] = {}
        for documento in gt.documentos:
            ruta_archivo = ruta / documento.archivo
            if not ruta_archivo.is_file():
                raise ErrorDatasetIncompleto(
                    f"Falta el Documento {documento.archivo} del legajo {gt.legajo_id}."
                )
            contenido = ruta_archivo.read_bytes()
            if sha256_hex(contenido) != documento.sha256:
                raise ErrorDatasetIncompleto(
                    f"SHA-256 no coincide para {documento.archivo} de {gt.legajo_id}."
                )
            datos_legajo[documento.doc_id] = contenido
        legajos.append(gt)
        archivos[gt.legajo_id] = datos_legajo
    if [gt.legajo_id for gt in legajos] != ids_esperados:
        raise ErrorDatasetIncompleto(
            f"Se cargaron {len(legajos)} legajos del split {split} y el manifiesto declara "
            f"{len(ids_esperados)}."
        )
    return manifiesto, legajos, archivos


def _content_type(nombre: str) -> str:
    return TIPOS_CONTENIDO.get(Path(nombre).suffix.lower(), "application/octet-stream")


def subir_gt(client: TestClient, gt: GroundTruth, archivos: Mapping[str, bytes]) -> tuple[str, Any]:
    multipart = [
        (
            "archivos",
            (documento.archivo, archivos[documento.doc_id], _content_type(documento.archivo)),
        )
        for documento in gt.documentos
    ]
    respuesta = client.post(
        "/api/legajos",
        files=multipart,
        data={"fecha_referencia": gt.fecha_referencia},
    )
    if respuesta.status_code != 201:
        raise AssertionError(
            f"No se pudo recibir {gt.legajo_id}: HTTP {respuesta.status_code}: {respuesta.text[:200]}"  # noqa: E501
        )
    return str(respuesta.json()["id"]), respuesta


def _codigo_error(respuesta: Any) -> str:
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


def _norm_arbol(valor: Any, mapa_doc: Mapping[int, str]) -> Any:
    if isinstance(valor, dict):
        salida: dict[str, Any] = {}
        for clave, contenido in valor.items():
            if clave in {"generado_en"}:
                continue
            if clave == "documento_id" and isinstance(contenido, int) and contenido in mapa_doc:
                salida[clave] = mapa_doc[contenido]
            else:
                salida[clave] = _norm_arbol(contenido, mapa_doc)
        return salida
    if isinstance(valor, list):
        return [_norm_arbol(item, mapa_doc) for item in valor]
    return valor


def _canon_json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _decimal_str(valor: Any) -> str:
    if valor is None:
        return "0"
    return decimal_canonico(Decimal(str(valor)))


def _normalizar_pasos(
    pasos: Sequence[Mapping[str, Any]], mapa_doc: Mapping[int, str]
) -> list[dict[str, Any]]:
    normalizados: list[dict[str, Any]] = []
    for paso in pasos:
        error = paso.get("error")
        resultado = paso.get("resultado")
        normalizados.append(
            {
                "paso": str(paso["paso"]),
                "estado": str(paso["estado"]),
                "version_paso": str(paso["version_paso"]),
                "hash_entradas": str(paso["hash_entradas"]),
                "intento": int(paso["intento"]),
                "error": None if error is None else dict(error),
                "resultado": None if resultado is None else _norm_arbol(resultado, mapa_doc),
            }
        )
    normalizados.sort(
        key=lambda item: (
            ORDEN_PASOS.index(item["paso"]) if item["paso"] in ORDEN_PASOS else len(ORDEN_PASOS)
        )
    )
    return normalizados


def observar_legajo(
    client: TestClient,
    legajo_id: str,
    gt: GroundTruth,
    *,
    estado_procesamiento: str,
    error_aprobacion: str | None = None,
    error_contrato: str | None = None,
) -> dict[str, Any]:
    """Observa el Legajo completo desde la API real (detalle + descargas)."""
    detalle_resp = client.get(f"/api/legajos/{legajo_id}")
    if detalle_resp.status_code != 200:
        raise AssertionError(f"No se pudo leer el detalle: HTTP {detalle_resp.status_code}")
    detalle: dict[str, Any] = detalle_resp.json()
    mapa_doc = {int(doc["id"]): str(doc["sha256"]) for doc in detalle["documentos"]}

    documentos: list[dict[str, Any]] = []
    for doc in detalle["documentos"]:
        clasif = doc.get("clasificacion")
        documentos.append(
            {
                "sha256": str(doc["sha256"]),
                "nombre_original": str(doc["nombre_original"]),
                "tamano": int(doc["tamano"]),
                "tipo_archivo": str(doc["tipo_archivo"]),
                "paginas": int(doc["paginas"]),
                "operador": str(doc["operador"]),
                "clasificacion": (
                    None
                    if clasif is None
                    else {
                        "tipo": str(clasif["tipo"]),
                        "calidad": str(clasif["calidad"]),
                        "confianza": str(clasif["confianza"]),
                        "proveedor": str(clasif["proveedor"]),
                        "modelo": str(clasif["modelo"]),
                        "version_prompt": str(clasif["version_prompt"]),
                    }
                ),
            }
        )
    documentos.sort(key=lambda item: item["sha256"])

    campos: list[dict[str, Any]] = []
    for campo in detalle.get("campos", []):
        documento_id = int(campo["documento_id"])
        campos.append(
            {
                "sha256": mapa_doc.get(documento_id, f"desconocido:{documento_id}"),
                "campo": str(campo["campo"]),
                "valor": campo.get("valor"),
                "confianza": campo.get("confianza"),
                "origen": campo.get("origen"),
                "causa_baja": campo.get("causa_baja"),
                "candidatos": campo.get("candidatos"),
                "evidencia": campo.get("evidencia"),
            }
        )
    campos.sort(key=lambda item: (item["sha256"], item["campo"]))

    hallazgos: list[dict[str, Any]] = []
    for hallazgo in detalle.get("hallazgos", []):
        hallazgos.append(
            {
                "regla_id": str(hallazgo["regla_id"]),
                "resultado": str(hallazgo["resultado"]),
                "explicacion": str(hallazgo["explicacion"]),
                "referencias": _norm_arbol(hallazgo.get("referencias", []), mapa_doc),
                "valores_comparados": hallazgo.get("valores_comparados", {}),
                "waiver_aplicado": bool(hallazgo.get("waiver_aplicado", False)),
                "version_reglas": str(hallazgo["version_reglas"]),
            }
        )
    hallazgos.sort(key=_canon_json)

    excepciones: list[dict[str, Any]] = []
    for excepcion in detalle.get("excepciones", []):
        excepciones.append(
            {
                "regla_id": str(excepcion["regla_id"]),
                "estado": str(excepcion["estado"]),
                "intento": int(excepcion["intento"]),
                "explicacion": str(excepcion["explicacion"]),
                "referencias": _norm_arbol(excepcion.get("referencias", []), mapa_doc),
                "valores_comparados": excepcion.get("valores_comparados", {}),
                "version_reglas": str(excepcion["version_reglas"]),
            }
        )
    excepciones.sort(key=_canon_json)

    snapshot_crudo = detalle.get("snapshot")
    snapshot: dict[str, Any] | None = None
    if snapshot_crudo is not None:
        contenido = _norm_arbol(snapshot_crudo.get("contenido", {}), mapa_doc)
        snapshot = {
            "version": int(snapshot_crudo["version"]),
            "hash_contenido": str(snapshot_crudo["hash_contenido"]),
            "aprobado_por": str(snapshot_crudo["aprobado_por"]),
            "contenido": contenido,
        }

    contratos: list[dict[str, Any]] = []
    for contrato in detalle.get("contratos", []):
        version = int(contrato["version"])
        docx_resp = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/docx")
        pdf_resp = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/pdf")
        if docx_resp.status_code != 200 or pdf_resp.status_code != 200:
            raise AssertionError(
                f"Descarga de contrato falló: DOCX {docx_resp.status_code}, PDF {pdf_resp.status_code}"  # noqa: E501
            )
        docx_bytes = docx_resp.content
        pdf_bytes = pdf_resp.content
        contratos.append(
            {
                "version": version,
                "plantilla": str(contrato["plantilla"]),
                "snapshot_version": int(contrato["snapshot_version"]),
                "snapshot_hash": str(contrato["snapshot_hash"]),
                "docx_sha256": str(contrato["docx_sha256"]),
                "pdf_sha256": str(contrato["pdf_sha256"]),
                "docx_descarga_sha256": hashlib.sha256(docx_bytes).hexdigest(),
                "pdf_descarga_sha256": hashlib.sha256(pdf_bytes).hexdigest(),
                "texto_docx": normalizar_texto(extraer_texto_docx(docx_bytes)),
                "texto_pdf": normalizar_texto(extraer_texto_pdf(pdf_bytes)),
                "generado_por": str(contrato["generado_por"]),
            }
        )
    contratos.sort(key=lambda item: item["version"])

    uso_crudo = detalle.get("uso_proveedor", {})
    uso_por_paso: list[dict[str, Any]] = [
        {
            "paso": str(item["paso"]),
            "llamadas": int(item["llamadas"]),
            "tokens_entrada": int(item["tokens_entrada"]),
            "tokens_salida": int(item["tokens_salida"]),
            "costo_estimado_usd": _decimal_str(item.get("costo_estimado_usd")),
        }
        for item in uso_crudo.get("por_paso", [])
    ]
    uso_por_paso.sort(key=lambda item: str(item["paso"]))
    uso = {
        "llamadas": int(uso_crudo.get("llamadas", 0)),
        "tokens_entrada": int(uso_crudo.get("tokens_entrada", 0)),
        "tokens_salida": int(uso_crudo.get("tokens_salida", 0)),
        "costo_estimado_usd": _decimal_str(uso_crudo.get("costo_estimado_usd")),
        "por_paso": uso_por_paso,
    }

    return {
        "legajo_id": gt.legajo_id,
        "estado_procesamiento": estado_procesamiento,
        "estado_final": str(detalle["estado"]),
        "error_aprobacion": error_aprobacion,
        "error_contrato": error_contrato,
        "documentos": documentos,
        "campos": campos,
        "pasos": _normalizar_pasos(detalle.get("pasos", []), mapa_doc),
        "hallazgos": hallazgos,
        "excepciones": excepciones,
        "snapshot": snapshot,
        "contratos": contratos,
        "uso_proveedor": uso,
    }


@dataclass
class ResultadoModo:
    """Resultado crudo de correr los 30 legajos en un modo."""

    modo: str
    observaciones: list[dict[str, Any]]
    tiempo_total_s: float
    llamadas_proveedor: int
    latencias_por_legajo_ms: dict[str, dict[str, float | None]]


def _latencias_vacio() -> dict[str, float | None]:
    return {
        "recepcion": None,
        "procesamiento": None,
        "aprobacion": None,
        "generacion": None,
        "total": None,
    }


def _procesar_un_legajo(
    client: TestClient,
    gt: GroundTruth,
    archivos: Mapping[str, bytes],
    *,
    tiempo: bool = False,
) -> tuple[dict[str, Any], dict[str, float | None]]:
    latencias = _latencias_vacio()
    inicio_total = time.perf_counter() if tiempo else 0.0

    inicio = time.perf_counter() if tiempo else 0.0
    legajo_id, _ = subir_gt(client, gt, archivos)
    if tiempo:
        latencias["recepcion"] = (time.perf_counter() - inicio) * 1000.0

    inicio = time.perf_counter() if tiempo else 0.0
    respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
    if tiempo:
        latencias["procesamiento"] = (time.perf_counter() - inicio) * 1000.0
    if respuesta.status_code != 200:
        raise AssertionError(
            f"POST /procesar falló para {gt.legajo_id}: {_codigo_error(respuesta)}"
        )
    detalle = respuesta.json()
    estado_procesamiento = str(detalle["estado"])
    error_aprobacion: str | None = None
    error_contrato: str | None = None

    if estado_procesamiento == "listo_para_aprobacion":
        inicio = time.perf_counter() if tiempo else 0.0
        aprobacion = client.post(f"/api/legajos/{legajo_id}/aprobar")
        if tiempo:
            latencias["aprobacion"] = (time.perf_counter() - inicio) * 1000.0
        if aprobacion.status_code != 200:
            error_aprobacion = f"HTTP {aprobacion.status_code}: {_codigo_error(aprobacion)}"
        else:
            inicio = time.perf_counter() if tiempo else 0.0
            generacion = client.post(f"/api/legajos/{legajo_id}/contrato")
            if generacion.status_code != 201:
                error_contrato = f"HTTP {generacion.status_code}: {_codigo_error(generacion)}"
            else:
                version = int(generacion.json()["version"])
                descarga_docx = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/docx")
                descarga_pdf = client.get(f"/api/legajos/{legajo_id}/contrato/{version}/pdf")
                if descarga_docx.status_code != 200 or descarga_pdf.status_code != 200:
                    error_contrato = (
                        f"descarga fallida: DOCX {descarga_docx.status_code}, "
                        f"PDF {descarga_pdf.status_code}"
                    )
            if tiempo:
                latencias["generacion"] = (time.perf_counter() - inicio) * 1000.0

    observacion = observar_legajo(
        client,
        legajo_id,
        gt,
        estado_procesamiento=estado_procesamiento,
        error_aprobacion=error_aprobacion,
        error_contrato=error_contrato,
    )
    if tiempo:
        latencias["total"] = (time.perf_counter() - inicio_total) * 1000.0
    return observacion, latencias


def correr_modo_en_proceso(
    legajos: Sequence[GroundTruth],
    archivos: Mapping[str, Mapping[str, bytes]],
    *,
    config_simulador: ConfigSimulador,
    reloj: Reloj | None = None,
    db_pg_url: str | None = None,
    etiqueta: str = "en_proceso_sqlite",
    tiempo: bool = False,
) -> ResultadoModo:
    """Corre el stack P3 en proceso (SQLite, o PostgreSQL inyectado si se indica)."""
    simulador = Simulador(config_simulador)
    simuladas = simulador.construir(legajos)
    proveedor = simuladas.crear_proveedor()
    ocr = simuladas.crear_ocr()
    reloj_efectivo: Reloj = reloj if reloj is not None else (lambda: _RELOJ_FIJO)
    inicio = time.perf_counter()
    observaciones: list[dict[str, Any]] = []
    latencias: dict[str, dict[str, float | None]] = {}

    with logs_silenciosos(), tempfile.TemporaryDirectory(prefix="docagent-nr-") as temporal:
        base = Path(temporal)
        if db_pg_url is None:
            settings = crear_settings_en_proceso(
                f"sqlite:///{(base / 'docagent.db').as_posix()}", base / "datos"
            )
            db = None
        else:
            # Settings en_proceso valida db_url sqlite; la base PG real se inyecta
            # con el mismo stack P3 (sin worker/cola/arriendo).
            settings = crear_settings_en_proceso(
                f"sqlite:///{(base / 'no-usada.db').as_posix()}", base / "datos"
            )
            db = crear_base_datos(db_pg_url)
        app = crear_app_harness(
            settings,
            reloj=reloj_efectivo,
            db=db,
            proveedor=proveedor,
            ocr=ocr,
            convertidor_pdf=ConvertidorPdfFalso(),
        )
        with TestClient(app) as client:
            for gt in legajos:
                obs, lat = _procesar_un_legajo(client, gt, archivos[gt.legajo_id], tiempo=tiempo)
                observaciones.append(obs)
                latencias[gt.legajo_id] = lat
    total_s = time.perf_counter() - inicio
    return ResultadoModo(
        modo=etiqueta,
        observaciones=observaciones,
        tiempo_total_s=total_s,
        llamadas_proveedor=proveedor.total_llamadas,
        latencias_por_legajo_ms=latencias,
    )


def correr_modo_durable(
    legajos: Sequence[GroundTruth],
    archivos: Mapping[str, Mapping[str, bytes]],
    *,
    pg_url: str,
    config_simulador: ConfigSimulador,
    reloj: Reloj | None = None,
    etiqueta: str = "durable_postgres_worker",
    tiempo: bool = False,
    worker_intervalo: float = 0.005,
    arriendo_segundos: float = 30.0,
    max_intentos: int = 3,
) -> ResultadoModo:
    """Corre el modo durable real (API + worker + PostgreSQL con schema aislado)."""
    simulador = Simulador(config_simulador)
    simuladas = simulador.construir(legajos)
    proveedor = simuladas.crear_proveedor()
    ocr = simuladas.crear_ocr()
    reloj_efectivo: Reloj = reloj if reloj is not None else (lambda: _RELOJ_FIJO)
    inicio = time.perf_counter()
    observaciones: list[dict[str, Any]] = []
    latencias: dict[str, dict[str, float | None]] = {}

    with (
        logs_silenciosos(),
        esquema_postgres(pg_url, "nr") as schema_url,
        tempfile.TemporaryDirectory(prefix="docagent-nr-pg-") as temporal,
    ):
        base = Path(temporal)
        settings = crear_settings_durable(
            schema_url,
            base / "datos",
            arriendo_segundos=arriendo_segundos,
            espera_segundos=30.0,
            espera_intervalo_segundos=0.005,
            max_intentos_paso=max_intentos,
            presupuesto_usd_legajo="0.25",
            presupuesto_usd_corrida="3.00",
            operador=OPERADOR_HARNESS,
        )
        app = crear_app_harness(
            settings,
            reloj=reloj_efectivo,
            proveedor=proveedor,
            ocr=ocr,
            convertidor_pdf=ConvertidorPdfFalso(),
        )
        worker = crear_worker_harness(
            app,
            reloj=reloj_efectivo,
            dueno="worker-no-regresion",
            arriendo_segundos=arriendo_segundos,
            heartbeat_automatico=False,
            max_intentos=max_intentos,
            backoff_base_segundos=4.0,
            backoff_tope_segundos=60.0,
            uniform=uniform_mitad,
        )
        with TestClient(app) as client, WorkerEnHilo(worker, intervalo=worker_intervalo) as hilo:
            for gt in legajos:
                obs, lat = _procesar_un_legajo(client, gt, archivos[gt.legajo_id], tiempo=tiempo)
                observaciones.append(obs)
                latencias[gt.legajo_id] = lat
            hilo.detener_verificado()
    total_s = time.perf_counter() - inicio
    return ResultadoModo(
        modo=etiqueta,
        observaciones=observaciones,
        tiempo_total_s=total_s,
        llamadas_proveedor=getattr(proveedor, "total_llamadas", 0),
        latencias_por_legajo_ms=latencias,
    )


def _diferencias_arbol(
    izq: Any,
    der: Any,
    ruta: str,
    salida: list[dict[str, Any]],
) -> None:
    if type(izq) is not type(der):
        salida.append({"ruta": ruta, "izquierda": izq, "derecha": der})
        return
    if isinstance(izq, dict):
        for clave in sorted(set(izq) | set(der)):
            if clave not in izq:
                salida.append(
                    {"ruta": f"{ruta}.{clave}", "izquierda": "<ausente>", "derecha": der[clave]}
                )
            elif clave not in der:
                salida.append(
                    {"ruta": f"{ruta}.{clave}", "izquierda": izq[clave], "derecha": "<ausente>"}
                )
            else:
                _diferencias_arbol(izq[clave], der[clave], f"{ruta}.{clave}", salida)
        return
    if isinstance(izq, list):
        if len(izq) != len(der):
            salida.append(
                {
                    "ruta": f"{ruta}.longitud",
                    "izquierda": len(izq),
                    "derecha": len(der),
                }
            )
        for indice, (a, b) in enumerate(zip(izq, der, strict=False)):
            _diferencias_arbol(a, b, f"{ruta}[{indice}]", salida)
        return
    if izq != der:
        salida.append({"ruta": ruta, "izquierda": izq, "derecha": der})


def comparar_modos(
    base: ResultadoModo, candidato: ResultadoModo
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Compara observación por observación y devuelve (diferencias, conteos)."""
    por_id_base = {obs["legajo_id"]: obs for obs in base.observaciones}
    por_id_cand = {obs["legajo_id"]: obs for obs in candidato.observaciones}
    diferencias: list[dict[str, Any]] = []
    conteos: Counter[str] = Counter()
    for legajo_id in sorted(set(por_id_base) | set(por_id_cand)):
        if legajo_id not in por_id_base:
            diferencias.append(
                {
                    "legajo_id": legajo_id,
                    "ruta": "legajo",
                    "izquierda": "<ausente>",
                    "derecha": "<presente>",
                }
            )
            continue
        if legajo_id not in por_id_cand:
            diferencias.append(
                {
                    "legajo_id": legajo_id,
                    "ruta": "legajo",
                    "izquierda": "<presente>",
                    "derecha": "<ausente>",
                }
            )
            continue
        obs_base = por_id_base[legajo_id]
        obs_cand = por_id_cand[legajo_id]
        conteos["legajos"] += 1
        conteos["documentos"] += len(obs_base["documentos"])
        conteos["campos"] += len(obs_base["campos"])
        conteos["pasos"] += len(obs_base["pasos"])
        conteos["hallazgos"] += len(obs_base["hallazgos"])
        conteos["excepciones"] += len(obs_base["excepciones"])
        conteos["snapshots"] += 1 if obs_base["snapshot"] is not None else 0
        conteos["contratos"] += len(obs_base["contratos"])
        conteos["uso_por_paso"] += len(obs_base["uso_proveedor"]["por_paso"])
        parciales: list[dict[str, Any]] = []
        _diferencias_arbol(obs_base, obs_cand, legajo_id, parciales)
        for diferencia in parciales:
            diferencias.append({"legajo_id": legajo_id, **diferencia})
    resumen_obs = {
        "estados": dict(sorted(Counter(obs["estado_final"] for obs in base.observaciones).items())),
        "estados_procesamiento": dict(
            sorted(Counter(obs["estado_procesamiento"] for obs in base.observaciones).items())
        ),
        "snapshots": sum(1 for obs in base.observaciones if obs["snapshot"] is not None),
        "contratos": sum(len(obs["contratos"]) for obs in base.observaciones),
    }
    return diferencias, {"comparados": dict(conteos), "resumen": resumen_obs}


def ejecutar_no_regresion(
    directorio_dataset: str | Path,
    *,
    pg_url: str,
    split: str = "eval",
    incluir_tasas_5: bool = False,
    legajos_limite: Sequence[str] | None = None,
) -> dict[str, Any]:
    """No-regresión funcional: eval (tasas 0) SQLite in-process vs durable PG."""
    manifiesto, legajos, archivos = cargar_split(directorio_dataset, split)
    if split == "eval" and len(legajos) != 30:
        raise ErrorDatasetIncompleto(
            f"La no regresión requiere los 30 legajos del split eval y se cargaron {len(legajos)}."
        )
    if legajos_limite is not None:
        permitidos = set(legajos_limite)
        legajos = [gt for gt in legajos if gt.legajo_id in permitidos]

    def _correr(config: ConfigSimulador, nombre: str) -> dict[str, Any]:
        def reloj() -> Any:
            return MOMENTO_FIJO

        sqlite = correr_modo_en_proceso(
            legajos,
            archivos,
            config_simulador=config,
            reloj=reloj,
            etiqueta="en_proceso_sqlite",
        )
        durable = correr_modo_durable(
            legajos,
            archivos,
            pg_url=pg_url,
            config_simulador=config,
            reloj=reloj,
            etiqueta="durable_postgres_worker",
        )
        diferencias, conteos = comparar_modos(sqlite, durable)
        detalle_legajos = []
        for obs in sqlite.observaciones:
            detalle_legajos.append(
                {
                    "legajo_id": obs["legajo_id"],
                    "estado_procesamiento": obs["estado_procesamiento"],
                    "estado_final": obs["estado_final"],
                    "documentos": len(obs["documentos"]),
                    "campos": len(obs["campos"]),
                    "hallazgos": len(obs["hallazgos"]),
                    "excepciones_abiertas": sum(
                        1 for exc in obs["excepciones"] if exc["estado"] == "abierta"
                    ),
                    "snapshot_hash": (
                        None if obs["snapshot"] is None else obs["snapshot"]["hash_contenido"]
                    ),
                    "contratos": [
                        {
                            "version": contrato["version"],
                            "docx_sha256": contrato["docx_sha256"],
                            "pdf_sha256": contrato["pdf_sha256"],
                        }
                        for contrato in obs["contratos"]
                    ],
                }
            )
        return {
            "nombre": nombre,
            "config_simulador": config.model_dump(mode="json"),
            "dataset": {
                "split": split,
                "hash_manifiesto": manifiesto.hash_manifiesto,
                "version": manifiesto.version,
                "legajos": len(legajos),
                "documentos": sum(len(gt.documentos) for gt in legajos),
                "campos_esperados": sum(
                    len(campos) for gt in legajos for campos in gt.campos.values()
                ),
            },
            "modos": [
                {
                    "modo": sqlite.modo,
                    "llamadas_proveedor": sqlite.llamadas_proveedor,
                    "tiempo_total_s": round(sqlite.tiempo_total_s, 3),
                },
                {
                    "modo": durable.modo,
                    "llamadas_proveedor": durable.llamadas_proveedor,
                    "tiempo_total_s": round(durable.tiempo_total_s, 3),
                },
            ],
            "comparados": conteos["comparados"],
            "resumen_funcional": conteos["resumen"],
            "diferencias_total": len(diferencias),
            "diferencias": diferencias,
            "detalle_legajos": detalle_legajos,
            "politica_aprobacion": (
                "Se aprueba (POST /aprobar) y genera contrato (POST /contrato) solo "
                "cuando el Legajo queda en listo_para_aprobacion; los Legajos en "
                "requiere_revision no se aprueban ni generan Contrato en la "
                "comparación (la compuerta humana de P3 no se automatiza)."
            ),
        }

    resultado: dict[str, Any] = {
        "tasas_0": _correr(SIN_PERTURBACIONES, "tasas_0"),
    }
    if incluir_tasas_5:
        resultado["tasas_5"] = _correr(ConfigSimulador(), "tasas_5")
    return resultado


@contextmanager
def _sin_uso() -> Any:
    yield None


__all__ = [
    "ORDEN_PASOS",
    "SIN_PERTURBACIONES",
    "ErrorDatasetIncompleto",
    "ResultadoModo",
    "cargar_split",
    "comparar_modos",
    "correr_modo_durable",
    "correr_modo_en_proceso",
    "ejecutar_no_regresion",
    "observar_legajo",
    "subir_gt",
]
