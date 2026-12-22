"""Seed de demo: fixtures JSON desde el Ground truth, Legajos semilla, CLI e idempotencia."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_recepcion import PNG_1X1, reloj_fijo, url_sqlite
from conftest import RAIZ_REPO
from docagent.api import create_app
from docagent.auditoria import Auditoria
from docagent.cli import main
from docagent.config import Settings
from docagent.dataset import cargar_ground_truth
from docagent.db import crear_base_datos
from docagent.dominio import ErrorConflicto, ErrorValidacionDominio, TipoDocumento
from docagent.extraccion.campos import CAMPOS_TEXTO
from docagent.extraccion.cruce import evaluar_campo, normalizar_para_cote, verificar_evidencia
from docagent.extraccion.parsers_ocr import parsear_ocr
from docagent.ingreso import ArchivoEntrante, recibir_legajo
from docagent.ocr import OcrFalso, TextoPorPagina, crear_ocr
from docagent.proveedores import (
    CampoPropuesto,
    DocumentoEntrada,
    EvidenciaPropuesta,
    ProveedorFalso,
)
from docagent.proveedores.fabrica import crear_proveedor
from docagent.seed import LEGAJOS_SMOKE, construir_fixtures, sembrar_demo

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"
IDS_DEMO = [
    "demo-limpio",
    "demo-discrepancia",
    "demo-regla-negocio",
    "demo-documento-otro",
]


def _settings(tmp_path: Path, **overrides: Any) -> Settings:
    base: dict[str, Any] = {
        "db_url": url_sqlite(tmp_path / "var" / "docagent.db"),
        "data_dir": tmp_path / "var" / "datos",
        "proveedor": "falso",
        "ocr": "falso",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _gt_de(origen: str) -> dict[str, Any]:
    ruta = RAIZ_DATASET / "dev" / origen / "ground_truth.json"
    return cargar_ground_truth(ruta).model_dump(mode="json")


def _detalle(tmp_path: Path, settings: Settings, legajo_id: str) -> dict[str, Any]:
    app = create_app(settings, reloj=reloj_fijo())
    with TestClient(app) as client:
        respuesta = client.get(f"/api/legajos/{legajo_id}")
    assert respuesta.status_code == 200, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _abiertas(detalle: dict[str, Any]) -> list[dict[str, Any]]:
    return [exc for exc in detalle["excepciones"] if exc["estado"] == "abierta"]


def _campo(detalle: dict[str, Any], documento_id: int, campo: str) -> dict[str, Any]:
    for item in detalle["campos"]:
        if item["documento_id"] == documento_id and item["campo"] == campo:
            return item
    raise AssertionError(f"No está el campo {campo} del documento {documento_id}")


def _documento_de_tipo(detalle: dict[str, Any], tipo: str) -> int:
    for documento in detalle["documentos"]:
        clasificacion = documento.get("clasificacion")
        if clasificacion and clasificacion["tipo"] == tipo:
            return int(documento["id"])
    raise AssertionError(f"No hay documento de tipo {tipo}")


def test_sembrar_demo_crea_cuatro_legajos_con_estados_y_excepciones_esperadas(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    resultado = sembrar_demo(
        settings, dataset_dir=RAIZ_DATASET, reloj=reloj_fijo()
    )

    assert resultado.fixtures_falso == settings.data_dir / "demo" / "fixtures_falso.json"
    assert resultado.fixtures_ocr == settings.data_dir / "demo" / "fixtures_ocr.json"
    assert resultado.fixtures_falso.is_file()
    assert resultado.fixtures_ocr.is_file()
    assert [legajo.legajo_id for legajo in resultado.legajos] == IDS_DEMO
    assert [legajo.origen for legajo in resultado.legajos] == [
        "dev-001",
        "dev-002",
        "dev-019",
        "dev-017",
    ]
    assert all(legajo.creado for legajo in resultado.legajos)

    resumen = {legajo.legajo_id: legajo for legajo in resultado.legajos}

    # 1) Limpio -> listo_para_aprobacion, sin Excepciones.
    limpio = _detalle(tmp_path, settings, "demo-limpio")
    assert limpio["estado"] == "listo_para_aprobacion"
    assert resumen["demo-limpio"].estado == "listo_para_aprobacion"
    assert resumen["demo-limpio"].excepciones_abiertas == 0
    assert limpio["excepciones"] == []
    assert {hallazgo["resultado"] for hallazgo in limpio["hallazgos"]} == {"conforme"}

    # 2) Discrepancia de fuentes -> R10 con candidatos y Evidencia.
    discrepancia = _detalle(tmp_path, settings, "demo-discrepancia")
    assert discrepancia["estado"] == "requiere_revision"
    assert resumen["demo-discrepancia"].estado == "requiere_revision"
    abiertas = _abiertas(discrepancia)
    assert [exc["regla_id"] for exc in abiertas] == ["R10_confianza_minima"]
    excepcion = abiertas[0]
    assert excepcion["intento"] == 1
    recibo_id = _documento_de_tipo(discrepancia, "recibo_sueldo")
    campo_neto = _campo(discrepancia, recibo_id, "ingreso_neto")
    assert campo_neto["confianza"] == "baja"
    assert campo_neto["causa_baja"] == "discrepancia_fuentes"
    assert campo_neto["origen"] == "proveedor"
    assert campo_neto["evidencia"]["pagina"] == 1
    assert campo_neto["evidencia"]["fragmento"]
    candidatos = campo_neto["candidatos"]
    assert set(candidatos) == {"proveedor", "ocr"}
    assert candidatos["proveedor"] != candidatos["ocr"]
    assert campo_neto["valor"] == candidatos["proveedor"]
    valor_ocr = candidatos["ocr"]
    assert valor_ocr == _gt_de("dev-002")["campos"]["recibo"]["ingreso_neto"]
    assert Decimal(candidatos["proveedor"]) == (
        Decimal(valor_ocr) * Decimal("1.02")
    ).quantize(Decimal("0.01"))
    baja = excepcion["valores_comparados"]["campos_confianza_baja"]
    assert len(baja) == 1
    assert baja[0]["documento_id"] == recibo_id
    assert baja[0]["campo"] == "ingreso_neto"
    assert baja[0]["causa"] == "discrepancia_fuentes"
    assert baja[0]["candidatos"] == candidatos
    # Las demás reglas de negocio siguen conformes (la alteración del 2 % no las rompe).
    assert {h["regla_id"] for h in discrepancia["hallazgos"] if h["resultado"] != "conforme"} == {
        "R10_confianza_minima"
    }

    # 3) Regla de negocio (dev-019: R02, R04 y R05 inyectadas, extracción fiel al GT).
    negocio = _detalle(tmp_path, settings, "demo-regla-negocio")
    assert negocio["estado"] == "requiere_revision"
    assert resumen["demo-regla-negocio"].estado == "requiere_revision"
    reglas_esperadas_negocio = {
        entrada["regla_id"] for entrada in _gt_de("dev-019")["inconsistencias_inyectadas"]
    }
    assert reglas_esperadas_negocio == {
        "R02_cuil_valido",
        "R04_nombre_coherente",
        "R05_ingreso_declarado_vs_recibo",
    }
    assert {exc["regla_id"] for exc in _abiertas(negocio)} == reglas_esperadas_negocio
    assert all(
        campo["confianza"] == "alta"
        for campo in negocio["campos"]
        if campo["valor"] is not None
    )

    # 4) Documento otro (dev-017: C03 + reglas inyectadas en el GT).
    con_otro = _detalle(tmp_path, settings, "demo-documento-otro")
    assert con_otro["estado"] == "requiere_revision"
    assert resumen["demo-documento-otro"].estado == "requiere_revision"
    reglas_esperadas_otro = {
        entrada["regla_id"] for entrada in _gt_de("dev-017")["inconsistencias_inyectadas"]
    }
    assert reglas_esperadas_otro == {
        "R04_nombre_coherente",
        "R05_ingreso_declarado_vs_recibo",
        "R07_fechas_contrato",
        "C03_documento_fuera_de_paquete",
    }
    assert {exc["regla_id"] for exc in _abiertas(con_otro)} == reglas_esperadas_otro
    otro_id = _documento_de_tipo(con_otro, "otro")
    assert not any(campo["documento_id"] == otro_id for campo in con_otro["campos"])
    assert (
        next(
            doc
            for doc in con_otro["documentos"]
            if doc["clasificacion"]["tipo"] == "otro"
        )["id"]
        == otro_id
    )

    # Todos los legajos semilla son auditables e íntegros.
    app = create_app(settings, reloj=reloj_fijo())
    with TestClient(app) as client:
        for legajo_id in IDS_DEMO:
            integridad = client.get(f"/api/legajos/{legajo_id}/auditoria/integridad")
            assert integridad.status_code == 200, integridad.text
            assert integridad.json()["valido"] is True
            eventos = client.get(f"/api/legajos/{legajo_id}/auditoria")
            assert eventos.status_code == 200, eventos.text
            assert len(eventos.json()) == integridad.json()["cantidad_eventos"]


def test_fixtures_generados_son_completos_y_legibles_por_parsers_y_fabricas(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    resultado = sembrar_demo(settings, dataset_dir=RAIZ_DATASET, reloj=reloj_fijo())
    fixtures_falso: dict[str, Any] = json.loads(
        resultado.fixtures_falso.read_text(encoding="utf-8")
    )
    fixtures_ocr: dict[str, Any] = json.loads(
        resultado.fixtures_ocr.read_text(encoding="utf-8")
    )
    assert set(fixtures_falso) == set(fixtures_ocr)

    rutas_gt = sorted((RAIZ_DATASET / "dev").glob("*/ground_truth.json"))
    hashes_dev: set[str] = set()
    for ruta_gt in rutas_gt:
        origen = ruta_gt.parent.name
        gt = _gt_de(origen)
        alterado = origen in {"dev-002", "dev-003"}
        for doc in gt["documentos"]:
            hashes_dev.add(doc["sha256"])
            sha = doc["sha256"]
            doc_id = doc["doc_id"]
            tipo = TipoDocumento(doc["tipo"])
            fixture = fixtures_falso[sha]
            assert fixture["clasificacion"] == {
                "tipo": doc["tipo"],
                "calidad": doc["calidad"],
                "confianza": "alta",
            }
            texto = TextoPorPagina.model_validate(fixtures_ocr[sha])
            assert len(texto.paginas) == 1
            assert texto.paginas[0].numero == 1
            if tipo is TipoDocumento.OTRO:
                assert "extraccion" not in fixture
                assert texto.paginas[0].texto == ""
                continue
            assert set(fixture["extraccion"]["campos"]) == set(gt["campos"][doc_id])
            parseados = parsear_ocr(tipo, texto)
            assert set(parseados) == set(gt["campos"][doc_id]), (origen, doc_id)
            for campo, esperado in gt["campos"][doc_id].items():
                crudo = fixture["extraccion"]["campos"][campo]
                evidencia = crudo["evidencia"]
                evidencia_gt = gt["evidencias"][doc_id][campo]
                assert evidencia == {
                    "pagina": evidencia_gt["pagina"],
                    "fragmento": evidencia_gt["fragmento"],
                }
                assert verificar_evidencia(
                    EvidenciaPropuesta.model_validate(evidencia), texto
                ), (origen, doc_id, campo)
                obtenido_ocr = parseados[campo].valor_normalizado
                if campo in CAMPOS_TEXTO:
                    assert normalizar_para_cote(obtenido_ocr) == normalizar_para_cote(
                        esperado
                    ), (origen, doc_id, campo)
                else:
                    assert obtenido_ocr == esperado, (origen, doc_id, campo)
                resultado_cruce = evaluar_campo(
                    campo,
                    CampoPropuesto.model_validate(crudo),
                    parseados[campo],
                    texto,
                )
                if alterado and doc_id == "recibo" and campo == "ingreso_neto":
                    assert resultado_cruce.confianza is not None
                    assert resultado_cruce.confianza.value == "baja"
                    assert resultado_cruce.causa_baja is not None
                    assert resultado_cruce.causa_baja.value == "discrepancia_fuentes"
                    assert resultado_cruce.candidatos is not None
                    assert resultado_cruce.candidatos["ocr"] == esperado
                    assert resultado_cruce.candidatos["proveedor"] != esperado
                else:
                    assert resultado_cruce.confianza is not None
                    assert resultado_cruce.confianza.value == "alta", (
                        origen,
                        doc_id,
                        campo,
                        resultado_cruce,
                    )
                    assert resultado_cruce.valor == esperado
    assert set(fixtures_falso) == hashes_dev

    # Smoke: dev-003 (discrepancia) y dev-004 (limpio) tienen fixtures completos.
    for origen in LEGAJOS_SMOKE:
        gt_smoke = _gt_de(origen)
        for doc in gt_smoke["documentos"]:
            assert doc["sha256"] in fixtures_falso
            assert doc["sha256"] in fixtures_ocr

    # Las fábricas aceptan los JSON escritos y responden con ellos.
    settings_con_fixtures = _settings(
        tmp_path,
        fixtures_falso=resultado.fixtures_falso,
        fixtures_ocr=resultado.fixtures_ocr,
    )
    proveedor = crear_proveedor(settings_con_fixtures)
    motor = crear_ocr(settings_con_fixtures)
    assert isinstance(proveedor, ProveedorFalso)
    assert isinstance(motor, OcrFalso)
    gt_001 = _gt_de("dev-001")
    doc_dni = next(d for d in gt_001["documentos"] if d["doc_id"] == "dni_frente")
    entrada = DocumentoEntrada(
        id=1,
        sha256=doc_dni["sha256"],
        tipo_archivo="png",
        paginas=1,
        contenido=b"no-usado-por-falso",
    )
    clasificacion = proveedor.clasificar(entrada)
    assert clasificacion.propuesta.tipo is TipoDocumento.DNI
    assert motor.ocr(entrada).paginas[0].texto.startswith("N° de documento:")


def test_construir_fixtures_no_altera_otros_legajos_que_dev_002_y_dev_003(
    tmp_path: Path,
) -> None:
    fixtures = construir_fixtures(RAIZ_DATASET)
    alterados = {"dev-002", "dev-003"}
    for ruta_gt in sorted((RAIZ_DATASET / "dev").glob("*/ground_truth.json")):
        origen = ruta_gt.parent.name
        gt = _gt_de(origen)
        recibo = next((d for d in gt["documentos"] if d["doc_id"] == "recibo"), None)
        if recibo is None:
            continue
        valor = fixtures.proveedor[recibo["sha256"]]["extraccion"]["campos"]["ingreso_neto"][
            "valor"
        ]
        esperado = gt["campos"]["recibo"]["ingreso_neto"]
        if origen in alterados:
            assert valor == str(
                (Decimal(esperado) * Decimal("1.02")).quantize(Decimal("0.01"))
            )
        else:
            assert valor == esperado
    # dev-004 (smoke limpio) no se altera.
    gt_004 = _gt_de("dev-004")
    recibo_004 = next(d for d in gt_004["documentos"] if d["doc_id"] == "recibo")
    assert fixtures.proveedor[recibo_004["sha256"]]["extraccion"]["campos"]["ingreso_neto"][
        "valor"
    ] == gt_004["campos"]["recibo"]["ingreso_neto"]


def test_construir_fixtures_detecta_conflicto_de_ocr_entre_legajos_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for legajo_id in ("dev-001", "dev-004"):
        carpeta = tmp_path / "dev" / legajo_id
        carpeta.mkdir(parents=True)
        (carpeta / "ground_truth.json").write_text(
            json.dumps(
                {
                    "legajo_id": legajo_id,
                    "split": "dev",
                    "fecha_referencia": "2026-07-18",
                    "documentos": [],
                    "campos": {},
                    "evidencias": {},
                    "inconsistencias_inyectadas": [],
                }
            ),
            encoding="utf-8",
        )
    sha = "a" * 64
    fixture_prov = {
        "clasificacion": {"tipo": "otro", "calidad": "legible", "confianza": "alta"}
    }

    def fixtures_falsos(
        gt: Any, *, alteraciones: Any
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
        texto = "texto A" if gt.legajo_id == "dev-001" else "texto B"
        return (
            {sha: fixture_prov},
            {sha: {"paginas": [{"numero": 1, "texto": texto, "ancho": 800, "alto": 1130}]}},
        )

    monkeypatch.setattr("docagent.seed._fixtures_de_gt", fixtures_falsos)

    with pytest.raises(ValueError, match="OCR en conflicto"):
        construir_fixtures(tmp_path)


def test_cli_seed_es_idempotente_y_no_duplica_legajos_ni_archivos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ruta_db = tmp_path / "var" / "docagent.db"
    monkeypatch.setenv("DOCAGENT_DB_URL", url_sqlite(ruta_db))
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(tmp_path / "var" / "datos"))
    monkeypatch.setenv("DOCAGENT_PROVEEDOR", "falso")
    monkeypatch.setenv("DOCAGENT_OCR", "falso")
    monkeypatch.setenv("DOCAGENT_OPERADOR", "operador-demo")

    assert main(["seed", "--dataset", str(RAIZ_DATASET)]) == 0
    primera = json.loads(capsys.readouterr().out)
    assert [legajo["id"] for legajo in primera["legajos"]] == IDS_DEMO
    assert [legajo["estado"] for legajo in primera["legajos"]] == [
        "listo_para_aprobacion",
        "requiere_revision",
        "requiere_revision",
        "requiere_revision",
    ]
    assert all(legajo["creado"] is True for legajo in primera["legajos"])
    ruta_falso = tmp_path / "var" / "datos" / "demo" / "fixtures_falso.json"
    ruta_ocr = tmp_path / "var" / "datos" / "demo" / "fixtures_ocr.json"
    assert primera["fixtures_falso"] == str(ruta_falso)
    assert primera["fixtures_ocr"] == str(ruta_ocr)
    bytes_falso = ruta_falso.read_bytes()
    bytes_ocr = ruta_ocr.read_bytes()
    objetos = sorted((tmp_path / "var" / "datos" / "objetos").iterdir())
    hashes_demo = {
        doc["sha256"]
        for origen in ("dev-001", "dev-002", "dev-019", "dev-017")
        for doc in _gt_de(origen)["documentos"]
    }
    assert len(objetos) == len(hashes_demo)
    assert {ruta.name for ruta in objetos} == hashes_demo
    db = crear_base_datos(url_sqlite(ruta_db))
    with db.lectura() as con:
        eventos_antes = con.execute("SELECT COUNT(*) FROM eventos_auditoria").fetchone()[0]
        legajos_antes = con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0]
    assert legajos_antes == 4

    assert main(["seed", "--dataset", str(RAIZ_DATASET)]) == 0
    segunda = json.loads(capsys.readouterr().out)
    assert [legajo["id"] for legajo in segunda["legajos"]] == IDS_DEMO
    assert all(legajo["creado"] is False for legajo in segunda["legajos"])
    assert [legajo["estado"] for legajo in segunda["legajos"]] == [
        legajo["estado"] for legajo in primera["legajos"]
    ]
    assert [legajo["excepciones_abiertas"] for legajo in segunda["legajos"]] == [
        legajo["excepciones_abiertas"] for legajo in primera["legajos"]
    ]
    assert ruta_falso.read_bytes() == bytes_falso
    assert ruta_ocr.read_bytes() == bytes_ocr
    assert sorted((tmp_path / "var" / "datos" / "objetos").iterdir()) == objetos
    with db.lectura() as con:
        assert con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0] == 4
        assert con.execute("SELECT COUNT(*) FROM eventos_auditoria").fetchone()[0] == (
            eventos_antes
        )
    contenido = json.loads(bytes_falso.decode("utf-8"))
    assert all(fixture["clasificacion"]["confianza"] == "alta" for fixture in contenido.values())


def test_cli_seed_con_dataset_inexistente_falla_sin_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DOCAGENT_DB_URL", url_sqlite(tmp_path / "var" / "docagent.db"))
    monkeypatch.setenv("DOCAGENT_DATA_DIR", str(tmp_path / "var" / "datos"))

    codigo = main(["seed", "--dataset", str(tmp_path / "no-existe")])

    salida = capsys.readouterr()
    assert codigo == 1
    assert "No se pudo sembrar la demo" in salida.err
    assert "Traceback" not in salida.err
    assert not (tmp_path / "var" / "datos" / "demo" / "fixtures_falso.json").exists()


def test_recibir_legajo_acepta_id_determinista_y_rechaza_duplicado_o_vacio(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    auditoria = Auditoria(db, reloj=reloj_fijo())

    recibido = recibir_legajo(
        [ArchivoEntrante(nombre="dni.png", contenido=PNG_1X1)],
        operador="operador-demo",
        db=db,
        auditoria=auditoria,
        reloj=reloj_fijo(),
        data_dir=tmp_path / "var" / "datos",
        legajo_id="demo-determinista",
    )
    assert recibido.id == "demo-determinista"

    with pytest.raises(ErrorConflicto) as exc_duplicado:
        recibir_legajo(
            [ArchivoEntrante(nombre="dni.png", contenido=PNG_1X1)],
            operador="operador-demo",
            db=db,
            auditoria=auditoria,
            reloj=reloj_fijo(),
            data_dir=tmp_path / "var" / "datos",
            legajo_id="demo-determinista",
        )
    assert exc_duplicado.value.codigo == "legajo_ya_existente"

    with pytest.raises(ErrorValidacionDominio) as exc_vacio:
        recibir_legajo(
            [ArchivoEntrante(nombre="dni.png", contenido=PNG_1X1)],
            operador="operador-demo",
            db=db,
            auditoria=auditoria,
            reloj=reloj_fijo(),
            data_dir=tmp_path / "var" / "datos",
            legajo_id="   ",
        )
    assert exc_vacio.value.codigo == "legajo_id_invalido"
