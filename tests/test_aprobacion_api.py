"""Costura API de aprobación humana y Snapshot aprobado (ticket 07)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_revision import (
    OPERADOR,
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
from ayudas_verificacion import gt_limpio, mutar_campo
from docagent.dominio import ErrorValidacionDominio
from docagent.extraccion.modelos import CampoExtraido
from docagent.revision import (
    ContenidoSnapshot,
    DocumentoSnapshot,
    SnapshotAprobado,
    calcular_hash_contenido,
    construir_contenido_snapshot,
    obtener_snapshot_aprobado,
    serializar_contenido,
)

MOMENTO_TXT = "2026-03-10T09:30:00.000000Z"


def _detalle(client: TestClient, legajo_id: str) -> dict[str, Any]:
    respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _aprobar(client: TestClient, legajo_id: str) -> Any:
    return client.post(f"/api/legajos/{legajo_id}/aprobar")


def _contenido_canonico_esperado_limpio() -> str:
    """JSON canónico literal e independiente del ground truth sintético de dev-001."""
    return (
        '{"campos_corregidos":[],"documentos":['
        '{"campos":{"fecha_fin":"2028-08-20","fecha_firma":"2026-07-04",'
        '"fecha_inicio":"2026-07-22","ingreso_declarado":"2476800.00",'
        '"inmueble_domicilio":"Av. Libertador Gral. San Martín 2450, Piso 4 B, '
        'Ciudad de Buenos Aires","locador_nombre":"Benítez Nicolás",'
        '"locatario_nombre":"Zamora Esteban","moneda":"ARS",'
        '"monto_alquiler":"640000.00"},"documento_id":1,"tipo":"contrato_alquiler"},'
        '{"campos":{"domicilio":"Calle 50 725, La Plata, Buenos Aires",'
        '"fecha_vencimiento":"2030-10-25"},"documento_id":2,"tipo":"dni"},'
        '{"campos":{"apellidos":"Zamora","fecha_nacimiento":"1976-10-19",'
        '"nombres":"Esteban","numero_dni":"34508525"},"documento_id":3,"tipo":"dni"},'
        '{"campos":{"empleador":"Constructora Horizonte Andino S.A.",'
        '"fecha_emision":"2026-07-10","fecha_ingreso":"2024-08-16",'
        '"ingreso_neto":"2476800.00","trabajador_cuil":"20345085255",'
        '"trabajador_nombre":"Zamora Esteban"},"documento_id":4,"tipo":"recibo_sueldo"}'
        '],"fecha_referencia":"2026-07-18","version":1}'
    )


# ------------------------------------------------------- contenido y hash puro


def test_hash_del_contenido_es_estable_depende_de_los_datos_y_usa_json_canonico() -> None:
    contenido = ContenidoSnapshot(
        version=1,
        fecha_referencia=date(2026, 7, 18),
        documentos=[
            DocumentoSnapshot(
                documento_id=1,
                tipo="dni",
                campos={"numero_dni": "34508525", "apellidos": "Zamora"},
            )
        ],
        campos_corregidos=[],
    )
    canonico = (
        '{"campos_corregidos":[],"documentos":[{"campos":{"apellidos":"Zamora",'
        '"numero_dni":"34508525"},"documento_id":1,"tipo":"dni"}],'
        '"fecha_referencia":"2026-07-18","version":1}'
    )
    esperado = hashlib.sha256(canonico.encode("utf-8")).hexdigest()
    assert serializar_contenido(contenido) == canonico
    assert calcular_hash_contenido(contenido) == esperado

    mismo = ContenidoSnapshot.model_validate(json.loads(canonico))
    assert calcular_hash_contenido(mismo) == esperado

    otro_valor = ContenidoSnapshot(
        version=1,
        fecha_referencia=date(2026, 7, 18),
        documentos=[
            DocumentoSnapshot(
                documento_id=1,
                tipo="dni",
                campos={"numero_dni": "34508526", "apellidos": "Zamora"},
            )
        ],
        campos_corregidos=[],
    )
    assert calcular_hash_contenido(otro_valor) != esperado


# ------------------------------------------------------------- aprobación feliz


def test_construir_snapshot_valida_campos_contra_el_catalogo_tipado() -> None:
    from datetime import UTC, datetime

    from docagent.ingreso import Documento
    from docagent.pipeline import ClasificacionDocumento

    documento = Documento(
        id=1,
        legajo_id="legajo-1",
        nombre_original="dni.png",
        tamano=10,
        sha256="a" * 64,
        tipo_archivo="png",
        paginas=1,
        operador=OPERADOR,
        creado_en=datetime(2026, 3, 10, 9, 30, tzinfo=UTC),
    )
    clasificacion = ClasificacionDocumento(
        documento_id=1,
        legajo_id="legajo-1",
        tipo="dni",
        calidad="legible",
        confianza="alta",
        proveedor="falso",
        modelo="falso",
        version_prompt="clasificacion@1",
        creado_en=datetime(2026, 3, 10, 9, 30, tzinfo=UTC),
        actualizado_en=datetime(2026, 3, 10, 9, 30, tzinfo=UTC),
    )
    campos_validos = {
        "numero_dni": "34508525",
        "apellidos": "Zamora",
        "nombres": "Esteban",
        "fecha_vencimiento": "2030-10-25",
    }
    campos = [
        CampoExtraido(
            id=indice,
            legajo_id="legajo-1",
            documento_id=1,
            campo=nombre,
            valor=valor,
            confianza="alta",
            origen="proveedor",
            causa_baja=None,
            candidatos=None,
            evidencia=None,
            creado_en=datetime(2026, 3, 10, 9, 30, tzinfo=UTC),
            actualizado_en=datetime(2026, 3, 10, 9, 30, tzinfo=UTC),
        )
        for indice, (nombre, valor) in enumerate(campos_validos.items(), start=1)
    ]
    contenido = construir_contenido_snapshot(
        fecha_referencia=date(2026, 7, 18),
        documentos=[documento],
        clasificaciones={1: clasificacion},
        campos=campos,
    )
    assert contenido.documentos[0].campos == campos_validos

    campos_invalidos = [
        campo.model_copy(update={"valor": "123"}) if campo.campo == "numero_dni" else campo
        for campo in campos
    ]
    with pytest.raises(ErrorValidacionDominio) as exc_info:
        construir_contenido_snapshot(
            fecha_referencia=date(2026, 7, 18),
            documentos=[documento],
            clasificaciones={1: clasificacion},
            campos=campos_invalidos,
        )
    assert exc_info.value.codigo == "snapshot_invalido"
    assert exc_info.value.estado_http == 422
    assert "numero_dni" in exc_info.value.mensaje


def test_aprobar_legajo_limpio_crea_snapshot_v1_audita_y_pasa_a_aprobado(
    tmp_path: Path,
) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "listo_para_aprobacion"
        assert antes["snapshot"] is None
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))

        respuesta = _aprobar(client, caso.legajo_id)
        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "aprobado"
        assert cuerpo["actualizado_en"] == "2026-03-10T09:30:00Z"
        snapshot = cuerpo["snapshot"]
        assert snapshot["version"] == 1
        assert snapshot["aprobado_por"] == OPERADOR
        assert snapshot["aprobado_en"] == "2026-03-10T09:30:00Z"
        assert snapshot["hash_contenido"] == hashlib.sha256(
            _contenido_canonico_esperado_limpio().encode("utf-8")
        ).hexdigest()
        assert snapshot["contenido"] == json.loads(_contenido_canonico_esperado_limpio())
        assert "legajo_id" not in snapshot
        assert "legajo_id" not in snapshot["contenido"]
        assert [d["documento_id"] for d in snapshot["contenido"]["documentos"]] == [1, 2, 3, 4]

        # GET detalle y persistencia devuelven el mismo Snapshot; el hash se recalcula.
        assert _detalle(client, caso.legajo_id) == cuerpo
        db = caso.servicios.db
        with db.lectura() as con:
            fila = con.execute(
                "SELECT version, hash_contenido, contenido_json, aprobado_por, aprobado_en, "
                "creado_en FROM snapshots_aprobados WHERE legajo_id = ?",
                (caso.legajo_id,),
            ).fetchone()
        assert fila is not None
        assert str(fila["contenido_json"]) == _contenido_canonico_esperado_limpio()
        assert str(fila["aprobado_por"]) == OPERADOR
        assert str(fila["aprobado_en"]) == MOMENTO_TXT
        assert str(fila["creado_en"]) == MOMENTO_TXT
        recalculado = hashlib.sha256(str(fila["contenido_json"]).encode("utf-8")).hexdigest()
        assert recalculado == str(fila["hash_contenido"]) == snapshot["hash_contenido"]
        persistido = obtener_snapshot_aprobado(db, caso.legajo_id)
        assert isinstance(persistido, SnapshotAprobado)
        assert persistido.hash_contenido == snapshot["hash_contenido"]
        assert serializar_contenido(persistido.contenido) == str(fila["contenido_json"])
        assert calcular_hash_contenido(persistido.contenido) == persistido.hash_contenido

        # Evento de Auditoría con actor Operador y payload sin valores personales.
        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        nuevos = eventos[eventos_antes:]
        aprobaciones = [e for e in nuevos if e.tipo_evento == "legajo_aprobado"]
        assert len(aprobaciones) == 1
        evento = aprobaciones[0]
        assert evento.actor == OPERADOR
        assert evento.payload == {
            "version": 1,
            "hash_contenido": snapshot["hash_contenido"],
            "estado": "aprobado",
            "trace_id": None,
        }
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True
        assert obtener_snapshot_aprobado(db, "no-existe") is None


def test_snapshot_incluye_valor_corregido_por_humano_y_no_el_anterior(
    tmp_path: Path,
) -> None:
    gt = gt_limpio()
    caso = preparar_legajo(
        tmp_path,
        gt,
        ajustar_ocr=lambda fixtures: poner_ocr_etiquetado(gt, fixtures, ["recibo"]),
        ajustar_proveedor=lambda fixtures: fijar_fixtures_proveedor(
            gt, fixtures, valores={("recibo", "fecha_emision"): "05/07/2026"}
        ),
    )
    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        assert inicial["estado"] == "requiere_revision"
        excepcion = excepcion_de(inicial, "R10_confianza_minima")
        recibo_id = documento_id_de(inicial, "recibo_sueldo")
        assert campo_de(inicial, recibo_id, "fecha_emision")["valor"] == "2026-07-05"
        resolucion = client.post(
            f"/api/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={
                "accion": "asignar_valor",
                "motivo": "Prevalece el OCR",
                "valor": "2026-07-10",
            },
        )
        assert resolucion.status_code == 200, resolucion.text
        listo = resolucion.json()
        assert listo["estado"] == "listo_para_aprobacion"
        assert listo["snapshot"] is None
        assert campo_de(listo, recibo_id, "fecha_emision")["origen"] == "correccion_humana"

        approval = _aprobar(client, caso.legajo_id)
        assert approval.status_code == 200, approval.text
        cuerpo = approval.json()
        assert cuerpo["estado"] == "aprobado"
        snapshot = cuerpo["snapshot"]
        contenido = snapshot["contenido"]
        recibo = next(
            d for d in contenido["documentos"] if d["documento_id"] == recibo_id
        )
        assert recibo["campos"]["fecha_emision"] == "2026-07-10"
        assert "2026-07-05" not in json.dumps(contenido, ensure_ascii=False)
        assert contenido["campos_corregidos"] == [
            {"documento_id": recibo_id, "campo": "fecha_emision"}
        ]
        assert snapshot["hash_contenido"] == hashlib.sha256(
            serializar_contenido(
                ContenidoSnapshot.model_validate(contenido)
            ).encode("utf-8")
        ).hexdigest()
        assert _detalle(client, caso.legajo_id)["snapshot"] == snapshot


def _insertar_excepcion_abierta(caso: Any, regla_id: str = "R06_ingreso_minimo") -> int:
    with caso.servicios.db.transaccion() as con:
        cursor = con.execute(
            "INSERT INTO hallazgos (legajo_id, intento, regla_id, version_reglas, "
            "resultado, explicacion, referencias_json, valores_json, waiver_aplicado, "
            "origen, creado_en) VALUES (?, 99, ?, 'reglas@1', 'discrepancia', "
            "'Sembrada para el test', '[]', '{}', 0, 'verificacion', ?)",
            (caso.legajo_id, regla_id, MOMENTO_TXT),
        )
        assert cursor.lastrowid is not None
        hallazgo_id = int(cursor.lastrowid)
        cursor_exc = con.execute(
            "INSERT INTO excepciones (legajo_id, hallazgo_id, regla_id, version_reglas, "
            "intento, estado, creado_en, actualizado_en) VALUES (?, ?, ?, 'reglas@1', 99, "
            "'abierta', ?, ?)",
            (caso.legajo_id, hallazgo_id, regla_id, MOMENTO_TXT, MOMENTO_TXT),
        )
        assert cursor_exc.lastrowid is not None
        return int(cursor_exc.lastrowid)


def _contar_snapshots(db: Any, legajo_id: str) -> int:
    with db.lectura() as con:
        fila = con.execute(
            "SELECT COUNT(*) AS total FROM snapshots_aprobados WHERE legajo_id = ?",
            (legajo_id,),
        ).fetchone()
    assert fila is not None
    return int(fila["total"])


def test_aprobar_es_404_si_el_legajo_no_existe_y_409_en_estados_no_permitidos(
    tmp_path: Path,
) -> None:
    gt_malo = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso_revision = preparar_legajo(tmp_path / "revision", gt_malo)
    with TestClient(caso_revision.app) as client_revision:
        assert _detalle(client_revision, caso_revision.legajo_id)["estado"] == (
            "requiere_revision"
        )
        eventos_antes = len(caso_revision.servicios.auditoria.eventos(caso_revision.legajo_id))
        respuesta_revision = _aprobar(client_revision, caso_revision.legajo_id)
        assert respuesta_revision.status_code == 409
        assert respuesta_revision.json()["codigo"] == "transicion_invalida"
        assert _detalle(client_revision, caso_revision.legajo_id)["estado"] == (
            "requiere_revision"
        )
        assert _contar_snapshots(caso_revision.servicios.db, caso_revision.legajo_id) == 0
        assert len(caso_revision.servicios.auditoria.eventos(caso_revision.legajo_id)) == (
            eventos_antes
        )

    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        db = app.state.servicios.db
        inexistente = _aprobar(client, "no-existe")
        assert inexistente.status_code == 404
        assert inexistente.json()["codigo"] == "legajo_no_encontrado"

        sembrar_legajo(db, "legajo-en-proceso", "en_procesamiento", documentos=0)
        sembrar_legajo(db, "legajo-error", "error_procesamiento", documentos=0)
        ingresado_id = subir_legajo(client, gt_limpio())
        rechazado_id = subir_y_procesar(client, gt_limpio())
        rechazo = client.post(
            f"/api/legajos/{rechazado_id}/rechazar", json={"motivo": "No cumple"}
        )
        assert rechazo.status_code == 200, rechazo.text
        aprobado_id = subir_y_procesar(client, gt_limpio())
        assert _aprobar(client, aprobado_id).status_code == 200
        contrato_id = subir_y_procesar(client, gt_limpio())
        assert _aprobar(client, contrato_id).status_code == 200
        with db.transaccion() as con:
            con.execute(
                "UPDATE legajos SET estado = 'contrato_generado' WHERE id = ?",
                (contrato_id,),
            )

        casos: list[tuple[str, str]] = [
            (ingresado_id, "ingresado"),
            ("legajo-en-proceso", "en_procesamiento"),
            ("legajo-error", "error_procesamiento"),
            (rechazado_id, "rechazado"),
            (aprobado_id, "aprobado"),
            (contrato_id, "contrato_generado"),
        ]
        for legajo_id, estado_esperado in casos:
            antes = _detalle(client, legajo_id)
            assert antes["estado"] == estado_esperado
            snapshots_antes = _contar_snapshots(db, legajo_id)
            eventos_antes = len(app.state.servicios.auditoria.eventos(legajo_id))
            respuesta = _aprobar(client, legajo_id)
            assert respuesta.status_code == 409, (legajo_id, respuesta.text)
            assert respuesta.json()["codigo"] == "transicion_invalida"
            assert set(respuesta.json()) == {"codigo", "mensaje"}
            assert _detalle(client, legajo_id) == antes
            assert _contar_snapshots(db, legajo_id) == snapshots_antes
            assert len(app.state.servicios.auditoria.eventos(legajo_id)) == eventos_antes


def test_aprobar_dos_veces_es_409_y_deja_un_solo_snapshot(tmp_path: Path) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    with TestClient(caso.app) as client:
        primera = _aprobar(client, caso.legajo_id)
        assert primera.status_code == 200, primera.text
        tras_primera = primera.json()
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))

        segunda = _aprobar(client, caso.legajo_id)
        assert segunda.status_code == 409
        assert segunda.json()["codigo"] == "transicion_invalida"
        assert _detalle(client, caso.legajo_id) == tras_primera
        assert _contar_snapshots(caso.servicios.db, caso.legajo_id) == 1
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes
        with caso.servicios.db.lectura() as con:
            total = con.execute(
                "SELECT COUNT(*) AS total FROM snapshots_aprobados"
            ).fetchone()
        assert total is not None and int(total["total"]) == 1


def test_legajo_rechazado_no_se_puede_aprobar(tmp_path: Path) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    caso = preparar_legajo(tmp_path, gt)
    with TestClient(caso.app) as client:
        rechazo = client.post(
            f"/api/legajos/{caso.legajo_id}/rechazar",
            json={"motivo": "Documentación inviable"},
        )
        assert rechazo.status_code == 200, rechazo.text
        assert rechazo.json()["estado"] == "rechazado"
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))
        respuesta = _aprobar(client, caso.legajo_id)
        assert respuesta.status_code == 409
        assert respuesta.json()["codigo"] == "transicion_invalida"
        assert _detalle(client, caso.legajo_id)["estado"] == "rechazado"
        assert _contar_snapshots(caso.servicios.db, caso.legajo_id) == 0
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes


def test_aprobar_con_excepciones_abiertas_insertadas_en_db_es_409_sin_efectos(
    tmp_path: Path,
) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    _insertar_excepcion_abierta(caso)
    with TestClient(caso.app) as client:
        antes = _detalle(client, caso.legajo_id)
        assert antes["estado"] == "listo_para_aprobacion"
        assert any(e["estado"] == "abierta" for e in antes["excepciones"])
        eventos_antes = len(caso.servicios.auditoria.eventos(caso.legajo_id))

        respuesta = _aprobar(client, caso.legajo_id)
        assert respuesta.status_code == 409
        assert respuesta.json()["codigo"] == "excepciones_abiertas"
        assert _detalle(client, caso.legajo_id) == antes
        assert _contar_snapshots(caso.servicios.db, caso.legajo_id) == 0
        assert len(caso.servicios.auditoria.eventos(caso.legajo_id)) == eventos_antes


def test_aprobar_con_pasos_no_vigentes_o_incompletos_es_409_sin_efectos(
    tmp_path: Path,
) -> None:
    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        db = app.state.servicios.db
        cambios: list[tuple[str, str]] = [
            (
                "estado",
                "UPDATE pasos SET estado = 'en_curso' "
                "WHERE legajo_id = ? AND paso = 'verificacion'",
            ),
            (
                "hash",
                "UPDATE pasos SET hash_entradas = '" + "f" * 64 + "' "
                "WHERE legajo_id = ? AND paso = 'extraccion'",
            ),
            (
                "recepcion",
                "DELETE FROM pasos WHERE legajo_id = ? AND paso = 'recepcion'",
            ),
        ]
        for nombre, sql in cambios:
            legajo_id = subir_y_procesar(client, gt_limpio())
            with db.transaccion() as con:
                con.execute(sql, (legajo_id,))
            antes = _detalle(client, legajo_id)
            assert antes["estado"] == "listo_para_aprobacion", nombre
            eventos_antes = len(app.state.servicios.auditoria.eventos(legajo_id))
            respuesta = _aprobar(client, legajo_id)
            assert respuesta.status_code == 409, (nombre, respuesta.text)
            assert respuesta.json()["codigo"] == "pasos_no_vigentes", nombre
            assert _detalle(client, legajo_id) == antes, nombre
            assert _contar_snapshots(db, legajo_id) == 0, nombre
            assert len(app.state.servicios.auditoria.eventos(legajo_id)) == eventos_antes


def test_snapshot_es_inmutable_en_la_base_por_triggers_update_y_delete(
    tmp_path: Path,
) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    with TestClient(caso.app) as client:
        respuesta = _aprobar(client, caso.legajo_id)
        assert respuesta.status_code == 200, respuesta.text
    db = caso.servicios.db
    snapshot = respuesta.json()["snapshot"]
    with db.lectura() as con:
        fila_antes = dict(
            con.execute(
                "SELECT * FROM snapshots_aprobados WHERE id = ?", (snapshot["id"],)
            ).fetchone()
        )
    assert hashlib.sha256(str(fila_antes["contenido_json"]).encode("utf-8")).hexdigest() == (
        snapshot["hash_contenido"]
    )

    with (
        pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"),
        db.transaccion() as con,
    ):
        con.execute(
            "UPDATE snapshots_aprobados SET hash_contenido = ? WHERE id = ?",
            ("0" * 64, snapshot["id"]),
        )
    with (
        pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"),
        db.transaccion() as con,
    ):
        con.execute(
            "UPDATE snapshots_aprobados SET contenido_json = ? WHERE id = ?",
            ("{}", snapshot["id"]),
        )
    with (
        pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"),
        db.transaccion() as con,
    ):
        con.execute("DELETE FROM snapshots_aprobados WHERE id = ?", (snapshot["id"],))

    with db.lectura() as con:
        fila_despues = dict(
            con.execute(
                "SELECT * FROM snapshots_aprobados WHERE id = ?", (snapshot["id"],)
            ).fetchone()
        )
    assert fila_despues == fila_antes
    persistido = obtener_snapshot_aprobado(db, caso.legajo_id)
    assert persistido is not None
    assert calcular_hash_contenido(persistido.contenido) == persistido.hash_contenido == (
        snapshot["hash_contenido"]
    )


def test_ningun_camino_automatico_lleva_a_aprobado_ni_crea_snapshot(tmp_path: Path) -> None:
    app, _, _ = crear_app_revision(tmp_path, gt_limpio())
    with TestClient(app) as client:
        db = app.state.servicios.db
        legajo_id = subir_y_procesar(client, gt_limpio())
        detalle = _detalle(client, legajo_id)
        assert detalle["estado"] == "listo_para_aprobacion"
        assert detalle["snapshot"] is None
        assert _contar_snapshots(db, legajo_id) == 0
        assert all(
            evento.tipo_evento != "legajo_aprobado"
            for evento in app.state.servicios.auditoria.eventos(legajo_id)
        )
        assert client.get("/api/legajos", params={"estado": "aprobado"}).json() == []

        # Repetir procesamiento no aprueba; la única acción humana lo hace.
        assert client.post(f"/api/legajos/{legajo_id}/procesar").status_code == 409
        assert _detalle(client, legajo_id)["estado"] == "listo_para_aprobacion"
        assert _contar_snapshots(db, legajo_id) == 0

        aprobado = _aprobar(client, legajo_id)
        assert aprobado.status_code == 200, aprobado.text
        assert aprobado.json()["estado"] == "aprobado"
        assert obtener_snapshot_aprobado(db, legajo_id) is not None
        listado = client.get("/api/legajos", params={"estado": "aprobado"}).json()
        assert [item["id"] for item in listado] == [legajo_id]


def test_aprobacion_redacta_valores_personales_en_logs_y_auditoria(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    caso = preparar_legajo(tmp_path, gt_limpio())
    secretos = (
        "Zamora",
        "Esteban",
        "34508525",
        "20345085255",
        "Constructora Horizonte Andino S.A.",
        "2476800.00",
        "640000.00",
        "Benítez Nicolás",
        "Av. Libertador",
        "Calle 50 725",
    )
    with TestClient(caso.app) as client:
        capsys.readouterr()
        respuesta = _aprobar(client, caso.legajo_id)
        assert respuesta.status_code == 200, respuesta.text
        salida = capsys.readouterr()
        logs = salida.out + salida.err
        assert "legajo_aprobado" in logs
        assert "docagent.revision" in logs
        for secreto in secretos:
            assert secreto not in logs
        eventos = caso.servicios.auditoria.eventos(caso.legajo_id)
        auditoria_json = json.dumps(
            [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
        )
        for secreto in secretos:
            assert secreto not in auditoria_json
        aprobaciones = [e for e in eventos if e.tipo_evento == "legajo_aprobado"]
        assert len(aprobaciones) == 1
        assert set(aprobaciones[0].payload) == {
            "version",
            "hash_contenido",
            "estado",
            "trace_id",
        }
        assert caso.servicios.auditoria.verificar_integridad(caso.legajo_id).valido is True


def test_snapshot_excluye_documentos_otro_y_usa_el_operador_configurado(
    tmp_path: Path,
) -> None:
    from ayudas_verificacion import agregar_otro

    gt = gt_limpio()
    archivos_extra: dict[str, bytes] = {}
    agregar_otro(gt, archivos_extra)
    operador = "operador-nocturno"
    caso = preparar_legajo(
        tmp_path,
        gt,
        archivos_extra=archivos_extra,
        operador=operador,
    )
    with TestClient(caso.app) as client:
        inicial = _detalle(client, caso.legajo_id)
        assert inicial["estado"] == "requiere_revision"
        excepcion = excepcion_de(inicial, "C03_documento_fuera_de_paquete")
        resolucion = client.post(
            f"/api/legajos/{caso.legajo_id}/excepciones/{excepcion['id']}/resolver",
            json={"accion": "aceptar_justificada", "motivo": "Anexo informativo"},
        )
        assert resolucion.status_code == 200, resolucion.text
        listo = resolucion.json()
        assert listo["estado"] == "listo_para_aprobacion"
        assert len(listo["documentos"]) == 5

        aprobacion = _aprobar(client, caso.legajo_id)
        assert aprobacion.status_code == 200, aprobacion.text
        cuerpo = aprobacion.json()
        snapshot = cuerpo["snapshot"]
        assert snapshot["aprobado_por"] == operador
        assert snapshot["contenido"]["campos_corregidos"] == []
        documentos_snapshot = snapshot["contenido"]["documentos"]
        assert len(documentos_snapshot) == 4
        assert all(d["tipo"] != "otro" for d in documentos_snapshot)
        assert [d["documento_id"] for d in documentos_snapshot] == sorted(
            d["documento_id"] for d in documentos_snapshot
        )
        eventos = [
            e
            for e in caso.servicios.auditoria.eventos(caso.legajo_id)
            if e.tipo_evento == "legajo_aprobado"
        ]
        assert len(eventos) == 1
        assert eventos[0].actor == operador


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
