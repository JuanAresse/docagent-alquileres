"""Costura HTTP del pipeline: procesar, idempotencia, reanudación y detalle."""

from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_recepcion import (
    JPG_1X1,
    MOMENTO_FIJO,
    PNG_1X1,
    pdf_sintetico,
    reloj_fijo,
    settings_de,
)
from docagent.api import create_app
from docagent.db import crear_base_datos
from docagent.dominio import NombrePaso
from docagent.ocr import OcrFalso, TesseractOcr
from docagent.pipeline import Procesador, obtener_uso
from docagent.proveedores import ProveedorFalso

OPERADOR = "operador-demo"


def _sha256(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _documentos_sinteticos() -> list[tuple[str, bytes, str]]:
    """Cuatro Documentos distintos: cubren los 4 tipos, 4 calidades y 3 confianzas."""
    return [
        ("dni.pdf", pdf_sintetico(paginas=1), "application/pdf"),
        ("recibo.png", PNG_1X1, "image/png"),
        ("contrato.jpg", JPG_1X1, "image/jpeg"),
        ("anexo.pdf", pdf_sintetico(paginas=2), "application/pdf"),
    ]


def _fixtures(documentos: list[tuple[str, bytes, str]]) -> dict[str, dict[str, Any]]:
    propuestas = [
        {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
        {"tipo": "recibo_sueldo", "calidad": "rotado", "confianza": "media"},
        {"tipo": "contrato_alquiler", "calidad": "borroso", "confianza": "baja"},
        {"tipo": "otro", "calidad": "ilegible", "confianza": "alta"},
    ]
    return {
        _sha256(contenido): {
            "clasificacion": propuesta,
            **(
                {}
                if propuesta["tipo"] == "otro"
                else {"extraccion": {"campos": {}}}
            ),
        }
        for (_nombre, contenido, _tipo), propuesta in zip(documentos, propuestas, strict=True)
    }


def _subir(client: TestClient, documentos: list[tuple[str, bytes, str]]) -> dict[str, Any]:
    respuesta = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, contenido, tipo)) for nombre, contenido, tipo in documentos],
    )
    assert respuesta.status_code == 201, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _app(
    tmp_path: Path,
    *,
    proveedor: ProveedorFalso | Any | None = None,
    momento: datetime = MOMENTO_FIJO,
    ocr: OcrFalso | None = None,
) -> Any:
    return create_app(
        settings_de(tmp_path),
        reloj=reloj_fijo(momento),
        proveedor=proveedor,
        ocr=ocr if ocr is not None else OcrFalso(fixtures={}),
    )


def test_detalle_de_legajo_ingresado_muestra_documentos_sin_clasificar_y_sin_pasos(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    app = _app(tmp_path)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        respuesta = client.get(f"/api/legajos/{creado['id']}")
        inexistente = client.get("/api/legajos/no-existe")

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["id"] == creado["id"]
    assert cuerpo["estado"] == "ingresado"
    assert cuerpo["operador"] == OPERADOR
    assert datetime.fromisoformat(cuerpo["fecha_recepcion"]) == MOMENTO_FIJO
    assert cuerpo["fecha_referencia"] == "2026-03-10"
    assert [d["nombre_original"] for d in cuerpo["documentos"]] == [
        "dni.pdf",
        "recibo.png",
        "contrato.jpg",
        "anexo.pdf",
    ]
    assert [d["sha256"] for d in cuerpo["documentos"]] == [
        _sha256(contenido) for _nombre, contenido, _tipo in documentos
    ]
    assert [d["tipo_archivo"] for d in cuerpo["documentos"]] == ["pdf", "png", "jpg", "pdf"]
    assert all(d["clasificacion"] is None for d in cuerpo["documentos"])
    assert [d["operador"] for d in cuerpo["documentos"]] == [OPERADOR] * 4
    assert cuerpo["pasos"] == []
    assert cuerpo["uso_proveedor"] == {
        "llamadas": 0,
        "tokens_entrada": 0,
        "tokens_salida": 0,
        "costo_estimado_usd": "0",
        "latencia_ms": 0,
        "por_paso": [],
    }

    assert inexistente.status_code == 404
    assert inexistente.json()["codigo"] == "legajo_no_encontrado"
    assert Decimal("0") == Decimal(str(cuerpo["uso_proveedor"]["costo_estimado_usd"]))


def test_procesar_clasifica_extrae_y_verifica_dejando_el_legajo_para_revision(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    fixtures = _fixtures(documentos)
    proveedor = ProveedorFalso(fixtures=fixtures)
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle = client.get(f"/api/legajos/{legajo_id}")

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert detalle.status_code == 200
    assert detalle.json() == cuerpo
    assert cuerpo["id"] == legajo_id
    assert cuerpo["estado"] == "requiere_revision"
    assert cuerpo["operador"] == OPERADOR

    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert list(pasos) == ["recepcion", "clasificacion", "extraccion", "verificacion"]
    assert pasos["recepcion"]["estado"] == "completado"
    assert pasos["recepcion"]["intento"] == 1
    assert pasos["recepcion"]["iniciado_en"] is not None
    assert pasos["recepcion"]["terminado_en"] is not None
    assert pasos["recepcion"]["error"] is None
    assert pasos["recepcion"]["resultado"]["cantidad_documentos"] == 4

    assert pasos["clasificacion"]["estado"] == "completado"
    assert pasos["clasificacion"]["intento"] == 1
    assert pasos["clasificacion"]["version_paso"] == "clasificacion@1"
    assert len(pasos["clasificacion"]["hash_entradas"]) == 64
    assert pasos["clasificacion"]["iniciado_en"] is not None
    assert pasos["clasificacion"]["terminado_en"] is not None
    assert pasos["clasificacion"]["error"] is None
    assert pasos["clasificacion"]["resultado"]["cantidad_documentos"] == 4
    assert pasos["clasificacion"]["resultado"]["cantidad_llamadas"] == 4
    assert pasos["clasificacion"]["resultado"]["llamadas_proveedor"] == 4
    assert pasos["clasificacion"]["resultado"]["cache_hits_clasificacion"] == 0
    assert all(
        clasificacion["llamada_proveedor"] is True
        and clasificacion["cache_clasificacion"] is False
        for clasificacion in pasos["clasificacion"]["resultado"]["clasificaciones"]
    )

    assert pasos["extraccion"]["estado"] == "completado"
    assert pasos["extraccion"]["intento"] == 1
    assert pasos["extraccion"]["version_paso"] == "extraccion@1"
    assert len(pasos["extraccion"]["hash_entradas"]) == 64
    assert pasos["extraccion"]["iniciado_en"] is not None
    assert pasos["extraccion"]["terminado_en"] is not None
    assert pasos["extraccion"]["error"] is None
    resultado_extraccion = pasos["extraccion"]["resultado"]
    assert resultado_extraccion["cantidad_documentos"] == 4
    assert resultado_extraccion["cantidad_documentos_extraidos"] == 3
    assert resultado_extraccion["cantidad_campos"] == 21  # 6 DNI + 6 recibo + 9 contrato
    assert resultado_extraccion["por_confianza"] == {"alta": 0, "media": 0, "baja": 0}
    assert resultado_extraccion["por_causa_baja"] == {
        "discrepancia_fuentes": 0,
        "evidencia_no_verificable": 0,
        "campo_ausente": 21,
    }
    assert resultado_extraccion["llamadas_proveedor"] == 3
    assert resultado_extraccion["llamadas_ocr"] == 3
    assert resultado_extraccion["cache_hits_extraccion"] == 0
    assert resultado_extraccion["cache_hits_ocr"] == 0
    assert resultado_extraccion["documentos"][3]["extraido"] is False
    assert [d["tipo"] for d in resultado_extraccion["documentos"]] == [
        "dni",
        "recibo_sueldo",
        "contrato_alquiler",
        "otro",
    ]

    assert pasos["verificacion"]["estado"] == "completado"
    assert pasos["verificacion"]["intento"] == 1
    assert pasos["verificacion"]["version_paso"] == "verificacion@1"
    assert len(pasos["verificacion"]["hash_entradas"]) == 64
    assert pasos["verificacion"]["iniciado_en"] is not None
    assert pasos["verificacion"]["terminado_en"] is not None
    assert pasos["verificacion"]["error"] is None
    resultado_verificacion = pasos["verificacion"]["resultado"]
    assert resultado_verificacion["version_reglas"] == "reglas@1"
    assert resultado_verificacion["parametros_reglas"] == {
        "factor_ingreso_minimo": "3",
        "max_antiguedad_recibo_dias": 60,
        "tolerancia_ingreso_declarado": "0.05",
    }
    assert resultado_verificacion["cantidad_hallazgos"] == 14
    assert set(resultado_verificacion["por_regla"]) == {
        "R01_paquete_completo",
        "R02_cuil_valido",
        "R03_cuil_dni_coherente",
        "R04_nombre_coherente",
        "R05_ingreso_declarado_vs_recibo",
        "R06_ingreso_minimo",
        "R07_fechas_contrato",
        "R08_dni_vigente",
        "R09_recibo_vigente",
        "R10_confianza_minima",
        "R11_campo_requerido_faltante",
        "C01_clasificacion_dudosa",
        "C02_calidad_no_legible",
        "C03_documento_fuera_de_paquete",
    }
    assert sum(resultado_verificacion["por_resultado"].values()) == 14
    assert resultado_verificacion["excepciones_abiertas"] >= 1
    assert len(cuerpo["hallazgos"]) == 14
    assert len(cuerpo["excepciones"]) == resultado_verificacion["excepciones_abiertas"]

    assert all(
        hallazgo["version_reglas"] == "reglas@1" for hallazgo in cuerpo["hallazgos"]
    )
    assert all(
        excepcion["version_reglas"] == "reglas@1" for excepcion in cuerpo["excepciones"]
    )
    esperado = [
        ("dni", "legible", "alta"),
        ("recibo_sueldo", "rotado", "media"),
        ("contrato_alquiler", "borroso", "baja"),
        ("otro", "ilegible", "alta"),
    ]
    clasificaciones = [documento["clasificacion"] for documento in cuerpo["documentos"]]
    assert [
        (c["tipo"], c["calidad"], c["confianza"]) for c in clasificaciones
    ] == esperado
    assert all(c["proveedor"] == "falso" for c in clasificaciones)
    assert all(c["modelo"] == "falso" for c in clasificaciones)
    assert all(c["version_prompt"] == "clasificacion@1" for c in clasificaciones)

    hashes = [_sha256(contenido) for _nombre, contenido, _tipo in documentos]
    assert proveedor.llamadas == {
        hashes[0]: 2,  # clasificar + extraer
        hashes[1]: 2,
        hashes[2]: 2,
        hashes[3]: 1,  # documento `otro`: no se extrae
    }
    assert proveedor.total_llamadas == 7

    uso = cuerpo["uso_proveedor"]
    assert uso["llamadas"] == 7
    assert uso["tokens_entrada"] == 0
    assert uso["tokens_salida"] == 0
    assert Decimal(str(uso["costo_estimado_usd"])) == Decimal("0")
    assert uso["latencia_ms"] == 0
    assert [(item["paso"], item["llamadas"]) for item in uso["por_paso"]] == [
        ("clasificacion", 4),
        ("extraccion", 3),
    ]

    servicios = app.state.servicios
    registros_uso = obtener_uso(servicios.db, legajo_id)
    assert len(registros_uso) == 7
    assert {registro.documento_id for registro in registros_uso} == {
        documento["id"] for documento in cuerpo["documentos"]
    }
    assert {registro.paso for registro in registros_uso} == {
        NombrePaso.CLASIFICACION,
        NombrePaso.EXTRACCION,
    }
    assert all(registro.trace_id is None for registro in registros_uso)
    assert all(registro.costo_estimado_usd == Decimal("0") for registro in registros_uso)
    assert len(cuerpo["campos"]) == 21
    assert all(campo["confianza"] is None for campo in cuerpo["campos"])
    assert all(campo["valor"] is None for campo in cuerpo["campos"])
    assert all(campo["causa_baja"] == "campo_ausente" for campo in cuerpo["campos"])
    assert all(campo["origen"] is None for campo in cuerpo["campos"])

    eventos = servicios.auditoria.eventos(legajo_id)
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True
    tipos = [evento.tipo_evento for evento in eventos]
    assert tipos[:5] == [
        "legajo_recibido",
        "documento_registrado",
        "documento_registrado",
        "documento_registrado",
        "documento_registrado",
    ]
    assert "procesamiento_iniciado" in tipos
    assert "paso_iniciado" in tipos
    assert tipos.count("documento_clasificado") == 4
    assert tipos.count("documento_extraido") == 3
    assert tipos.count("paso_completado") == 4
    assert tipos.count("excepcion_abierta") == resultado_verificacion["excepciones_abiertas"]

    eventos_doc = [e for e in eventos if e.tipo_evento == "documento_clasificado"]
    assert [e.actor for e in eventos_doc] == ["sistema"] * 4
    for evento, (tipo, calidad, confianza) in zip(eventos_doc, esperado, strict=True):
        payload = evento.payload
        assert payload["paso"] == "clasificacion"
        assert payload["proveedor"] == "falso"
        assert payload["modelo"] == "falso"
        assert payload["version_prompt"] == "clasificacion@1"
        assert (payload["tipo"], payload["calidad"], payload["confianza"]) == (
            tipo,
            calidad,
            confianza,
        )
        assert payload["documento_id"] in {d["id"] for d in cuerpo["documentos"]}
        assert len(payload["sha256"]) == 64
        assert payload["llamada_proveedor"] is True
        assert payload["cache_clasificacion"] is False
        assert payload["trace_id"] is None

    eventos_paso = [e for e in eventos if e.tipo_evento == "paso_completado"]
    assert {e.payload["paso"] for e in eventos_paso} == {
        "recepcion",
        "clasificacion",
        "extraccion",
        "verificacion",
    }
    for evento in eventos_paso:
        assert evento.payload["estado"] == "completado"
        assert evento.payload["trace_id"] is None
        assert len(evento.payload["hash_entradas"]) == 64
    eventos_extraidos = [e for e in eventos if e.tipo_evento == "documento_extraido"]
    assert len(eventos_extraidos) == 3
    assert all(evento.payload["paso"] == "extraccion" for evento in eventos_extraidos)
    assert all(evento.payload["trace_id"] is None for evento in eventos_extraidos)
    assert all(len(evento.payload["sha256"]) == 64 for evento in eventos_extraidos)


def test_segundo_procesar_no_repite_clasificacion_ni_llama_al_proveedor(tmp_path: Path) -> None:
    documentos = _documentos_sinteticos()
    proveedor = ProveedorFalso(fixtures=_fixtures(documentos))
    ocr = OcrFalso(fixtures={})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        primero = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        eventos_antes = len(servicios.auditoria.eventos(legajo_id))
        segundo = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle_segundo = client.get(f"/api/legajos/{legajo_id}")
        procesador = Procesador(
            db=servicios.db,
            auditoria=servicios.auditoria,
            proveedor=proveedor,
            reloj=reloj_fijo(MOMENTO_FIJO),
            data_dir=servicios.settings.data_dir,
            operador=OPERADOR,
            ocr=ocr,
        )
        estado_reverificado = procesador.reverificar(legajo_id)
        detalle_reverificado = client.get(f"/api/legajos/{legajo_id}")

    assert primero.status_code == 200
    assert primero.json()["estado"] == "requiere_revision"
    assert segundo.status_code == 409
    assert segundo.json()["codigo"] == "transicion_invalida"
    assert detalle_segundo.json() == primero.json()
    assert estado_reverificado.value == "requiere_revision"
    assert detalle_reverificado.json() == primero.json()
    assert proveedor.total_llamadas == 7
    assert sorted(proveedor.llamadas.values()) == [1, 2, 2, 2]
    assert ocr.total_llamadas == 3
    assert len(servicios.auditoria.eventos(legajo_id)) == eventos_antes
    assert len(obtener_uso(servicios.db, legajo_id)) == 7
    pasos = {paso["paso"]: paso for paso in detalle_reverificado.json()["pasos"]}
    assert pasos["clasificacion"]["intento"] == 1
    assert pasos["extraccion"]["intento"] == 1
    assert pasos["verificacion"]["intento"] == 1
    assert pasos["recepcion"]["intento"] == 1
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True


@pytest.mark.parametrize(
    "estado",
    [
        "requiere_revision",
        "listo_para_aprobacion",
        "aprobado",
        "contrato_generado",
        "rechazado",
    ],
)
def test_procesar_en_estado_no_permitido_responde_409_sin_modificar_nada(
    tmp_path: Path, estado: str
) -> None:
    documentos = _documentos_sinteticos()
    proveedor = ProveedorFalso(fixtures=_fixtures(documentos))
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        servicios = app.state.servicios
        with servicios.db.transaccion() as con:
            con.execute(
                "UPDATE legajos SET estado = ? WHERE id = ?", (estado, legajo_id)
            )
        eventos_antes = len(servicios.auditoria.eventos(legajo_id))

        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle = client.get(f"/api/legajos/{legajo_id}")

    assert respuesta.status_code == 409, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "transicion_invalida"
    assert estado in cuerpo["mensaje"]
    assert proveedor.total_llamadas == 0
    assert detalle.json()["estado"] == estado
    assert detalle.json()["pasos"] == []
    assert detalle.json()["uso_proveedor"]["llamadas"] == 0
    assert len(servicios.auditoria.eventos(legajo_id)) == eventos_antes


def test_procesar_legajo_inexistente_responde_404(tmp_path: Path) -> None:
    proveedor = ProveedorFalso(fixtures={})
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        respuesta = client.post("/api/legajos/no-existe/procesar")

    assert respuesta.status_code == 404
    assert respuesta.json()["codigo"] == "legajo_no_encontrado"
    assert proveedor.total_llamadas == 0


def test_paso_en_curso_huerfano_se_reintenta_desde_su_inicio_e_incrementa_intento(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    proveedor = ProveedorFalso(fixtures=_fixtures(documentos))
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        assert client.post(f"/api/legajos/{legajo_id}/procesar").status_code == 200
        servicios = app.state.servicios
        # Simula un proceso interrumpido a mitad de Clasificación.
        with servicios.db.transaccion() as con:
            con.execute(
                "UPDATE pasos SET estado = 'en_curso', terminado_en = NULL "
                "WHERE legajo_id = ? AND paso = 'clasificacion'",
                (legajo_id,),
            )
            con.execute(
                "UPDATE legajos SET estado = 'en_procesamiento' WHERE id = ?",
                (legajo_id,),
            )

        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
        tercero = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle_tercero = client.get(f"/api/legajos/{legajo_id}")

    assert reintento.status_code == 200, reintento.text
    cuerpo = reintento.json()
    assert cuerpo["estado"] == "requiere_revision"
    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert pasos["recepcion"]["estado"] == "completado"
    assert pasos["recepcion"]["intento"] == 1
    assert pasos["clasificacion"]["estado"] == "completado"
    assert pasos["clasificacion"]["intento"] == 2
    hashes = [_sha256(contenido) for _nombre, contenido, _tipo in documentos]
    assert pasos["extraccion"]["estado"] == "completado"
    assert pasos["extraccion"]["intento"] == 1
    assert pasos["verificacion"]["estado"] == "completado"
    assert pasos["verificacion"]["intento"] == 1
    assert pasos["clasificacion"]["resultado"]["llamadas_proveedor"] == 0
    assert pasos["clasificacion"]["resultado"]["cache_hits_clasificacion"] == 4
    assert pasos["clasificacion"]["resultado"]["cantidad_llamadas"] == 0
    assert proveedor.total_llamadas == 7
    assert [proveedor.llamadas[sha] for sha in hashes] == [2, 2, 2, 1]
    assert len(cuerpo["documentos"]) == 4
    assert all(d["clasificacion"] is not None for d in cuerpo["documentos"])
    assert cuerpo["uso_proveedor"]["llamadas"] == 7

    assert tercero.status_code == 409
    assert tercero.json()["codigo"] == "transicion_invalida"
    assert detalle_tercero.json() == cuerpo
    assert proveedor.total_llamadas == 7
    pasos_tercero = {p["paso"]: p for p in detalle_tercero.json()["pasos"]}
    assert pasos_tercero["clasificacion"]["intento"] == 2
    assert pasos_tercero["extraccion"]["intento"] == 1
    assert pasos_tercero["verificacion"]["intento"] == 1
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True


def test_fallo_del_proveedor_deja_paso_fallido_y_el_reintento_retoma_sin_repetir_recepcion(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    fixtures = _fixtures(documentos)
    sha_falla = _sha256(documentos[2][1])
    proveedor = ProveedorFalso(fixtures=fixtures, fallar_en={sha_falla})
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        fallo = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        detalle_fallo = client.get(f"/api/legajos/{legajo_id}")
        eventos_fallo = servicios.auditoria.eventos(legajo_id)
        assert len(obtener_uso(servicios.db, legajo_id)) == 2
        llamadas_tras_fallo = dict(proveedor.llamadas)

        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
        eventos_reintento = servicios.auditoria.eventos(legajo_id)
        tercero = client.post(f"/api/legajos/{legajo_id}/procesar")

    assert fallo.status_code == 200, fallo.text
    cuerpo_fallo = fallo.json()
    assert detalle_fallo.json() == cuerpo_fallo
    assert cuerpo_fallo["estado"] == "error_procesamiento"
    pasos = {paso["paso"]: paso for paso in cuerpo_fallo["pasos"]}
    assert pasos["recepcion"]["estado"] == "completado"
    assert pasos["recepcion"]["intento"] == 1
    assert pasos["clasificacion"]["estado"] == "fallido"
    assert pasos["clasificacion"]["intento"] == 1
    assert pasos["clasificacion"]["iniciado_en"] is not None
    assert pasos["clasificacion"]["terminado_en"] is not None
    assert pasos["clasificacion"]["resultado"] is None
    assert pasos["clasificacion"]["error"] == {
        "codigo": "fallo_simulado",
        "mensaje": "Fallo simulado del Proveedor para pruebas.",
        "transitorio": True,
        "cobro_confirmado": False,
    }
    assert pasos["extraccion"]["estado"] == "pendiente"
    assert pasos["verificacion"]["estado"] == "pendiente"
    assert all(documento["clasificacion"] is None for documento in cuerpo_fallo["documentos"])
    assert cuerpo_fallo["uso_proveedor"]["llamadas"] == 2
    assert llamadas_tras_fallo == {
        _sha256(documentos[0][1]): 1,
        _sha256(documentos[1][1]): 1,
        sha_falla: 1,
    }

    tipos_fallo = [evento.tipo_evento for evento in eventos_fallo]
    assert tipos_fallo.count("paso_iniciado") == 1
    assert tipos_fallo.count("paso_fallido") == 1
    assert "documento_clasificado" not in tipos_fallo
    assert [e.payload["paso"] for e in eventos_fallo if e.tipo_evento == "paso_completado"] == [
        "recepcion"
    ]
    evento_fallido = next(e for e in eventos_fallo if e.tipo_evento == "paso_fallido")
    assert evento_fallido.payload["paso"] == "clasificacion"
    assert evento_fallido.payload["intento"] == 1
    assert evento_fallido.payload["error"]["codigo"] == "fallo_simulado"
    assert evento_fallido.payload["trace_id"] is None

    assert reintento.status_code == 200, reintento.text
    cuerpo_ok = reintento.json()
    assert cuerpo_ok["estado"] == "requiere_revision"
    pasos_ok = {paso["paso"]: paso for paso in cuerpo_ok["pasos"]}
    assert pasos_ok["recepcion"]["estado"] == "completado"
    assert pasos_ok["recepcion"]["intento"] == 1
    assert pasos_ok["recepcion"]["terminado_en"] == pasos["recepcion"]["terminado_en"]
    assert pasos_ok["clasificacion"]["estado"] == "completado"
    assert pasos_ok["clasificacion"]["intento"] == 2
    assert pasos_ok["clasificacion"]["error"] is None
    assert pasos_ok["clasificacion"]["resultado"]["llamadas_proveedor"] == 2
    assert pasos_ok["clasificacion"]["resultado"]["cache_hits_clasificacion"] == 2
    assert pasos_ok["extraccion"]["estado"] == "completado"
    assert pasos_ok["extraccion"]["intento"] == 1
    assert pasos_ok["verificacion"]["estado"] == "completado"
    assert pasos_ok["verificacion"]["intento"] == 1
    assert all(documento["clasificacion"] is not None for documento in cuerpo_ok["documentos"])
    assert proveedor.llamadas == {
        _sha256(documentos[0][1]): 2,  # clasificar (intento 1, cacheada) + extraer
        _sha256(documentos[1][1]): 2,
        sha_falla: 3,  # clasificar falla + clasificar éxito + extraer
        _sha256(documentos[3][1]): 1,  # otro: clasificar (intento 2) y nada más
    }
    assert proveedor.total_llamadas == 8
    assert cuerpo_ok["uso_proveedor"]["llamadas"] == 7
    assert len(obtener_uso(servicios.db, legajo_id)) == 7

    tipos_reintento = [evento.tipo_evento for evento in eventos_reintento]
    assert tipos_reintento.count("paso_completado") == 4
    assert [e.payload["paso"] for e in eventos_reintento if e.tipo_evento == "paso_completado"] == [
        "recepcion",
        "clasificacion",
        "extraccion",
        "verificacion",
    ]
    assert tipos_reintento.count("paso_iniciado") == 4
    assert tipos_reintento.count("documento_clasificado") == 4
    assert tipos_reintento.count("documento_extraido") == 3
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True

    assert tercero.status_code == 409
    assert tercero.json()["codigo"] == "transicion_invalida"
    assert proveedor.total_llamadas == 8
    pasos_tercero = {p["paso"]: p for p in reintento.json()["pasos"]}
    assert pasos_tercero["clasificacion"]["intento"] == 2
    assert len(servicios.auditoria.eventos(legajo_id)) == len(eventos_reintento)


def test_fixture_ausente_deja_error_legible_en_el_paso_y_el_legajo(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    fixtures = _fixtures(documentos)
    sha_sin_fixture = _sha256(documentos[1][1])
    del fixtures[sha_sin_fixture]
    proveedor = ProveedorFalso(fixtures=fixtures)
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "error_procesamiento"
    paso = {p["paso"]: p for p in cuerpo["pasos"]}["clasificacion"]
    assert paso["estado"] == "fallido"
    assert paso["intento"] == 1
    assert paso["error"]["codigo"] == "fixture_ausente"
    assert paso["error"]["mensaje"] == "El Proveedor no tiene fixture para el documento."
    assert paso["error"]["transitorio"] is False
    assert paso["error"]["cobro_confirmado"] is False
    assert all(documento["clasificacion"] is None for documento in cuerpo["documentos"])
    # El documento anterior al fixture ausente ya pagó su llamada y quedó cacheado.
    assert cuerpo["uso_proveedor"]["llamadas"] == 1
    assert proveedor.total_llamadas == 2
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True


def test_procesar_no_filtra_nombres_ni_contenido_a_logs_auditoria_ni_uso(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from pypdf import PdfWriter

    marcador = "MARCADORSINTETICOSECRETO123"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Title": marcador})
    buffer = io.BytesIO()
    writer.write(buffer)
    pdf_marcado = buffer.getvalue()
    assert marcador.encode("utf-8") in pdf_marcado

    documentos = [
        ("dni-sintetico-secreto.pdf", pdf_marcado, "application/pdf"),
        ("recibo-sintetico-secreto.png", PNG_1X1, "image/png"),
    ]
    fixtures = {
        _sha256(pdf_marcado): {
            "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
            "extraccion": {"campos": {}},
        },
        _sha256(PNG_1X1): {
            "clasificacion": {
                "tipo": "recibo_sueldo",
                "calidad": "borroso",
                "confianza": "media",
            },
            "extraccion": {"campos": {}},
        },
    }
    proveedor = ProveedorFalso(fixtures=fixtures)
    app = _app(tmp_path, proveedor=proveedor)

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        eventos = servicios.auditoria.eventos(legajo_id)
        uso = obtener_uso(servicios.db, legajo_id)

    assert respuesta.status_code == 200
    assert respuesta.json()["estado"] == "requiere_revision"
    salida = capsys.readouterr()
    logs = salida.out + salida.err
    assert "paso_completado" in logs
    assert "dni-sintetico-secreto.pdf" not in logs
    assert "recibo-sintetico-secreto.png" not in logs
    assert marcador not in logs

    auditoria_json = json.dumps(
        [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
    )
    assert "dni-sintetico-secreto.pdf" not in auditoria_json
    assert "recibo-sintetico-secreto.png" not in auditoria_json
    assert marcador not in auditoria_json
    assert "contenido" not in auditoria_json
    assert len(uso) == 4  # 2 Clasificación + 2 Extracción
    uso_json = json.dumps([registro.model_dump(mode="json") for registro in uso])
    assert marcador not in uso_json
    assert "dni-sintetico-secreto.pdf" not in uso_json


def test_error_inesperado_del_proveedor_se_sanea_sin_filtrar_su_mensaje(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    marcador = "MARCADOR-PII-SINTETICO-ERROR"

    class _ProveedorRoto:
        nombre = "roto"
        modelo_clasificacion = "roto"
        modelo_extraccion = "roto"
        version_prompt_clasificacion = "clasificacion@1"
        version_prompt_extraccion = "extraccion@1"

        def clasificar(self, documento: Any) -> Any:
            raise RuntimeError(f"falla con {marcador}")

        def extraer(self, documento: Any, tipo: Any) -> Any:
            raise RuntimeError(f"falla con {marcador}")

    app = _app(tmp_path, proveedor=_ProveedorRoto())  # type: ignore[arg-type]
    with TestClient(app) as client:
        creado = _subir(client, _documentos_sinteticos()[:1])
        respuesta = client.post(f"/api/legajos/{creado['id']}/procesar")
        eventos = app.state.servicios.auditoria.eventos(creado["id"])

    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "error_procesamiento"
    paso = {p["paso"]: p for p in cuerpo["pasos"]}["clasificacion"]
    assert paso["estado"] == "fallido"
    assert paso["error"] == {
        "codigo": "error_interno_paso",
        "mensaje": "El Paso falló por un error interno.",
        "transitorio": False,
        "cobro_confirmado": False,
    }
    salida = capsys.readouterr()
    assert marcador not in salida.out
    assert marcador not in salida.err
    auditoria_json = json.dumps(
        [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
    )
    assert marcador not in auditoria_json
    assert marcador not in respuesta.text


def test_uso_acumulado_suma_tokens_costo_decimal_y_latencia_de_cada_llamada(
    tmp_path: Path,
) -> None:
    class _ProveedorConUso:
        nombre = "simulado"
        modelo_clasificacion = "modelo-simulado"
        modelo_extraccion = "modelo-simulado"
        version_prompt_clasificacion = "clasificacion@1"
        version_prompt_extraccion = "extraccion@1"

        def clasificar(self, documento: Any) -> Any:
            from docagent.proveedores import (
                PropuestaClasificacion,
                Resultado,
                UsoProveedor,
            )

            return Resultado[PropuestaClasificacion](
                propuesta=PropuestaClasificacion(
                    tipo="dni", calidad="legible", confianza="alta"
                ),
                uso=UsoProveedor(
                    proveedor="simulado",
                    modelo="modelo-simulado",
                    version_prompt="clasificacion@1",
                    tokens_entrada=10,
                    tokens_salida=5,
                    costo_estimado_usd=Decimal("0.0015"),
                    latencia_ms=120,
                ),
            )

        def extraer(self, documento: Any, tipo: Any) -> Any:
            raise NotImplementedError

    app = _app(tmp_path, proveedor=_ProveedorConUso())  # type: ignore[arg-type]
    with TestClient(app) as client:
        creado = _subir(client, _documentos_sinteticos()[:2])
        respuesta = client.post(f"/api/legajos/{creado['id']}/procesar")
        eventos = app.state.servicios.auditoria.eventos(creado["id"])

    assert respuesta.status_code == 200, respuesta.text
    uso = respuesta.json()["uso_proveedor"]
    assert uso["llamadas"] == 2
    assert uso["tokens_entrada"] == 20
    assert uso["tokens_salida"] == 10
    assert Decimal(str(uso["costo_estimado_usd"])) == Decimal("0.0030")
    assert uso["latencia_ms"] == 240
    assert uso["por_paso"] == [
        {
            "paso": "clasificacion",
            "llamadas": 2,
            "tokens_entrada": 20,
            "tokens_salida": 10,
            "costo_estimado_usd": "0.0030",
            "latencia_ms": 240,
        }
    ]
    eventos_doc = [e for e in eventos if e.tipo_evento == "documento_clasificado"]
    assert [e.payload["proveedor"] for e in eventos_doc] == ["simulado", "simulado"]
    assert [e.payload["modelo"] for e in eventos_doc] == [
        "modelo-simulado",
        "modelo-simulado",
    ]


def test_cambiar_modelo_del_proveedor_cambia_la_clave_y_reclasifica(
    tmp_path: Path,
) -> None:
    documentos = _documentos_sinteticos()
    fixtures = _fixtures(documentos)
    primero = ProveedorFalso(fixtures=fixtures, modelo_clasificacion="modelo-a")
    segundo = ProveedorFalso(fixtures=fixtures, modelo_clasificacion="modelo-b")
    settings = settings_de(tmp_path)
    db = crear_base_datos(settings.db_url)

    with TestClient(
        create_app(
            settings,
            reloj=reloj_fijo(MOMENTO_FIJO),
            proveedor=primero,
            ocr=OcrFalso(fixtures={}),
        )
    ) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        inicial = client.post(f"/api/legajos/{legajo_id}/procesar")
        hashes_iniciales = {p["paso"]: p["hash_entradas"] for p in inicial.json()["pasos"]}
        hash_inicial = hashes_iniciales["clasificacion"]

    app_segunda = create_app(
        settings,
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=segundo,
        ocr=OcrFalso(fixtures={}),
    )
    with TestClient(app_segunda) as client:
        servicios = app_segunda.state.servicios
        procesador = Procesador(
            db=servicios.db,
            auditoria=servicios.auditoria,
            proveedor=segundo,
            reloj=reloj_fijo(MOMENTO_FIJO),
            data_dir=settings.data_dir,
            operador=OPERADOR,
            ocr=servicios.ocr,
        )
        estado_actualizado = procesador.reverificar(legajo_id)
        actualizado = client.get(f"/api/legajos/{legajo_id}")
        estado_cuarto = procesador.reverificar(legajo_id)
        cuarto = client.get(f"/api/legajos/{legajo_id}")

    assert inicial.status_code == 200
    assert inicial.json()["estado"] == "requiere_revision"
    assert estado_actualizado.value == "requiere_revision"
    assert actualizado.status_code == 200, actualizado.text
    cuerpo = actualizado.json()
    assert cuerpo["estado"] == "requiere_revision"
    pasos = {p["paso"]: p for p in cuerpo["pasos"]}
    assert pasos["recepcion"]["intento"] == 1
    assert pasos["clasificacion"]["intento"] == 2
    assert pasos["clasificacion"]["hash_entradas"] != hash_inicial
    assert pasos["extraccion"]["intento"] == 1
    assert pasos["extraccion"]["hash_entradas"] == hashes_iniciales["extraccion"]
    assert pasos["verificacion"]["intento"] == 1
    assert pasos["verificacion"]["hash_entradas"] == hashes_iniciales["verificacion"]
    assert primero.total_llamadas == 7  # 4 Clasificación + 3 Extracción
    assert segundo.total_llamadas == 4  # solo reclasifica
    assert all(d["clasificacion"]["modelo"] == "modelo-b" for d in cuerpo["documentos"])
    assert cuerpo["uso_proveedor"]["llamadas"] == 11
    assert estado_cuarto.value == "requiere_revision"
    assert cuarto.json() == cuerpo
    assert segundo.total_llamadas == 4
    assert len(obtener_uso(db, legajo_id)) == 11


def test_por_defecto_la_app_usa_proveedor_falso_segun_configuracion(tmp_path: Path) -> None:
    app = create_app(settings_de(tmp_path), reloj=reloj_fijo(MOMENTO_FIJO))

    with TestClient(app) as client:
        creado = _subir(client, _documentos_sinteticos()[:1])
        respuesta = client.post(f"/api/legajos/{creado['id']}/procesar")

    assert app.state.servicios.proveedor.nombre == "falso"
    assert app.state.servicios.proveedor.modelo_clasificacion == "deepseek-v4.1-flash"
    assert isinstance(app.state.servicios.ocr, TesseractOcr)
    assert app.state.servicios.ocr.nombre == "tesseract"
    assert app.state.servicios.ocr.version == "tesseract-spa@1"
    assert respuesta.status_code == 200
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "error_procesamiento"
    paso = {p["paso"]: p for p in cuerpo["pasos"]}["clasificacion"]
    assert paso["estado"] == "fallido"
    assert paso["error"]["codigo"] == "fixture_ausente"


def test_ocr_se_configura_con_docagent_ocr_falso(tmp_path: Path) -> None:
    app = create_app(
        settings_de(tmp_path, ocr="falso"), reloj=reloj_fijo(MOMENTO_FIJO)
    )
    assert isinstance(app.state.servicios.ocr, OcrFalso)


def test_proveedor_opencode_go_sin_clave_falla_con_codigo_estable(tmp_path: Path) -> None:
    from docagent.dominio import ErrorNoDisponible

    with pytest.raises(ErrorNoDisponible) as exc_info:
        create_app(settings_de(tmp_path, proveedor="opencode-go"))
    assert exc_info.value.codigo == "proveedor_sin_clave"
    assert exc_info.value.estado_http == 503
    assert "OPENCODE_API_KEY" in exc_info.value.mensaje


def test_clasificacion_cachea_y_persiste_uso_por_documento_ante_fallo_y_corta_por_presupuesto(
    tmp_path: Path,
) -> None:
    """Un fallo en el documento N conserva N-1 usos; el reintento no repite y el tope los cuenta."""
    from docagent.proveedores import (
        PropuestaClasificacion,
        Resultado,
        UsoProveedor,
    )

    documentos = _documentos_sinteticos()[:3]
    hashes = [_sha256(contenido) for _nombre, contenido, _tipo in documentos]
    sha_falla = hashes[2]

    class _ProveedorConCosto:
        nombre = "simulado"
        modelo_clasificacion = "modelo-simulado"
        modelo_extraccion = "modelo-simulado"
        version_prompt_clasificacion = "clasificacion@1"
        version_prompt_extraccion = "extraccion@1"

        def __init__(self) -> None:
            self.llamadas: dict[str, int] = {}
            self.ya_fallo = False

        def clasificar(self, documento: Any) -> Any:
            self.llamadas[documento.sha256] = self.llamadas.get(documento.sha256, 0) + 1
            if documento.sha256 == sha_falla and not self.ya_fallo:
                self.ya_fallo = True
                raise RuntimeError("falla simulada a mitad de Clasificación")
            return Resultado[PropuestaClasificacion](
                propuesta=PropuestaClasificacion(
                    tipo="otro", calidad="legible", confianza="alta"
                ),
                uso=UsoProveedor(
                    proveedor="simulado",
                    modelo="modelo-simulado",
                    version_prompt="clasificacion@1",
                    tokens_entrada=10,
                    tokens_salida=5,
                    costo_estimado_usd=Decimal("0.01"),
                    latencia_ms=100,
                ),
            )

        def extraer(self, documento: Any, tipo: Any) -> Any:
            raise AssertionError("los documentos 'otro' no se extraen")

    proveedor = _ProveedorConCosto()
    app = _app(tmp_path, proveedor=proveedor)  # type: ignore[arg-type]

    with TestClient(app) as client:
        creado = _subir(client, documentos)
        legajo_id = creado["id"]
        fallo = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        uso_tras_fallo = obtener_uso(servicios.db, legajo_id)
        eventos_tras_fallo = servicios.auditoria.eventos(legajo_id)
        detalle_fallo = client.get(f"/api/legajos/{legajo_id}").json()
        llamadas_tras_fallo = dict(proveedor.llamadas)

        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
        cuerpo_ok = reintento.json()
        eventos_ok = servicios.auditoria.eventos(legajo_id)
        uso_final = obtener_uso(servicios.db, legajo_id)
        detalle_final = client.get(f"/api/legajos/{legajo_id}").json()

    assert fallo.status_code == 200, fallo.text
    assert detalle_fallo["estado"] == "error_procesamiento"
    paso_clasif = {p["paso"]: p for p in detalle_fallo["pasos"]}["clasificacion"]
    assert paso_clasif["estado"] == "fallido"
    assert paso_clasif["intento"] == 1
    assert paso_clasif["error"]["codigo"] == "error_interno_paso"
    assert detalle_fallo["uso_proveedor"]["llamadas"] == 2
    assert Decimal(str(detalle_fallo["uso_proveedor"]["costo_estimado_usd"])) == Decimal("0.02")
    assert detalle_fallo["uso_proveedor"]["tokens_entrada"] == 20
    assert detalle_fallo["uso_proveedor"]["tokens_salida"] == 10
    assert [(r.documento_id, r.paso.value) for r in uso_tras_fallo] == [
        (creado["documentos"][0]["id"], "clasificacion"),
        (creado["documentos"][1]["id"], "clasificacion"),
    ]
    # El fallo no persiste Clasificaciones ni eventos documento_clasificado del intento.
    assert all(d["clasificacion"] is None for d in detalle_fallo["documentos"])
    assert "documento_clasificado" not in [e.tipo_evento for e in eventos_tras_fallo]
    assert llamadas_tras_fallo == {hashes[0]: 1, hashes[1]: 1, sha_falla: 1}
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True

    assert reintento.status_code == 200, reintento.text
    assert cuerpo_ok["estado"] == "requiere_revision"
    assert detalle_final == cuerpo_ok
    pasos_ok = {p["paso"]: p for p in cuerpo_ok["pasos"]}
    assert pasos_ok["clasificacion"]["estado"] == "completado"
    assert pasos_ok["clasificacion"]["intento"] == 2
    assert pasos_ok["clasificacion"]["resultado"]["llamadas_proveedor"] == 1
    assert pasos_ok["clasificacion"]["resultado"]["cache_hits_clasificacion"] == 2
    assert pasos_ok["clasificacion"]["resultado"]["cantidad_llamadas"] == 1
    # El reintento solo llamó al documento que falló; los dos anteriores salieron de caché.
    assert proveedor.llamadas == {hashes[0]: 1, hashes[1]: 1, sha_falla: 2}
    assert [(r.documento_id, r.paso.value) for r in uso_final] == [
        (creado["documentos"][0]["id"], "clasificacion"),
        (creado["documentos"][1]["id"], "clasificacion"),
        (creado["documentos"][2]["id"], "clasificacion"),
    ]
    assert cuerpo_ok["uso_proveedor"]["llamadas"] == 3
    assert Decimal(str(cuerpo_ok["uso_proveedor"]["costo_estimado_usd"])) == Decimal("0.03")
    assert all(d["clasificacion"] is not None for d in cuerpo_ok["documentos"])
    clasificados_ok = [e for e in eventos_ok if e.tipo_evento == "documento_clasificado"]
    assert len(clasificados_ok) == 3
    assert [e.payload["cache_clasificacion"] for e in clasificados_ok] == [
        True,
        True,
        False,
    ]
    assert [e.payload["llamada_proveedor"] for e in clasificados_ok] == [
        False,
        False,
        True,
    ]
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True

    # Presupuesto por legajo: el uso persistido de los N-1 documentos cuenta en el tope.
    tmp_budget = tmp_path / "presupuesto"
    proveedor_budget = _ProveedorConCosto()
    settings_budget = settings_de(tmp_budget, presupuesto_usd_legajo=Decimal("0.025"))
    app_budget = create_app(
        settings_budget,
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=proveedor_budget,  # type: ignore[arg-type]
        ocr=OcrFalso(fixtures={}),
    )
    with TestClient(app_budget) as client:
        creado_b = _subir(client, documentos)
        legajo_b = creado_b["id"]
        fallo_b = client.post(f"/api/legajos/{legajo_b}/procesar")
        assert fallo_b.status_code == 200
        assert fallo_b.json()["estado"] == "error_procesamiento"
        assert fallo_b.json()["uso_proveedor"]["llamadas"] == 2
    proveedor_budget.ya_fallo = False  # el reintento debe cortar por presupuesto, no por el fallo
    app_budget_bajo = create_app(
        settings_de(tmp_budget, presupuesto_usd_legajo=Decimal("0.02")),
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=proveedor_budget,  # type: ignore[arg-type]
        ocr=OcrFalso(fixtures={}),
    )
    with TestClient(app_budget_bajo) as client:
        reintento_b = client.post(f"/api/legajos/{legajo_b}/procesar")
        uso_b = obtener_uso(app_budget_bajo.state.servicios.db, legajo_b)
    assert reintento_b.status_code == 200
    assert reintento_b.json()["estado"] == "error_procesamiento"
    paso_b = {p["paso"]: p for p in reintento_b.json()["pasos"]}["clasificacion"]
    assert paso_b["intento"] == 2
    assert paso_b["error"]["codigo"] == "presupuesto_excedido"
    assert proveedor_budget.llamadas == {hashes[0]: 1, hashes[1]: 1, sha_falla: 1}
    assert len(uso_b) == 2
    assert Decimal(str(reintento_b.json()["uso_proveedor"]["costo_estimado_usd"])) == Decimal(
        "0.02"
    )


def test_mismo_documento_en_otro_legajo_reutiliza_cache_de_clasificacion_sin_costo(
    tmp_path: Path,
) -> None:
    class _ProveedorClasificador:
        nombre = "simulado"
        modelo_clasificacion = "modelo-simulado"
        modelo_extraccion = "modelo-simulado"
        version_prompt_clasificacion = "clasificacion@1"
        version_prompt_extraccion = "extraccion@1"

        def __init__(self) -> None:
            self.llamadas = 0

        def clasificar(self, documento: Any) -> Any:
            from docagent.proveedores import (
                PropuestaClasificacion,
                Resultado,
                UsoProveedor,
            )

            self.llamadas += 1
            return Resultado[PropuestaClasificacion](
                propuesta=PropuestaClasificacion(
                    tipo="otro", calidad="legible", confianza="alta"
                ),
                uso=UsoProveedor(
                    proveedor="simulado",
                    modelo="modelo-simulado",
                    version_prompt="clasificacion@1",
                    tokens_entrada=10,
                    tokens_salida=5,
                    costo_estimado_usd=Decimal("0.01"),
                    latencia_ms=100,
                ),
            )

        def extraer(self, documento: Any, tipo: Any) -> Any:
            raise AssertionError("los documentos 'otro' no se extraen")

    proveedor = _ProveedorClasificador()
    app = _app(tmp_path, proveedor=proveedor)  # type: ignore[arg-type]
    with TestClient(app) as client:
        primero = _subir(client, [("unico.png", PNG_1X1, "image/png")])
        segundo = _subir(client, [("otro-nombre.png", PNG_1X1, "image/png")])
        assert primero["id"] != segundo["id"]
        r1 = client.post(f"/api/legajos/{primero['id']}/procesar")
        r2 = client.post(f"/api/legajos/{segundo['id']}/procesar")
        uso1 = r1.json()["uso_proveedor"]
        uso2 = r2.json()["uso_proveedor"]
        pasos2 = {p["paso"]: p for p in r2.json()["pasos"]}
    assert r1.status_code == 200 and r2.status_code == 200
    assert proveedor.llamadas == 1
    assert uso1["llamadas"] == 1
    assert Decimal(str(uso1["costo_estimado_usd"])) == Decimal("0.01")
    assert uso2["llamadas"] == 0
    assert Decimal(str(uso2["costo_estimado_usd"])) == Decimal("0")
    assert pasos2["clasificacion"]["resultado"]["llamadas_proveedor"] == 0
    assert pasos2["clasificacion"]["resultado"]["cache_hits_clasificacion"] == 1
    assert r2.json()["documentos"][0]["clasificacion"]["tipo"] == "otro"
