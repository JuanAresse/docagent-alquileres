"""Verificación independiente del dataset versionado ``data/sintetico/v1``.

Estos tests no importan el generador ni sus funciones de reglas: leen los
archivos versionados (Ground truth, manifiesto, PDFs e imágenes) y recalculan
hashes, condiciones de las reglas, leyenda y evidencias con código propio.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pypdf
import pytest
from PIL import Image

from conftest import RAIZ_REPO

RAIZ_DATASET = RAIZ_REPO / "data" / "sintetico" / "v1"
LEYENDA = "MUESTRA SINTÉTICA — SIN VALIDEZ"

# Contrato de reglas de la spec, escrito de forma independiente al generador.
TIPO_A_REGLA: dict[str, str] = {
    "R01_documento_faltante": "R01_paquete_completo",
    "R02_cuil_invalido": "R02_cuil_valido",
    "R03_cuil_dni_incoherente": "R03_cuil_dni_coherente",
    "R04_nombre_incoherente": "R04_nombre_coherente",
    "R05_ingreso_declarado_inflado": "R05_ingreso_declarado_vs_recibo",
    "R06_ingreso_insuficiente": "R06_ingreso_minimo",
    "R07_fechas_contrato_incoherentes": "R07_fechas_contrato",
    "R08_dni_vencido": "R08_dni_vigente",
    "R09_recibo_antiguo": "R09_recibo_vigente",
    "C02_calidad_no_legible": "C02_calidad_no_legible",
    "C03_documento_otro": "C03_documento_fuera_de_paquete",
}
REGLA_A_TIPO: dict[str, str] = {regla: tipo for tipo, regla in TIPO_A_REGLA.items()}

REQUERIDOS_POR_DOC: dict[str, set[str]] = {
    "dni_frente": {"numero_dni", "apellidos", "nombres"},
    "dni_dorso": {"fecha_vencimiento"},
    "recibo": {
        "empleador",
        "trabajador_nombre",
        "trabajador_cuil",
        "fecha_ingreso",
        "fecha_emision",
        "ingreso_neto",
    },
    "contrato": {
        "locador_nombre",
        "locatario_nombre",
        "inmueble_domicilio",
        "monto_alquiler",
        "moneda",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
        "ingreso_declarado",
    },
}

CAMPOS_FECHA: dict[str, tuple[str, ...]] = {
    "dni_frente": ("fecha_nacimiento",),
    "dni_dorso": ("fecha_vencimiento",),
    "recibo": ("fecha_ingreso", "fecha_emision"),
    "contrato": ("fecha_fin", "fecha_firma", "fecha_inicio"),
}
CAMPOS_MONTO: dict[str, tuple[str, ...]] = {
    "recibo": ("ingreso_neto",),
    "contrato": ("monto_alquiler", "ingreso_declarado"),
}


@dataclass(frozen=True)
class LegajoLeido:
    ruta: Path
    relativa: str
    split: str
    gt: dict[str, Any]


@dataclass(frozen=True)
class DatasetLeido:
    raiz: Path
    manifiesto: dict[str, Any]
    legajos: list[LegajoLeido]


@pytest.fixture(scope="module")
def dataset() -> DatasetLeido:
    assert RAIZ_DATASET.is_dir(), "Falta el dataset versionado data/sintetico/v1"
    manifiesto = json.loads((RAIZ_DATASET / "manifiesto.json").read_text(encoding="utf-8"))
    legajos: list[LegajoLeido] = []
    for gt_path in sorted(RAIZ_DATASET.glob("*/*/ground_truth.json")):
        gt = json.loads(gt_path.read_text(encoding="utf-8"))
        relativa = gt_path.parent.relative_to(RAIZ_DATASET).as_posix()
        split = gt_path.relative_to(RAIZ_DATASET).parts[0]
        legajos.append(LegajoLeido(ruta=gt_path.parent, relativa=relativa, split=split, gt=gt))
    return DatasetLeido(raiz=RAIZ_DATASET, manifiesto=manifiesto, legajos=legajos)


def _normalizar(texto: str) -> str:
    return " ".join(unicodedata.normalize("NFC", texto).split())


def _tokens(texto: str) -> set[str]:
    descompuesto = unicodedata.normalize("NFD", texto)
    sin_acentos = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    limpio = re.sub(r"[^a-z0-9]+", " ", sin_acentos.casefold())
    return set(limpio.split())


def _cuil_valido(cuil: str) -> bool:
    """Validación módulo 11 con la tabla de pesos completa (incluye el DV)."""
    if len(cuil) != 11 or not cuil.isdigit():
        return False
    pesos = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2, 1)
    return sum(int(digito) * peso for digito, peso in zip(cuil, pesos, strict=True)) % 11 == 0


def _resultado_por_regla(gt: dict[str, Any]) -> dict[str, bool]:
    """Evalúa las reglas independientemente sobre el Ground truth del legajo.

    Solo incluye reglas cuyos datos existen en el legajo (las reglas sin datos
    serían ``no_verificable`` para el Verificador y no se evalúan acá).
    """
    docs = {doc["doc_id"]: doc for doc in gt["documentos"]}
    campos = gt["campos"]
    ref = date.fromisoformat(gt["fecha_referencia"])
    resultados: dict[str, bool] = {}

    legibles = {doc["tipo"] for doc in gt["documentos"] if doc["calidad"] == "legible"}
    resultados["R01_paquete_completo"] = {"dni", "recibo_sueldo", "contrato_alquiler"} <= legibles

    if "recibo" in docs:
        recibo = campos["recibo"]
        cuil = recibo["trabajador_cuil"]
        resultados["R02_cuil_valido"] = _cuil_valido(cuil)
        emision = date.fromisoformat(recibo["fecha_emision"])
        ingreso = date.fromisoformat(recibo["fecha_ingreso"])
        resultados["R09_recibo_vigente"] = (
            emision <= ref and (ref - emision).days <= 60 and ingreso <= emision
        )
        if "dni_frente" in docs:
            resultados["R03_cuil_dni_coherente"] = (
                cuil[2:10] == campos["dni_frente"]["numero_dni"]
            )
        if "contrato" in docs:
            neto = Decimal(recibo["ingreso_neto"])
            declarado = Decimal(campos["contrato"]["ingreso_declarado"])
            monto = Decimal(campos["contrato"]["monto_alquiler"])
            resultados["R05_ingreso_declarado_vs_recibo"] = (
                neto > 0 and abs(declarado - neto) / neto <= Decimal("0.05")
            )
            resultados["R06_ingreso_minimo"] = (
                campos["contrato"]["moneda"] == "ARS" and neto >= 3 * monto
            )
        if "dni_frente" in docs and "contrato" in docs:
            dni = campos["dni_frente"]
            resultados["R04_nombre_coherente"] = (
                _tokens(recibo["trabajador_nombre"])
                == _tokens(f"{dni['apellidos']} {dni['nombres']}")
                == _tokens(campos["contrato"]["locatario_nombre"])
            )

    if "contrato" in docs:
        contrato = campos["contrato"]
        inicio = date.fromisoformat(contrato["fecha_inicio"])
        fin = date.fromisoformat(contrato["fecha_fin"])
        firma = date.fromisoformat(contrato["fecha_firma"])
        resultados["R07_fechas_contrato"] = inicio < fin and firma <= inicio and fin > ref

    if "dni_dorso" in docs:
        vencimiento = date.fromisoformat(campos["dni_dorso"]["fecha_vencimiento"])
        resultados["R08_dni_vigente"] = vencimiento >= ref

    resultados["C02_calidad_no_legible"] = all(
        doc["calidad"] == "legible" for doc in gt["documentos"]
    )
    resultados["C03_documento_fuera_de_paquete"] = not any(
        doc["tipo"] == "otro" for doc in gt["documentos"]
    )
    return resultados


def test_ground_truth_limpios_cumplen_todas_las_reglas_e_inyectados_violan_las_suyas(
    dataset: DatasetLeido,
) -> None:
    limpios = 0
    con_inconsistencias = 0
    for legajo in dataset.legajos:
        gt = legajo.gt
        resultados = _resultado_por_regla(gt)
        violadas = {regla for regla, conforme in resultados.items() if not conforme}
        inyectadas = gt["inconsistencias_inyectadas"]
        if not inyectadas:
            limpios += 1
            assert violadas == set(), f"{legajo.relativa} limpio viola {violadas}"
            assert {doc["doc_id"] for doc in gt["documentos"]} == {
                "dni_frente",
                "dni_dorso",
                "recibo",
                "contrato",
            }
        else:
            con_inconsistencias += 1
            esperadas = {entrada["regla_id"] for entrada in inyectadas}
            for entrada in inyectadas:
                assert entrada["regla_id"] in REGLA_A_TIPO
            assert esperadas <= set(resultados), (
                f"{legajo.relativa}: regla inyectada no evaluable {esperadas - set(resultados)}"
            )
            # Cada inconsistencia inyectada viola su regla y no rompe otras reglas
            # que siguen siendo evaluables sobre el Ground truth.
            assert violadas == esperadas, (
                f"{legajo.relativa}: esperadas {esperadas}, observadas {violadas}"
            )
            for regla in esperadas:
                assert resultados[regla] is False
    assert limpios == 24
    assert con_inconsistencias == 26


def test_composicion_por_split_y_tipos_de_inconsistencia(dataset: DatasetLeido) -> None:
    por_split: dict[str, list[dict[str, Any]]] = {"dev": [], "eval": []}
    for legajo in dataset.legajos:
        por_split[legajo.split].append(legajo.gt)
        assert legajo.gt["split"] == legajo.split
        assert legajo.gt["legajo_id"] == legajo.ruta.name

    assert len(por_split["dev"]) == 20
    assert len(por_split["eval"]) == 30
    assert sum(1 for gt in por_split["dev"] if not gt["inconsistencias_inyectadas"]) == 14
    assert sum(1 for gt in por_split["eval"] if not gt["inconsistencias_inyectadas"]) == 10
    assert sum(1 for gt in por_split["eval"] if gt["inconsistencias_inyectadas"]) == 20

    for split in ("dev", "eval"):
        pares_tipo: dict[str, set[str]] = {tipo: set() for tipo in TIPO_A_REGLA}
        pares_regla: dict[str, set[str]] = {regla: set() for regla in TIPO_A_REGLA.values()}
        for gt in por_split[split]:
            for entrada in gt["inconsistencias_inyectadas"]:
                pares_tipo[REGLA_A_TIPO[entrada["regla_id"]]].add(gt["legajo_id"])
                pares_regla[entrada["regla_id"]].add(gt["legajo_id"])
        for tipo, legajos in pares_tipo.items():
            minimo = 5 if split == "eval" else 1
            assert len(legajos) >= minimo, (split, tipo, len(legajos))
            assert (
                dataset.manifiesto["conteos"]["pares_tipo_inconsistencia_por_split"][split][tipo]
                == len(legajos)
            )
            assert (
                dataset.manifiesto["conteos"]["pares_legajo_regla_por_split"][split][
                    TIPO_A_REGLA[tipo]
                ]
                == len(pares_regla[TIPO_A_REGLA[tipo]])
            )
        for regla, legajos in pares_regla.items():
            minimo = 5 if split == "eval" else 1
            assert len(legajos) >= minimo, (split, regla, len(legajos))

    conteos = dataset.manifiesto["conteos"]
    assert conteos["legajos_por_split"] == {"dev": 20, "eval": 30}
    assert conteos["legajos_limpios_por_split"] == {"dev": 14, "eval": 10}
    assert conteos["legajos_con_inconsistencias_por_split"] == {"dev": 6, "eval": 20}

    # Calidad no legible: >= 15 documentos en eval, repartidos en las 3 calidades.
    eval_docs = [doc for gt in por_split["eval"] for doc in gt["documentos"]]
    eval_no_legibles = [doc for doc in eval_docs if doc["calidad"] != "legible"]
    assert len(eval_no_legibles) >= 15
    assert {doc["calidad"] for doc in eval_no_legibles} == {"rotado", "borroso", "ilegible"}
    for calidad in ("rotado", "borroso", "ilegible"):
        assert sum(1 for doc in eval_no_legibles if doc["calidad"] == calidad) >= 3
    legajos_eval_c02 = [gt for gt in por_split["eval"] if any(
        doc["calidad"] != "legible" for doc in gt["documentos"]
    )]
    assert len(legajos_eval_c02) >= 5
    c02_pairs = {
        gt["legajo_id"]
        for gt in por_split["eval"]
        if any(i["regla_id"] == "C02_calidad_no_legible" for i in gt["inconsistencias_inyectadas"])
    }
    assert len(c02_pairs) >= 5

    # Documento extra otro: >= 5 legajos en eval y al menos 1 en dev.
    eval_con_otro = [
        gt
        for gt in por_split["eval"]
        if any(d["tipo"] == "otro" for d in gt["documentos"])
    ]
    dev_con_otro = [
        gt
        for gt in por_split["dev"]
        if any(d["tipo"] == "otro" for d in gt["documentos"])
    ]
    assert len(eval_con_otro) >= 5
    assert len(dev_con_otro) >= 1
    assert conteos["legajos_con_documento_otro_por_split"]["eval"] == len(eval_con_otro)
    assert conteos["legajos_con_documento_otro_por_split"]["dev"] == len(dev_con_otro)
    for gt in eval_con_otro:
        extra = [d for d in gt["documentos"] if d["tipo"] == "otro"]
        assert len(extra) == 1 and extra[0]["doc_id"] == "otro_1"
        assert any(
            i["regla_id"] == "C03_documento_fuera_de_paquete" and i["doc_id"] == "otro_1"
            for i in gt["inconsistencias_inyectadas"]
        )


def test_campos_canonicos_evidencias_e_inconsistencias_consistentes(
    dataset: DatasetLeido,
) -> None:
    for legajo in dataset.legajos:
        gt = legajo.gt
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", gt["fecha_referencia"])
        date.fromisoformat(gt["fecha_referencia"])
        doc_ids = [doc["doc_id"] for doc in gt["documentos"]]
        assert len(doc_ids) == len(set(doc_ids))
        assert set(gt["campos"]) == set(doc_ids)
        assert set(gt["evidencias"]) == set(doc_ids)
        hashes = [doc["sha256"] for doc in gt["documentos"]]
        assert len(hashes) == len(set(hashes))

        docs = {doc["doc_id"]: doc for doc in gt["documentos"]}
        for doc_id, doc in docs.items():
            assert "/" not in doc["archivo"] and "\\" not in doc["archivo"]
            ruta = legajo.ruta / doc["archivo"]
            assert ruta.is_file(), (legajo.relativa, doc["archivo"])
            datos = ruta.read_bytes()
            assert hashlib.sha256(datos).hexdigest() == doc["sha256"]
            assert doc["paginas"] == 1
            assert doc["calidad"] in {"legible", "rotado", "borroso", "ilegible"}
            esperado_tipo = {
                "dni_frente": "dni",
                "dni_dorso": "dni",
                "recibo": "recibo_sueldo",
                "contrato": "contrato_alquiler",
                "otro_1": "otro",
            }[doc_id]
            assert doc["tipo"] == esperado_tipo
            if doc_id in REQUERIDOS_POR_DOC:
                assert REQUERIDOS_POR_DOC[doc_id] <= set(gt["campos"][doc_id])
            else:
                assert gt["campos"][doc_id] == {}
                assert gt["evidencias"][doc_id] == {}

            for campo, valor in gt["campos"][doc_id].items():
                assert isinstance(valor, str) and valor
                if campo in CAMPOS_FECHA.get(doc_id, ()):
                    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor), (doc_id, campo, valor)
                    assert date.fromisoformat(valor).isoformat() == valor
                if campo in CAMPOS_MONTO.get(doc_id, ()):
                    assert re.fullmatch(r"\d+\.\d{2}", valor), (doc_id, campo, valor)
                    assert Decimal(valor) > 0
                if campo == "moneda":
                    assert valor == "ARS"
                if campo == "numero_dni":
                    assert re.fullmatch(r"\d{8}", valor)
                if campo == "trabajador_cuil":
                    assert re.fullmatch(r"\d{11}", valor)
            # Formato estricto de fechas ISO también en campos de contrato/recibo.
            for campo in (
                "fecha_nacimiento",
                "fecha_vencimiento",
                "fecha_ingreso",
                "fecha_emision",
                "fecha_inicio",
                "fecha_fin",
                "fecha_firma",
            ):
                if campo in gt["campos"][doc_id]:
                    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", gt["campos"][doc_id][campo])

            assert set(gt["evidencias"][doc_id]) == set(gt["campos"][doc_id])
            for evidencia in gt["evidencias"][doc_id].values():
                assert set(evidencia) == {"archivo", "pagina", "fragmento"}
                assert evidencia["archivo"] == doc["archivo"]
                assert evidencia["pagina"] == 1
                assert evidencia["fragmento"].strip()

            no_legible_esperado = any(
                i["regla_id"] == "C02_calidad_no_legible" and i["doc_id"] == doc_id
                for i in gt["inconsistencias_inyectadas"]
            )
            assert (doc["calidad"] != "legible") == no_legible_esperado

        for entrada in gt["inconsistencias_inyectadas"]:
            assert set(entrada) <= {"regla_id", "descripcion", "doc_id", "campo"}
            assert {"regla_id", "descripcion"} <= set(entrada)
            assert entrada["regla_id"] in REGLA_A_TIPO
            assert entrada["descripcion"].strip()
            if "doc_id" in entrada:
                assert entrada["doc_id"] in docs, (legajo.relativa, entrada)
            if "campo" in entrada:
                assert "doc_id" in entrada
                assert entrada["campo"] in gt["campos"][entrada["doc_id"]], (
                    legajo.relativa,
                    entrada,
                )

        # Los legajos con R01 omiten un tipo requerido completo.
        for entrada in gt["inconsistencias_inyectadas"]:
            if entrada["regla_id"] == "R01_paquete_completo":
                tipos_presentes = {doc["tipo"] for doc in gt["documentos"]}
                assert not {"dni", "recibo_sueldo", "contrato_alquiler"} <= tipos_presentes
                assert set(docs) in (
                    {"dni_frente", "dni_dorso", "contrato"},
                    {"dni_frente", "dni_dorso", "recibo"},
                    {"recibo", "contrato"},
                    {"recibo", "contrato", "otro_1"},
                    {"dni_frente", "dni_dorso", "recibo", "otro_1"},
                    {"dni_frente", "dni_dorso", "contrato", "otro_1"},
                )


def test_manifiesto_coherente_con_archivos_y_hash_canonico(dataset: DatasetLeido) -> None:
    m = dataset.manifiesto
    sin_fecha = {
        clave: valor
        for clave, valor in m.items()
        if clave not in {"fecha_generacion", "hash_manifiesto"}
    }
    canonico = json.dumps(
        sin_fecha, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    assert m["hash_manifiesto"] == hashlib.sha256(canonico.encode("utf-8")).hexdigest()
    assert m["version"] == "sintetico-v1"
    assert m["generado_por"] == "docagent dataset generar --version sintetico-v1"
    assert "T" in m["fecha_generacion"]
    assert set(m["semillas"]) == {"base", "dev", "eval"}
    assert all(isinstance(v, int) for v in m["semillas"].values())
    assert m["semillas"]["dev"] != m["semillas"]["eval"]

    archivos = m["archivos"]
    rutas = [a["ruta"] for a in archivos]
    assert len(rutas) == len(set(rutas))
    reales = {
        p.relative_to(dataset.raiz).as_posix(): p
        for p in dataset.raiz.rglob("*")
        if p.is_file() and p.name != "manifiesto.json"
    }
    assert set(rutas) == set(reales)
    total = 0
    for entrada in archivos:
        datos = reales[entrada["ruta"]].read_bytes()
        assert entrada["bytes"] == len(datos)
        assert entrada["sha256"] == hashlib.sha256(datos).hexdigest()
        total += len(datos)
    assert "README.md" in reales
    assert "dev/dev-001/ground_truth.json" in reales
    assert "eval/eval-030/ground_truth.json" in reales
    total_con_manifiesto = total + (dataset.raiz / "manifiesto.json").stat().st_size
    assert total_con_manifiesto <= 25 * 1024 * 1024
    assert total_con_manifiesto > 0

    readme = (dataset.raiz / "README.md").read_text(encoding="utf-8")
    for texto in (
        "sintetico-v1",
        "MUESTRA SINTÉTICA — SIN VALIDEZ",
        "docagent dataset generar",
        "dev-001",
        "dev-002",
        "hash_manifiesto",
        "Tamaño",
    ):
        assert texto in readme


def test_conteos_del_manifiesto_derivados_del_ground_truth(dataset: DatasetLeido) -> None:
    conteos = dataset.manifiesto["conteos"]
    legajos = dataset.legajos
    derivado: dict[str, Any] = {
        "legajos_por_split": {"dev": 0, "eval": 0},
        "legajos_limpios_por_split": {"dev": 0, "eval": 0},
        "legajos_con_inconsistencias_por_split": {"dev": 0, "eval": 0},
        "inconsistencias_inyectadas_por_split": {"dev": 0, "eval": 0},
        "documentos_por_split": {"dev": 0, "eval": 0},
        "documentos_por_tipo_y_split": {
            t: {"dev": 0, "eval": 0} for t in ("dni", "recibo_sueldo", "contrato_alquiler", "otro")
        },
        "documentos_por_calidad_y_split": {
            s: {c: 0 for c in ("legible", "rotado", "borroso", "ilegible")}
            for s in ("dev", "eval")
        },
        "documentos_no_legibles_por_split": {"dev": 0, "eval": 0},
        "legajos_con_calidad_no_legible_por_split": {"dev": 0, "eval": 0},
        "legajos_con_documento_otro_por_split": {"dev": 0, "eval": 0},
        "documentos_por_extension_y_split": {
            s: {"pdf": 0, "png": 0, "jpg": 0} for s in ("dev", "eval")
        },
    }
    plantillas_derivadas: dict[str, set[str]] = {
        "dni_frente": set(),
        "dni_dorso": set(),
        "recibo_sueldo": set(),
        "contrato_alquiler": set(),
        "otro": set(),
    }
    docs_por_doc_id: dict[str, dict[str, int]] = {
        doc_id: {"dev": 0, "eval": 0}
        for doc_id in ("dni_frente", "dni_dorso", "recibo", "contrato", "otro_1")
    }

    for legajo in legajos:
        split = legajo.split
        gt = legajo.gt
        derivado["legajos_por_split"][split] += 1
        if gt["inconsistencias_inyectadas"]:
            derivado["legajos_con_inconsistencias_por_split"][split] += 1
            derivado["inconsistencias_inyectadas_por_split"][split] += len(
                gt["inconsistencias_inyectadas"]
            )
        else:
            derivado["legajos_limpios_por_split"][split] += 1

        hay_no_legible = False
        hay_otro = False
        for doc in gt["documentos"]:
            derivado["documentos_por_split"][split] += 1
            derivado["documentos_por_tipo_y_split"][doc["tipo"]][split] += 1
            derivado["documentos_por_calidad_y_split"][split][doc["calidad"]] += 1
            docs_por_doc_id[doc["doc_id"]][split] += 1
            extension = Path(doc["archivo"]).suffix.lstrip(".").lower()
            derivado["documentos_por_extension_y_split"][split][extension] += 1
            if doc["calidad"] != "legible":
                derivado["documentos_no_legibles_por_split"][split] += 1
                hay_no_legible = True
            if doc["tipo"] == "otro":
                hay_otro = True
        if hay_no_legible:
            derivado["legajos_con_calidad_no_legible_por_split"][split] += 1
        if hay_otro:
            derivado["legajos_con_documento_otro_por_split"][split] += 1

        for doc_id in {d["doc_id"] for d in gt["documentos"]}:
            familia = {
                "otro_1": "otro",
                "recibo": "recibo_sueldo",
                "contrato": "contrato_alquiler",
            }.get(doc_id, doc_id)
            assert familia in plantillas_derivadas

    for clave, valor in derivado.items():
        assert conteos[clave] == valor, clave

    # Plantillas: >= 3 por familia en cada split y sumas consistentes con docs.
    for familia, por_split in conteos["plantillas_por_tipo_y_split"].items():
        assert len(por_split) == 2
        for split in ("dev", "eval"):
            activas = {p: n for p, n in por_split[split].items() if n > 0}
            assert len(activas) >= 3, (familia, split, activas)
            if familia == "dni_frente":
                assert sum(por_split[split].values()) == docs_por_doc_id["dni_frente"][split]
            elif familia == "dni_dorso":
                assert sum(por_split[split].values()) == docs_por_doc_id["dni_dorso"][split]
            elif familia == "recibo_sueldo":
                assert sum(por_split[split].values()) == docs_por_doc_id["recibo"][split]
            elif familia == "contrato_alquiler":
                assert sum(por_split[split].values()) == docs_por_doc_id["contrato"][split]
            else:
                assert sum(por_split[split].values()) == docs_por_doc_id["otro_1"][split]
    assert set(plantillas_derivadas) == set(conteos["plantillas_por_tipo_y_split"])

    # Formatos: >= 2 por split y totales = campos fecha/monto efectivamente presentes.
    for split in ("dev", "eval"):
        fechas_activas = {k: v for k, v in conteos["formatos_fecha_por_split"][split].items() if v}
        montos_activos = {k: v for k, v in conteos["formatos_monto_por_split"][split].items() if v}
        assert len(fechas_activas) >= 2
        assert len(montos_activos) >= 2
        fechas_esperadas = 0
        montos_esperados = 0
        for legajo in legajos:
            if legajo.split != split:
                continue
            for doc in legajo.gt["documentos"]:
                doc_id = doc["doc_id"]
                for campo in CAMPOS_FECHA.get(doc_id, ()):
                    if campo in legajo.gt["campos"][doc_id]:
                        fechas_esperadas += 1
                montos_esperados += len(CAMPOS_MONTO.get(doc_id, ()))
        assert sum(conteos["formatos_fecha_por_split"][split].values()) == fechas_esperadas
        assert sum(conteos["formatos_monto_por_split"][split].values()) == montos_esperados


def test_variedad_nombres_formatos_y_fixture_rapido(dataset: DatasetLeido) -> None:
    con_acentos = False
    fragmentos_apellidos_upper: list[bool] = []
    extensiones_dni: dict[str, set[str]] = {"dev": set(), "eval": set()}
    for legajo in dataset.legajos:
        for doc in legajo.gt["documentos"]:
            if doc["doc_id"] in {"dni_frente", "dni_dorso"}:
                extensiones_dni[legajo.split].add(Path(doc["archivo"]).suffix.lower())
        for doc_id, campos in legajo.gt["campos"].items():
            for campo in ("apellidos", "nombres", "domicilio", "trabajador_nombre"):
                valor = campos.get(campo)
                if valor and any(c in valor for c in "áéíóúñÁÉÍÓÚÑ"):
                    con_acentos = True
            if doc_id == "dni_frente":
                fragmentos_apellidos_upper.append(
                    legajo.gt["evidencias"][doc_id]["apellidos"]["fragmento"].isupper()
                )
    assert con_acentos
    assert any(fragmentos_apellidos_upper)
    assert not all(fragmentos_apellidos_upper)
    assert extensiones_dni["dev"] == {".png", ".jpg"}
    assert extensiones_dni["eval"] == {".png", ".jpg"}

    # Algunos legajos omiten campos opcionales del DNI (variedad del catálogo).
    faltan_nacimiento = sum(
        1
        for legajo in dataset.legajos
        if "dni_frente" in legajo.gt["campos"]
        and "fecha_nacimiento" not in legajo.gt["campos"]["dni_frente"]
    )
    faltan_domicilio = sum(
        1
        for legajo in dataset.legajos
        if "dni_dorso" in legajo.gt["campos"]
        and "domicilio" not in legajo.gt["campos"]["dni_dorso"]
    )
    assert faltan_nacimiento >= 1
    assert faltan_domicilio >= 1

    # Fixture rápido: primeros dos legajos de dev, limpios, completos y con
    # ambos PDFs con capa de texto.
    for legajo_id in ("dev-001", "dev-002"):
        ruta = dataset.raiz / "dev" / legajo_id
        gt = json.loads((ruta / "ground_truth.json").read_text(encoding="utf-8"))
        assert gt["legajo_id"] == legajo_id
        assert gt["inconsistencias_inyectadas"] == []
        assert {doc["doc_id"] for doc in gt["documentos"]} == {
            "dni_frente",
            "dni_dorso",
            "recibo",
            "contrato",
        }
        assert "fecha_nacimiento" in gt["campos"]["dni_frente"]
        assert "domicilio" in gt["campos"]["dni_dorso"]
        for archivo in ("recibo_sueldo.pdf", "contrato_alquiler.pdf"):
            reader = pypdf.PdfReader(str(ruta / archivo))
            assert reader.pages[0].extract_text().strip()


def test_leyenda_en_todos_los_documentos_y_evidencias_en_pdfs(dataset: DatasetLeido) -> None:
    escaneados = {"dev": 0, "eval": 0}
    textos_pdf = 0
    imagenes = 0
    evidencias_verificadas = 0
    for legajo in dataset.legajos:
        gt = legajo.gt
        for doc in gt["documentos"]:
            ruta = legajo.ruta / doc["archivo"]
            if doc["archivo"].lower().endswith(".pdf"):
                reader = pypdf.PdfReader(str(ruta))
                assert len(reader.pages) == doc["paginas"]
                meta = reader.metadata or {}
                assert LEYENDA in str(meta.get("/Subject", "")), (legajo.relativa, doc)
                assert LEYENDA in str(meta.get("/Keywords", "")), (legajo.relativa, doc)
                textos = [pagina.extract_text() or "" for pagina in reader.pages]
                if all(not texto.strip() for texto in textos):
                    escaneados[legajo.split] += 1
                    for pagina in reader.pages:
                        recursos = pagina.get("/Resources") or {}
                        assert len(recursos.get("/XObject") or {}) >= 1, (
                            legajo.relativa,
                            doc["doc_id"],
                        )
                else:
                    textos_pdf += 1
                    for numero, texto in enumerate(textos, start=1):
                        assert LEYENDA in texto, (legajo.relativa, doc["doc_id"], numero)
                    for campo, evidencia in gt["evidencias"][doc["doc_id"]].items():
                        assert evidencia["archivo"] == doc["archivo"]
                        pagina = evidencia["pagina"]
                        assert 1 <= pagina <= len(textos)
                        fragmento = _normalizar(evidencia["fragmento"])
                        texto_pagina = _normalizar(textos[pagina - 1])
                        assert fragmento in texto_pagina, (
                            legajo.relativa,
                            doc["doc_id"],
                            campo,
                            evidencia["fragmento"],
                        )
                        evidencias_verificadas += 1
            else:
                imagenes += 1
                imagen = Image.open(ruta)
                if ruta.suffix.lower() == ".png":
                    assert imagen.info.get("Description") == LEYENDA, ruta
                elif ruta.suffix.lower() == ".jpg":
                    comentario = imagen.info.get("comment")
                    assert isinstance(comentario, bytes)
                    assert comentario.decode("utf-8") == LEYENDA, ruta
                else:
                    pytest.fail(f"Extensión inesperada: {ruta}")
                esperado = (400, 640) if doc["calidad"] == "rotado" else (640, 400)
                assert imagen.size == esperado, (legajo.relativa, doc["doc_id"], imagen.size)

    assert textos_pdf >= 50
    assert imagenes >= 80
    assert evidencias_verificadas >= 200
    assert escaneados["dev"] > 0
    assert escaneados["eval"] > 0
    assert dataset.manifiesto["conteos"]["documentos_pdf_escaneados_por_split"] == escaneados
