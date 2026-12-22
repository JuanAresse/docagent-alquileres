"""Smoke E2E de DocAgent contra un stack levantado (o un TestClient en tests).

Recorre el flujo completo sin clave con los fixtures que escribe ``docagent
seed`` (ProveedorFalso/OcrFalso):

1. Salud: ``GET /api/health`` y ``GET /api/ready`` en 200 y UI ``/`` accesible
   con el aviso de solo datos sintéticos.
2. Legajo con discrepancia de fuentes (``dev-003`` del dataset, cuyo fixture del
   Proveedor altera ``ingreso_neto`` +2 %): subir su ZIP → ``POST /procesar`` →
   Excepción ``R10_confianza_minima`` con Evidencia y candidatos → resolver por
   API con ``asignar_valor`` eligiendo el valor del OCR → el Legajo queda
   ``listo_para_aprobacion`` sin Excepciones abiertas.
3. Legajo limpio (``dev-004``): subir su ZIP → ``POST /procesar`` → queda
   ``listo_para_aprobacion`` sin Excepciones.
4. En ambos: ``POST /aprobar`` → Snapshot aprobado v1 → ``POST /contrato`` →
   descargar DOCX y PDF verificando Content-Type, bytes mágicos, SHA-256 y
   tamaño → ``GET /auditoria`` y ``GET /auditoria/integridad`` válida.

No imprime secretos ni valores personales (todo es sintético). Cualquier
desvío lanza :class:`ErrorSmoke` con un mensaje legible.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx

from docagent.contrato import (
    TIPO_CONTENIDO_DOCX,
    TIPO_CONTENIDO_PDF,
    VERSION_PLANTILLA,
)
from docagent.dataset import GroundTruth, cargar_ground_truth

MOTIVO_SMOKE = "Smoke E2E: se asigna el valor respaldado por el OCR del recibo."
CAMPOS_CONFIANZA_BAJA = "campos_confianza_baja"


class ErrorSmoke(RuntimeError):
    """El smoke E2E encontró una respuesta o un estado inesperado."""


def _cuerpo(respuesta: httpx.Response, paso: str) -> Any:
    try:
        return respuesta.json()
    except ValueError as exc:
        raise ErrorSmoke(
            f"{paso}: la respuesta no es JSON (HTTP {respuesta.status_code})."
        ) from exc


def _resumen_error_http(respuesta: httpx.Response) -> str:
    """Resumen saneado de error: solo ``codigo`` y ``mensaje`` del envelope JSON."""
    try:
        datos: Any = respuesta.json()
    except ValueError:
        return ""
    if not isinstance(datos, dict):
        return ""
    detalle = datos.get("detail")
    origen: Mapping[str, Any] = detalle if isinstance(detalle, dict) else datos
    codigo = origen.get("codigo")
    mensaje = origen.get("mensaje")
    partes = [str(parte) for parte in (codigo, mensaje) if isinstance(parte, str) and parte]
    return ": " + " — ".join(partes) if partes else ""


def _objeto(respuesta: httpx.Response, paso: str) -> dict[str, Any]:
    datos = _cuerpo(respuesta, paso)
    if not isinstance(datos, dict):
        raise ErrorSmoke(f"{paso}: se esperaba un objeto JSON.")
    return datos


def _lista(respuesta: httpx.Response, paso: str) -> list[Any]:
    datos = _cuerpo(respuesta, paso)
    if not isinstance(datos, list):
        raise ErrorSmoke(f"{paso}: se esperaba una lista JSON.")
    return datos


def _exigir(
    respuesta: httpx.Response, esperado: int | tuple[int, ...], paso: str
) -> None:
    codigos = (esperado,) if isinstance(esperado, int) else esperado
    if respuesta.status_code not in codigos:
        raise ErrorSmoke(
            f"{paso}: HTTP {respuesta.status_code} (se esperaba {codigos})"
            f"{_resumen_error_http(respuesta)}."
        )


def _sha256(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _zip_de_legajo(dataset_dir: Path, origen: str, gt: GroundTruth) -> bytes:
    """ZIP en memoria con los documentos del legajo del dataset (sin escritura a disco)."""
    base = dataset_dir / "dev" / origen
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archivo_zip:
        for documento in gt.documentos:
            nombre = documento.archivo
            datos = (base / nombre).read_bytes()
            if _sha256(datos) != documento.sha256:
                raise ErrorSmoke(
                    f"El documento {origen}/{nombre} no coincide con el SHA-256 del Ground truth."
                )
            archivo_zip.writestr(nombre, datos)
    return buffer.getvalue()


def _cargar_gt(dataset_dir: Path, origen: str) -> GroundTruth:
    ruta = dataset_dir / "dev" / origen / "ground_truth.json"
    if not ruta.is_file():
        raise ErrorSmoke(
            f"No se encontró el Ground truth de {origen} en {ruta}. "
            "Ejecutá el smoke desde la raíz del repo (o pasá --dataset)."
        )
    try:
        return cargar_ground_truth(ruta)
    except ValueError as exc:
        raise ErrorSmoke(f"Ground truth inválido: {ruta}") from exc


def _evento(eventos: list[Any], tipo_evento: str) -> dict[str, Any] | None:
    for evento in eventos:
        if isinstance(evento, dict) and evento.get("tipo_evento") == tipo_evento:
            return evento
    return None


def _descargar_y_verificar_contrato(
    cliente: httpx.Client, legajo_id: str, contrato: Mapping[str, Any], paso: str
) -> dict[str, int]:
    version = contrato["version"]
    if not isinstance(version, int):
        raise ErrorSmoke(f"{paso}: versión de contrato inválida.")
    if contrato.get("plantilla") != VERSION_PLANTILLA:
        raise ErrorSmoke(f"{paso}: plantilla inesperada {contrato.get('plantilla')!r}.")
    bytes_por_formato: dict[str, int] = {}
    especificaciones = (
        (
            "docx",
            "docx_sha256",
            b"PK\x03\x04",
            TIPO_CONTENIDO_DOCX,
        ),
        (
            "pdf",
            "pdf_sha256",
            b"%PDF-",
            TIPO_CONTENIDO_PDF,
        ),
    )
    for formato, campo_hash, magia, tipo_contenido in especificaciones:
        respuesta = cliente.get(
            f"/api/legajos/{legajo_id}/contrato/{version}/{formato}"
        )
        _exigir(respuesta, 200, f"{paso}: descargar {formato.upper()}")
        recibido = respuesta.headers.get("content-type", "").split(";", 1)[0].strip()
        if recibido != tipo_contenido:
            raise ErrorSmoke(
                f"{paso}: Content-Type de {formato} {recibido!r} != {tipo_contenido!r}."
            )
        contenido = respuesta.content
        if len(contenido) < 1000:
            raise ErrorSmoke(f"{paso}: el {formato.upper()} descargado es demasiado chico.")
        if not contenido.startswith(magia):
            raise ErrorSmoke(f"{paso}: el {formato.upper()} no empieza con {magia!r}.")
        if formato == "pdf" and b"%%EOF" not in contenido[-2048:]:
            raise ErrorSmoke(f"{paso}: el PDF no termina con %%EOF.")
        if _sha256(contenido) != contrato[campo_hash]:
            raise ErrorSmoke(
                f"{paso}: el SHA-256 del {formato.upper()} descargado no coincide "
                "con el Contrato generado."
            )
        bytes_por_formato[formato] = len(contenido)
    return bytes_por_formato


def _verificar_auditoria(
    cliente: httpx.Client, legajo_id: str, paso: str, *, con_excepcion: bool
) -> dict[str, Any]:
    respuesta = cliente.get(f"/api/legajos/{legajo_id}/auditoria")
    _exigir(respuesta, 200, f"{paso}: GET auditoría")
    eventos = _lista(respuesta, f"{paso}: GET auditoría")
    if not eventos:
        raise ErrorSmoke(f"{paso}: la auditoría del Legajo está vacía.")
    secuencias = [
        evento.get("secuencia") if isinstance(evento, dict) else None for evento in eventos
    ]
    if secuencias != list(range(1, len(eventos) + 1)):
        raise ErrorSmoke(f"{paso}: secuencias de auditoría no contiguas: {secuencias!r}.")
    for evento in eventos:
        if not isinstance(evento, dict):
            raise ErrorSmoke(f"{paso}: evento de auditoría inválido.")
        hash_evento = evento.get("hash_evento")
        if not isinstance(hash_evento, str) or len(hash_evento) != 64:
            raise ErrorSmoke(f"{paso}: evento de auditoría sin hash SHA-256.")
    for tipo in ("legajo_recibido", "legajo_aprobado", "contrato_generado"):
        if _evento(eventos, tipo) is None:
            raise ErrorSmoke(f"{paso}: falta el evento de auditoría '{tipo}'.")
    if con_excepcion and _evento(eventos, "excepcion_resuelta") is None:
        raise ErrorSmoke(f"{paso}: falta el evento de auditoría 'excepcion_resuelta'.")

    integridad_resp = cliente.get(
        f"/api/legajos/{legajo_id}/auditoria/integridad"
    )
    _exigir(integridad_resp, 200, f"{paso}: GET integridad de auditoría")
    integridad = _objeto(integridad_resp, f"{paso}: GET integridad de auditoría")
    if integridad.get("valido") is not True:
        raise ErrorSmoke(
            f"{paso}: la integridad de auditoría no es válida (valido != true)."
        )
    if integridad.get("cantidad_eventos") != len(eventos):
        raise ErrorSmoke(
            f"{paso}: cantidad_eventos de integridad no coincide con los eventos."
        )
    if integridad.get("motivo") is not None:
        raise ErrorSmoke(f"{paso}: integridad válida con motivo {integridad.get('motivo')!r}.")
    return {"eventos": len(eventos), "integridad_valida": True}


def _cerrar_legajo(
    cliente: httpx.Client,
    legajo_id: str,
    detalle: Mapping[str, Any],
    paso: str,
    *,
    con_excepcion: bool,
) -> dict[str, Any]:
    """Aprueba, genera contrato, descarga DOCX/PDF y verifica auditoría."""
    aprobacion = cliente.post(f"/api/legajos/{legajo_id}/aprobar")
    _exigir(aprobacion, 200, f"{paso}: POST /aprobar")
    aprobado = _objeto(aprobacion, f"{paso}: POST /aprobar")
    if aprobado.get("estado") != "aprobado":
        raise ErrorSmoke(
            f"{paso}: tras aprobar el estado es {aprobado.get('estado')!r}, no 'aprobado'."
        )
    snapshot = aprobado.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ErrorSmoke(f"{paso}: la aprobación no devolvió el Snapshot aprobado.")
    if snapshot.get("version") != 1 or not isinstance(snapshot.get("hash_contenido"), str):
        raise ErrorSmoke(f"{paso}: Snapshot aprobado inválido.")
    if len(snapshot["hash_contenido"]) != 64 or not snapshot.get("aprobado_por"):
        raise ErrorSmoke(f"{paso}: Snapshot aprobado sin hash o aprobador.")

    generacion = cliente.post(f"/api/legajos/{legajo_id}/contrato")
    _exigir(generacion, 201, f"{paso}: POST /contrato")
    contrato = _objeto(generacion, f"{paso}: POST /contrato")
    for campo in ("docx_sha256", "pdf_sha256"):
        valor = contrato.get(campo)
        if not isinstance(valor, str) or len(valor) != 64:
            raise ErrorSmoke(f"{paso}: contrato sin {campo} SHA-256.")
    if contrato.get("version") != 1:
        raise ErrorSmoke(f"{paso}: versión de contrato inesperada {contrato.get('version')!r}.")
    if contrato.get("snapshot_hash") != snapshot.get("hash_contenido"):
        raise ErrorSmoke(f"{paso}: el contrato no referencia el hash del Snapshot aprobado.")
    # En contrato_generado, POST /contrato es idempotente (200, mismo contrato).
    repetida = cliente.post(f"/api/legajos/{legajo_id}/contrato")
    _exigir(repetida, 200, f"{paso}: POST /contrato idempotente")
    contrato_repetido = _objeto(repetida, f"{paso}: POST /contrato idempotente")
    if contrato_repetido.get("id") != contrato.get("id"):
        raise ErrorSmoke(f"{paso}: POST /contrato duplicó el contrato en vez de ser idempotente.")

    final = cliente.get(f"/api/legajos/{legajo_id}")
    _exigir(final, 200, f"{paso}: GET detalle final")
    detalle_final = _objeto(final, f"{paso}: GET detalle final")
    if detalle_final.get("estado") != "contrato_generado":
        raise ErrorSmoke(
            f"{paso}: el estado final es {detalle_final.get('estado')!r}, "
            "no 'contrato_generado'."
        )
    contratos = detalle_final.get("contratos")
    if not isinstance(contratos, list) or len(contratos) != 1:
        raise ErrorSmoke(f"{paso}: se esperaba exactamente un Contrato generado.")
    tamanos = _descargar_y_verificar_contrato(cliente, legajo_id, contrato, paso)
    auditoria = _verificar_auditoria(
        cliente, legajo_id, paso, con_excepcion=con_excepcion
    )
    return {
        "legajo_id": legajo_id,
        "estado_final": detalle_final["estado"],
        "contrato_version": contrato["version"],
        "docx_sha256": contrato["docx_sha256"],
        "pdf_sha256": contrato["pdf_sha256"],
        "docx_bytes": tamanos["docx"],
        "pdf_bytes": tamanos["pdf"],
        "eventos_auditoria": auditoria["eventos"],
        "integridad_auditoria": True,
        "aprobado_por": snapshot["aprobado_por"],
        "paso_previo": paso,
        "estado_antes_de_aprobar": detalle.get("estado"),
    }


def _subir_y_procesar(
    cliente: httpx.Client, dataset_dir: Path, origen: str, paso: str
) -> tuple[str, dict[str, Any], GroundTruth]:
    gt = _cargar_gt(dataset_dir, origen)
    zip_bytes = _zip_de_legajo(dataset_dir, origen, gt)
    subida = cliente.post(
        "/api/legajos",
        files={"archivos": (f"{origen}.zip", zip_bytes, "application/zip")},
        data={"fecha_referencia": gt.fecha_referencia},
    )
    _exigir(subida, 201, f"{paso}: subir ZIP")
    creado = _objeto(subida, f"{paso}: subir ZIP")
    legajo_id = creado.get("id")
    if not isinstance(legajo_id, str) or not legajo_id:
        raise ErrorSmoke(f"{paso}: la carga no devolvió el id del Legajo.")
    if creado.get("estado") != "ingresado":
        raise ErrorSmoke(f"{paso}: el Legajo recién creado no está 'ingresado'.")
    if len(creado.get("documentos", [])) != len(gt.documentos):
        raise ErrorSmoke(f"{paso}: la carga no registró todos los Documentos del ZIP.")
    procesado = cliente.post(f"/api/legajos/{legajo_id}/procesar")
    _exigir(procesado, 200, f"{paso}: POST /procesar")
    detalle = _objeto(procesado, f"{paso}: POST /procesar")
    return legajo_id, detalle, gt


def _ejecutar_caso_discrepancia(
    cliente: httpx.Client, dataset_dir: Path, origen: str, anotar: Callable[[str], None]
) -> dict[str, Any]:
    paso = f"discrepancia ({origen})"
    legajo_id, detalle, _gt = _subir_y_procesar(cliente, dataset_dir, origen, paso)
    if detalle.get("estado") != "requiere_revision":
        raise ErrorSmoke(
            f"{paso}: se esperaba requiere_revision tras procesar y quedó "
            f"{detalle.get('estado')!r}."
        )
    abiertas = [
        excepcion
        for excepcion in detalle.get("excepciones", [])
        if isinstance(excepcion, dict) and excepcion.get("estado") == "abierta"
    ]
    excepcion_r10 = next(
        (e for e in abiertas if e.get("regla_id") == "R10_confianza_minima"), None
    )
    if excepcion_r10 is None:
        raise ErrorSmoke(
            f"{paso}: no se abrió la Excepción R10_confianza_minima "
            f"(abiertas: {[e.get('regla_id') for e in abiertas]})."
        )
    comparados = excepcion_r10.get("valores_comparados")
    if not isinstance(comparados, dict):
        raise ErrorSmoke(f"{paso}: la Excepción R10 no trae valores_comparados.")
    bajas = comparados.get(CAMPOS_CONFIANZA_BAJA)
    if not isinstance(bajas, list) or not bajas:
        raise ErrorSmoke(f"{paso}: la Excepción R10 no informa campos de confianza baja.")
    baja = next(
        (
            item
            for item in bajas
            if isinstance(item, dict) and item.get("campo") == "ingreso_neto"
        ),
        None,
    )
    if baja is None:
        raise ErrorSmoke(f"{paso}: la discrepancia no corresponde a ingreso_neto.")
    documento_id = baja.get("documento_id")
    campo = baja.get("campo")
    candidatos = baja.get("candidatos")
    if (
        not isinstance(documento_id, int)
        or not isinstance(campo, str)
        or not isinstance(candidatos, dict)
        or set(candidatos) != {"proveedor", "ocr"}
    ):
        raise ErrorSmoke(f"{paso}: la Excepción R10 no trae candidatos proveedor/ocr.")
    if baja.get("causa") != "discrepancia_fuentes":
        raise ErrorSmoke(f"{paso}: causa inesperada {baja.get('causa')!r}.")
    if candidatos["proveedor"] == candidatos["ocr"]:
        raise ErrorSmoke(f"{paso}: los candidatos proveedor y OCR no difieren.")
    if baja.get("confianza") != "baja":
        raise ErrorSmoke(f"{paso}: el campo en discrepancia no tiene confianza baja.")

    # Evidencia del Campo extraído en el detalle del Legajo.
    campo_detalle = next(
        (
            item
            for item in detalle.get("campos", [])
            if isinstance(item, dict)
            and item.get("documento_id") == documento_id
            and item.get("campo") == campo
        ),
        None,
    )
    if campo_detalle is None:
        raise ErrorSmoke(f"{paso}: no se encontró el Campo extraído {campo}.")
    evidencia = campo_detalle.get("evidencia")
    if not isinstance(evidencia, dict):
        raise ErrorSmoke(f"{paso}: el Campo {campo} en discrepancia no tiene Evidencia.")
    if (
        not isinstance(evidencia.get("pagina"), int)
        or evidencia["pagina"] < 1
        or not str(evidencia.get("fragmento", "")).strip()
    ):
        raise ErrorSmoke(f"{paso}: la Evidencia del Campo {campo} está incompleta.")
    if campo_detalle.get("confianza") != "baja" or campo_detalle.get("candidatos") != candidatos:
        raise ErrorSmoke(f"{paso}: el detalle del Campo {campo} no refleja la discrepancia.")
    anotar(
        f"ok {paso}: Legajo {legajo_id} en requiere_revision; R10 sobre {campo} "
        f"con candidatos proveedor/ocr y Evidencia página {evidencia['pagina']}"
    )

    excepcion_id = excepcion_r10.get("id")
    if not isinstance(excepcion_id, int):
        raise ErrorSmoke(f"{paso}: la Excepción no tiene id.")
    resolucion = cliente.post(
        f"/api/legajos/{legajo_id}/excepciones/{excepcion_id}/resolver",
        json={
            "accion": "asignar_valor",
            "motivo": MOTIVO_SMOKE,
            "valor": candidatos["ocr"],
            "documento_id": documento_id,
            "campo": campo,
        },
    )
    _exigir(resolucion, 200, f"{paso}: resolver Excepción R10")
    resuelto = _objeto(resolucion, f"{paso}: resolver Excepción R10")
    if resuelto.get("estado") != "listo_para_aprobacion":
        raise ErrorSmoke(
            f"{paso}: tras resolver la Excepción el estado es "
            f"{resuelto.get('estado')!r}, no 'listo_para_aprobacion'."
        )
    abiertas_despues = [
        e
        for e in resuelto.get("excepciones", [])
        if isinstance(e, dict) and e.get("estado") == "abierta"
    ]
    if abiertas_despues:
        raise ErrorSmoke(
            f"{paso}: quedaron Excepciones abiertas tras resolver: "
            f"{[e.get('regla_id') for e in abiertas_despues]}."
        )
    campo_corregido = next(
        (
            item
            for item in resuelto.get("campos", [])
            if isinstance(item, dict)
            and item.get("documento_id") == documento_id
            and item.get("campo") == campo
        ),
        None,
    )
    if (
        campo_corregido is None
        or campo_corregido.get("valor") != candidatos["ocr"]
        or campo_corregido.get("origen") != "correccion_humana"
        or campo_corregido.get("confianza") != "alta"
    ):
        raise ErrorSmoke(
            f"{paso}: el Campo {campo} no quedó con el valor del OCR como corrección humana."
        )
    anotar(
        f"ok {paso}: Excepción {excepcion_id} resuelta con asignar_valor; "
        "Legajo en listo_para_aprobacion"
    )
    return _cerrar_legajo(
        cliente, legajo_id, resuelto, paso, con_excepcion=True
    )


def _ejecutar_caso_limpio(
    cliente: httpx.Client, dataset_dir: Path, origen: str, anotar: Callable[[str], None]
) -> dict[str, Any]:
    paso = f"limpio ({origen})"
    legajo_id, detalle, _gt = _subir_y_procesar(cliente, dataset_dir, origen, paso)
    if detalle.get("estado") != "listo_para_aprobacion":
        raise ErrorSmoke(
            f"{paso}: se esperaba listo_para_aprobacion y quedó {detalle.get('estado')!r}."
        )
    abiertas = [
        e
        for e in detalle.get("excepciones", [])
        if isinstance(e, dict) and e.get("estado") == "abierta"
    ]
    if abiertas:
        raise ErrorSmoke(
            f"{paso}: el Legajo limpio tiene Excepciones abiertas: "
            f"{[e.get('regla_id') for e in abiertas]}."
        )
    anotar(f"ok {paso}: Legajo {legajo_id} en listo_para_aprobacion sin Excepciones")
    return _cerrar_legajo(cliente, legajo_id, detalle, paso, con_excepcion=False)


def ejecutar_smoke_e2e(
    cliente: httpx.Client,
    *,
    dataset_dir: Path,
    progreso: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Ejecuta el smoke E2E contra ``cliente`` y devuelve un resumen JSON-serializable."""
    anotar = progreso if progreso is not None else (lambda _mensaje: None)

    salud = cliente.get("/api/health")
    _exigir(salud, 200, "salud")
    cuerpo_salud = _objeto(salud, "salud")
    if cuerpo_salud.get("estado") != "ok":
        raise ErrorSmoke("salud: respuesta inesperada (estado != ok).")
    listo = cliente.get("/api/ready")
    _exigir(listo, 200, "readiness")
    cuerpo_listo = _objeto(listo, "readiness")
    if cuerpo_listo.get("estado") != "ok" or cuerpo_listo.get("base") != "ok":
        raise ErrorSmoke("readiness: respuesta inesperada (estado/base != ok).")
    anotar("ok salud: /api/health y /api/ready en 200")

    ui = cliente.get("/")
    _exigir(ui, 200, "UI inicial")
    html = ui.text.lower()
    if "solo datos sintéticos" not in html or "operador:" not in html:
        raise ErrorSmoke(
            "UI inicial: falta el aviso de solo datos sintéticos o el Operador activo."
        )
    anotar("ok UI: / responde 200 con aviso de datos sintéticos y Operador activo")

    discrepancia = _ejecutar_caso_discrepancia(cliente, dataset_dir, "dev-003", anotar)
    limpio = _ejecutar_caso_limpio(cliente, dataset_dir, "dev-004", anotar)
    anotar(
        "ok contrato: DOCX y PDF descargados con Content-Type, bytes mágicos y SHA-256 "
        "verificados; auditoría íntegra"
    )
    return {
        "salud": True,
        "ui": True,
        "legajos": [discrepancia, limpio],
        "integridad_auditoria": True,
    }


__all__ = ["ErrorSmoke", "ejecutar_smoke_e2e"]
