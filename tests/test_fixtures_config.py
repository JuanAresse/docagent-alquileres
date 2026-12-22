"""Fixtures JSON por variables de entorno: fábricas, recarga y create_app (demo sin clave)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ayudas_recepcion import reloj_fijo, url_sqlite
from conftest import RAIZ_REPO
from docagent.api import create_app
from docagent.config import Settings
from docagent.fixtures import ErrorFixtures
from docagent.ocr import OcrFalso, crear_ocr
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorProveedor,
    ProveedorFalso,
)
from docagent.proveedores.fabrica import crear_proveedor

SHA_A = "a" * 64
SHA_B = "b" * 64
RUTA_GT_DEV_001 = RAIZ_REPO / "data" / "sintetico" / "v1" / "dev" / "dev-001"


def _doc(sha256: str = SHA_A) -> DocumentoEntrada:
    return DocumentoEntrada(
        id=1,
        sha256=sha256,
        tipo_archivo="pdf",
        paginas=1,
        contenido=b"contenido-sintetico",
    )


def _fixture_proveedor(
    *, tipo: str = "recibo_sueldo", ingreso: str = "1000.00", sha: str = SHA_A
) -> dict[str, Any]:
    return {
        sha: {
            "clasificacion": {"tipo": tipo, "calidad": "legible", "confianza": "alta"},
            "extraccion": {
                "campos": {
                    "ingreso_neto": {
                        "valor": ingreso,
                        "evidencia": {"pagina": 1, "fragmento": "$ 1.000,00"},
                    }
                }
            },
        }
    }


def _fixture_ocr(texto: str = "INGRESO NETO: $ 1.000,00", sha: str = SHA_A) -> dict[str, Any]:
    return {
        sha: {
            "paginas": [
                {"numero": 1, "texto": texto, "ancho": 800, "alto": 1130},
            ]
        }
    }


def _escribir(ruta: Path, datos: Any) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")


def _settings_de_prueba(
    tmp_path: Path, *, fixtures_falso: Path, fixtures_ocr: Path
) -> Settings:
    return Settings(
        _env_file=None,
        proveedor="falso",
        ocr="falso",
        fixtures_falso=fixtures_falso,
        fixtures_ocr=fixtures_ocr,
    )


def test_crear_proveedor_y_crear_ocr_cargan_fixtures_desde_json(tmp_path: Path) -> None:
    ruta_falso = tmp_path / "fixtures_falso.json"
    ruta_ocr = tmp_path / "fixtures_ocr.json"
    _escribir(ruta_falso, _fixture_proveedor())
    _escribir(ruta_ocr, _fixture_ocr())
    settings = _settings_de_prueba(
        tmp_path, fixtures_falso=ruta_falso, fixtures_ocr=ruta_ocr
    )

    proveedor = crear_proveedor(settings)
    motor = crear_ocr(settings)

    assert isinstance(proveedor, ProveedorFalso)
    assert isinstance(motor, OcrFalso)
    resultado = proveedor.extraer(_doc(), "recibo_sueldo")
    assert resultado.propuesta.campos["ingreso_neto"].valor == "1000.00"
    assert proveedor.extraer(_doc(), "recibo_sueldo").propuesta.campos["ingreso_neto"].valor == (
        "1000.00"
    )
    texto = motor.ocr(_doc())
    assert texto.paginas[0].texto == "INGRESO NETO: $ 1.000,00"
    assert texto.paginas[0].ancho == 800


def test_archivo_ausente_es_fixtures_vacios_y_recarga_al_crearse_o_cambiar(
    tmp_path: Path,
) -> None:
    ruta_falso = tmp_path / "demo" / "fixtures_falso.json"
    ruta_ocr = tmp_path / "demo" / "fixtures_ocr.json"
    settings = _settings_de_prueba(
        tmp_path, fixtures_falso=ruta_falso, fixtures_ocr=ruta_ocr
    )
    proveedor = crear_proveedor(settings)
    motor = crear_ocr(settings)

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.clasificar(_doc())
    assert exc_info.value.codigo == "fixture_ausente"
    assert motor.ocr(_doc()).paginas == []

    _escribir(ruta_falso, _fixture_proveedor(ingreso="1000.00"))
    _escribir(ruta_ocr, _fixture_ocr("INGRESO NETO: $ 1.000,00"))
    assert proveedor.extraer(_doc(), "recibo_sueldo").propuesta.campos["ingreso_neto"].valor == (
        "1000.00"
    )
    assert motor.ocr(_doc()).paginas[0].texto == "INGRESO NETO: $ 1.000,00"

    # Cambiar el archivo en disco se observa sin reconstruir los adaptadores.
    _escribir(ruta_falso, _fixture_proveedor(ingreso="2000.50", sha=SHA_B))
    _escribir(ruta_ocr, _fixture_ocr("INGRESO NETO: $ 2.000,50", sha=SHA_B))
    assert proveedor.extraer(_doc(SHA_B), "recibo_sueldo").propuesta.campos[
        "ingreso_neto"
    ].valor == "2000.50"
    assert motor.ocr(_doc(SHA_B)).paginas[0].texto == "INGRESO NETO: $ 2.000,50"
    with pytest.raises(ErrorProveedor):
        proveedor.clasificar(_doc(SHA_A))


def test_json_invalido_o_forma_incorrecta_falla_con_error_claro(tmp_path: Path) -> None:
    ruta_json = tmp_path / "roto.json"
    ruta_json.write_text("{no es json", encoding="utf-8")
    settings = _settings_de_prueba(
        tmp_path, fixtures_falso=ruta_json, fixtures_ocr=ruta_json
    )
    with pytest.raises(ErrorFixtures) as exc_info:
        crear_proveedor(settings)
    assert "roto.json" in str(exc_info.value)
    with pytest.raises(ErrorFixtures):
        crear_ocr(settings)

    ruta_lista = tmp_path / "lista.json"
    ruta_lista.write_text("[]", encoding="utf-8")
    with pytest.raises(ErrorFixtures):
        ProveedorFalso(fixtures=ruta_lista)
    with pytest.raises(ErrorFixtures):
        OcrFalso(fixtures=ruta_lista)

    ruta_esquema = tmp_path / "esquema.json"
    _escribir(
        ruta_esquema,
        {
            SHA_A: {
                "clasificacion": {
                    "tipo": "pasaporte",
                    "calidad": "legible",
                    "confianza": "alta",
                }
            }
        },
    )
    with pytest.raises((ValidationError, ValueError)):
        ProveedorFalso(fixtures=ruta_esquema)


def _fixtures_dni_frente() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Fixtures de Proveedor/OCR y GT de ``dev-001/dni_frente.png``."""
    gt: dict[str, Any] = json.loads(
        (RUTA_GT_DEV_001 / "ground_truth.json").read_text(encoding="utf-8")
    )
    doc = next(d for d in gt["documentos"] if d["doc_id"] == "dni_frente")
    sha = str(doc["sha256"])
    etiquetas = {
        "numero_dni": "N° de documento",
        "apellidos": "Apellidos",
        "nombres": "Nombres",
        "fecha_nacimiento": "Fecha de nacimiento",
    }
    campos: dict[str, Any] = {}
    lineas: list[str] = []
    for campo, valor in gt["campos"]["dni_frente"].items():
        evidencia = gt["evidencias"]["dni_frente"][campo]
        campos[campo] = {
            "valor": valor,
            "evidencia": {
                "pagina": evidencia["pagina"],
                "fragmento": evidencia["fragmento"],
            },
        }
        lineas.append(f"{etiquetas[campo]}: {evidencia['fragmento']}")
    fixtures_falso = {
        sha: {
            "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
            "extraccion": {"campos": campos},
        }
    }
    fixtures_ocr = {
        sha: {
            "paginas": [
                {
                    "numero": 1,
                    "texto": "\n".join(lineas),
                    "ancho": 640,
                    "alto": 400,
                }
            ]
        }
    }
    return gt, fixtures_falso, fixtures_ocr


def _configurar_entorno(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ruta_falso: Path,
    ruta_ocr: Path,
) -> None:
    monkeypatch.setenv("DOCAGENT_DB_URL", url_sqlite(tmp_path / "var" / "docagent.db"))
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(tmp_path / "var" / "datos"))
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "falso")
    monkeypatch.setenv("DOCAGENT_OCR", "falso")
    monkeypatch.setenv("DOCAGENT_FIXTURES_FALSO", str(ruta_falso))
    monkeypatch.setenv("DOCAGENT_FIXTURES_OCR", str(ruta_ocr))


def _subir_y_procesar_dni(app: Any, gt: dict[str, Any]) -> dict[str, Any]:
    datos = (RUTA_GT_DEV_001 / "dni_frente.png").read_bytes()
    with TestClient(app) as client:
        subida = client.post(
            "/api/legajos",
            files=[("archivos", ("dni_frente.png", datos, "image/png"))],
            data={"fecha_referencia": gt["fecha_referencia"]},
        )
        assert subida.status_code == 201, subida.text
        legajo_id = subida.json()["id"]
        procesado = client.post(f"/api/legajos/{legajo_id}/procesar")
        assert procesado.status_code == 200, procesado.text
        detalle: dict[str, Any] = procesado.json()
    return detalle


def _assert_fixture_dni_aplicado(detalle: dict[str, Any]) -> None:
    assert detalle["estado"] == "requiere_revision"
    documento = detalle["documentos"][0]
    assert documento["clasificacion"]["tipo"] == "dni"
    assert documento["clasificacion"]["confianza"] == "alta"
    assert documento["clasificacion"]["proveedor"] == "falso"
    campos = {campo["campo"]: campo for campo in detalle["campos"]}
    assert campos["numero_dni"]["valor"] == "34508525"
    assert campos["numero_dni"]["confianza"] == "alta"
    assert campos["numero_dni"]["origen"] == "proveedor"
    assert campos["numero_dni"]["evidencia"]["pagina"] == 1
    assert campos["numero_dni"]["evidencia"]["fragmento"] == "34.508.525"


def test_create_app_lee_fixtures_de_las_variables_de_entorno(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ruta_falso = entorno_limpio / "demo" / "fixtures_falso.json"
    ruta_ocr = entorno_limpio / "demo" / "fixtures_ocr.json"
    gt, fixtures_falso, fixtures_ocr = _fixtures_dni_frente()
    _escribir(ruta_falso, fixtures_falso)
    _escribir(ruta_ocr, fixtures_ocr)
    _configurar_entorno(entorno_limpio, monkeypatch, ruta_falso, ruta_ocr)

    app = create_app(reloj=reloj_fijo())

    _assert_fixture_dni_aplicado(_subir_y_procesar_dni(app, gt))


def test_create_app_ve_fixtures_escritos_despues_de_arrancar_sin_reiniciar(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ruta_falso = entorno_limpio / "demo" / "fixtures_falso.json"
    ruta_ocr = entorno_limpio / "demo" / "fixtures_ocr.json"
    gt, fixtures_falso, fixtures_ocr = _fixtures_dni_frente()
    _configurar_entorno(entorno_limpio, monkeypatch, ruta_falso, ruta_ocr)
    app = create_app(reloj=reloj_fijo())

    # La app arranca antes que el seed: los archivos todavía no existen.
    with TestClient(app) as client:
        assert client.get("/api/ready").status_code == 200
    _escribir(ruta_falso, fixtures_falso)
    _escribir(ruta_ocr, fixtures_ocr)

    _assert_fixture_dni_aplicado(_subir_y_procesar_dni(app, gt))
