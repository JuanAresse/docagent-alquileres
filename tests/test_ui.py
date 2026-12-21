"""Costura UI (Jinja2): página de carga, aviso de datos sintéticos, resultado y errores."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ayudas_recepcion import (
    JPG_1X1,
    MOMENTO_FIJO,
    PNG_1X1,
    crear_app_de_prueba,
    objetos_guardados,
    pdf_sintetico,
    zip_sintetico,
)
from docagent.ingreso import obtener_legajo


def _sha256(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _legajos_en_base(app: FastAPI) -> list[str]:
    with app.state.servicios.db.lectura() as con:
        return [str(fila["id"]) for fila in con.execute("SELECT id FROM legajos")]


def test_pagina_inicial_muestra_formulario_y_aviso_de_datos_sinteticos(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.get("/")

    assert respuesta.status_code == 200
    assert "text/html" in respuesta.headers["content-type"]
    html = respuesta.text
    assert "text/html" in respuesta.headers["content-type"]
    assert "solo datos sintéticos" in html.lower()
    assert "no cargar documentos reales" in html.lower()
    assert 'action="/ui/legajos"' in html
    assert 'method="post"' in html.lower()
    assert 'enctype="multipart/form-data"' in html.lower()
    assert 'name="archivos"' in html
    assert "multiple" in html
    assert 'name="fecha_referencia"' in html
    assert 'type="date"' in html
    assert "operador-demo" in html


def test_ui_post_carga_archivos_muestra_legajo_creado(tmp_path: Path) -> None:
    pdf = pdf_sintetico(paginas=2)
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/ui/legajos",
            files=[
                ("archivos", ("dni.pdf", pdf, "application/pdf")),
                ("archivos", ("foto.png", PNG_1X1, "image/png")),
            ],
            data={"fecha_referencia": "2025-12-31"},
        )

    assert respuesta.status_code == 200
    assert "text/html" in respuesta.headers["content-type"]
    html = respuesta.text
    legajo_id = _legajos_en_base(app)[0]
    assert legajo_id in html
    assert "ingresado" in html
    assert "operador-demo" in html
    assert "2025-12-31" in html
    assert "2026-03-10" in html  # fecha de recepción del reloj inyectado
    assert "dni.pdf" in html
    assert "foto.png" in html
    assert _sha256(pdf) in html
    assert "solo datos sintéticos" in html.lower()

    servicios = app.state.servicios
    legajo = obtener_legajo(servicios.db, legajo_id)
    assert legajo.estado == "ingresado"
    assert legajo.fecha_recepcion == MOMENTO_FIJO
    assert objetos_guardados(tmp_path) == {
        _sha256(pdf): pdf,
        _sha256(PNG_1X1): PNG_1X1,
    }
    eventos = servicios.auditoria.eventos(legajo_id)
    assert [e.tipo_evento for e in eventos] == [
        "legajo_recibido",
        "documento_registrado",
        "documento_registrado",
    ]
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True


def test_ui_post_zip_muestra_duplicados_e_ignorados_con_texto_claro(tmp_path: Path) -> None:
    contenido_zip = zip_sintetico(
        [
            ("dni.png", PNG_1X1),
            ("copia.png", PNG_1X1),
            ("recibo.jpg", JPG_1X1),
            ("notas.txt", b"texto sintetico"),
        ]
    )
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/ui/legajos",
            files=[("archivos", ("carga.zip", contenido_zip, "application/zip"))],
        )

    assert respuesta.status_code == 200
    html = respuesta.text
    assert "dni.png" in html
    assert "recibo.jpg" in html
    assert "copia.png" in html
    assert "notas.txt" in html
    assert "Extensión no admitida" in html
    assert "Duplicados descartados" in html
    assert "Archivos ignorados" in html
    assert len(_legajos_en_base(app)) == 1


def test_ui_post_invalido_muestra_errores_de_validacion_sin_crear_legajo(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/ui/legajos",
            files=[("archivos", ("notas.txt", b"texto sintetico", "text/plain"))],
        )

    assert respuesta.status_code == 422
    assert "text/html" in respuesta.headers["content-type"]
    html = respuesta.text
    assert "No se pudo crear el legajo" in html
    assert "notas.txt" in html
    assert "Extensión no admitida" in html
    assert 'action="/ui/legajos"' in html
    assert _legajos_en_base(app) == []
    assert objetos_guardados(tmp_path) == {}


def test_ui_post_sin_archivos_y_fecha_invalida_muestran_error_claro(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        sin_archivos = client.post("/ui/legajos", data={"fecha_referencia": "2026-03-10"})
        fecha_invalida = client.post(
            "/ui/legajos",
            files=[("archivos", ("dni.png", PNG_1X1, "image/png"))],
            data={"fecha_referencia": "31/12/2025"},
        )

    assert sin_archivos.status_code == 422
    assert "No se seleccionaron archivos" in sin_archivos.text
    assert fecha_invalida.status_code == 422
    assert "No se pudo crear el legajo" in fecha_invalida.text
    assert "fecha de referencia" in fecha_invalida.text.lower()
    assert "YYYY-MM-DD" in fecha_invalida.text
    assert "31/12/2025" not in fecha_invalida.text
    assert _legajos_en_base(app) == []
    assert objetos_guardados(tmp_path) == {}
