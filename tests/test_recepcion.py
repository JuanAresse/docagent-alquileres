"""Costura HTTP de Recepción: carga de archivos/ZIP, hash, Procedencia y Duplicados."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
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
from docagent.almacen import AlmacenContenido
from docagent.dominio import ErrorNoEncontrado, ErrorValidacionDominio
from docagent.ingreso import documentos_de_legajo, obtener_legajo

OPERADOR = "operador-demo"


def _sha256(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def test_subir_archivos_sueltos_validos_crea_legajo_ingresado(tmp_path: Path) -> None:
    pdf = pdf_sintetico(paginas=2)
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[
                ("archivos", ("dni.pdf", pdf, "application/pdf")),
                ("archivos", ("foto.png", PNG_1X1, "image/png")),
                ("archivos", ("recibo.jpg", JPG_1X1, "image/jpeg")),
            ],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["id"]
    assert cuerpo["estado"] == "ingresado"
    assert cuerpo["operador"] == OPERADOR
    assert datetime.fromisoformat(cuerpo["fecha_recepcion"]) == MOMENTO_FIJO
    assert cuerpo["fecha_referencia"] == "2026-03-10"
    assert cuerpo["duplicados"] == []
    assert cuerpo["ignorados"] == []
    assert [
        (doc["nombre_original"], doc["tamano"], doc["tipo_archivo"], doc["paginas"])
        for doc in cuerpo["documentos"]
    ] == [
        ("dni.pdf", len(pdf), "pdf", 2),
        ("foto.png", len(PNG_1X1), "png", 1),
        ("recibo.jpg", len(JPG_1X1), "jpg", 1),
    ]
    assert [doc["sha256"] for doc in cuerpo["documentos"]] == [
        _sha256(pdf),
        _sha256(PNG_1X1),
        _sha256(JPG_1X1),
    ]
    assert len({doc["id"] for doc in cuerpo["documentos"]}) == 3

    # El binario queda en el almacén direccionado por contenido.
    assert objetos_guardados(tmp_path) == {
        _sha256(pdf): pdf,
        _sha256(PNG_1X1): PNG_1X1,
        _sha256(JPG_1X1): JPG_1X1,
    }

    # Procedencia persistida en legajos/documentos.
    servicios = app.state.servicios
    legajo = obtener_legajo(servicios.db, cuerpo["id"])
    assert legajo.estado == "ingresado"
    assert legajo.operador == OPERADOR
    assert legajo.fecha_recepcion == MOMENTO_FIJO
    assert legajo.fecha_referencia.isoformat() == "2026-03-10"
    documentos = documentos_de_legajo(servicios.db, cuerpo["id"])
    assert [(d.id, d.nombre_original, d.sha256, d.creado_en) for d in documentos] == [
        (doc["id"], doc["nombre_original"], doc["sha256"], MOMENTO_FIJO)
        for doc in cuerpo["documentos"]
    ]
    assert all(d.legajo_id == cuerpo["id"] for d in documentos)
    # La Procedencia de cada Documento incluye el Operador que lo cargó.
    assert all(d.operador == OPERADOR for d in documentos)
    assert all(doc["operador"] == OPERADOR for doc in cuerpo["documentos"])

    # Auditoría: recepción + un evento por Documento, encadenados y válidos.
    eventos = servicios.auditoria.eventos(cuerpo["id"])
    assert [evento.tipo_evento for evento in eventos] == [
        "legajo_recibido",
        "documento_registrado",
        "documento_registrado",
        "documento_registrado",
    ]
    assert all(evento.actor == OPERADOR for evento in eventos)
    assert all(evento.payload["trace_id"] is None for evento in eventos)
    assert servicios.auditoria.verificar_integridad(cuerpo["id"]).valido is True
    eventos_json = json.dumps([evento.payload for evento in eventos], ensure_ascii=False)
    for nombre in ("dni.pdf", "foto.png", "recibo.jpg"):
        assert nombre not in eventos_json
    registrados = [e.payload for e in eventos if e.tipo_evento == "documento_registrado"]
    assert [(p["sha256"], p["tamano"], p["tipo_archivo"], p["paginas"]) for p in registrados] == [
        (doc["sha256"], doc["tamano"], doc["tipo_archivo"], doc["paginas"])
        for doc in cuerpo["documentos"]
    ]


def test_el_default_de_fecha_referencia_usa_el_reloj_inyectado(tmp_path: Path) -> None:
    momento = datetime(2027, 11, 5, 23, 45, 0, tzinfo=UTC)
    app = crear_app_de_prueba(tmp_path, momento=momento)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("dni.png", PNG_1X1, "image/png"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert datetime.fromisoformat(cuerpo["fecha_recepcion"]) == momento
    assert cuerpo["fecha_referencia"] == "2027-11-05"


def test_fecha_referencia_explicita_se_persiste_en_respuesta_y_legajo(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("dni.pdf", pdf_sintetico(), "application/pdf"))],
            data={"fecha_referencia": "2025-12-31"},
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["fecha_referencia"] == "2025-12-31"
    assert datetime.fromisoformat(cuerpo["fecha_recepcion"]) == MOMENTO_FIJO
    legajo = obtener_legajo(app.state.servicios.db, cuerpo["id"])
    assert legajo.fecha_referencia.isoformat() == "2025-12-31"
    assert legajo.fecha_recepcion == MOMENTO_FIJO


@pytest.mark.parametrize(
    "valor",
    ["2026-02-30", "31/12/2025", "2026-1-5", "no-es-fecha", "2025-13-01", "20260115"],
)
def test_fecha_referencia_invalida_responde_422_sin_crear_legajo(
    tmp_path: Path, valor: str
) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("dni.pdf", pdf_sintetico(), "application/pdf"))],
            data={"fecha_referencia": valor},
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "fecha_referencia_invalida"
    assert cuerpo["mensaje"]
    assert cuerpo["detalles"] == [
        {
            "campo": "fecha_referencia",
            "motivo": "formato_iso_invalido",
            "mensaje": "La fecha de referencia debe tener el formato ISO YYYY-MM-DD.",
        }
    ]
    assert valor not in respuesta.text
    with app.state.servicios.db.lectura() as con:
        assert int(con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0]) == 0
    assert objetos_guardados(tmp_path) == {}


def _sin_legajos_ni_objetos(app: FastAPI, tmp_path: Path) -> None:
    servicios = app.state.servicios
    with servicios.db.lectura() as con:
        assert int(con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0]) == 0
        assert int(con.execute("SELECT COUNT(*) FROM documentos").fetchone()[0]) == 0
    assert objetos_guardados(tmp_path) == {}


@pytest.mark.parametrize(
    "envio",
    [
        {},
        {"data": {"fecha_referencia": "2026-03-10"}},
        {"files": [("archivos", ("", b"", "application/octet-stream"))]},
    ],
)
def test_sin_archivos_responde_422_sin_crear_legajo(
    tmp_path: Path, envio: dict[str, object]
) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post("/api/legajos", **envio)  # type: ignore[arg-type]

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "sin_archivos"
    assert cuerpo["mensaje"]
    assert cuerpo["detalles"][0]["campo"] == "archivos"
    _sin_legajos_ni_objetos(app, tmp_path)


@pytest.mark.parametrize(
    ("nombre", "contenido"),
    [
        ("dni.pdf", b"esto no es un pdf"),
        ("dni.pdf", PNG_1X1),
        ("foto.png", pdf_sintetico()),
        ("recibo.jpg", PNG_1X1),
        ("roto.pdf", b"%PDF-1.4\nesto es un pdf corrupto"),
        ("vacio.png", b""),
    ],
)
def test_archivo_invalido_responde_422_con_detalle_por_archivo(
    tmp_path: Path, nombre: str, contenido: bytes
) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[
                ("archivos", ("valido.png", PNG_1X1, "image/png")),
                ("archivos", (nombre, contenido, "application/octet-stream")),
            ],
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "archivos_invalidos"
    assert cuerpo["mensaje"]
    motivo_esperado = "vacio" if not contenido else "contenido_invalido"
    assert cuerpo["detalles"] == [
        {
            "nombre": nombre,
            "motivo": motivo_esperado,
            "mensaje": cuerpo["detalles"][0]["mensaje"],
        }
    ]
    assert "valido.png" not in respuesta.text
    _sin_legajos_ni_objetos(app, tmp_path)


def test_formato_no_admitido_responde_422_con_detalle(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[
                ("archivos", ("notas.txt", b"texto sintetico", "text/plain")),
                ("archivos", ("sin_extension", pdf_sintetico(), "application/octet-stream")),
            ],
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "archivos_invalidos"
    assert [(d["nombre"], d["motivo"]) for d in cuerpo["detalles"]] == [
        ("notas.txt", "formato_no_admitido"),
        ("sin_extension", "formato_no_admitido"),
    ]
    assert all(d["mensaje"] for d in cuerpo["detalles"])
    _sin_legajos_ni_objetos(app, tmp_path)


def test_tamano_excedido_responde_422_sin_guardar_binarios(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path, max_tamano_archivo_mb=1)
    grande = b"%PDF-1.4\n" + b"0" * (1024 * 1024)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("grande.pdf", grande, "application/pdf"))],
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "archivos_invalidos"
    assert cuerpo["detalles"][0]["nombre"] == "grande.pdf"
    assert cuerpo["detalles"][0]["motivo"] == "tamano_excedido"
    assert "traceback" not in respuesta.text.lower()
    _sin_legajos_ni_objetos(app, tmp_path)


@pytest.mark.parametrize("nombre_envio", ["carga.zip", "carga.pdf", "carga"])
def test_zip_valido_expande_entradas_y_se_detecta_por_contenido(
    tmp_path: Path, nombre_envio: str
) -> None:
    pdf = pdf_sintetico(paginas=2)
    contenido_zip = zip_sintetico(
        [
            ("carpeta/dni.pdf", pdf),
            ("recibo.jpg", JPG_1X1),
            ("foto.png", PNG_1X1),
        ]
    )
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", (nombre_envio, contenido_zip, "application/zip"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["ignorados"] == []
    assert cuerpo["duplicados"] == []
    assert [
        (d["nombre_original"], d["tipo_archivo"], d["paginas"], d["sha256"])
        for d in cuerpo["documentos"]
    ] == [
        ("carpeta/dni.pdf", "pdf", 2, _sha256(pdf)),
        ("recibo.jpg", "jpg", 1, _sha256(JPG_1X1)),
        ("foto.png", "png", 1, _sha256(PNG_1X1)),
    ]
    assert objetos_guardados(tmp_path) == {
        _sha256(pdf): pdf,
        _sha256(JPG_1X1): JPG_1X1,
        _sha256(PNG_1X1): PNG_1X1,
    }


def test_zip_ignora_no_admitidos_corruptos_y_rutas_inseguras(tmp_path: Path) -> None:
    pdf = pdf_sintetico(paginas=2)
    contenido_zip = zip_sintetico(
        [
            ("ok/dni.pdf", pdf),
            ("solo_dir/", b""),
            ("notas.txt", b"texto sintetico"),
            ("foto.gif", b"GIF89a"),
            ("vacio.pdf", b""),
            ("falso.pdf", b"hola"),
            ("roto.pdf", b"%PDF-1.4\nesto es un pdf corrupto"),
            ("dni.png", pdf),
            ("../../evil.pdf", pdf_sintetico()),
            ("/abs/evil.pdf", pdf_sintetico()),
            ("C:\\evil\\x.pdf", pdf_sintetico()),
            ("carpeta/../evil.pdf", pdf_sintetico()),
            ("recibo.jpg", JPG_1X1),
        ]
    )
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", contenido_zip, "application/zip"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert [d["nombre_original"] for d in cuerpo["documentos"]] == [
        "ok/dni.pdf",
        "recibo.jpg",
    ]
    assert cuerpo["ignorados"] == [
        {"nombre": "notas.txt", "motivo": "formato_no_admitido"},
        {"nombre": "foto.gif", "motivo": "formato_no_admitido"},
        {"nombre": "vacio.pdf", "motivo": "vacio"},
        {"nombre": "falso.pdf", "motivo": "contenido_invalido"},
        {"nombre": "roto.pdf", "motivo": "contenido_invalido"},
        {"nombre": "dni.png", "motivo": "contenido_invalido"},
        {"nombre": "../../evil.pdf", "motivo": "ruta_insegura"},
        {"nombre": "/abs/evil.pdf", "motivo": "ruta_insegura"},
        {"nombre": "C:/evil/x.pdf", "motivo": "ruta_insegura"},
        {"nombre": "carpeta/../evil.pdf", "motivo": "ruta_insegura"},
    ]
    assert all(set(item) == {"nombre", "motivo"} for item in cuerpo["ignorados"])
    assert objetos_guardados(tmp_path) == {
        _sha256(pdf): pdf,
        _sha256(JPG_1X1): JPG_1X1,
    }
    assert list(tmp_path.rglob("evil.pdf")) == []
    servicios = app.state.servicios
    assert [
        (d.nombre_original, d.tipo_archivo, d.paginas)
        for d in documentos_de_legajo(servicios.db, cuerpo["id"])
    ] == [("ok/dni.pdf", "pdf", 2), ("recibo.jpg", "jpg", 1)]
    eventos = servicios.auditoria.eventos(cuerpo["id"])
    assert servicios.auditoria.verificar_integridad(cuerpo["id"]).valido is True
    eventos_json = json.dumps([e.payload for e in eventos], ensure_ascii=False)
    assert "evil" not in eventos_json
    assert "ok/dni.pdf" not in eventos_json
    assert "notas.txt" not in eventos_json
    legajo_recibido = next(e for e in eventos if e.tipo_evento == "legajo_recibido")
    assert legajo_recibido.payload["cantidad_ignorados"] == 10


def test_zip_ignora_entradas_que_superan_el_maximo_de_entradas(tmp_path: Path) -> None:
    entradas = [(f"foto_{indice:03d}.png", PNG_1X1) for indice in range(102)]
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", zip_sintetico(entradas), "application/zip"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert [d["nombre_original"] for d in cuerpo["documentos"]] == ["foto_000.png"]
    assert len(cuerpo["duplicados"]) == 99
    assert cuerpo["ignorados"] == [
        {"nombre": "foto_100.png", "motivo": "limite_entradas"},
        {"nombre": "foto_101.png", "motivo": "limite_entradas"},
    ]


def test_zip_ignora_entradas_demasiado_grandes_y_aplica_tope_total(tmp_path: Path) -> None:
    max_bytes = 1024 * 1024
    # Cada entrada mide exactamente 1 MB y tiene magic PNG válido; el relleno se
    # comprime muy bien en el ZIP. El tope total es 10 x 1 MB.
    entradas: list[tuple[str, bytes]] = []
    for indice in range(10):
        relleno = b"\x00" * (max_bytes - len(PNG_1X1) - 1) + bytes([indice])
        entradas.append((f"valido_{indice:02d}.png", PNG_1X1 + relleno))
    entradas.append(("enorme.png", PNG_1X1 + b"\x00" * max_bytes))
    entradas.append(("excedente_total.png", PNG_1X1 + b"\x00" * (max_bytes // 2)))
    app = crear_app_de_prueba(tmp_path, max_tamano_archivo_mb=1)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", zip_sintetico(entradas), "application/zip"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert len(cuerpo["documentos"]) == 10
    assert [d["nombre_original"] for d in cuerpo["documentos"]] == [
        f"valido_{indice:02d}.png" for indice in range(10)
    ]
    assert cuerpo["ignorados"] == [
        {"nombre": "enorme.png", "motivo": "tamano_excedido"},
        {"nombre": "excedente_total.png", "motivo": "limite_tamano_total"},
    ]


def test_zip_corrupto_responde_422_sin_crear_legajo(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        truncado = client.post(
            "/api/legajos",
            files=[
                (
                    "archivos",
                    ("carga.zip", b"PK\x03\x04esto no es un zip", "application/zip"),
                )
            ],
        )
        sin_firma = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", b"texto plano", "application/zip"))],
        )

    for respuesta in (truncado, sin_firma):
        assert respuesta.status_code == 422
        cuerpo = respuesta.json()
        assert cuerpo["codigo"] == "zip_invalido"
        assert cuerpo["detalles"][0]["nombre"] == "carga.zip"
        assert cuerpo["detalles"][0]["motivo"] == "zip_invalido"
        assert cuerpo["detalles"][0]["mensaje"]
    _sin_legajos_ni_objetos(app, tmp_path)


def test_zip_mezclado_con_archivos_sueltos_responde_422(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[
                ("archivos", ("foto.png", PNG_1X1, "image/png")),
                (
                    "archivos",
                    (
                        "carga.zip",
                        zip_sintetico([("dni.pdf", pdf_sintetico())]),
                        "application/zip",
                    ),
                ),
            ],
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "zip_mezclado"
    assert cuerpo["detalles"] == [
        {
            "nombre": "carga.zip",
            "motivo": "zip_mezclado",
            "mensaje": "Un ZIP debe enviarse solo, sin otros archivos.",
        }
    ]
    _sin_legajos_ni_objetos(app, tmp_path)


def test_zip_sin_documentos_admitidos_responde_422(tmp_path: Path) -> None:
    contenido_zip = zip_sintetico([("notas.txt", b"texto"), ("../../evil.pdf", pdf_sintetico())])
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", contenido_zip, "application/zip"))],
        )

    assert respuesta.status_code == 422
    cuerpo = respuesta.json()
    assert cuerpo["codigo"] == "sin_documentos_admitidos"
    assert cuerpo["mensaje"]
    assert [(d["nombre"], d["motivo"]) for d in cuerpo["detalles"]] == [
        ("notas.txt", "formato_no_admitido"),
        ("../../evil.pdf", "ruta_insegura"),
    ]
    assert all(d["mensaje"] for d in cuerpo["detalles"])
    _sin_legajos_ni_objetos(app, tmp_path)


def test_duplicados_en_el_mismo_envio_se_colapsan_y_binario_se_guarda_una_vez(
    tmp_path: Path,
) -> None:
    pdf = pdf_sintetico(paginas=3)
    sha_pdf = _sha256(pdf)
    sha_png = _sha256(PNG_1X1)
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[
                ("archivos", ("dni.pdf", pdf, "application/pdf")),
                ("archivos", ("copia-dni.pdf", pdf, "application/pdf")),
                ("archivos", ("otra-copia.pdf", pdf, "application/pdf")),
                ("archivos", ("foto.png", PNG_1X1, "image/png")),
            ],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert [(d["nombre_original"], d["sha256"]) for d in cuerpo["documentos"]] == [
        ("dni.pdf", sha_pdf),
        ("foto.png", sha_png),
    ]
    assert cuerpo["duplicados"] == [
        {"nombre_original": "copia-dni.pdf", "sha256": sha_pdf},
        {"nombre_original": "otra-copia.pdf", "sha256": sha_pdf},
    ]
    assert cuerpo["ignorados"] == []
    directorio_objetos = tmp_path / "var" / "datos" / "objetos"
    assert sorted(ruta.name for ruta in directorio_objetos.iterdir()) == sorted([sha_pdf, sha_png])
    assert objetos_guardados(tmp_path) == {sha_pdf: pdf, sha_png: PNG_1X1}

    servicios = app.state.servicios
    assert [
        (d.nombre_original, d.sha256, d.paginas)
        for d in documentos_de_legajo(servicios.db, cuerpo["id"])
    ] == [("dni.pdf", sha_pdf, 3), ("foto.png", sha_png, 1)]
    eventos = servicios.auditoria.eventos(cuerpo["id"])
    assert [e.tipo_evento for e in eventos] == [
        "legajo_recibido",
        "documento_registrado",
        "documento_registrado",
        "duplicado_descartado",
        "duplicado_descartado",
    ]
    assert servicios.auditoria.verificar_integridad(cuerpo["id"]).valido is True
    descartes = [e.payload for e in eventos if e.tipo_evento == "duplicado_descartado"]
    assert descartes == [
        {
            "documento_id": cuerpo["documentos"][0]["id"],
            "sha256": sha_pdf,
            "tamano": len(pdf),
            "tipo_archivo": "pdf",
            "paginas": 3,
            "motivo": "duplicado_en_legajo",
            "trace_id": None,
        }
    ] * 2
    eventos_json = json.dumps([e.payload for e in eventos], ensure_ascii=False)
    assert "copia-dni.pdf" not in eventos_json
    assert "otra-copia.pdf" not in eventos_json
    assert "dni.pdf" not in eventos_json


def test_duplicado_dentro_de_un_zip_tambien_se_colapsa(tmp_path: Path) -> None:
    contenido_zip = zip_sintetico(
        [("a.png", PNG_1X1), ("b.png", PNG_1X1), ("c.jpg", JPG_1X1)]
    )
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("carga.zip", contenido_zip, "application/zip"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert [d["nombre_original"] for d in cuerpo["documentos"]] == ["a.png", "c.jpg"]
    assert cuerpo["duplicados"] == [
        {"nombre_original": "b.png", "sha256": _sha256(PNG_1X1)}
    ]
    assert cuerpo["ignorados"] == []
    assert objetos_guardados(tmp_path) == {
        _sha256(PNG_1X1): PNG_1X1,
        _sha256(JPG_1X1): JPG_1X1,
    }
    servicios = app.state.servicios
    tipos = [e.tipo_evento for e in servicios.auditoria.eventos(cuerpo["id"])]
    assert tipos.count("duplicado_descartado") == 1
    assert tipos.count("documento_registrado") == 2


def test_mismo_original_en_otro_legajo_se_guarda_una_sola_vez(tmp_path: Path) -> None:
    pdf = pdf_sintetico()
    sha_pdf = _sha256(pdf)
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        primero = client.post(
            "/api/legajos",
            files=[("archivos", ("dni.pdf", pdf, "application/pdf"))],
        )
        segundo = client.post(
            "/api/legajos",
            files=[("archivos", ("otro-nombre.pdf", pdf, "application/pdf"))],
        )

    assert primero.status_code == 201, primero.text
    assert segundo.status_code == 201, segundo.text
    cuerpo_uno = primero.json()
    cuerpo_dos = segundo.json()
    assert cuerpo_uno["id"] != cuerpo_dos["id"]
    assert cuerpo_uno["duplicados"] == []
    assert cuerpo_dos["duplicados"] == []
    assert cuerpo_dos["documentos"][0]["nombre_original"] == "otro-nombre.pdf"
    assert cuerpo_dos["documentos"][0]["sha256"] == sha_pdf
    assert objetos_guardados(tmp_path) == {sha_pdf: pdf}
    assert len(list((tmp_path / "var" / "datos" / "objetos").iterdir())) == 1

    servicios = app.state.servicios
    for cuerpo in (cuerpo_uno, cuerpo_dos):
        documentos = documentos_de_legajo(servicios.db, cuerpo["id"])
        assert [(d.legajo_id, d.sha256) for d in documentos] == [(cuerpo["id"], sha_pdf)]
        assert [e.tipo_evento for e in servicios.auditoria.eventos(cuerpo["id"])] == [
            "legajo_recibido",
            "documento_registrado",
        ]
        assert servicios.auditoria.verificar_integridad(cuerpo["id"]).valido is True


def test_operador_configurado_queda_en_respuesta_legajo_y_auditoria(tmp_path: Path) -> None:
    app = crear_app_de_prueba(tmp_path, operador="operador-sintetico-7")

    with TestClient(app) as client:
        respuesta = client.post(
            "/api/legajos",
            files=[("archivos", ("dni.pdf", pdf_sintetico(), "application/pdf"))],
        )

    assert respuesta.status_code == 201, respuesta.text
    cuerpo = respuesta.json()
    assert cuerpo["operador"] == "operador-sintetico-7"
    servicios = app.state.servicios
    legajo = obtener_legajo(servicios.db, cuerpo["id"])
    assert legajo.operador == "operador-sintetico-7"
    documentos = documentos_de_legajo(servicios.db, cuerpo["id"])
    assert documentos[0].creado_en == MOMENTO_FIJO
    eventos = servicios.auditoria.eventos(cuerpo["id"])
    assert all(evento.actor == "operador-sintetico-7" for evento in eventos)


def test_logs_de_carga_no_incluyen_nombres_originales_ni_contenido(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nombre_valido = "documento-sintetico-privado-123.pdf"
    nombre_invalido = "secreto-sintetico-456.pdf"
    app = crear_app_de_prueba(tmp_path)

    with TestClient(app) as client:
        valido = client.post(
            "/api/legajos",
            files=[("archivos", (nombre_valido, pdf_sintetico(), "application/pdf"))],
        )
        invalido = client.post(
            "/api/legajos",
            files=[
                (
                    "archivos",
                    (
                        nombre_invalido,
                        b"%PDF-1.4\ncorrupto-sintetico",
                        "application/pdf",
                    ),
                )
            ],
        )

    assert valido.status_code == 201
    assert invalido.status_code == 422
    salida = capsys.readouterr()
    texto_logs = salida.out + salida.err
    assert nombre_valido not in texto_logs
    assert nombre_invalido not in texto_logs
    assert "corrupto-sintetico" not in texto_logs
    lineas = [linea for linea in salida.out.splitlines() if linea.strip()]
    assert lineas
    assert all(isinstance(json.loads(linea), dict) for linea in lineas)


def test_almacen_lee_por_hash_es_idempotente_y_rechaza_hashes_invalidos(tmp_path: Path) -> None:
    almacen = AlmacenContenido(tmp_path / "datos")
    sha = almacen.guardar(PNG_1X1)

    assert sha == _sha256(PNG_1X1)
    assert almacen.guardar(PNG_1X1) == sha
    assert almacen.existe(sha) is True
    assert almacen.leer(sha) == PNG_1X1
    assert sorted(ruta.name for ruta in almacen.directorio_objetos.iterdir()) == [sha]

    with pytest.raises(ErrorNoEncontrado):
        almacen.leer("0" * 64)
    with pytest.raises(ErrorValidacionDominio):
        almacen.leer("../../fuera-del-almacen")
