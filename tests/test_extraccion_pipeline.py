"""Costura API del Paso Extracción: cruce OCR, Confianza, Evidencia, caché y uso."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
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
from docagent.dominio import NombrePaso
from docagent.extraccion.repositorio import obtener_campos_extraidos
from docagent.ocr import OcrFalso
from docagent.pipeline import obtener_uso
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorFalloSimulado,
    PropuestaClasificacion,
    Proveedor,
    ProveedorFalso,
    Resultado,
)


def _sha(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _campo(
    valor: str,
    fragmento: str,
    *,
    pagina: int = 1,
    bbox: list[float] | None = None,
) -> dict[str, Any]:
    evidencia: dict[str, Any] = {"pagina": pagina, "fragmento": fragmento}
    if bbox is not None:
        evidencia["bbox"] = bbox
    return {"valor": valor, "evidencia": evidencia}


def _fixture(
    tipo: str,
    campos: dict[str, dict[str, Any]] | None = None,
    *,
    calidad: str = "legible",
    confianza: str = "alta",
) -> dict[str, Any]:
    fixture: dict[str, Any] = {
        "clasificacion": {"tipo": tipo, "calidad": calidad, "confianza": confianza}
    }
    if campos is not None:
        fixture["extraccion"] = {"campos": campos}
    return fixture


def _ocr_texto(
    texto: str, *, ancho: float | None = 800, alto: float | None = 1130
) -> dict[str, Any]:
    pagina: dict[str, Any] = {"numero": 1, "texto": texto}
    if ancho is not None:
        pagina["ancho"] = ancho
    if alto is not None:
        pagina["alto"] = alto
    return {"paginas": [pagina]}


def _app(
    tmp_path: Path,
    *,
    proveedor: Proveedor,
    ocr: OcrFalso,
    momento: datetime = MOMENTO_FIJO,
) -> Any:
    return create_app(
        settings_de(tmp_path),
        reloj=reloj_fijo(momento),
        proveedor=proveedor,
        ocr=ocr,
    )


def _subir(client: TestClient, archivos: list[tuple[str, bytes, str]]) -> dict[str, Any]:
    respuesta = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in archivos],
    )
    assert respuesta.status_code == 201, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _recibo_completo() -> tuple[bytes, str, dict[str, Any], dict[str, Any]]:
    contenido = PNG_1X1
    sha = _sha(contenido)
    campos = {
        "empleador": _campo(
            "Constructora Horizonte Andino S.A.",
            "Constructora Horizonte Andino S.A.",
            bbox=[10.0, 20.0, 400.0, 45.0],
        ),
        "trabajador_nombre": _campo("Zamora Esteban", "Zamora Esteban"),
        "trabajador_cuil": _campo("20-34508525-5", "20-34508525-5"),
        "fecha_ingreso": _campo("16 de agosto de 2024", "16 de agosto de 2024"),
        "fecha_emision": _campo("10/07/2026", "10/07/2026"),
        # ingreso_neto se omite en el Proveedor: solo lo aporta el OCR.
    }
    texto_ocr = (
        "RECIBO DE SUELDO\n"
        "EMPLEADOR\n"
        "Constructora Horizonte Andino S.A.\n"
        "TRABAJADOR\n"
        "ZAMORA ESTEBAN\n"
        "CUIL\n"
        "20-34508525-5\n"
        "FECHA DE INGRESO\n"
        "16 de agosto de 2024\n"
        "FECHA DE EMISIÓN\n"
        "11/07/2026\n"
        "INGRESO NETO\n"
        "$ 2.476.800,00\n"
        "MUESTRA SINTÉTICA - SIN VALIDEZ\n"
    )
    return contenido, sha, _fixture("recibo_sueldo", campos), _ocr_texto(texto_ocr)


def test_extraccion_deriva_alta_media_y_discrepancia_y_expone_detalle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    contenido, sha, fixture, ocr_fixture = _recibo_completo()
    proveedor = ProveedorFalso(fixtures={sha: fixture})
    ocr = OcrFalso(fixtures={sha: ocr_fixture})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, [("recibo.png", contenido, "image/png")])
        legajo_id = creado["id"]
        primera = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle = client.get(f"/api/legajos/{legajo_id}")
        eventos_antes = len(app.state.servicios.auditoria.eventos(legajo_id))
        uso_antes = len(obtener_uso(app.state.servicios.db, legajo_id))
        segunda = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle_segunda = client.get(f"/api/legajos/{legajo_id}")
        salida = capsys.readouterr()

    assert primera.status_code == 200, primera.text
    assert detalle.status_code == 200
    cuerpo = primera.json()
    assert detalle.json() == cuerpo
    assert cuerpo["estado"] == "requiere_revision"
    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert list(pasos) == ["recepcion", "clasificacion", "extraccion", "verificacion"]
    assert pasos["extraccion"]["estado"] == "completado"
    assert pasos["extraccion"]["intento"] == 1
    assert pasos["extraccion"]["version_paso"] == "extraccion@1"
    assert pasos["extraccion"]["error"] is None
    assert pasos["verificacion"]["estado"] == "completado"
    assert pasos["verificacion"]["intento"] == 1
    assert pasos["verificacion"]["error"] is None
    assert pasos["verificacion"]["resultado"]["version_reglas"] == "reglas@1"
    resultado = pasos["extraccion"]["resultado"]
    assert resultado["cantidad_documentos"] == 1
    assert resultado["cantidad_documentos_extraidos"] == 1
    assert resultado["cantidad_campos"] == 6
    assert resultado["por_confianza"] == {"alta": 4, "media": 1, "baja": 1}
    assert resultado["por_causa_baja"] == {
        "discrepancia_fuentes": 1,
        "evidencia_no_verificable": 0,
        "campo_ausente": 0,
    }
    assert resultado["llamadas_proveedor"] == 1
    assert resultado["llamadas_ocr"] == 1
    assert resultado["cache_hits_extraccion"] == 0
    assert resultado["cache_hits_ocr"] == 0
    assert resultado["documentos"] == [
        {
            "documento_id": cuerpo["documentos"][0]["id"],
            "tipo": "recibo_sueldo",
            "extraido": True,
            "cantidad_campos": 6,
            "llamada_proveedor": True,
            "cache_extraccion": False,
            "llamada_ocr": True,
            "cache_ocr": False,
            "campos_ignorados": 0,
        }
    ]

    campos = cuerpo["campos"]
    assert [campo["campo"] for campo in campos] == [
        "empleador",
        "fecha_emision",
        "fecha_ingreso",
        "ingreso_neto",
        "trabajador_cuil",
        "trabajador_nombre",
    ]
    assert all(campo["documento_id"] == cuerpo["documentos"][0]["id"] for campo in campos)
    por_campo = {campo["campo"]: campo for campo in campos}
    assert por_campo["empleador"] == {
        "documento_id": cuerpo["documentos"][0]["id"],
        "campo": "empleador",
        "valor": "Constructora Horizonte Andino S.A.",
        "confianza": "alta",
        "origen": "proveedor",
        "causa_baja": None,
        "candidatos": None,
        "evidencia": {
            "pagina": 1,
            "fragmento": "Constructora Horizonte Andino S.A.",
            "bbox": [10.0, 20.0, 400.0, 45.0],
        },
    }
    assert por_campo["trabajador_nombre"]["valor"] == "Zamora Esteban"
    assert por_campo["trabajador_nombre"]["confianza"] == "alta"
    assert por_campo["trabajador_cuil"]["valor"] == "20345085255"
    assert por_campo["trabajador_cuil"]["confianza"] == "alta"
    assert por_campo["fecha_ingreso"]["valor"] == "2024-08-16"
    assert por_campo["fecha_ingreso"]["confianza"] == "alta"
    assert por_campo["fecha_ingreso"]["evidencia"] == {
        "pagina": 1,
        "fragmento": "16 de agosto de 2024",
        "bbox": None,
    }
    assert por_campo["fecha_emision"] == {
        "documento_id": cuerpo["documentos"][0]["id"],
        "campo": "fecha_emision",
        "valor": "2026-07-10",
        "confianza": "baja",
        "origen": "proveedor",
        "causa_baja": "discrepancia_fuentes",
        "candidatos": {"proveedor": "2026-07-10", "ocr": "2026-07-11"},
        "evidencia": {"pagina": 1, "fragmento": "10/07/2026", "bbox": None},
    }
    assert por_campo["ingreso_neto"] == {
        "documento_id": cuerpo["documentos"][0]["id"],
        "campo": "ingreso_neto",
        "valor": "2476800.00",
        "confianza": "media",
        "origen": "ocr",
        "causa_baja": None,
        "candidatos": None,
        "evidencia": {"pagina": 1, "fragmento": "$ 2.476.800,00", "bbox": None},
    }

    uso = cuerpo["uso_proveedor"]
    assert uso["llamadas"] == 2
    assert {
        (item["paso"], item["llamadas"]) for item in uso["por_paso"]
    } == {("clasificacion", 1), ("extraccion", 1)}

    eventos = app.state.servicios.auditoria.eventos(legajo_id)
    tipos = [evento.tipo_evento for evento in eventos]
    assert tipos.count("documento_extraido") == 1
    assert tipos.count("paso_completado") == 4
    assert tipos.count("excepcion_abierta") == pasos["verificacion"]["resultado"][
        "excepciones_abiertas"
    ]
    evento_completado = next(
        evento
        for evento in eventos
        if evento.tipo_evento == "paso_completado"
        and evento.payload["paso"] == "extraccion"
    )
    assert evento_completado.payload["por_confianza"] == {"alta": 4, "media": 1, "baja": 1}
    assert evento_completado.payload["llamadas_proveedor"] == 1
    assert evento_completado.payload["llamadas_ocr"] == 1
    assert evento_completado.payload["intento"] == 1
    assert len(evento_completado.payload["hash_entradas"]) == 64
    assert evento_completado.payload["trace_id"] is None
    auditoria_json = json.dumps(
        [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
    )
    logs = salida.out + salida.err
    for valor_personal in (
        "Constructora Horizonte",
        "Zamora",
        "20345085255",
        "20-34508525-5",
        "2476800",
        "2.476.800",
        "2024-08-16",
        "16 de agosto",
        "2026-07-10",
        "10/07/2026",
        "11/07/2026",
        "MUESTRA SINTÉTICA",
    ):
        assert valor_personal not in auditoria_json
        assert valor_personal not in logs
    assert app.state.servicios.auditoria.verificar_integridad(legajo_id).valido is True

    assert segunda.status_code == 409
    assert segunda.json()["codigo"] == "transicion_invalida"
    assert detalle_segunda.json() == cuerpo
    assert proveedor.total_llamadas == 2
    assert proveedor.llamadas_por_documento(sha) == 2
    assert ocr.total_llamadas == 1
    assert app.state.servicios.auditoria.eventos(legajo_id)[-1].tipo_evento == tipos[-1]
    assert len(app.state.servicios.auditoria.eventos(legajo_id)) == eventos_antes
    assert len(obtener_uso(app.state.servicios.db, legajo_id)) == uso_antes == 2
    pasos_segunda = {
        paso["paso"]: paso for paso in detalle_segunda.json()["pasos"]
    }
    assert pasos_segunda["extraccion"]["intento"] == 1
    assert pasos_segunda["clasificacion"]["intento"] == 1
    assert pasos_segunda["verificacion"]["intento"] == 1


def test_solo_proveedor_es_confianza_media_si_su_evidencia_verifica(
    tmp_path: Path,
) -> None:
    contenido = JPG_1X1
    sha = _sha(contenido)
    campos = {
        "numero_dni": _campo("34.508.525", "34.508.525"),
        "apellidos": _campo("Zamora", "Zamora"),
        "nombres": _campo("Esteban", "Esteban"),
        "fecha_vencimiento": _campo("25/10/2030", "25/10/2030"),
        "fecha_nacimiento": _campo("fecha-imposible", "fecha-imposible"),
    }
    texto_ocr = "Zamora Esteban 34.508.525 25/10/2030"  # sin etiquetas: el parser no extrae
    proveedor = ProveedorFalso(fixtures={sha: _fixture("dni", campos, calidad="rotado")})
    ocr = OcrFalso(fixtures={sha: _ocr_texto(texto_ocr, ancho=640, alto=400)})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, [("dni.jpg", contenido, "image/jpeg")])
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        eventos = servicios.auditoria.eventos(legajo_id)

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "requiere_revision"
    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    resultado = pasos["extraccion"]["resultado"]
    assert resultado["cantidad_campos"] == 6
    assert resultado["por_confianza"] == {"alta": 0, "media": 4, "baja": 0}
    assert resultado["por_causa_baja"] == {
        "discrepancia_fuentes": 0,
        "evidencia_no_verificable": 0,
        "campo_ausente": 2,
    }
    assert resultado["motivos"] == [
        {
            "documento_id": cuerpo["documentos"][0]["id"],
            "campo": "fecha_nacimiento",
            "fuente": "proveedor",
            "motivo": "valor_no_normalizable",
        }
    ]
    campos = {campo["campo"]: campo for campo in cuerpo["campos"]}
    assert set(campos) == {
        "numero_dni",
        "apellidos",
        "nombres",
        "fecha_nacimiento",
        "fecha_vencimiento",
        "domicilio",
    }
    for nombre, esperado in (
        ("numero_dni", "34508525"),
        ("apellidos", "Zamora"),
        ("nombres", "Esteban"),
        ("fecha_vencimiento", "2030-10-25"),
    ):
        assert campos[nombre]["valor"] == esperado
        assert campos[nombre]["confianza"] == "media"
        assert campos[nombre]["origen"] == "proveedor"
        assert campos[nombre]["causa_baja"] is None
        assert campos[nombre]["candidatos"] is None
        assert campos[nombre]["evidencia"]["pagina"] == 1
        assert campos[nombre]["evidencia"]["bbox"] is None
    for ausente in ("fecha_nacimiento", "domicilio"):
        assert campos[ausente] == {
            "documento_id": cuerpo["documentos"][0]["id"],
            "campo": ausente,
            "valor": None,
            "confianza": None,
            "origen": None,
            "causa_baja": "campo_ausente",
            "candidatos": None,
            "evidencia": None,
        }
    auditoria_json = json.dumps(
        [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
    )
    assert "fecha-imposible" not in auditoria_json
    assert "34.508.525" not in auditoria_json
    assert "Zamora" not in auditoria_json


def test_evidencia_no_verificable_por_fragmento_ausente_y_bbox_fuera_de_pagina(
    tmp_path: Path,
) -> None:
    contenido = PNG_1X1
    sha = _sha(contenido)
    campos = {
        "numero_dni": _campo("31.415.926", "31.415.926"),
        "apellidos": _campo("Pérez", "Pérez"),
        "nombres": _campo("Juan", "Juan"),
        "fecha_vencimiento": _campo(
            "25/10/2030", "25/10/2030", bbox=[0.0, 0.0, 900.0, 40.0]
        ),
    }
    # El texto OCR contiene el fragmento de apellidos/nombres/fecha_vencimiento
    # pero sin etiquetas; el bbox de vencimiento sale de la página (640x400) y el
    # fragmento del número de DNI no aparece.
    texto_ocr = "Pérez Juan 25/10/2030"
    proveedor = ProveedorFalso(fixtures={sha: _fixture("dni", campos)})
    ocr = OcrFalso(fixtures={sha: _ocr_texto(texto_ocr, ancho=640, alto=400)})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, [("dni.png", contenido, "image/png")])
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    campos = {campo["campo"]: campo for campo in cuerpo["campos"]}
    assert campos["numero_dni"]["confianza"] == "baja"
    assert campos["numero_dni"]["causa_baja"] == "evidencia_no_verificable"
    assert campos["numero_dni"]["origen"] == "proveedor"
    assert campos["numero_dni"]["valor"] == "31415926"
    assert campos["fecha_vencimiento"]["confianza"] == "baja"
    assert campos["fecha_vencimiento"]["causa_baja"] == "evidencia_no_verificable"
    assert campos["fecha_vencimiento"]["valor"] == "2030-10-25"
    assert campos["fecha_vencimiento"]["evidencia"]["bbox"] == [0.0, 0.0, 900.0, 40.0]
    assert campos["apellidos"]["confianza"] == "media"
    assert campos["nombres"]["confianza"] == "media"
    resultado = {paso["paso"]: paso for paso in cuerpo["pasos"]}["extraccion"]["resultado"]
    assert resultado["por_confianza"] == {"alta": 0, "media": 2, "baja": 2}
    assert resultado["por_causa_baja"] == {
        "discrepancia_fuentes": 0,
        "evidencia_no_verificable": 2,
        "campo_ausente": 2,
    }


def test_documento_otro_no_se_extrae_ni_genera_filas_ni_llamadas(tmp_path: Path) -> None:
    contenido = pdf_sintetico(1)
    sha = _sha(contenido)
    proveedor = ProveedorFalso(
        fixtures={sha: _fixture("otro", {"numero_dni": _campo("1", "1")}, calidad="ilegible")}
    )
    ocr = OcrFalso(fixtures={sha: _ocr_texto("N° DE DOCUMENTO\n31415926\n")})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, [("anexo.pdf", contenido, "application/pdf")])
        legajo_id = creado["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        campos_db = obtener_campos_extraidos(servicios.db, legajo_id)
        eventos = servicios.auditoria.eventos(legajo_id)

    assert respuesta.status_code == 200, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["estado"] == "requiere_revision"
    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert pasos["extraccion"]["estado"] == "completado"
    resultado = pasos["extraccion"]["resultado"]
    assert resultado["cantidad_documentos"] == 1
    assert resultado["cantidad_documentos_extraidos"] == 0
    assert resultado["cantidad_campos"] == 0
    assert resultado["llamadas_proveedor"] == 0
    assert resultado["llamadas_ocr"] == 0
    assert resultado["documentos"][0]["extraido"] is False
    assert cuerpo["campos"] == []
    assert campos_db == []
    assert proveedor.total_llamadas == 1  # solo Clasificación
    assert ocr.total_llamadas == 0
    assert len(obtener_uso(app.state.servicios.db, legajo_id)) == 1
    assert "documento_extraido" not in [evento.tipo_evento for evento in eventos]


class _ProveedorFallaExtraer:
    """Envuelve un ProveedorFalso y falla una vez al extraer el hash indicado."""

    def __init__(self, base: ProveedorFalso, sha_falla: str) -> None:
        self._base = base
        self._sha_falla = sha_falla
        self.intentos_extraer: list[str] = []

    @property
    def nombre(self) -> str:
        return self._base.nombre

    @property
    def modelo_clasificacion(self) -> str:
        return self._base.modelo_clasificacion

    @property
    def modelo_extraccion(self) -> str:
        return self._base.modelo_extraccion

    @property
    def version_prompt_clasificacion(self) -> str:
        return self._base.version_prompt_clasificacion

    @property
    def version_prompt_extraccion(self) -> str:
        return self._base.version_prompt_extraccion

    def clasificar(self, documento: DocumentoEntrada) -> Resultado[PropuestaClasificacion]:
        return self._base.clasificar(documento)

    def extraer(
        self, documento: DocumentoEntrada, tipo: Any
    ) -> Resultado[Any]:
        self.intentos_extraer.append(documento.sha256)
        if documento.sha256 == self._sha_falla:
            self._sha_falla = ""
            raise ErrorFalloSimulado()
        return self._base.extraer(documento, tipo)


def _dos_documentos() -> tuple[
    tuple[bytes, str, dict[str, Any], dict[str, Any]],
    tuple[bytes, str, dict[str, Any], dict[str, Any]],
]:
    recibo = _recibo_completo()
    contrato_bytes = pdf_sintetico(1)
    contrato_sha = _sha(contrato_bytes)
    contrato_campos = {
        "locador_nombre": _campo("Benítez Nicolás", "Benítez Nicolás"),
        "locatario_nombre": _campo("Zamora Esteban", "Zamora Esteban"),
        "inmueble_domicilio": _campo(
            "Av. Libertador Gral. San Martín 2450, Piso 4 B",
            "Av. Libertador Gral. San Martín 2450, Piso 4 B",
        ),
        "monto_alquiler": _campo("$ 640.000,00", "$ 640.000,00"),
        "moneda": _campo("ARS", "ARS"),
        "fecha_inicio": _campo("2026-07-22", "2026-07-22"),
        "fecha_fin": _campo("20 de agosto de 2028", "20 de agosto de 2028"),
        "fecha_firma": _campo("2026-07-04", "2026-07-04"),
        "ingreso_declarado": _campo("$ 2.476.800,00", "$ 2.476.800,00"),
    }
    contrato_texto = (
        "CONTRATO DE ALQUILER\n"
        "LOCADOR\n"
        "BENÍTEZ NICOLÁS\n"
        "LOCATARIO\n"
        "ZAMORA ESTEBAN\n"
        "DOMICILIO DEL INMUEBLE\n"
        "Av. Libertador Gral. San Martín 2450, Piso 4 B\n"
        "MONTO DEL ALQUILER\n"
        "$ 640.000,00\n"
        "MONEDA\n"
        "ARS\n"
        "FECHA DE INICIO\n"
        "2026-07-22\n"
        "FECHA DE FIN\n"
        "20 de agosto de 2028\n"
        "FECHA DE FIRMA\n"
        "2026-07-04\n"
        "INGRESO DECLARADO\n"
        "$ 2.476.800,00\n"
    )
    return recibo, (
        contrato_bytes,
        contrato_sha,
        _fixture("contrato_alquiler", contrato_campos),
        _ocr_texto(contrato_texto),
    )


def cualquier_extraccion(registros: list[Any]) -> bool:
    return any(registro.paso is NombrePaso.EXTRACCION for registro in registros)


def test_reintento_tras_fallo_del_proveedor_no_repite_llamadas_del_primer_documento(
    tmp_path: Path,
) -> None:
    (recibo_bytes, recibo_sha, recibo_fix, recibo_ocr), (
        contrato_bytes,
        contrato_sha,
        contrato_fix,
        contrato_ocr,
    ) = _dos_documentos()
    base = ProveedorFalso(
        fixtures={recibo_sha: recibo_fix, contrato_sha: contrato_fix}
    )
    proveedor = _ProveedorFallaExtraer(base, contrato_sha)
    assert isinstance(proveedor, Proveedor)
    ocr = OcrFalso(fixtures={recibo_sha: recibo_ocr, contrato_sha: contrato_ocr})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(
            client,
            [
                ("recibo.png", recibo_bytes, "image/png"),
                ("contrato.pdf", contrato_bytes, "application/pdf"),
            ],
        )
        legajo_id = creado["id"]
        fallo = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        assert obtener_campos_extraidos(servicios.db, legajo_id) == []
        uso_tras_fallo = obtener_uso(servicios.db, legajo_id)
        llamadas_tras_fallo = dict(base.llamadas)
        intentos_tras_fallo = list(proveedor.intentos_extraer)
        ocr_tras_fallo = dict(ocr.llamadas)
        assert cualquier_extraccion(uso_tras_fallo)
        assert len(uso_tras_fallo) == 3  # 2 Clasificación + 1 Extracción del primer doc

        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
        uso_tras_reintento = obtener_uso(servicios.db, legajo_id)
        eventos_tras_reintento = servicios.auditoria.eventos(legajo_id)
        tercero = client.post(f"/api/legajos/{legajo_id}/procesar")

    assert fallo.status_code == 200, fallo.text
    cuerpo_fallo = fallo.json()
    assert cuerpo_fallo["estado"] == "error_procesamiento"
    pasos_fallo = {paso["paso"]: paso for paso in cuerpo_fallo["pasos"]}
    assert pasos_fallo["clasificacion"]["estado"] == "completado"
    assert pasos_fallo["extraccion"]["estado"] == "fallido"
    assert pasos_fallo["extraccion"]["intento"] == 1
    assert pasos_fallo["extraccion"]["error"]["codigo"] == "fallo_simulado"
    assert pasos_fallo["verificacion"]["estado"] == "pendiente"
    assert cuerpo_fallo["campos"] == []
    assert llamadas_tras_fallo == {recibo_sha: 2, contrato_sha: 1}  # contrato: solo clasificar
    assert intentos_tras_fallo == [recibo_sha, contrato_sha]
    assert ocr_tras_fallo == {recibo_sha: 1}
    assert [r.paso for r in uso_tras_fallo] == [
        NombrePaso.CLASIFICACION,
        NombrePaso.CLASIFICACION,
        NombrePaso.EXTRACCION,
    ]

    assert reintento.status_code == 200, reintento.text
    cuerpo_ok = reintento.json()
    assert cuerpo_ok["estado"] == "requiere_revision"
    pasos_ok = {paso["paso"]: paso for paso in cuerpo_ok["pasos"]}
    assert pasos_ok["clasificacion"]["estado"] == "completado"
    assert pasos_ok["clasificacion"]["intento"] == 1
    assert pasos_ok["extraccion"]["estado"] == "completado"
    assert pasos_ok["extraccion"]["intento"] == 2
    assert pasos_ok["extraccion"]["error"] is None
    assert pasos_ok["verificacion"]["estado"] == "completado"
    assert pasos_ok["verificacion"]["intento"] == 1
    resultado = pasos_ok["extraccion"]["resultado"]
    assert resultado["cantidad_campos"] == 15  # 6 recibo + 9 contrato
    assert resultado["llamadas_proveedor"] == 1  # solo el segundo documento
    assert resultado["llamadas_ocr"] == 1
    assert resultado["cache_hits_extraccion"] == 1
    assert resultado["cache_hits_ocr"] == 1
    assert resultado["documentos"][0]["cache_extraccion"] is True
    assert resultado["documentos"][0]["cache_ocr"] is True
    assert resultado["documentos"][1]["llamada_proveedor"] is True
    assert base.llamadas_por_documento(recibo_sha) == 2  # no se repitió
    assert base.llamadas_por_documento(contrato_sha) == 2  # clasificar + extraer exitoso
    assert proveedor.intentos_extraer == [recibo_sha, contrato_sha, contrato_sha]
    assert ocr.llamadas == {recibo_sha: 1, contrato_sha: 1}
    assert len(uso_tras_fallo) == 3
    assert len(uso_tras_reintento) == 4  # + Extracción del segundo doc, sin duplicar el primero
    assert [r.paso for r in uso_tras_reintento].count(NombrePaso.EXTRACCION) == 2
    assert len(cuerpo_ok["campos"]) == 15
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True

    assert tercero.status_code == 409
    assert tercero.json()["codigo"] == "transicion_invalida"
    assert base.total_llamadas == 4
    assert ocr.total_llamadas == 2
    assert len(servicios.auditoria.eventos(legajo_id)) == len(eventos_tras_reintento)
    assert len(obtener_uso(servicios.db, legajo_id)) == 4


def test_fallo_de_ocr_conserva_la_extraccion_ya_pagada_y_reintenta_solo_ocr(
    tmp_path: Path,
) -> None:
    (recibo_bytes, recibo_sha, recibo_fix, recibo_ocr), (
        contrato_bytes,
        contrato_sha,
        contrato_fix,
        contrato_ocr,
    ) = _dos_documentos()
    base = ProveedorFalso(
        fixtures={recibo_sha: recibo_fix, contrato_sha: contrato_fix}
    )
    ocr = OcrFalso(
        fixtures={recibo_sha: recibo_ocr, contrato_sha: contrato_ocr},
        fallar_en={contrato_sha},
    )
    app = _app(tmp_path, proveedor=base, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(
            client,
            [
                ("recibo.png", recibo_bytes, "image/png"),
                ("contrato.pdf", contrato_bytes, "application/pdf"),
            ],
        )
        legajo_id = creado["id"]
        fallo = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        assert obtener_campos_extraidos(servicios.db, legajo_id) == []
        assert len(obtener_uso(servicios.db, legajo_id)) == 4  # 2 clasif + 2 extracción
        assert base.llamadas_por_documento(recibo_sha) == 2
        assert base.llamadas_por_documento(contrato_sha) == 2  # clasif + extraer (quedó cacheado)
        assert ocr.llamadas == {recibo_sha: 1, contrato_sha: 1}

        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")

    assert fallo.status_code == 200
    cuerpo_fallo = fallo.json()
    assert cuerpo_fallo["estado"] == "error_procesamiento"
    pasos_fallo = {paso["paso"]: paso for paso in cuerpo_fallo["pasos"]}
    assert pasos_fallo["extraccion"]["estado"] == "fallido"
    assert pasos_fallo["extraccion"]["error"]["codigo"] == "fallo_simulado_ocr"
    assert pasos_fallo["extraccion"]["error"]["transitorio"] is True
    assert pasos_fallo["extraccion"]["error"]["cobro_confirmado"] is False
    assert cuerpo_fallo["campos"] == []

    assert reintento.status_code == 200, reintento.text
    cuerpo_ok = reintento.json()
    assert cuerpo_ok["estado"] == "requiere_revision"
    pasos_ok = {paso["paso"]: paso for paso in cuerpo_ok["pasos"]}
    assert pasos_ok["extraccion"]["estado"] == "completado"
    assert pasos_ok["extraccion"]["intento"] == 2
    assert pasos_ok["verificacion"]["estado"] == "completado"
    resultado = pasos_ok["extraccion"]["resultado"]
    assert resultado["llamadas_proveedor"] == 0
    assert resultado["llamadas_ocr"] == 1
    assert resultado["cache_hits_extraccion"] == 2
    assert resultado["cache_hits_ocr"] == 1
    assert base.llamadas_por_documento(recibo_sha) == 2
    assert base.llamadas_por_documento(contrato_sha) == 2
    assert ocr.llamadas == {recibo_sha: 1, contrato_sha: 2}
    assert len(obtener_uso(servicios.db, legajo_id)) == 4
    assert len(cuerpo_ok["campos"]) == 15


def test_mismo_documento_en_otro_legajo_reutiliza_cache_de_extraccion_y_ocr(
    tmp_path: Path,
) -> None:
    contenido, sha, fixture, ocr_fixture = _recibo_completo()
    proveedor = ProveedorFalso(fixtures={sha: fixture})
    ocr = OcrFalso(fixtures={sha: ocr_fixture})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        primero = _subir(client, [("recibo.png", contenido, "image/png")])
        legajo_uno = primero["id"]
        resp_uno = client.post(f"/api/legajos/{legajo_uno}/procesar")

        segundo = _subir(client, [("recibo.png", contenido, "image/png")])
        legajo_dos = segundo["id"]
        resp_dos = client.post(f"/api/legajos/{legajo_dos}/procesar")
        servicios = app.state.servicios
        uso_dos = obtener_uso(servicios.db, legajo_dos)
        campos_uno = obtener_campos_extraidos(servicios.db, legajo_uno)
        campos_dos = obtener_campos_extraidos(servicios.db, legajo_dos)

    assert resp_uno.status_code == 200
    assert resp_dos.status_code == 200, resp_dos.text
    cuerpo_dos = resp_dos.json()
    assert cuerpo_dos["estado"] == "requiere_revision"
    pasos_dos = {paso["paso"]: paso for paso in cuerpo_dos["pasos"]}
    resultado_dos = pasos_dos["extraccion"]["resultado"]
    assert resultado_dos["llamadas_proveedor"] == 0
    assert resultado_dos["llamadas_ocr"] == 0
    assert resultado_dos["cache_hits_extraccion"] == 1
    assert resultado_dos["cache_hits_ocr"] == 1
    assert resultado_dos["por_confianza"] == {"alta": 4, "media": 1, "baja": 1}
    assert resultado_dos["documentos"][0]["tipo"] == "recibo_sueldo"

    # El mismo Documento en otro Legajo reutiliza la caché de Clasificación y de
    # Extracción: el Proveedor solo se llamó para el legajo 1 (1 Clasificación + 1 Extracción).
    assert proveedor.llamadas == {sha: 2}  # legajo1: clasificar+extraer; legajo2: todo caché
    assert proveedor.total_llamadas == 2
    assert ocr.llamadas == {sha: 1}
    assert ocr.total_llamadas == 1
    assert uso_dos == []
    assert cuerpo_dos["uso_proveedor"]["llamadas"] == 0
    assert cuerpo_dos["uso_proveedor"]["por_paso"] == []
    pasos_dos_clasif = pasos_dos["clasificacion"]["resultado"]
    assert pasos_dos_clasif["llamadas_proveedor"] == 0
    assert pasos_dos_clasif["cache_hits_clasificacion"] == 1
    assert [(c.campo, c.valor, c.confianza) for c in campos_uno] == [
        (c.campo, c.valor, c.confianza) for c in campos_dos
    ]
    assert [c.campo for c in campos_dos] == [
        "empleador",
        "fecha_emision",
        "fecha_ingreso",
        "ingreso_neto",
        "trabajador_cuil",
        "trabajador_nombre",
    ]
    assert "fecha_emision" in {c.campo for c in campos_dos}
    assert next(c for c in campos_dos if c.campo == "fecha_emision").confianza is not None
    assert "documento_extraido" in [
        evento.tipo_evento
        for evento in servicios.auditoria.eventos(legajo_dos)
    ]
    assert servicios.auditoria.verificar_integridad(legajo_uno).valido is True
    assert servicios.auditoria.verificar_integridad(legajo_dos).valido is True


def test_ocr_fallido_siempre_queda_tipado_y_no_repite_llamada_al_proveedor(
    tmp_path: Path,
) -> None:
    contenido, sha, fixture, ocr_fixture = _recibo_completo()
    proveedor = ProveedorFalso(fixtures={sha: fixture})
    ocr = OcrFalso(fixtures={sha: ocr_fixture}, fallar_siempre={sha})
    app = _app(tmp_path, proveedor=proveedor, ocr=ocr)

    with TestClient(app) as client:
        creado = _subir(client, [("recibo.png", contenido, "image/png")])
        legajo_id = creado["id"]
        primero = client.post(f"/api/legajos/{legajo_id}/procesar")
        segundo = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        eventos = servicios.auditoria.eventos(legajo_id)

    for respuesta in (primero, segundo):
        assert respuesta.status_code == 200
        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "error_procesamiento"
        pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
        assert pasos["extraccion"]["estado"] == "fallido"
        assert pasos["extraccion"]["error"]["codigo"] == "fallo_simulado_ocr"
        assert cuerpo["campos"] == []
    assert proveedor.llamadas == {sha: 2}  # clasificar + extraer una sola vez
    assert ocr.llamadas == {sha: 2}  # el OCR se reintenta
    assert len(obtener_uso(servicios.db, legajo_id)) == 2
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True
    assert len(eventos) > 0


def test_hash_de_entradas_de_extraccion_incluye_motor_ocr_y_catalogo(tmp_path: Path) -> None:
    from docagent.ingreso.modelos import Documento
    from docagent.pipeline.entradas import hash_entradas_extraccion
    from docagent.pipeline.modelos import ClasificacionDocumento

    momento = MOMENTO_FIJO
    documento = Documento(
        id=1,
        legajo_id="legajo-x",
        nombre_original="recibo.png",
        tamano=10,
        sha256="a" * 64,
        tipo_archivo="png",
        paginas=1,
        operador="operador-demo",
        creado_en=momento,
    )
    clasificacion = ClasificacionDocumento(
        documento_id=1,
        legajo_id="legajo-x",
        tipo="recibo_sueldo",
        calidad="legible",
        confianza="alta",
        proveedor="falso",
        modelo="falso",
        version_prompt="clasificacion@1",
        creado_en=momento,
        actualizado_en=momento,
    )
    proveedor = ProveedorFalso()
    hash_ocr_a = hash_entradas_extraccion(
        [documento], {1: clasificacion}, proveedor, OcrFalso(version="a@1")
    )
    hash_ocr_b = hash_entradas_extraccion(
        [documento], {1: clasificacion}, proveedor, OcrFalso(version="b@1")
    )
    hash_sin_ocr = hash_entradas_extraccion([documento], {1: clasificacion}, proveedor, None)
    assert len(hash_ocr_a) == 64
    assert len({hash_ocr_a, hash_ocr_b, hash_sin_ocr}) == 3
