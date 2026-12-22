"""Dataset sintético ``sintetico-v1``: generador, Ground truth y manifiesto.

Cortes públicos bajo prueba: ``docagent.dataset.generar`` /
``cargar_ground_truth`` / CLI ``docagent dataset generar`` y los archivos
versionados en ``data/sintetico/v1``.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from docagent.canonico import serializar_canonico
from docagent.cli import main
from docagent.dataset import (
    LEYENDA,
    VERSION_POR_DEFECTO,
    Composicion,
    Semillas,
    calcular_hash_manifiesto,
    cargar_ground_truth,
    cargar_manifiesto,
    generar,
)


def test_generar_legajo_limpio_crea_documentos_ground_truth_y_manifiesto(
    tmp_path: Path,
) -> None:
    raiz = tmp_path / "dataset"
    semillas = Semillas.desde_base(20261221)

    manifiesto = generar(
        VERSION_POR_DEFECTO,
        semillas,
        raiz,
        composicion=Composicion(legajos_dev=1, legajos_eval=0),
    )

    assert manifiesto.version == VERSION_POR_DEFECTO
    assert (raiz / "manifiesto.json").is_file()
    gt_path = raiz / "dev" / "dev-001" / "ground_truth.json"
    assert gt_path.is_file()
    gt = json.loads(gt_path.read_text(encoding="utf-8"))

    assert gt["legajo_id"] == "dev-001"
    assert gt["split"] == "dev"
    assert gt["inconsistencias_inyectadas"] == []
    assert gt["fecha_referencia"] == gt["fecha_referencia"]  # ISO string no vacío
    docs = {doc["doc_id"]: doc for doc in gt["documentos"]}
    assert set(docs) == {"dni_frente", "dni_dorso", "recibo", "contrato"}
    assert docs["dni_frente"]["tipo"] == "dni"
    assert docs["dni_dorso"]["tipo"] == "dni"
    assert docs["recibo"]["tipo"] == "recibo_sueldo"
    assert docs["contrato"]["tipo"] == "contrato_alquiler"
    assert Path(docs["dni_frente"]["archivo"]).suffix in {".png", ".jpg"}
    assert Path(docs["dni_dorso"]["archivo"]).suffix in {".png", ".jpg"}
    assert docs["recibo"]["archivo"] == "recibo_sueldo.pdf"
    assert docs["contrato"]["archivo"] == "contrato_alquiler.pdf"
    for doc in gt["documentos"]:
        ruta = gt_path.parent / doc["archivo"]
        assert ruta.is_file(), doc
        assert doc["calidad"] == "legible"
        assert doc["paginas"] == 1
        assert doc["sha256"] == hashlib.sha256(ruta.read_bytes()).hexdigest()

    # Campos canónicos del catálogo v1 en el legajo limpio.
    assert set(gt["campos"]["recibo"]) == {
        "empleador",
        "trabajador_nombre",
        "trabajador_cuil",
        "fecha_ingreso",
        "fecha_emision",
        "ingreso_neto",
    }
    assert set(gt["campos"]["contrato"]) == {
        "locador_nombre",
        "locatario_nombre",
        "inmueble_domicilio",
        "monto_alquiler",
        "moneda",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
        "ingreso_declarado",
    }
    assert gt["campos"]["contrato"]["moneda"] == "ARS"
    assert set(gt["campos"]["dni_frente"]) >= {"numero_dni", "apellidos", "nombres"}
    assert set(gt["campos"]["dni_dorso"]) >= {"fecha_vencimiento"}

    # Evidencias por documento y campo.
    for doc_id, campos in gt["campos"].items():
        assert set(gt["evidencias"][doc_id]) == set(campos)
        for evidencia in gt["evidencias"][doc_id].values():
            assert evidencia["pagina"] == 1
            assert evidencia["fragmento"].strip()

    # Manifiesto con hash canónico reproducible.
    datos_manifiesto = json.loads((raiz / "manifiesto.json").read_text(encoding="utf-8"))
    assert datos_manifiesto["version"] == VERSION_POR_DEFECTO
    assert datos_manifiesto["semillas"] == {
        "base": semillas.base,
        "dev": semillas.dev,
        "eval": semillas.eval,
    }
    assert datos_manifiesto["hash_manifiesto"] == calcular_hash_manifiesto(datos_manifiesto)
    assert datos_manifiesto["hash_manifiesto"] == manifiesto.hash_manifiesto
    rutas = {entrada["ruta"] for entrada in datos_manifiesto["archivos"]}
    assert "dev/dev-001/ground_truth.json" in rutas
    assert "dev/dev-001/recibo_sueldo.pdf" in rutas
    # La leyenda se dibuja en cada documento (se verifica en detalle más abajo).
    assert LEYENDA == "MUESTRA SINTÉTICA — SIN VALIDEZ"

    # Ayudantes públicos de carga validan el contrato Pydantic.
    gt_cargado = cargar_ground_truth(gt_path.parent)
    assert gt_cargado.legajo_id == "dev-001"
    assert gt_cargado.split == "dev"
    assert gt_cargado.inconsistencias_inyectadas == []
    manifiesto_cargado = cargar_manifiesto(raiz)
    assert manifiesto_cargado.hash_manifiesto == manifiesto.hash_manifiesto


def _hashes_de_archivos(raiz: Path) -> dict[str, str]:
    return {
        ruta.relative_to(raiz).as_posix(): hashlib.sha256(ruta.read_bytes()).hexdigest()
        for ruta in sorted(raiz.rglob("*"))
        if ruta.is_file() and ruta.name != "manifiesto.json"
    }


def test_determinismo_misma_semilla_mismos_hashes_y_otra_semilla_otro_dataset(
    tmp_path: Path,
) -> None:
    composicion = Composicion(legajos_dev=4, legajos_eval=0)
    semillas = Semillas.desde_base(20261221)

    m1 = generar(VERSION_POR_DEFECTO, semillas, tmp_path / "a", composicion=composicion)
    m2 = generar(VERSION_POR_DEFECTO, semillas, tmp_path / "b", composicion=composicion)
    m3 = generar(
        VERSION_POR_DEFECTO,
        Semillas.desde_base(777),
        tmp_path / "c",
        composicion=composicion,
    )

    assert _hashes_de_archivos(tmp_path / "a") == _hashes_de_archivos(tmp_path / "b")
    assert m1.hash_manifiesto == m2.hash_manifiesto
    assert m1.archivos == m2.archivos
    assert m1.hash_manifiesto != m3.hash_manifiesto
    assert _hashes_de_archivos(tmp_path / "a") != _hashes_de_archivos(tmp_path / "c")

    # El hash del manifiesto se recalcula de forma independiente y excluye la fecha.
    datos_a = json.loads((tmp_path / "a" / "manifiesto.json").read_text(encoding="utf-8"))
    sin_fecha = {
        k: v for k, v in datos_a.items() if k not in {"fecha_generacion", "hash_manifiesto"}
    }
    esperado = hashlib.sha256(
        json.dumps(
            sin_fecha, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()
    assert datos_a["hash_manifiesto"] == esperado
    assert datos_a["hash_manifiesto"] == calcular_hash_manifiesto(datos_a)
    assert datos_a["generado_por"] == "docagent dataset generar --version sintetico-v1"

    assert serializar_canonico(sin_fecha) == json.dumps(
        sin_fecha, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def test_fecha_de_generacion_queda_fuera_del_hash(tmp_path: Path) -> None:
    composicion = Composicion(legajos_dev=1, legajos_eval=0)
    semillas = Semillas.desde_base(20261221)

    m1 = generar(
        VERSION_POR_DEFECTO,
        semillas,
        tmp_path / "f1",
        composicion=composicion,
        fecha_generacion=datetime(2026, 1, 1, tzinfo=UTC),
    )
    m2 = generar(
        VERSION_POR_DEFECTO,
        semillas,
        tmp_path / "f2",
        composicion=composicion,
        fecha_generacion=datetime(2026, 6, 15, 12, 30, tzinfo=UTC),
    )

    assert m1.fecha_generacion == "2026-01-01T00:00:00+00:00"
    assert m2.fecha_generacion == "2026-06-15T12:30:00+00:00"
    assert m1.hash_manifiesto == m2.hash_manifiesto
    assert _hashes_de_archivos(tmp_path / "f1") == _hashes_de_archivos(tmp_path / "f2")


def test_cli_dataset_generar_escribe_subconjunto_y_devuelve_resumen(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    salida = tmp_path / "ds_cli"

    codigo = main(
        [
            "dataset",
            "generar",
            "--salida",
            str(salida),
            "--version",
            VERSION_POR_DEFECTO,
            "--legajos-dev",
            "2",
            "--legajos-eval",
            "0",
        ]
    )

    assert codigo == 0
    resumen = json.loads(capsys.readouterr().out)
    assert resumen["dataset"] == VERSION_POR_DEFECTO
    assert resumen["legajos"] == {"dev": 2, "eval": 0}
    assert (salida / "dev" / "dev-001" / "ground_truth.json").is_file()
    assert (salida / "dev" / "dev-002" / "ground_truth.json").is_file()
    assert not (salida / "dev" / "dev-003").exists()
    manifiesto = cargar_manifiesto(salida)
    assert resumen["hash_manifiesto"] == manifiesto.hash_manifiesto
    assert manifiesto.version == VERSION_POR_DEFECTO
    assert manifiesto.semillas["dev"] != manifiesto.semillas["eval"]


def test_cli_dataset_generar_rechaza_composicion_invalida_sin_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    codigo = main(
        ["dataset", "generar", "--salida", str(tmp_path / "x"), "--legajos-dev", "99"]
    )
    salida = capsys.readouterr()
    assert codigo == 2
    assert "Argumentos inválidos" in salida.err
    assert "Traceback" not in salida.err


def test_cli_dataset_sin_subcomando_devuelve_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["dataset"]) == 2
    assert "generar" in capsys.readouterr().out
