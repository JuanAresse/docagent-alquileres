"""Ticket 18: aprobación durable de P3 y Generación como tarea durable (PG real)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_contrato import (
    VALORES_ESPERADOS_DEV001,
    rutas_contrato,
    texto_golden,
)
from ayudas_durable import (
    RelojControlable,
    WorkerEnHilo,
    crear_app_durable,
    crear_worker,
    esperar_hasta,
    subir_legajo_durable,
)
from ayudas_revision import (
    OPERADOR,
    campo_de,
    documento_id_de,
    excepcion_de,
    fijar_fixtures_proveedor,
    poner_ocr_etiquetado,
    sembrar_legajo,
)
from ayudas_verificacion import fixtures_para_gt, gt_limpio, mutar_campo
from docagent.api.dependencias import crear_generador
from docagent.contrato import (
    VERSION_PLANTILLA,
    ConvertidorPdfFalso,
    GeneradorContrato,
    extraer_texto_docx,
    extraer_texto_pdf,
    normalizar_texto,
)
from docagent.dominio import NombrePaso
from docagent.durable import EstadoTarea, TipoTarea
from docagent.durable.modelos import ErrorTareaDurable
from docagent.durable.repositorio import (
    crear_o_unir_tarea,
    marcar_tarea_fallida,
    obtener_error_tarea,
    reclamar_tarea,
)
from docagent.pipeline.entradas import VERSION_GENERACION, hash_entradas_generacion
from docagent.pipeline.modelos import ErrorPaso
from docagent.revision import obtener_snapshot_aprobado

pytestmark = pytest.mark.postgres


class ConvertidorPdfPausable(ConvertidorPdfFalso):
    """Conversor que pausa la primera conversión hasta liberar el evento."""

    def __init__(self) -> None:
        super().__init__()
        self.primera_entrada = threading.Event()
        self.liberar_primera = threading.Event()
        self._lock = threading.Lock()
        self._pausada = False

    def convertir(self, docx: bytes) -> bytes:
        with self._lock:
            pausar = not self._pausada
            self._pausada = True
        if pausar:
            self.primera_entrada.set()
            assert self.liberar_primera.wait(timeout=40)
        return super().convertir(docx)


class ConvertidorPdfAvanzaReloj(ConvertidorPdfFalso):
    """Conversor que avanza el reloj controlado durante la conversión."""

    def __init__(
        self, reloj: RelojControlable, *, segundos: float = 5.0, fallar: bool = False
    ) -> None:
        super().__init__(fallar_siempre=fallar)
        self._reloj = reloj
        self._segundos = segundos

    def convertir(self, docx: bytes) -> bytes:
        self._reloj.avanzar(self._segundos)
        return super().convertir(docx)


def _detalle(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _ejecucion(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}/ejecucion")
    assert respuesta.status_code == 200, respuesta.text
    datos: dict[str, Any] = respuesta.json()
    return datos


def _post_en_hilo(client: TestClient, ruta: str, salida: list[Any]) -> threading.Thread:
    def _post() -> None:
        salida.append(client.post(ruta))

    hilo = threading.Thread(target=_post)
    hilo.start()
    return hilo


def _archivos_en(directorio: Path) -> list[Path]:
    if not directorio.exists():
        return []
    return sorted(ruta for ruta in directorio.rglob("*") if ruta.is_file())


def _contar(
    db: Any, tabla: str, legajo_id: str, *, paso: str | None = None
) -> int:
    with db.lectura() as con:
        if tabla == "pasos":
            fila = con.execute(
                "SELECT COUNT(*) AS total FROM pasos WHERE legajo_id = ? AND paso = ?",
                (legajo_id, paso or "generacion"),
            ).fetchone()
        elif tabla == "snapshots_aprobados":
            fila = con.execute(
                "SELECT COUNT(*) AS total FROM snapshots_aprobados WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchone()
        else:
            fila = con.execute(
                f"SELECT COUNT(*) AS total FROM {tabla} WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchone()
    assert fila is not None
    return int(fila["total"])


def _procesar_durable(
    client: TestClient,
    app: Any,
    reloj: Any,
    gt: dict[str, Any],
    *,
    dueno: str = "worker-proc",
) -> tuple[str, dict[str, Any]]:
    legajo_id = subir_legajo_durable(client, gt)
    with WorkerEnHilo(crear_worker(app, reloj, dueno=dueno)):
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return legajo_id, cuerpo


def _preparar_aprobado(
    client: TestClient,
    app: Any,
    reloj: Any,
    gt: dict[str, Any],
    *,
    dueno: str = "worker-preparar",
) -> str:
    """Sube, procesa con worker y aprueba un Legajo limpio en modo durable."""
    legajo_id, detalle = _procesar_durable(
        client, app, reloj, gt, dueno=f"{dueno}-proc"
    )
    assert detalle["estado"] == "listo_para_aprobacion", detalle["estado"]
    aprobacion = client.post(f"/api/legajos/{legajo_id}/aprobar")
    assert aprobacion.status_code == 200, aprobacion.text
    assert aprobacion.json()["estado"] == "aprobado"
    return legajo_id


def test_flujo_durable_excepcion_resolver_aprobar_contrato_y_descargas(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    fx_prov, fx_ocr = fixtures_para_gt(gt)
    poner_ocr_etiquetado(gt, fx_ocr, ["contrato"])
    fijar_fixtures_proveedor(
        gt, fx_prov, valores={("contrato", "fecha_inicio"): "10/07/2026"}
    )
    app, _proveedor, _ocr, reloj = crear_app_durable(
        pg_url,
        tmp_path,
        gt=gt,
        fixtures_proveedor=fx_prov,
        fixtures_ocr=fx_ocr,
    )
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-proc")):
            procesado = client.post(f"/api/legajos/{legajo_id}/procesar")
            assert procesado.status_code == 200, procesado.text
            detalle_revision = procesado.json()

        assert detalle_revision["estado"] == "requiere_revision"
        assert detalle_revision["snapshot"] is None
        excepcion = excepcion_de(detalle_revision, "R10_confianza_minima")
        contrato_doc_id = documento_id_de(detalle_revision, "contrato_alquiler")
        assert campo_de(detalle_revision, contrato_doc_id, "fecha_inicio")[
            "candidatos"
        ] == {"proveedor": "2026-07-10", "ocr": "2026-07-22"}

        # La tarea de procesamiento termina completada y sin arriendo retenido.
        ejec_proc = _ejecucion(client, legajo_id)
        assert len(ejec_proc["tareas"]) == 1
        tarea_proc = ejec_proc["tareas"][0]
        assert tarea_proc["tipo"] == TipoTarea.PROCESAR_LEGAJO.value
        assert tarea_proc["estado"] == EstadoTarea.COMPLETADA.value
        assert tarea_proc["arriendo_vencimiento"] is None

        # Resolver excepción usa la re-verificación inline de P3, sin tarea nueva.
        resolucion = client.post(
            f"/api/legajos/{legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={
                "accion": "asignar_valor",
                "motivo": "Prevalece el valor del OCR",
                "valor": "2026-07-22",
            },
        )
        assert resolucion.status_code == 200, resolucion.text
        assert resolucion.json()["estado"] == "listo_para_aprobacion"
        assert len(_ejecucion(client, legajo_id)["tareas"]) == 1

        aprobacion = client.post(f"/api/legajos/{legajo_id}/aprobar")
        assert aprobacion.status_code == 200, aprobacion.text
        detalle_aprobado = aprobacion.json()
        assert detalle_aprobado["estado"] == "aprobado"
        snapshot = detalle_aprobado["snapshot"]
        assert snapshot["version"] == 1
        assert snapshot["aprobado_por"] == OPERADOR
        assert len(_ejecucion(client, legajo_id)["tareas"]) == 1

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-gen")):
            generado = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert generado.status_code == 201, generado.text
        contrato = generado.json()
        assert contrato["version"] == 1
        assert contrato["plantilla"] == VERSION_PLANTILLA
        assert contrato["snapshot_version"] == 1
        assert contrato["snapshot_hash"] == snapshot["hash_contenido"]
        assert contrato["generado_por"] == OPERADOR
        assert contrato["generado_en"] == "2026-03-10T09:30:00Z"

        ejec_final = _ejecucion(client, legajo_id)
        assert [t["tipo"] for t in ejec_final["tareas"]] == [
            TipoTarea.PROCESAR_LEGAJO.value,
            TipoTarea.GENERAR_CONTRATO.value,
        ]
        tarea_gen = ejec_final["tareas"][1]
        assert tarea_gen["estado"] == EstadoTarea.COMPLETADA.value
        assert tarea_gen["arriendo_vencimiento"] is None
        assert len(tarea_gen["intentos"]) == 1
        intento_gen = tarea_gen["intentos"][0]
        assert intento_gen["estado"] == "completado"
        assert len(intento_gen["trace_id"]) == 32

        detalle_final = _detalle(client, legajo_id)
        assert detalle_final["estado"] == "contrato_generado"
        assert detalle_final["snapshot"] == snapshot
        assert detalle_final["contratos"] == [contrato]
        pasos = {paso["paso"]: paso for paso in detalle_final["pasos"]}
        generacion = pasos["generacion"]
        assert generacion["estado"] == "completado"
        assert generacion["version_paso"] == VERSION_GENERACION
        assert generacion["intento"] == 1
        assert generacion["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )

        # Descargas DOCX/PDF con hashes coincidentes y texto esperado.
        for formato, media_type in (
            (
                "docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ),
            ("pdf", "application/pdf"),
        ):
            descarga = client.get(f"/api/legajos/{legajo_id}/contrato/1/{formato}")
            assert descarga.status_code == 200, descarga.text
            assert descarga.headers["content-type"] == media_type
            assert (
                hashlib.sha256(descarga.content).hexdigest()
                == contrato[f"{formato}_sha256"]
            )
        docx = client.get(f"/api/legajos/{legajo_id}/contrato/1/docx").content
        pdf = client.get(f"/api/legajos/{legajo_id}/contrato/1/pdf").content
        texto_docx = normalizar_texto(extraer_texto_docx(docx))
        texto_pdf = normalizar_texto(extraer_texto_pdf(pdf))
        assert texto_docx == texto_pdf == texto_golden()
        for valor in VALORES_ESPERADOS_DEV001.values():
            assert valor in texto_docx
        assert "22/07/2026" in texto_docx

        # Auditoría íntegra: contrato_generado con actor Operador y trace del intento.
        integridad = client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()
        assert integridad["valido"] is True
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        eventos_contrato = [
            evento for evento in eventos if evento["tipo_evento"] == "contrato_generado"
        ]
        assert len(eventos_contrato) == 1
        assert eventos_contrato[0]["actor"] == OPERADOR
        assert eventos_contrato[0]["payload"]["trace_id"] == intento_gen["trace_id"]

        # En contrato_generado devuelve el existente 200 sin tarea ni escrituras.
        ruta_docx, ruta_pdf = rutas_contrato(
            app.state.servicios.settings.data_dir, legajo_id, 1
        )
        bytes_antes = (ruta_docx.read_bytes(), ruta_pdf.read_bytes())
        segunda = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert segunda.status_code == 200, segunda.text
        assert segunda.json() == contrato
        assert _ejecucion(client, legajo_id) == ejec_final
        assert len(client.get(f"/api/legajos/{legajo_id}/auditoria").json()) == len(
            eventos
        )
        assert (ruta_docx.read_bytes(), ruta_pdf.read_bytes()) == bytes_antes


def test_contrato_durable_es_409_en_estados_invalidos_sin_crear_tarea(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        db = app.state.servicios.db
        ingresado = subir_legajo_durable(client, gt)
        listo, detalle_listo = _procesar_durable(client, app, reloj, gt)
        assert detalle_listo["estado"] == "listo_para_aprobacion"

        rechazado, detalle_rech = _procesar_durable(
            client, app, reloj, gt_limpio(), dueno="worker-rech"
        )
        assert detalle_rech["estado"] == "listo_para_aprobacion"
        rechazo = client.post(
            f"/api/legajos/{rechazado}/rechazar",
            json={"motivo": "Documentación inviable"},
        )
        assert rechazo.status_code == 200, rechazo.text
        assert rechazo.json()["estado"] == "rechazado"

        sembrar_legajo(db, "legajo-revision-durable", "requiere_revision", abiertas=1)
        sembrar_legajo(db, "legajo-en-proceso-durable", "en_procesamiento", documentos=0)
        sembrar_legajo(db, "legajo-error-durable", "error_procesamiento", documentos=0)
        sembrar_legajo(db, "legajo-aprobado-sin-snapshot", "aprobado", documentos=0)

        casos = [
            (ingresado, "transicion_invalida"),
            (listo, "transicion_invalida"),
            ("legajo-revision-durable", "transicion_invalida"),
            (rechazado, "transicion_invalida"),
            ("legajo-en-proceso-durable", "transicion_invalida"),
            ("legajo-error-durable", "transicion_invalida"),
            ("legajo-aprobado-sin-snapshot", "snapshot_no_encontrado"),
        ]
        for legajo_id, codigo in casos:
            tareas_antes = _ejecucion(client, legajo_id)["tareas"]
            eventos_antes = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
            respuesta = client.post(f"/api/legajos/{legajo_id}/contrato")
            assert respuesta.status_code == 409, (legajo_id, respuesta.text)
            assert respuesta.json()["codigo"] == codigo, (legajo_id, respuesta.text)
            assert set(respuesta.json()) == {"codigo", "mensaje"}
            assert _ejecucion(client, legajo_id)["tareas"] == tareas_antes
            assert len(client.get(f"/api/legajos/{legajo_id}/auditoria").json()) == len(
                eventos_antes
            )
            assert _contar(db, "contratos_generados", legajo_id) == 0
            assert _contar(db, "pasos", legajo_id) == 0
        assert _archivos_en(tmp_path / "var" / "datos" / "contratos") == []


def test_aprobacion_duplicada_y_rechazo_terminal_no_crean_tarea_ni_snapshot(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        db = app.state.servicios.db
        legajo = _preparar_aprobado(client, app, reloj, gt)
        ejec_antes = _ejecucion(client, legajo)
        eventos_antes = client.get(f"/api/legajos/{legajo}/auditoria").json()
        assert _contar(db, "snapshots_aprobados", legajo) == 1

        segunda = client.post(f"/api/legajos/{legajo}/aprobar")
        assert segunda.status_code == 409, segunda.text
        assert segunda.json()["codigo"] == "transicion_invalida"
        assert set(segunda.json()) == {"codigo", "mensaje"}
        assert _contar(db, "snapshots_aprobados", legajo) == 1
        assert _ejecucion(client, legajo) == ejec_antes
        assert len(client.get(f"/api/legajos/{legajo}/auditoria").json()) == len(
            eventos_antes
        )

        sembrar_legajo(
            db, "legajo-revision-aprobar", "requiere_revision", documentos=0, abiertas=1
        )
        eventos_rev_antes = client.get(
            "/api/legajos/legajo-revision-aprobar/auditoria"
        ).json()
        aprobar_rev = client.post("/api/legajos/legajo-revision-aprobar/aprobar")
        assert aprobar_rev.status_code == 409
        assert aprobar_rev.json()["codigo"] == "transicion_invalida"
        assert _contar(db, "snapshots_aprobados", "legajo-revision-aprobar") == 0
        assert _ejecucion(client, "legajo-revision-aprobar")["tareas"] == []
        assert (
            len(
                client.get(
                    "/api/legajos/legajo-revision-aprobar/auditoria"
                ).json()
            )
            == len(eventos_rev_antes)
        )

        rechazable, detalle_listo = _procesar_durable(
            client, app, reloj, gt_limpio(), dueno="worker-rech"
        )
        assert detalle_listo["estado"] == "listo_para_aprobacion"
        rechazo = client.post(
            f"/api/legajos/{rechazable}/rechazar",
            json={"motivo": "No cumple condiciones"},
        )
        assert rechazo.status_code == 200, rechazo.text
        assert rechazo.json()["estado"] == "rechazado"
        ejec_rech = _ejecucion(client, rechazable)
        tareas_rech = len(ejec_rech["tareas"])

        contrato = client.post(f"/api/legajos/{rechazable}/contrato")
        assert contrato.status_code == 409, contrato.text
        assert contrato.json()["codigo"] == "transicion_invalida"
        aprobar_rech = client.post(f"/api/legajos/{rechazable}/aprobar")
        assert aprobar_rech.status_code == 409
        assert aprobar_rech.json()["codigo"] == "transicion_invalida"
        assert _detalle(client, rechazable)["estado"] == "rechazado"
        assert _contar(db, "snapshots_aprobados", rechazable) == 0
        assert _contar(db, "contratos_generados", rechazable) == 0
        assert len(_ejecucion(client, rechazable)["tareas"]) == tareas_rech
        assert all(
            tarea["tipo"] == TipoTarea.PROCESAR_LEGAJO.value
            for tarea in _ejecucion(client, rechazable)["tareas"]
        )


def test_espera_en_requiere_revision_sin_worker_ni_arriendo_y_otro_procesa(
    pg_url: str, tmp_path: Path
) -> None:
    gt_malo = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path, gt=gt_malo)
    with TestClient(app) as client:
        revision, detalle_rev = _procesar_durable(
            client, app, reloj, gt_malo, dueno="worker-rev"
        )
        assert detalle_rev["estado"] == "requiere_revision"
        ejec_rev = _ejecucion(client, revision)
        assert len(ejec_rev["tareas"]) == 1
        tarea = ejec_rev["tareas"][0]
        assert tarea["estado"] == "completada"
        assert tarea["arriendo_vencimiento"] is None

        # Otro Legajo se procesa normalmente mientras el primero espera revisión.
        otro, detalle_otro = _procesar_durable(
            client, app, reloj, gt_malo, dueno="worker-otro"
        )
        assert detalle_otro["estado"] == "requiere_revision"
        assert _detalle(client, revision)["estado"] == "requiere_revision"
        assert _ejecucion(client, revision) == ejec_rev

    # Reinicio de API: el estado y la ausencia de arriendo se conservan.
    app2, _p2, _o2, _reloj2 = crear_app_durable(pg_url, tmp_path, gt=gt_malo)
    with TestClient(app2) as client2:
        assert _detalle(client2, revision)["estado"] == "requiere_revision"
        assert _detalle(client2, otro)["estado"] == "requiere_revision"
        assert _ejecucion(client2, revision) == ejec_rev


def test_espera_en_listo_y_aprobado_sin_worker_ni_arriendo_y_otro_procesa(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        listo, detalle_listo = _procesar_durable(
            client, app, reloj, gt, dueno="worker-listo"
        )
        assert detalle_listo["estado"] == "listo_para_aprobacion"
        ejec_listo = _ejecucion(client, listo)
        assert len(ejec_listo["tareas"]) == 1
        assert ejec_listo["tareas"][0]["estado"] == "completada"
        assert ejec_listo["tareas"][0]["arriendo_vencimiento"] is None

        aprobado = client.post(f"/api/legajos/{listo}/aprobar")
        assert aprobado.status_code == 200, aprobado.text
        assert aprobado.json()["estado"] == "aprobado"
        ejec_aprobado = _ejecucion(client, listo)
        assert len(ejec_aprobado["tareas"]) == 1
        assert ejec_aprobado["tareas"][0]["arriendo_vencimiento"] is None

        # Otro Legajo se procesa normalmente mientras el aprobado espera contrato.
        otro, detalle_otro = _procesar_durable(
            client, app, reloj, gt, dueno="worker-otro"
        )
        assert detalle_otro["estado"] == "listo_para_aprobacion"
        assert _detalle(client, listo)["estado"] == "aprobado"
        assert _ejecucion(client, listo) == ejec_aprobado
        assert len(_ejecucion(client, otro)["tareas"]) == 1

    # Reinicio de API: aprobado con Snapshot y sin tarea ni arriendo retenido.
    app2, _p2, _o2, _reloj2 = crear_app_durable(pg_url, tmp_path, reloj=reloj)
    with TestClient(app2) as client2:
        detalle = _detalle(client2, listo)
        assert detalle["estado"] == "aprobado"
        assert detalle["snapshot"]["version"] == 1
        ejec = _ejecucion(client2, listo)
        assert len(ejec["tareas"]) == 1
        assert ejec["tareas"][0]["estado"] == "completada"
        assert ejec["tareas"][0]["arriendo_vencimiento"] is None


def test_dos_post_concurrentes_crean_una_tarea_y_un_solo_contrato(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfPausable()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        respuestas: list[Any] = []
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-conc")):
            h1 = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
            assert converter.primera_entrada.wait(20)
            h2 = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
            time.sleep(0.2)
            assert h2.is_alive(), "el segundo POST debió quedar esperando la tarea activa"
            converter.liberar_primera.set()
            h1.join(timeout=30)
            h2.join(timeout=30)

        assert len(respuestas) == 2
        assert [r.status_code for r in respuestas] == [201, 201]
        assert respuestas[0].json() == respuestas[1].json()
        contrato = respuestas[0].json()
        ejec = _ejecucion(client, legajo_id)
        tareas_gen = [
            tarea
            for tarea in ejec["tareas"]
            if tarea["tipo"] == TipoTarea.GENERAR_CONTRATO.value
        ]
        assert len(tareas_gen) == 1
        assert tareas_gen[0]["estado"] == "completada"
        assert _contar(
            app.state.servicios.db, "contratos_generados", legajo_id
        ) == 1
        ruta_docx, ruta_pdf = rutas_contrato(
            app.state.servicios.settings.data_dir, legajo_id, 1
        )
        assert _archivos_en(app.state.servicios.settings.data_dir / "contratos") == sorted(
            [ruta_docx, ruta_pdf]
        )
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]


def test_si_el_cliente_deja_de_esperar_el_worker_completa_el_contrato(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app1, _p1, _o1, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app1) as client1:
        legajo_id = _preparar_aprobado(client1, app1, reloj, gt)
    converter = ConvertidorPdfPausable()
    app2, _p2, _o2, _reloj2 = crear_app_durable(
        pg_url,
        tmp_path,
        reloj=reloj,
        convertidor_pdf=converter,
        espera_segundos=0.4,
    )
    with TestClient(app2) as client:
        with WorkerEnHilo(crear_worker(app2, reloj, dueno="worker-lento")):
            respuesta = client.post(f"/api/legajos/{legajo_id}/contrato")
            assert respuesta.status_code == 504, respuesta.text
            assert respuesta.json()["codigo"] == "procesamiento_en_curso"
            tarea = _ejecucion(client, legajo_id)["tareas"][-1]
            assert tarea["estado"] == "ejecutando"
            converter.liberar_primera.set()
            esperar_hasta(
                lambda: _detalle(client, legajo_id)["estado"] == "contrato_generado"
            )
        ejec = _ejecucion(client, legajo_id)
        assert ejec["tareas"][-1]["estado"] == "completada"
        assert _contar(app2.state.servicios.db, "contratos_generados", legajo_id) == 1
        ruta_docx, ruta_pdf = rutas_contrato(
            app2.state.servicios.settings.data_dir, legajo_id, 1
        )
        assert ruta_docx.is_file() and ruta_pdf.is_file()


def test_reinicio_entre_aprobar_y_contrato_conserva_snapshot_y_genera(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app1, _p1, _o1, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app1) as client1:
        legajo_id = _preparar_aprobado(client1, app1, reloj, gt)
        detalle_antes = _detalle(client1, legajo_id)
        assert detalle_antes["estado"] == "aprobado"
        snapshot = detalle_antes["snapshot"]
        assert snapshot["version"] == 1
        ejec_antes = _ejecucion(client1, legajo_id)

    app2, _p2, _o2, reloj2 = crear_app_durable(pg_url, tmp_path, reloj=reloj)
    with TestClient(app2) as client2:
        detalle = _detalle(client2, legajo_id)
        assert detalle["estado"] == "aprobado"
        assert detalle["snapshot"] == snapshot
        assert _ejecucion(client2, legajo_id) == ejec_antes

        with WorkerEnHilo(crear_worker(app2, reloj2, dueno="worker-post-reinicio")):
            respuesta = client2.post(f"/api/legajos/{legajo_id}/contrato")
        assert respuesta.status_code == 201, respuesta.text
        contrato = respuesta.json()
        assert contrato["snapshot_hash"] == snapshot["hash_contenido"]
        assert _detalle(client2, legajo_id)["estado"] == "contrato_generado"
        for formato in ("docx", "pdf"):
            descarga = client2.get(f"/api/legajos/{legajo_id}/contrato/1/{formato}")
            assert descarga.status_code == 200
            assert (
                hashlib.sha256(descarga.content).hexdigest()
                == contrato[f"{formato}_sha256"]
            )


def test_arriendo_vencido_durante_generacion_otro_worker_retoma_con_fencing(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfPausable()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        respuestas: list[Any] = []
        h_post = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
        esperar_hasta(
            lambda: len(_ejecucion(client, legajo_id)["tareas"]) == 2
        )
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-gen-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert converter.primera_entrada.wait(30)

        ejec_antes = _ejecucion(client, legajo_id)
        tarea_antes = ejec_antes["tareas"][1]
        assert tarea_antes["tipo"] == TipoTarea.GENERAR_CONTRATO.value
        assert tarea_antes["estado"] == "ejecutando"
        assert tarea_antes["epoca"] == 1
        assert [i["estado"] for i in tarea_antes["intentos"]] == ["ejecutando"]
        assert tarea_antes["intentos"][0]["paso"] == "generacion"
        detalle_antes = _detalle(client, legajo_id)
        paso_antes = {p["paso"]: p for p in detalle_antes["pasos"]}["generacion"]
        assert paso_antes["estado"] == "en_curso"
        assert paso_antes["intento"] == 1
        assert paso_antes["version_paso"] == VERSION_GENERACION
        assert paso_antes["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=detalle_antes["snapshot"]["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )
        assert paso_antes["terminado_en"] is None
        assert paso_antes["error"] is None
        assert paso_antes["resultado"] is None

        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-gen-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        assert resultado2.trace_id == "2" * 32
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 201
        contrato = respuestas[0].json()

        db = app.state.servicios.db
        tablas = [
            "eventos_auditoria",
            "anclas_auditoria",
            "pasos",
            "snapshots_aprobados",
            "contratos_generados",
            "tareas_durables",
            "intentos_tarea",
        ]

        def _snapshot() -> dict[str, list[dict[str, Any]]]:
            with db.lectura() as con:
                return {
                    tabla: [
                        dict(fila)
                        for fila in con.execute(f"SELECT * FROM {tabla}").fetchall()
                    ]
                    for tabla in tablas
                }

        antes = _snapshot()
        converter.liberar_primera.set()
        h1.join(timeout=30)
        despues = _snapshot()
        assert antes == despues
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None

        ejec_despues = _ejecucion(client, legajo_id)
        tarea = ejec_despues["tareas"][1]
        assert tarea["estado"] == "completada"
        assert tarea["epoca"] == 2
        assert tarea["arriendo_vencimiento"] is None
        assert [(i["numero"], i["estado"], i["trace_id"]) for i in tarea["intentos"]] == [
            (1, "abandonado", "1" * 32),
            (2, "completado", "2" * 32),
        ]
        assert all(i["paso"] == "generacion" for i in tarea["intentos"])
        assert _detalle(client, legajo_id)["estado"] == "contrato_generado"
        detalle_despues = _detalle(client, legajo_id)
        paso_despues = {p["paso"]: p for p in detalle_despues["pasos"]}["generacion"]
        assert paso_despues["estado"] == "completado"
        assert paso_despues["intento"] == 2
        assert paso_despues["hash_entradas"] == paso_antes["hash_entradas"]
        assert paso_despues["resultado"]["docx_sha256"] == contrato["docx_sha256"]
        assert paso_despues["resultado"]["pdf_sha256"] == contrato["pdf_sha256"]
        assert _contar(db, "contratos_generados", legajo_id) == 1
        ruta_docx, ruta_pdf = rutas_contrato(
            app.state.servicios.settings.data_dir, legajo_id, 1
        )
        assert _archivos_en(app.state.servicios.settings.data_dir / "contratos") == sorted(
            [ruta_docx, ruta_pdf]
        )
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]
        integridad = client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()
        assert integridad["valido"] is True
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        contrato_eventos = [
            e for e in eventos if e["tipo_evento"] == "contrato_generado"
        ]
        assert len(contrato_eventos) == 1
        assert contrato_eventos[0]["payload"]["trace_id"] == "2" * 32


def test_fallo_de_conversion_deja_paso_fallido_y_el_reintento_completa(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfFalso(fallar_siempre=True)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        db = app.state.servicios.db
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        snapshot = _detalle(client, legajo_id)["snapshot"]
        assert snapshot is not None
        # Temporales huérfanos de un crash anterior: el fallo fenced también los limpia.
        directorio = tmp_path / "var" / "datos" / "contratos" / legajo_id / "v1"
        directorio.mkdir(parents=True, exist_ok=True)
        (directorio / ".contrato.docx.huerfano.tmp").write_bytes(b"huerfano")
        (directorio / ".contrato.pdf.huerfano.tmp").write_bytes(b"huerfano")

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-fallo")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "pdf_conversion_fallida"
        assert set(fallo.json()) == {"codigo", "mensaje"}
        assert converter.total_llamadas == 1

        detalle_fallido = _detalle(client, legajo_id)
        assert detalle_fallido["estado"] == "aprobado"
        assert detalle_fallido["snapshot"] == snapshot
        assert detalle_fallido["contratos"] == []
        pasos = {paso["paso"]: paso for paso in detalle_fallido["pasos"]}
        generacion = pasos["generacion"]
        assert generacion["estado"] == "fallido"
        assert generacion["version_paso"] == VERSION_GENERACION
        assert generacion["intento"] == 1
        assert generacion["error"]["codigo"] == "pdf_conversion_fallida"
        assert generacion["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )

        ejec_fallida = _ejecucion(client, legajo_id)
        assert len(ejec_fallida["tareas"]) == 2
        tarea_fallida = ejec_fallida["tareas"][1]
        assert tarea_fallida["tipo"] == TipoTarea.GENERAR_CONTRATO.value
        assert tarea_fallida["estado"] == "fallida"
        assert tarea_fallida["arriendo_vencimiento"] is None
        assert len(tarea_fallida["intentos"]) == 1
        assert tarea_fallida["intentos"][0]["estado"] == "fallido"
        assert tarea_fallida["intentos"][0]["error_codigo"] == "pdf_conversion_fallida"
        assert _contar(db, "contratos_generados", legajo_id) == 0
        assert _archivos_en(tmp_path / "var" / "datos" / "contratos") == []
        eventos = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        fallidos = [e for e in eventos if e["tipo_evento"] == "paso_fallido"]
        assert len(fallidos) == 1
        assert fallidos[0]["payload"]["paso"] == "generacion"
        assert fallidos[0]["payload"]["error"]["codigo"] == "pdf_conversion_fallida"
        assert not any(e["tipo_evento"] == "contrato_generado" for e in eventos)
        assert client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()["valido"] is True

        converter.fallar_siempre = False
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-reintento")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        contrato = reintento.json()
        assert contrato["snapshot_hash"] == snapshot["hash_contenido"]
        detalle_final = _detalle(client, legajo_id)
        assert detalle_final["estado"] == "contrato_generado"
        pasos_finales = {paso["paso"]: paso for paso in detalle_final["pasos"]}
        assert pasos_finales["generacion"]["estado"] == "completado"
        assert pasos_finales["generacion"]["intento"] == 2
        assert pasos_finales["generacion"]["error"] is None

        ejec_final = _ejecucion(client, legajo_id)
        assert [t["estado"] for t in ejec_final["tareas"]] == [
            "completada",
            "fallida",
            "completada",
        ]
        assert ejec_final["tareas"][1]["id"] != ejec_final["tareas"][2]["id"]
        assert _contar(db, "contratos_generados", legajo_id) == 1
        ruta_docx, ruta_pdf = rutas_contrato(
            tmp_path / "var" / "datos", legajo_id, 1
        )
        assert _archivos_en(tmp_path / "var" / "datos" / "contratos") == sorted(
            [ruta_docx, ruta_pdf]
        )
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]
        assert client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()["valido"] is True


def test_dato_faltante_en_generacion_durable_falla_y_el_reintento_completa(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        db = app.state.servicios.db
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        snapshot = obtener_snapshot_aprobado(db, legajo_id)
        assert snapshot is not None
        incompleto = snapshot.contenido.model_copy(
            update={
                "documentos": [
                    documento.model_copy(
                        update={
                            "campos": {
                                campo: valor
                                for campo, valor in documento.campos.items()
                                if not (documento.tipo == "dni" and campo == "numero_dni")
                            }
                        }
                    )
                    for documento in snapshot.contenido.documentos
                ]
            }
        )
        snapshot_incompleto = snapshot.model_copy(update={"contenido": incompleto})
        with monkeypatch.context() as m:
            m.setattr(
                modulo_generador,
                "obtener_snapshot_aprobado",
                lambda db, legajo_id: snapshot_incompleto,
            )
            with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-dato")):
                fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 422, fallo.text
        cuerpo_fallo = fallo.json()
        assert set(cuerpo_fallo) == {"codigo", "mensaje", "detalles"}
        assert cuerpo_fallo["codigo"] == "dato_requerido_faltante"
        assert cuerpo_fallo["mensaje"] == (
            "Faltan datos requeridos en el Snapshot aprobado para generar el contrato: "
            "numero_dni."
        )
        assert cuerpo_fallo["detalles"] == [{"campo": "numero_dni"}]
        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "aprobado"
        assert detalle["contratos"] == []
        paso = {p["paso"]: p for p in detalle["pasos"]}["generacion"]
        assert paso["estado"] == "fallido"
        assert paso["error"]["codigo"] == "dato_requerido_faltante"
        tarea = _ejecucion(client, legajo_id)["tareas"][-1]
        assert tarea["estado"] == "fallida"
        assert tarea["intentos"][0]["error_codigo"] == "dato_requerido_faltante"
        assert _contar(db, "contratos_generados", legajo_id) == 0
        assert _archivos_en(tmp_path / "var" / "datos" / "contratos") == []

        with db.lectura() as con:
            ultimo_error = con.execute(
                "SELECT error_json FROM intentos_tarea WHERE tarea_id = ? "
                "ORDER BY numero DESC LIMIT 1",
                (tarea["id"],),
            ).fetchone()
        assert ultimo_error is not None
        assert ultimo_error["error_json"] is not None
        error_persistido = json.loads(str(ultimo_error["error_json"]))
        assert error_persistido["codigo"] == "dato_requerido_faltante"
        assert error_persistido["detalles"] == [{"campo": "numero_dni"}]
        assert "valor" not in json.dumps(error_persistido, ensure_ascii=False)
        for sensible in ("Zamora", "Esteban", "34508525"):
            assert sensible not in fallo.text
            assert sensible not in str(ultimo_error["error_json"])

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-dato-ok")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        assert _detalle(client, legajo_id)["estado"] == "contrato_generado"
        assert _contar(db, "contratos_generados", legajo_id) == 1


def test_sanear_detalles_error_conserva_solo_campos_y_codigos() -> None:
    from docagent.durable.errores import sanear_detalles_error

    assert sanear_detalles_error(
        [
            {"campo": "numero_dni", "valor": "34508525", "nombre": "Zamora"},
            {"codigo": "campo_invalido", "mensaje": "dato sensible"},
        ]
    ) == [{"campo": "numero_dni"}, {"codigo": "campo_invalido"}]
    assert sanear_detalles_error({"valor": "34508525"}) is None


def test_error_tarea_se_valida_como_modelo_y_json_corrupto_es_controlado(
    pg_url: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        legajo_id = subir_legajo_durable(client, gt)
        servicios = app.state.servicios
        db = servicios.db
        with db.transaccion() as con:
            _tarea, creada = crear_o_unir_tarea(
                con,
                tipo=TipoTarea.PROCESAR_LEGAJO,
                legajo_id=legajo_id,
                ahora=reloj(),
            )
            assert creada
        reclamada = reclamar_tarea(
            db, dueno="worker-error-modelo", ahora=reloj(), arriendo_segundos=30
        )
        assert reclamada is not None
        modelo = ErrorTareaDurable(
            codigo="dato_requerido_faltante",
            mensaje="Falta un dato requerido.",
            transitorio=False,
            cobro_confirmado=False,
            detalles=[{"campo": "numero_dni", "valor": "34508525"}],
        )
        assert modelo.detalles == [{"campo": "numero_dni"}]
        with db.transaccion() as con:
            marcar_tarea_fallida(
                con,
                tarea_id=reclamada.tarea.id,
                intento_id=reclamada.intento_id,
                momento=reloj(),
                error_json=modelo.a_json_canonico(),
                causa=modelo.codigo,
                codigo_error=modelo.codigo,
                paso=NombrePaso.CLASIFICACION.value,
            )
        leido = obtener_error_tarea(db, reclamada.tarea.id)
        assert isinstance(leido, ErrorTareaDurable)
        assert leido == modelo

        # JSON corrupto: se devuelve None con warning controlado (sin romper).
        with db.transaccion() as con:
            con.execute(
                "UPDATE intentos_tarea SET error_json = ? WHERE id = ?",
                ("{json corrupto", reclamada.intento_id),
            )
        capsys.readouterr()
        assert obtener_error_tarea(db, reclamada.tarea.id) is None
        salida = capsys.readouterr().out
        assert "error_tarea_corrupto" in salida
        assert "json corrupto" not in salida

        with pytest.raises(ValueError):
            ErrorTareaDurable.model_validate(
                {"codigo": "x", "mensaje": "m", "extra": "no permitido"}
            )


def test_ui_contrato_en_durable_usa_la_misma_tarea_y_preserva_errores(
    pg_url: str, tmp_path: Path
) -> None:
    gt = gt_limpio()
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt)
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-ui")):
            respuesta = client.post(
                f"/ui/legajos/{legajo_id}/contrato", follow_redirects=False
            )
        assert respuesta.status_code == 303, respuesta.text
        assert respuesta.headers["location"] == f"/legajos/{legajo_id}"
        assert _detalle(client, legajo_id)["estado"] == "contrato_generado"
        ejec = _ejecucion(client, legajo_id)
        assert [t["tipo"] for t in ejec["tareas"]] == [
            TipoTarea.PROCESAR_LEGAJO.value,
            TipoTarea.GENERAR_CONTRATO.value,
        ]
        assert ejec["tareas"][-1]["estado"] == "completada"

        ingresado = subir_legajo_durable(client, gt)
        error = client.post(
            f"/ui/legajos/{ingresado}/contrato", follow_redirects=False
        )
        assert error.status_code == 409, error.text
        assert "No se pudo completar la acción" in error.text
        assert "no puede generar contrato" in error.text
        assert _ejecucion(client, ingresado)["tareas"] == []
        assert _contar(app.state.servicios.db, "contratos_generados", ingresado) == 0


def test_crash_tras_crear_temporales_los_limpia_el_reintento_sin_tocar_al_ganador(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    original = modulo_generador._crear_temporal
    bloqueo = threading.Lock()
    estado = {"creadas": 0}
    entrada_temporales = threading.Event()
    liberar_temporales = threading.Event()

    def crear_temporal_pausable(destino: Path, datos: bytes) -> Path:
        ruta = original(destino, datos)
        with bloqueo:
            estado["creadas"] += 1
            numero = estado["creadas"]
        if numero == 2:
            entrada_temporales.set()
            assert liberar_temporales.wait(timeout=40)
        return ruta

    monkeypatch.setattr(modulo_generador, "_crear_temporal", crear_temporal_pausable)
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    data_dir = app.state.servicios.settings.data_dir
    ajeno_legajo = data_dir / "contratos" / "otro-legajo" / "v1"
    ajeno_legajo.mkdir(parents=True, exist_ok=True)
    ajeno = ajeno_legajo / ".contrato.docx.ajeno.tmp"
    ajeno.write_bytes(b"no tocar")
    fuera = tmp_path / "fuera" / ".contrato.docx.ajeno.tmp"
    fuera.parent.mkdir(parents=True, exist_ok=True)
    fuera.write_bytes(b"no tocar")
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        respuestas: list[Any] = []
        h_post = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
        esperar_hasta(lambda: len(_ejecucion(client, legajo_id)["tareas"]) == 2)

        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-tmp-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "a" * 32,
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert entrada_temporales.wait(timeout=30)

        directorio = data_dir / "contratos" / legajo_id / "v1"
        temporales = sorted(
            ruta.name for ruta in directorio.iterdir() if ruta.name.endswith(".tmp")
        )
        assert len(temporales) == 2, temporales
        assert all(
            nombre.startswith((".contrato.docx.", ".contrato.pdf."))
            for nombre in temporales
        ), temporales
        assert not (directorio / "contrato.docx").exists()
        assert not (directorio / "contrato.pdf").exists()

        # Arriendo vencido mientras el worker 1 quedó pausado con sus .tmp en disco.
        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-tmp-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "b" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 201
        contrato = respuestas[0].json()

        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        assert _archivos_en(directorio) == [ruta_docx, ruta_pdf]
        assert list(directorio.glob("*.tmp")) == []
        bytes_ganador = (ruta_docx.read_bytes(), ruta_pdf.read_bytes())
        assert hashlib.sha256(bytes_ganador[0]).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(bytes_ganador[1]).hexdigest() == contrato["pdf_sha256"]

        db = app.state.servicios.db
        tablas = [
            "eventos_auditoria",
            "anclas_auditoria",
            "pasos",
            "snapshots_aprobados",
            "contratos_generados",
            "tareas_durables",
            "intentos_tarea",
        ]

        def _snapshot() -> dict[str, list[dict[str, Any]]]:
            with db.lectura() as con:
                return {
                    tabla: [
                        dict(fila)
                        for fila in con.execute(f"SELECT * FROM {tabla}").fetchall()
                    ]
                    for tabla in tablas
                }

        antes = _snapshot()
        liberar_temporales.set()
        h1.join(timeout=30)
        despues = _snapshot()
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        assert antes == despues
        # El worker vencido no borra ni pisa los archivos publicados del ganador.
        assert _archivos_en(directorio) == [ruta_docx, ruta_pdf]
        assert (ruta_docx.read_bytes(), ruta_pdf.read_bytes()) == bytes_ganador
        # La limpieza se acota al legajo/versión/patrón: no toca otros legajos ni fuera de data_dir.
        assert ajeno.read_bytes() == b"no tocar"
        assert fuera.read_bytes() == b"no tocar"


def test_fecha_emision_estable_al_cruzar_medianoche_entre_intentos(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfPausable()
    reloj = RelojControlable(datetime(2026, 3, 10, 23, 59, 0, tzinfo=UTC))
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, reloj=reloj, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        db = app.state.servicios.db
        respuestas: list[Any] = []
        h_post = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
        esperar_hasta(lambda: len(_ejecucion(client, legajo_id)["tareas"]) == 2)

        def _tarea_generacion() -> dict[str, Any]:
            with db.lectura() as con:
                fila = con.execute(
                    "SELECT id, estado, epoca, fecha_emision FROM tareas_durables "
                    "WHERE legajo_id = ? AND tipo = 'generar_contrato' "
                    "ORDER BY id DESC LIMIT 1",
                    (legajo_id,),
                ).fetchone()
            assert fila is not None
            return dict(fila)

        assert str(_tarea_generacion()["fecha_emision"]) == "2026-03-10"
        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-medianoche-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert converter.primera_entrada.wait(timeout=30)

        # El reloj cruza la medianoche UTC (y vence el arriendo de 30 s).
        reloj.avanzar(120)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-medianoche-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 201
        contrato = respuestas[0].json()
        assert contrato["generado_en"] == "2026-03-11T00:01:00Z"
        assert str(_tarea_generacion()["fecha_emision"]) == "2026-03-10"

        data_dir = app.state.servicios.settings.data_dir
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        bytes_ganador = (ruta_docx.read_bytes(), ruta_pdf.read_bytes())
        converter.liberar_primera.set()
        h1.join(timeout=30)
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert (ruta_docx.read_bytes(), ruta_pdf.read_bytes()) == bytes_ganador
        assert _archivos_en(data_dir / "contratos") == [ruta_docx, ruta_pdf]
        assert hashlib.sha256(bytes_ganador[0]).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(bytes_ganador[1]).hexdigest() == contrato["pdf_sha256"]

        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "contrato_generado"
        assert detalle["contratos"] == [contrato]
        snapshot = detalle["snapshot"]
        paso = {p["paso"]: p for p in detalle["pasos"]}["generacion"]
        assert paso["estado"] == "completado"
        assert paso["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )
        texto_docx = normalizar_texto(extraer_texto_docx(bytes_ganador[0]))
        texto_pdf = normalizar_texto(extraer_texto_pdf(bytes_ganador[1]))
        for texto in (texto_docx, texto_pdf):
            assert "10/03/2026" in texto
            assert "11/03/2026" not in texto


def test_reintento_explicito_tras_fallo_usa_fecha_emision_vigente(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfFalso(fallar_siempre=True)
    reloj = RelojControlable(datetime(2026, 3, 10, 23, 59, 0, tzinfo=UTC))
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, reloj=reloj, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        db = app.state.servicios.db
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-fallo-medianoche")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "pdf_conversion_fallida"

        with db.lectura() as con:
            tareas_uno = con.execute(
                "SELECT id, estado, fecha_emision FROM tareas_durables "
                "WHERE legajo_id = ? AND tipo = 'generar_contrato' ORDER BY id ASC",
                (legajo_id,),
            ).fetchall()
        assert len(tareas_uno) == 1
        assert str(tareas_uno[0]["estado"]) == "fallida"
        assert str(tareas_uno[0]["fecha_emision"]) == "2026-03-10"
        snapshot = _detalle(client, legajo_id)["snapshot"]
        paso_fallido = {
            p["paso"]: p for p in _detalle(client, legajo_id)["pasos"]
        }["generacion"]
        assert paso_fallido["estado"] == "fallido"
        assert paso_fallido["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )

        reloj.avanzar(120)
        converter.fallar_siempre = False
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-reintento-medianoche")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        contrato = reintento.json()
        assert contrato["generado_en"] == "2026-03-11T00:01:00Z"
        with db.lectura() as con:
            tareas_dos = con.execute(
                "SELECT id, estado, fecha_emision FROM tareas_durables "
                "WHERE legajo_id = ? AND tipo = 'generar_contrato' ORDER BY id ASC",
                (legajo_id,),
            ).fetchall()
        assert len(tareas_dos) == 2
        assert tareas_dos[0]["id"] != tareas_dos[1]["id"]
        assert [str(fila["fecha_emision"]) for fila in tareas_dos] == [
            "2026-03-10",
            "2026-03-11",
        ]
        detalle_final = _detalle(client, legajo_id)
        paso_final = {p["paso"]: p for p in detalle_final["pasos"]}["generacion"]
        assert paso_final["estado"] == "completado"
        assert paso_final["intento"] == 2
        assert paso_final["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 11),
        )
        docx = client.get(f"/api/legajos/{legajo_id}/contrato/1/docx").content
        pdf = client.get(f"/api/legajos/{legajo_id}/contrato/1/pdf").content
        for texto in (
            normalizar_texto(extraer_texto_docx(docx)),
            normalizar_texto(extraer_texto_pdf(pdf)),
        ):
            assert "11/03/2026" in texto
            assert "10/03/2026" not in texto


def test_fallo_tras_publicar_no_borra_archivos_del_contrato_confirmado_por_otro_worker(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    original_guardar = modulo_generador.guardar_contrato
    lock = threading.Lock()
    llamadas_guardar = {"n": 0}

    def guardar_falla_primera(*args: Any, **kwargs: Any) -> Any:
        with lock:
            llamadas_guardar["n"] += 1
            numero = llamadas_guardar["n"]
        if numero == 1:
            raise RuntimeError("fallo simulado de transacción tras publicar")
        return original_guardar(*args, **kwargs)

    monkeypatch.setattr(modulo_generador, "guardar_contrato", guardar_falla_primera)

    original_limpiar = GeneradorContrato._limpiar_publicados_si_no_confirmados
    entrada_limpieza = threading.Event()
    liberar_limpieza = threading.Event()
    llamadas_limpieza = {"n": 0}

    def limpiar_pausable(
        self: Any, legajo_id: str, version: int, rutas: Any
    ) -> int:
        with lock:
            llamadas_limpieza["n"] += 1
            numero = llamadas_limpieza["n"]
        if numero == 1:
            entrada_limpieza.set()
            assert liberar_limpieza.wait(timeout=40)
        return int(original_limpiar(self, legajo_id, version, rutas))

    monkeypatch.setattr(
        GeneradorContrato,
        "_limpiar_publicados_si_no_confirmados",
        limpiar_pausable,
    )

    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        data_dir = app.state.servicios.settings.data_dir
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        respuestas: list[Any] = []
        h_post = _post_en_hilo(client, f"/api/legajos/{legajo_id}/contrato", respuestas)
        esperar_hasta(lambda: len(_ejecucion(client, legajo_id)["tareas"]) == 2)

        worker1 = crear_worker(
            app,
            reloj,
            dueno="worker-rollback-1",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "1" * 32,
        )
        resultados1: list[Any] = []
        h1 = threading.Thread(
            target=lambda: resultados1.append(worker1.trabajar_una_vez())
        )
        h1.start()
        assert entrada_limpieza.wait(timeout=30)

        # Worker 1 ya publicó ambos archivos y su transacción hizo rollback; su
        # limpieza quedó pausada (sin locks) antes de borrar.
        assert ruta_docx.is_file() and ruta_pdf.is_file()
        assert _contar(app.state.servicios.db, "contratos_generados", legajo_id) == 0
        assert _detalle(client, legajo_id)["estado"] == "aprobado"

        reloj.avanzar(31)
        worker2 = crear_worker(
            app,
            reloj,
            dueno="worker-rollback-2",
            heartbeat_automatico=False,
            generador_trace_id=lambda: "2" * 32,
        )
        resultado2 = worker2.trabajar_una_vez()
        assert resultado2 is not None
        assert resultado2.estado is EstadoTarea.COMPLETADA
        h_post.join(timeout=30)
        assert len(respuestas) == 1 and respuestas[0].status_code == 201
        contrato = respuestas[0].json()
        bytes_ganador = (ruta_docx.read_bytes(), ruta_pdf.read_bytes())
        assert hashlib.sha256(bytes_ganador[0]).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(bytes_ganador[1]).hexdigest() == contrato["pdf_sha256"]

        liberar_limpieza.set()
        h1.join(timeout=30)
        assert resultados1 and resultados1[0] is not None
        assert resultados1[0].fencing_rechazado is True
        assert resultados1[0].estado is None
        # El rollback/limpieza vencida no borra ni pisa el Contrato confirmado.
        assert ruta_docx.is_file() and ruta_pdf.is_file()
        assert (ruta_docx.read_bytes(), ruta_pdf.read_bytes()) == bytes_ganador
        assert _contar(app.state.servicios.db, "contratos_generados", legajo_id) == 1
        assert _detalle(client, legajo_id)["estado"] == "contrato_generado"
        for formato, sha in (
            ("docx", contrato["docx_sha256"]),
            ("pdf", contrato["pdf_sha256"]),
        ):
            descarga = client.get(f"/api/legajos/{legajo_id}/contrato/1/{formato}")
            assert descarga.status_code == 200, descarga.text
            assert hashlib.sha256(descarga.content).hexdigest() == sha
        assert list(ruta_docx.parent.glob("*.tmp")) == []
        assert client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()["valido"] is True


def test_fallo_tras_publicar_sin_ganador_limpia_archivos_no_confirmados(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    def guardar_que_falla(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("fallo simulado de transacción tras publicar")

    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        data_dir = app.state.servicios.settings.data_dir
        with monkeypatch.context() as m:
            m.setattr(modulo_generador, "guardar_contrato", guardar_que_falla)
            with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-sin-ganador")):
                fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "generacion_fallida"
        assert _archivos_en(data_dir / "contratos") == []
        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "aprobado"
        assert detalle["contratos"] == []
        paso = {p["paso"]: p for p in detalle["pasos"]}["generacion"]
        assert paso["estado"] == "fallido"
        assert _contar(app.state.servicios.db, "contratos_generados", legajo_id) == 0
        tarea = _ejecucion(client, legajo_id)["tareas"][-1]
        assert tarea["estado"] == "fallida"

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-reintento-sano")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        contrato = reintento.json()
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        assert _archivos_en(data_dir / "contratos") == [ruta_docx, ruta_pdf]
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]


def test_fallo_de_recuperacion_limpia_publicados_sin_confirmar_y_reintento_completa(
    pg_url: str, tmp_path: Path
) -> None:
    converter = ConvertidorPdfFalso(fallar_siempre=True)
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        db = app.state.servicios.db
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        data_dir = app.state.servicios.settings.data_dir
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        ruta_docx.parent.mkdir(parents=True, exist_ok=True)
        # Simula crash tras os.replace y antes del commit: publicados sin fila.
        ruta_docx.write_bytes(b"docx publicado sin fila")
        ruta_pdf.write_bytes(b"%PDF-1.4 publicado sin fila")
        (ruta_docx.parent / ".contrato.docx.previo.tmp").write_bytes(b"tmp huerfano")
        (ruta_docx.parent / ".contrato.pdf.previo.tmp").write_bytes(b"tmp huerfano")

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-recuperacion")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "pdf_conversion_fallida"
        assert _archivos_en(data_dir / "contratos") == []

        detalle_fallido = _detalle(client, legajo_id)
        assert detalle_fallido["estado"] == "aprobado"
        assert detalle_fallido["contratos"] == []
        assert detalle_fallido["snapshot"] is not None
        paso = {p["paso"]: p for p in detalle_fallido["pasos"]}["generacion"]
        assert paso["estado"] == "fallido"
        assert paso["error"]["codigo"] == "pdf_conversion_fallida"
        assert _contar(db, "contratos_generados", legajo_id) == 0
        tarea = _ejecucion(client, legajo_id)["tareas"][-1]
        assert tarea["estado"] == "fallida"
        assert tarea["intentos"][0]["error_codigo"] == "pdf_conversion_fallida"

        converter.fallar_siempre = False
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-recuperacion-ok")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        contrato = reintento.json()
        assert _archivos_en(data_dir / "contratos") == [ruta_docx, ruta_pdf]
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]
        assert _detalle(client, legajo_id)["estado"] == "contrato_generado"
        for formato, sha in (
            ("docx", contrato["docx_sha256"]),
            ("pdf", contrato["pdf_sha256"]),
        ):
            descarga = client.get(f"/api/legajos/{legajo_id}/contrato/1/{formato}")
            assert descarga.status_code == 200, descarga.text
            assert hashlib.sha256(descarga.content).hexdigest() == sha
        assert client.get(
            f"/api/legajos/{legajo_id}/auditoria/integridad"
        ).json()["valido"] is True


def test_registrar_fallo_con_contrato_confirmado_no_borra_archivos(
    pg_url: str, tmp_path: Path
) -> None:
    app, _p, _o, reloj = crear_app_durable(pg_url, tmp_path)
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        data_dir = app.state.servicios.settings.data_dir
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-confirmado")):
            generado = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert generado.status_code == 201, generado.text
        contrato = generado.json()
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        bytes_antes = (ruta_docx.read_bytes(), ruta_pdf.read_bytes())
        detalle_antes = _detalle(client, legajo_id)
        paso_antes = {p["paso"]: p for p in detalle_antes["pasos"]}["generacion"]
        ejec_antes = _ejecucion(client, legajo_id)
        eventos_antes = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        confirmaciones: list[bool] = []

        resultado_fallo = crear_generador(
            app.state.servicios
        ).registrar_fallo_generacion(
            legajo_id,
            ErrorPaso(
                codigo="pdf_conversion_fallida",
                mensaje="Falla simulada sobre un Contrato ya confirmado.",
                transitorio=False,
                cobro_confirmado=False,
            ),
            al_confirmar=lambda _con: confirmaciones.append(True),
        )
        assert resultado_fallo is False
        assert confirmaciones == []
        assert ruta_docx.is_file() and ruta_pdf.is_file()
        assert (ruta_docx.read_bytes(), ruta_pdf.read_bytes()) == bytes_antes
        assert _detalle(client, legajo_id) == detalle_antes
        paso_despues = {p["paso"]: p for p in _detalle(client, legajo_id)["pasos"]}[
            "generacion"
        ]
        assert paso_despues == paso_antes
        assert paso_despues["estado"] == "completado"
        assert paso_despues["intento"] == 1
        assert paso_despues["resultado"] is not None
        assert paso_despues["error"] is None
        assert _ejecucion(client, legajo_id) == ejec_antes
        eventos_despues = client.get(f"/api/legajos/{legajo_id}/auditoria").json()
        assert eventos_despues == eventos_antes
        assert all(
            evento["tipo_evento"] != "paso_fallido" for evento in eventos_despues
        )
        assert _contar(app.state.servicios.db, "contratos_generados", legajo_id) == 1
        for formato, sha in (
            ("docx", contrato["docx_sha256"]),
            ("pdf", contrato["pdf_sha256"]),
        ):
            descarga = client.get(f"/api/legajos/{legajo_id}/contrato/1/{formato}")
            assert descarga.status_code == 200, descarga.text
            assert hashlib.sha256(descarga.content).hexdigest() == sha


def test_fallo_en_commit_limpia_publicados_no_confirmados_y_no_enmascara_error(
    pg_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import MethodType

    import docagent.contrato.generador as modulo_generador

    class ConvertidorMarcaFalloCommit(ConvertidorPdfFalso):
        def __init__(self) -> None:
            super().__init__()
            self.marcar_fallo_commit = True
            self.fallar_commit = False

        def convertir(self, docx: bytes) -> bytes:
            resultado = super().convertir(docx)
            if self.marcar_fallo_commit:
                self.fallar_commit = True
                self.marcar_fallo_commit = False
            return resultado

    converter = ConvertidorMarcaFalloCommit()
    app, _p, _o, reloj = crear_app_durable(
        pg_url, tmp_path, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        data_dir = app.state.servicios.settings.data_dir
        db = app.state.servicios.db
        commit_original = db._commit

        def commit_puede_fallar(self_con: Any, con: Any) -> None:
            if converter.fallar_commit:
                converter.fallar_commit = False
                raise RuntimeError("fallo simulado de COMMIT")
            commit_original(con)

        monkeypatch.setattr(db, "_commit", MethodType(commit_puede_fallar, db))
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-commit")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "generacion_fallida"
        assert _archivos_en(data_dir / "contratos") == []
        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "aprobado"
        assert detalle["contratos"] == []
        assert _contar(db, "contratos_generados", legajo_id) == 0

        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-commit-ok")):
            reintento = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        contrato = reintento.json()
        ruta_docx, ruta_pdf = rutas_contrato(data_dir, legajo_id, 1)
        assert _archivos_en(data_dir / "contratos") == [ruta_docx, ruta_pdf]
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato["pdf_sha256"]

        # Un error en la limpieza no reemplaza al error original del intento.
        legajo_dos = _preparar_aprobado(
            client, app, reloj, gt_limpio(), dueno="proc-dos"
        )

        def guardar_original(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError("error original de la transacción")

        def limpieza_rota(*_args: Any, **_kwargs: Any) -> int:
            raise RuntimeError("error de limpieza que no debe enmascarar")

        with monkeypatch.context() as m:
            m.setattr(modulo_generador, "guardar_contrato", guardar_original)
            m.setattr(
                GeneradorContrato,
                "_limpiar_publicados_si_no_confirmados",
                limpieza_rota,
            )
            with pytest.raises(RuntimeError, match="error original de la transacción"):
                crear_generador(app.state.servicios).generar(legajo_dos)


def test_timestamps_paso_generacion_conservan_inicio_en_exito_y_camino_directo(
    pg_url: str, tmp_path: Path
) -> None:
    reloj = RelojControlable(datetime(2026, 3, 10, 9, 30, 0, tzinfo=UTC))
    converter = ConvertidorPdfAvanzaReloj(reloj, segundos=5)
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, reloj=reloj, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_durable = _preparar_aprobado(client, app, reloj, gt_limpio())
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-ts")):
            respuesta = client.post(f"/api/legajos/{legajo_durable}/contrato")
        assert respuesta.status_code == 201, respuesta.text
        contrato = respuesta.json()
        assert contrato["generado_en"] == "2026-03-10T09:30:05Z"
        detalle = _detalle(client, legajo_durable)
        paso = {p["paso"]: p for p in detalle["pasos"]}["generacion"]
        assert paso["estado"] == "completado"
        assert paso["iniciado_en"] == "2026-03-10T09:30:00Z"
        assert paso["terminado_en"] == "2026-03-10T09:30:05Z"
        assert paso["resultado"]["generado_en"] == "2026-03-10T09:30:05.000000Z"

        # Camino directo P3 (sin fila previa): inserta intento 1 con ambos
        # timestamps iguales al momento de confirmación.
        legajo_directo = _preparar_aprobado(
            client, app, reloj, gt_limpio(), dueno="proc-directo"
        )
        contrato_directo = crear_generador(app.state.servicios).generar(legajo_directo)
        assert contrato_directo.generado_en == datetime(2026, 3, 10, 9, 30, 10, tzinfo=UTC)
        detalle_directo = _detalle(client, legajo_directo)
        paso_directo = {p["paso"]: p for p in detalle_directo["pasos"]}["generacion"]
        assert paso_directo["estado"] == "completado"
        assert paso_directo["intento"] == 1
        assert paso_directo["iniciado_en"] == "2026-03-10T09:30:10Z"
        assert paso_directo["terminado_en"] == paso_directo["iniciado_en"]


def test_timestamps_paso_generacion_conservan_inicio_en_fallo(
    pg_url: str, tmp_path: Path
) -> None:
    reloj = RelojControlable(datetime(2026, 3, 10, 9, 30, 0, tzinfo=UTC))
    converter = ConvertidorPdfAvanzaReloj(reloj, segundos=5, fallar=True)
    app, _p, _o, _reloj = crear_app_durable(
        pg_url, tmp_path, reloj=reloj, convertidor_pdf=converter
    )
    with TestClient(app) as client:
        legajo_id = _preparar_aprobado(client, app, reloj, gt_limpio())
        with WorkerEnHilo(crear_worker(app, reloj, dueno="worker-ts-fallo")):
            fallo = client.post(f"/api/legajos/{legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "pdf_conversion_fallida"
        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "aprobado"
        paso = {p["paso"]: p for p in detalle["pasos"]}["generacion"]
        assert paso["estado"] == "fallido"
        assert paso["iniciado_en"] == "2026-03-10T09:30:00Z"
        assert paso["terminado_en"] == "2026-03-10T09:30:05Z"
        assert paso["error"]["codigo"] == "pdf_conversion_fallida"



