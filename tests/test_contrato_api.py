"""Costura API/servicio de la Generación del Contrato generado (ticket 08)."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from fastapi.testclient import TestClient

from ayudas_contrato import (
    OPERADOR,
    VALORES_ESPERADOS_DEV001,
    contenido_snapshot_fijo,
    preparar_aprobado,
    rutas_contrato,
    texto_golden,
)
from ayudas_revision import (
    campo_de,
    crear_app_revision,
    documento_id_de,
    excepcion_de,
    fijar_fixtures_proveedor,
    poner_ocr_etiquetado,
    preparar_legajo,
    sembrar_legajo,
    subir_legajo,
    subir_y_procesar,
)
from ayudas_verificacion import gt_limpio, quitar_campo
from docagent.api.dependencias import crear_generador
from docagent.contrato import (
    LEYENDA_SINTETICA,
    VERSION_PLANTILLA,
    ConvertidorPdfFalso,
    extraer_texto_docx,
    extraer_texto_pdf,
    normalizar_texto,
    obtener_contrato,
    obtener_contratos,
)
from docagent.pipeline.entradas import VERSION_GENERACION, hash_entradas_generacion
from docagent.revision import obtener_snapshot_aprobado

MOMENTO_TXT = "2026-03-10T09:30:00.000000Z"
CAMPOS_DETALLE_CONTRATO = {
    "id",
    "version",
    "plantilla",
    "snapshot_version",
    "snapshot_hash",
    "docx_sha256",
    "pdf_sha256",
    "generado_por",
    "generado_en",
}


def _detalle(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _contar(db: Any, tabla: str, legajo_id: str) -> int:
    assert tabla in {"contratos_generados", "pasos"}
    with db.lectura() as con:
        if tabla == "pasos":
            fila = con.execute(
                "SELECT COUNT(*) AS total FROM pasos WHERE legajo_id = ? AND paso = 'generacion'",
                (legajo_id,),
            ).fetchone()
        else:
            fila = con.execute(
                "SELECT COUNT(*) AS total FROM contratos_generados WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchone()
    assert fila is not None
    return int(fila["total"])


def _archivos_en(directorio: Path) -> list[Path]:
    if not directorio.exists():
        return []
    return sorted(ruta for ruta in directorio.rglob("*") if ruta.is_file())


def _eventos_con_tipo(caso: Any, tipo: str) -> list[Any]:
    return [
        evento
        for evento in caso.servicios.auditoria.eventos(caso.legajo_id)
        if evento.tipo_evento == tipo
    ]


def _sin_marcadores(texto: str) -> None:
    for marcador in ("{{", "}}", "<<", ">>"):
        assert marcador not in texto


# ------------------------------------------------------------ generación feliz


def test_generar_contrato_feliz_persiste_archivos_paso_auditoria_y_detalle(
    tmp_path: Path,
) -> None:
    caso = preparar_aprobado(tmp_path)
    ruta_docx, ruta_pdf = rutas_contrato(caso.data_dir, caso.legajo_id, 1)
    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "aprobado"
        assert antes["contratos"] == []
        snapshot = antes["snapshot"]
        assert snapshot is not None
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))

        respuesta = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert respuesta.status_code == 201, respuesta.text
        contrato = respuesta.json()
        assert set(contrato) == CAMPOS_DETALLE_CONTRATO
        assert contrato["version"] == 1
        assert contrato["plantilla"] == VERSION_PLANTILLA == "contrato_locacion@1"
        assert contrato["snapshot_version"] == 1
        assert contrato["snapshot_hash"] == snapshot["hash_contenido"]
        assert contrato["generado_por"] == OPERADOR
        assert contrato["generado_en"] == "2026-03-10T09:30:00Z"
        assert caso.convertidor.total_llamadas == 1

        # Archivos en DOCAGENT_DATA_DIR/contratos/<legajo>/v1 con hashes coincidentes.
        assert ruta_docx.is_file() and ruta_pdf.is_file()
        docx_bytes = ruta_docx.read_bytes()
        pdf_bytes = ruta_pdf.read_bytes()
        assert docx_bytes.startswith(b"PK")
        assert pdf_bytes.startswith(b"%PDF-")
        assert hashlib.sha256(docx_bytes).hexdigest() == contrato["docx_sha256"]
        assert hashlib.sha256(pdf_bytes).hexdigest() == contrato["pdf_sha256"]
        assert _archivos_en(caso.data_dir / "contratos") == sorted([ruta_docx, ruta_pdf])

        despues = _detalle(client, caso.legajo_id)
        assert despues["estado"] == "contrato_generado"
        assert despues["contratos"] == [contrato]
        assert despues["actualizado_en"] == "2026-03-10T09:30:00Z"
        assert despues["snapshot"] == snapshot

        # Paso generacion completado con version, clave de idempotencia y resultado.
        pasos = {paso["paso"]: paso for paso in despues["pasos"]}
        generacion = pasos["generacion"]
        assert generacion["estado"] == "completado"
        assert generacion["version_paso"] == VERSION_GENERACION == "generacion@1"
        assert generacion["intento"] == 1
        assert generacion["hash_entradas"] == hash_entradas_generacion(
            snapshot_hash=snapshot["hash_contenido"],
            plantilla=VERSION_PLANTILLA,
            fecha_emision=date(2026, 3, 10),
        )
        assert generacion["iniciado_en"] == "2026-03-10T09:30:00Z"
        assert generacion["terminado_en"] == "2026-03-10T09:30:00Z"
        assert generacion["error"] is None
        assert generacion["resultado"] == {
            "version": 1,
            "plantilla": VERSION_PLANTILLA,
            "snapshot_version": 1,
            "snapshot_hash": snapshot["hash_contenido"],
            "docx_sha256": contrato["docx_sha256"],
            "pdf_sha256": contrato["pdf_sha256"],
            "generado_en": MOMENTO_TXT,
        }

        # Fila persistida en contratos_generados.
        with caso.servicios.db.lectura() as con:
            fila = con.execute(
                "SELECT id, legajo_id, version, plantilla, snapshot_version, snapshot_hash, "
                "docx_sha256, pdf_sha256, generado_por, generado_en, creado_en "
                "FROM contratos_generados WHERE legajo_id = ?",
                (caso.legajo_id,),
            ).fetchone()
        assert fila is not None
        assert dict(fila) == {
            "id": contrato["id"],
            "legajo_id": caso.legajo_id,
            "version": 1,
            "plantilla": VERSION_PLANTILLA,
            "snapshot_version": 1,
            "snapshot_hash": snapshot["hash_contenido"],
            "docx_sha256": contrato["docx_sha256"],
            "pdf_sha256": contrato["pdf_sha256"],
            "generado_por": OPERADOR,
            "generado_en": MOMENTO_TXT,
            "creado_en": MOMENTO_TXT,
        }

        # Evento de Auditoría contrato_generado con actor Operador y payload sin PII.
        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        nuevos = eventos[eventos_antes:]
        assert [evento.tipo_evento for evento in nuevos] == ["contrato_generado"]
        evento = nuevos[0]
        assert evento.actor == OPERADOR
        assert evento.payload == {
            "version": 1,
            "plantilla": VERSION_PLANTILLA,
            "snapshot_hash": snapshot["hash_contenido"],
            "docx_sha256": contrato["docx_sha256"],
            "pdf_sha256": contrato["pdf_sha256"],
            "trace_id": None,
        }
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True

        # Texto DOCX y PDF: mismos datos, leyenda, fecha de emisión y sin marcadores.
        texto_docx = normalizar_texto(extraer_texto_docx(docx_bytes))
        texto_pdf = normalizar_texto(extraer_texto_pdf(pdf_bytes))
        assert texto_docx == texto_pdf == texto_golden()
        for valor in VALORES_ESPERADOS_DEV001.values():
            assert valor in texto_docx
        assert LEYENDA_SINTETICA in texto_docx
        _sin_marcadores(texto_docx)
        _sin_marcadores(texto_pdf)


def test_generacion_usa_operador_configurado_y_reloj_inyectado(tmp_path: Path) -> None:
    operador = "operador-nocturno"
    momento = datetime(2027, 1, 5, 14, 0, tzinfo=UTC)
    caso = preparar_aprobado(tmp_path, operador=operador, momento=momento)
    with TestClient(caso.app) as client:
        respuesta = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert respuesta.status_code == 201, respuesta.text
        contrato = respuesta.json()
        assert contrato["generado_por"] == operador
        assert contrato["generado_en"] == "2027-01-05T14:00:00Z"
        assert contrato["snapshot_hash"] == _detalle(client, caso.legajo_id)["snapshot"][
            "hash_contenido"
        ]

        descarga = client.get(f"/api/legajos/{caso.legajo_id}/contrato/1/docx")
        assert descarga.status_code == 200
        texto = normalizar_texto(extraer_texto_docx(descarga.content))
        assert "Fecha de emisión: 05/01/2027" in texto
        assert "10/03/2026" not in texto
        _sin_marcadores(texto)

        eventos = _eventos_con_tipo(caso, "contrato_generado")
        assert len(eventos) == 1
        assert eventos[0].actor == operador
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True


# ---------------------------------------------------------------- idempotencia


def test_generar_contrato_es_idempotente_en_contrato_generado(tmp_path: Path) -> None:
    caso = preparar_aprobado(tmp_path)
    ruta_docx, ruta_pdf = rutas_contrato(caso.data_dir, caso.legajo_id, 1)
    with TestClient(caso.app) as client:
        primera = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert primera.status_code == 201, primera.text
        contrato = primera.json()
        bytes_docx = ruta_docx.read_bytes()
        bytes_pdf = ruta_pdf.read_bytes()
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        pasos_antes = _detalle(client, caso.legajo_id)["pasos"]

        segunda = client.post(f"/api/legajos/{caso.legajo_id}/contrato", json={})
        assert segunda.status_code == 200, segunda.text
        assert segunda.json() == contrato
        tercera = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert tercera.status_code == 200, tercera.text
        assert tercera.json() == contrato

        assert caso.convertidor.total_llamadas == 1
        assert ruta_docx.read_bytes() == bytes_docx
        assert ruta_pdf.read_bytes() == bytes_pdf
        assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 1
        assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 1
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes
        detalle = _detalle(client, caso.legajo_id)
        assert detalle["estado"] == "contrato_generado"
        assert detalle["contratos"] == [contrato]
        assert detalle["pasos"] == pasos_antes


# --------------------------------------------------------------- gates y 404


def test_generar_contrato_es_409_en_estados_no_permitidos_sin_efectos(
    tmp_path: Path,
) -> None:
    convertidor = ConvertidorPdfFalso()
    app, _, _ = crear_app_revision(tmp_path, gt_limpio(), convertidor_pdf=convertidor)
    with TestClient(app) as client:
        db = app.state.servicios.db
        ingresado_id = subir_legajo(client, gt_limpio())
        listo_id = subir_y_procesar(client, gt_limpio())
        rechazado_id = subir_y_procesar(client, gt_limpio())
        rechazo = client.post(
            f"/api/legajos/{rechazado_id}/rechazar", json={"motivo": "No cumple"}
        )
        assert rechazo.status_code == 200, rechazo.text
        sembrar_legajo(
            db, "legajo-revision", "requiere_revision", documentos=0, abiertas=1
        )
        sembrar_legajo(db, "legajo-en-proceso", "en_procesamiento", documentos=0)
        sembrar_legajo(db, "legajo-error", "error_procesamiento", documentos=0)
        sembrar_legajo(db, "legajo-aprobado-sin-snapshot", "aprobado", documentos=0)

        casos: list[tuple[str, str, str]] = [
            (ingresado_id, "ingresado", "transicion_invalida"),
            (listo_id, "listo_para_aprobacion", "transicion_invalida"),
            ("legajo-revision", "requiere_revision", "transicion_invalida"),
            (rechazado_id, "rechazado", "transicion_invalida"),
            ("legajo-en-proceso", "en_procesamiento", "transicion_invalida"),
            ("legajo-error", "error_procesamiento", "transicion_invalida"),
            ("legajo-aprobado-sin-snapshot", "aprobado", "snapshot_no_encontrado"),
        ]
        for legajo_id, estado_esperado, codigo in casos:
            antes = _detalle(client, legajo_id)
            assert antes["estado"] == estado_esperado
            assert antes["contratos"] == []
            eventos_antes = len(app.state.servicios.auditoria.eventos(legajo_id))
            respuesta = client.post(f"/api/legajos/{legajo_id}/contrato")
            assert respuesta.status_code == 409, (legajo_id, respuesta.text)
            assert respuesta.json()["codigo"] == codigo, (legajo_id, respuesta.text)
            assert set(respuesta.json()) == {"codigo", "mensaje"}
            assert _detalle(client, legajo_id) == antes
            assert len(app.state.servicios.auditoria.eventos(legajo_id)) == eventos_antes
            assert _contar(db, "contratos_generados", legajo_id) == 0
            assert _contar(db, "pasos", legajo_id) == 0

        assert convertidor.total_llamadas == 0
        assert not (tmp_path / "var" / "datos" / "contratos").exists() or (
            _archivos_en(tmp_path / "var" / "datos" / "contratos") == []
        )


def test_generar_y_descargar_404_para_legajo_o_version_inexistente(tmp_path: Path) -> None:
    caso = preparar_aprobado(tmp_path)
    with TestClient(caso.app) as client:
        sin_legajo = client.post("/api/legajos/no-existe/contrato")
        assert sin_legajo.status_code == 404
        assert sin_legajo.json()["codigo"] == "legajo_no_encontrado"
        assert set(sin_legajo.json()) == {"codigo", "mensaje"}

        for formato in ("docx", "pdf"):
            sin_legajo_descarga = client.get(
                f"/api/legajos/no-existe/contrato/1/{formato}"
            )
            assert sin_legajo_descarga.status_code == 404
            assert sin_legajo_descarga.json()["codigo"] == "legajo_no_encontrado"

            sin_contrato = client.get(
                f"/api/legajos/{caso.legajo_id}/contrato/1/{formato}"
            )
            assert sin_contrato.status_code == 404
            assert sin_contrato.json()["codigo"] == "contrato_no_encontrado"
            assert set(sin_contrato.json()) == {"codigo", "mensaje"}

        assert client.post(f"/api/legajos/{caso.legajo_id}/contrato").status_code == 201
        for formato in ("docx", "pdf"):
            for version in (0, 2, 99):
                respuesta = client.get(
                    f"/api/legajos/{caso.legajo_id}/contrato/{version}/{formato}"
                )
                assert respuesta.status_code == 404, (formato, version, respuesta.text)
                assert respuesta.json()["codigo"] == "contrato_no_encontrado"
        invalida = client.get(f"/api/legajos/{caso.legajo_id}/contrato/abc/docx")
        assert invalida.status_code == 422
        assert invalida.json()["codigo"] == "solicitud_invalida"


# ------------------------------------------------------------------- descargas


def test_descargar_docx_y_pdf_devuelve_bytes_content_type_y_filename_estables(
    tmp_path: Path,
) -> None:
    caso = preparar_aprobado(tmp_path)
    ruta_docx, ruta_pdf = rutas_contrato(caso.data_dir, caso.legajo_id, 1)
    with TestClient(caso.app) as client:
        generado = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert generado.status_code == 201, generado.text
        contrato = generado.json()

        esperados: list[tuple[str, str, bytes]] = [
            (
                "docx",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ruta_docx.read_bytes(),
            ),
            ("pdf", "application/pdf", ruta_pdf.read_bytes()),
        ]
        for formato, media_type, bytes_archivo in esperados:
            nombre = f"contrato-{caso.legajo_id}-v1.{formato}"
            respuesta = client.get(
                f"/api/legajos/{caso.legajo_id}/contrato/1/{formato}"
            )
            assert respuesta.status_code == 200, respuesta.text
            assert respuesta.headers["content-type"] == media_type
            assert (
                respuesta.headers["content-disposition"]
                == f'attachment; filename="{nombre}"'
            )
            assert respuesta.content == bytes_archivo
            esperado = (
                contrato["docx_sha256"] if formato == "docx" else contrato["pdf_sha256"]
            )
            assert hashlib.sha256(respuesta.content).hexdigest() == esperado

        docx = client.get(f"/api/legajos/{caso.legajo_id}/contrato/1/docx").content
        pdf = client.get(f"/api/legajos/{caso.legajo_id}/contrato/1/pdf").content
        documento = Document(io.BytesIO(docx))
        assert documento.core_properties.author == "DocAgent (demo sintética)"
        texto_docx = normalizar_texto(
            "\n".join(parrafo.text for parrafo in documento.paragraphs)
        )
        texto_pdf = normalizar_texto(extraer_texto_pdf(pdf))
        assert texto_docx == texto_pdf == texto_golden()
        _sin_marcadores(texto_docx)
        _sin_marcadores(texto_pdf)


# ----------------------------------------------------------------- procedencia


def test_procedencia_usa_valor_corregido_por_humano_y_solo_el_snapshot(
    tmp_path: Path,
) -> None:
    gt = gt_limpio()
    caso_rev = preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(gt, fixtures, ["contrato"]),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt, fixtures, valores={("contrato", "fecha_inicio"): "10/07/2026"}
        ),
        convertidor_pdf=ConvertidorPdfFalso(),
    )
    with TestClient(caso_rev.app) as client:
        inicial = client.get(f"/api/legajos/{caso_rev.legajo_id}").json()
        assert inicial["estado"] == "requiere_revision"
        excepcion = excepcion_de(inicial, "R10_confianza_minima")
        contrato_id = documento_id_de(inicial, "contrato_alquiler")
        campo_antes = campo_de(inicial, contrato_id, "fecha_inicio")
        assert campo_antes["valor"] == "2026-07-10"
        assert campo_antes["candidatos"] == {
            "proveedor": "2026-07-10",
            "ocr": "2026-07-22",
        }
        resolucion = client.post(
            f"/api/legajos/{caso_rev.legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={
                "accion": "asignar_valor",
                "motivo": "Prevalece el OCR",
                "valor": "2026-07-22",
            },
        )
        assert resolucion.status_code == 200, resolucion.text
        assert resolucion.json()["estado"] == "listo_para_aprobacion"
        aprobacion = client.post(f"/api/legajos/{caso_rev.legajo_id}/aprobar")
        assert aprobacion.status_code == 200, aprobacion.text
        snapshot = aprobacion.json()["snapshot"]
        contrato_snapshot = next(
            documento
            for documento in snapshot["contenido"]["documentos"]
            if documento["tipo"] == "contrato_alquiler"
        )
        assert contrato_snapshot["campos"]["fecha_inicio"] == "2026-07-22"
        assert {"documento_id": contrato_id, "campo": "fecha_inicio"} in snapshot[
            "contenido"
        ]["campos_corregidos"]

        # Después de aprobar, ensuciar campos_extraidos no debe afectar el contrato:
        # la Generación lee exclusivamente el Snapshot aprobado.
        with caso_rev.servicios.db.transaccion() as con:
            con.execute(
                "UPDATE campos_extraidos SET valor = '2026-01-01' "
                "WHERE documento_id = ? AND campo = 'fecha_inicio'",
                (contrato_id,),
            )
            con.execute(
                "UPDATE campos_extraidos SET valor = 'LOCADOR VENENO' "
                "WHERE documento_id = ? AND campo = 'locador_nombre'",
                (contrato_id,),
            )
            con.execute(
                "UPDATE campos_extraidos SET valor = 'EMPLEADOR VENENO' "
                "WHERE legajo_id = ? AND campo = 'empleador'",
                (caso_rev.legajo_id,),
            )

        generado = client.post(f"/api/legajos/{caso_rev.legajo_id}/contrato")
        assert generado.status_code == 201, generado.text
        contrato = generado.json()
        assert contrato["snapshot_hash"] == snapshot["hash_contenido"]
        assert contrato["generado_en"] == "2026-03-10T09:30:00Z"

        docx_bytes = client.get(
            f"/api/legajos/{caso_rev.legajo_id}/contrato/1/docx"
        ).content
        pdf_bytes = client.get(
            f"/api/legajos/{caso_rev.legajo_id}/contrato/1/pdf"
        ).content
        for texto in (
            normalizar_texto(extraer_texto_docx(docx_bytes)),
            normalizar_texto(extraer_texto_pdf(pdf_bytes)),
        ):
            assert "22/07/2026" in texto
            assert "10/07/2026" not in texto
            assert "2026-01-01" not in texto
            assert "01/01/2026" not in texto
            assert "VENENO" not in texto
            assert "Benítez Nicolás" in texto
            assert "Constructora Horizonte Andino S.A." in texto
            _sin_marcadores(texto)


def test_procedencia_campo_faltante_asignado_por_humano_aparece_en_contrato(
    tmp_path: Path,
) -> None:
    gt = quitar_campo(gt_limpio(), "recibo", "empleador")
    caso_rev = preparar_legajo(tmp_path, gt, convertidor_pdf=ConvertidorPdfFalso())
    nuevo_empleador = "Estudio Contable Sintético S.A."
    with TestClient(caso_rev.app) as client:
        inicial = client.get(f"/api/legajos/{caso_rev.legajo_id}").json()
        assert inicial["estado"] == "requiere_revision"
        excepcion = excepcion_de(inicial, "R11_campo_requerido_faltante")
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        resolucion = client.post(
            f"/api/legajos/{caso_rev.legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={
                "accion": "asignar_valor",
                "motivo": "Corrección humana",
                "valor": nuevo_empleador,
                "documento_id": recibo_id,
                "campo": "empleador",
            },
        )
        assert resolucion.status_code == 200, resolucion.text
        assert resolucion.json()["estado"] == "listo_para_aprobacion"
        aprobacion = client.post(f"/api/legajos/{caso_rev.legajo_id}/aprobar")
        assert aprobacion.status_code == 200, aprobacion.text
        snapshot = aprobacion.json()["snapshot"]
        assert {"documento_id": recibo_id, "campo": "empleador"} in snapshot[
            "contenido"
        ]["campos_corregidos"]

        generado = client.post(f"/api/legajos/{caso_rev.legajo_id}/contrato")
        assert generado.status_code == 201, generado.text
        pdf = client.get(f"/api/legajos/{caso_rev.legajo_id}/contrato/1/pdf").content
        docx = client.get(f"/api/legajos/{caso_rev.legajo_id}/contrato/1/docx").content
        assert nuevo_empleador in normalizar_texto(extraer_texto_docx(docx))
        assert nuevo_empleador in normalizar_texto(extraer_texto_pdf(pdf))
        assert "Constructora Horizonte Andino S.A." not in normalizar_texto(
            extraer_texto_docx(docx)
        )


# --------------------------------------------------------- fallos y robustez


def test_dato_faltante_en_render_no_registra_nada(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    caso = preparar_aprobado(tmp_path)
    snapshot = obtener_snapshot_aprobado(caso.servicios.db, caso.legajo_id)
    assert snapshot is not None
    base = contenido_snapshot_fijo()
    incompleto = base.model_copy(
        update={
            "documentos": [
                documento.model_copy(
                    update={"campos": {"fecha_vencimiento": "2030-10-25"}}
                )
                if documento.tipo == "dni"
                else documento
                for documento in base.documentos
            ]
        }
    )
    snapshot_incompleto = snapshot.model_copy(update={"contenido": incompleto})
    monkeypatch.setattr(
        modulo_generador,
        "obtener_snapshot_aprobado",
        lambda db, legajo_id: snapshot_incompleto,
    )

    with TestClient(caso.app) as client:
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        respuesta = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert respuesta.status_code == 422, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["codigo"] == "dato_requerido_faltante"
        assert "numero_dni" in cuerpo["mensaje"]
        assert set(cuerpo) == {"codigo", "mensaje", "detalles"}
        assert cuerpo["detalles"] == [{"campo": "numero_dni"}]

        assert _detalle(client, caso.legajo_id)["estado"] == "aprobado"
        assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 0
        assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 0
        assert _archivos_en(caso.data_dir / "contratos") == []
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes
        assert caso.convertidor.total_llamadas == 0


def test_fallo_del_convertidor_no_deja_rastro_y_el_reintento_funciona(
    tmp_path: Path,
) -> None:
    convertidor = ConvertidorPdfFalso(fallar_siempre=True)
    caso = preparar_aprobado(tmp_path, convertidor=convertidor)
    with TestClient(caso.app) as client:
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        fallo = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert fallo.status_code == 500, fallo.text
        assert fallo.json()["codigo"] == "pdf_conversion_fallida"
        assert set(fallo.json()) == {"codigo", "mensaje"}
        assert convertidor.total_llamadas == 1

        assert _detalle(client, caso.legajo_id)["estado"] == "aprobado"
        assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 0
        assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 0
        assert _archivos_en(caso.data_dir / "contratos") == []
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes

        convertidor.fallar_siempre = False
        reintento = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        assert convertidor.total_llamadas == 2
        assert _detalle(client, caso.legajo_id)["estado"] == "contrato_generado"
        assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 1
        assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 1
        assert len(_archivos_en(caso.data_dir / "contratos")) == 2
        pasos = {paso["paso"]: paso for paso in _detalle(client, caso.legajo_id)["pasos"]}
        assert pasos["generacion"]["estado"] == "completado"
        assert pasos["generacion"]["intento"] == 1
        assert len(_eventos_con_tipo(caso, "contrato_generado")) == 1


def test_fallo_de_la_transaccion_limpia_archivos_y_propaga_el_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.contrato.generador as modulo_generador

    caso = preparar_aprobado(tmp_path)
    original = modulo_generador.guardar_contrato

    def guardar_que_falla(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("fallo simulado de transaccion")

    monkeypatch.setattr(modulo_generador, "guardar_contrato", guardar_que_falla)
    eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
    with pytest.raises(RuntimeError, match="fallo simulado de transaccion"):
        crear_generador(caso.servicios).generar(caso.legajo_id)

    assert caso.convertidor.total_llamadas == 1
    assert _archivos_en(caso.data_dir / "contratos") == []
    assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 0
    assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 0
    assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes
    with TestClient(caso.app) as client:
        assert _detalle(client, caso.legajo_id)["estado"] == "aprobado"

        monkeypatch.setattr(modulo_generador, "guardar_contrato", original)
        reintento = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert reintento.status_code == 201, reintento.text
        assert caso.convertidor.total_llamadas == 2
        assert _detalle(client, caso.legajo_id)["estado"] == "contrato_generado"
        assert _contar(caso.servicios.db, "contratos_generados", caso.legajo_id) == 1
        assert _contar(caso.servicios.db, "pasos", caso.legajo_id) == 1
        assert len(_archivos_en(caso.data_dir / "contratos")) == 2
        ruta_docx, ruta_pdf = rutas_contrato(caso.data_dir, caso.legajo_id, 1)
        contrato = obtener_contrato(caso.servicios.db, caso.legajo_id, 1)
        assert contrato is not None
        assert hashlib.sha256(ruta_docx.read_bytes()).hexdigest() == contrato.docx_sha256
        assert hashlib.sha256(ruta_pdf.read_bytes()).hexdigest() == contrato.pdf_sha256


def test_contratos_generados_es_inmutable_en_la_base_por_triggers(
    tmp_path: Path,
) -> None:
    caso = preparar_aprobado(tmp_path)
    with TestClient(caso.app) as client:
        respuesta = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert respuesta.status_code == 201, respuesta.text
    db = caso.servicios.db
    contrato = obtener_contrato(db, caso.legajo_id, 1)
    assert contrato is not None
    with db.lectura() as con:
        fila_antes = dict(
            con.execute(
                "SELECT * FROM contratos_generados WHERE id = ?", (contrato.id,)
            ).fetchone()
        )
    intentos = [
        (
            "UPDATE contratos_generados SET docx_sha256 = ? WHERE id = ?",
            ("0" * 64, contrato.id),
        ),
        (
            "UPDATE contratos_generados SET plantilla = ? WHERE id = ?",
            ("otra@1", contrato.id),
        ),
        (
            "UPDATE contratos_generados SET generado_por = ? WHERE id = ?",
            ("otro", contrato.id),
        ),
        ("DELETE FROM contratos_generados WHERE id = ?", (contrato.id,)),
    ]
    for sql, parametros in intentos:
        with (
            pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"),
            db.transaccion() as con,
        ):
            con.execute(sql, parametros)
    with db.lectura() as con:
        fila_despues = dict(
            con.execute(
                "SELECT * FROM contratos_generados WHERE id = ?", (contrato.id,)
            ).fetchone()
        )
    assert fila_despues == fila_antes
    assert [c.id for c in obtener_contratos(db, caso.legajo_id)] == [contrato.id]


def test_generacion_redacta_valores_personales_en_logs_y_auditoria(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    caso = preparar_aprobado(tmp_path)
    secretos = (
        "Zamora",
        "Esteban",
        "34508525",
        "20345085255",
        "Constructora Horizonte Andino S.A.",
        "2476800.00",
        "640000.00",
        "640.000,00",
        "2.476.800,00",
        "Benítez Nicolás",
        "Av. Libertador",
        "Calle 50 725",
        "22/07/2026",
        "2026-07-22",
    )
    with TestClient(caso.app) as client:
        capsys.readouterr()
        respuesta = client.post(f"/api/legajos/{caso.legajo_id}/contrato")
        assert respuesta.status_code == 201, respuesta.text
        salida = capsys.readouterr()
        logs = salida.out + salida.err
        assert "contrato_generado" in logs
        assert "docagent.contrato" in logs
        for secreto in secretos:
            assert secreto not in logs, secreto
        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        auditoria_json = json.dumps(
            [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
        )
        for secreto in secretos:
            assert secreto not in auditoria_json, secreto
        generados = [e for e in eventos if e.tipo_evento == "contrato_generado"]
        assert len(generados) == 1
        assert set(generados[0].payload) == {
            "version",
            "plantilla",
            "snapshot_hash",
            "docx_sha256",
            "pdf_sha256",
            "trace_id",
        }
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
