"""Costura API/pipeline del Paso Verificación: estados finales, defectos, waivers, auditoría."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ayudas_recepcion import MOMENTO_FIJO, reloj_fijo, settings_de
from ayudas_verificacion import (
    agregar_otro,
    cambiar_documento,
    documentos_para_subir,
    fixtures_para_gt,
    gt_limpio,
    mutar_campo,
    quitar_campo,
    quitar_tipo_documento,
)
from docagent.api import create_app
from docagent.api.consultas import obtener_detalle
from docagent.dominio import (
    Confianza,
    NombrePaso,
    OrigenCampo,
    ResultadoHallazgo,
)
from docagent.extraccion.modelos import CampoExtraido
from docagent.ingreso.modelos import Documento
from docagent.ocr import OcrFalso
from docagent.pipeline import Procesador
from docagent.pipeline.entradas import hash_entradas_verificacion
from docagent.pipeline.modelos import ClasificacionDocumento
from docagent.proveedores import ProveedorFalso
from docagent.verificacion.config import ConfigReglas
from docagent.verificacion.modelos import Referencia, WaiverActivo, canonicalizar_referencias
from docagent.verificacion.repositorio import (
    crear_waiver,
    obtener_excepciones,
    obtener_excepciones_abiertas,
    obtener_hallazgos,
    obtener_hallazgos_ultimo_intento,
)
from docagent.verificacion.verificador import REGLAS_CATALOGO

OPERADOR = "operador-demo"


@dataclass(frozen=True)
class Corrida:
    respuesta: Any
    detalle: Any
    app: FastAPI
    proveedor: ProveedorFalso
    ocr: OcrFalso
    legajo_id: str

    @property
    def cuerpo(self) -> dict[str, Any]:
        cuerpo: dict[str, Any] = self.respuesta.json()
        return cuerpo

    @property
    def servicios(self) -> Any:
        return self.app.state.servicios


def _procesar(
    tmp_path: Path,
    gt: dict[str, Any],
    *,
    ocultar_en_ocr: frozenset[tuple[str, str]] = frozenset(),
    archivos_extra: dict[str, bytes] | None = None,
    config_reglas: ConfigReglas | None = None,
) -> Corrida:
    documentos = documentos_para_subir(gt, archivos_extra=archivos_extra)
    fixtures_proveedor, fixtures_ocr = fixtures_para_gt(
        gt, ocultar_en_ocr=ocultar_en_ocr, archivos_extra=archivos_extra
    )
    proveedor = ProveedorFalso(fixtures=fixtures_proveedor)
    ocr = OcrFalso(fixtures=fixtures_ocr)
    app = create_app(
        settings_de(tmp_path),
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=proveedor,
        ocr=ocr,
        config_reglas=config_reglas,
    )
    with TestClient(app) as client:
        subida = client.post(
            "/api/legajos",
            files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in documentos],
            data={"fecha_referencia": gt["fecha_referencia"]},
        )
        assert subida.status_code == 201, subida.text
        legajo_id = subida.json()["id"]
        respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle = client.get(f"/api/legajos/{legajo_id}")
    return Corrida(
        respuesta=respuesta,
        detalle=detalle,
        app=app,
        proveedor=proveedor,
        ocr=ocr,
        legajo_id=legajo_id,
    )


def _crear_procesador(
    corrida: Corrida,
    *,
    config_reglas: ConfigReglas | None = None,
) -> Procesador:
    servicios = corrida.servicios
    return Procesador(
        db=servicios.db,
        auditoria=servicios.auditoria,
        proveedor=corrida.proveedor,
        reloj=reloj_fijo(MOMENTO_FIJO),
        data_dir=servicios.settings.data_dir,
        operador=OPERADOR,
        ocr=corrida.ocr,
        config_reglas=config_reglas,
    )


def _reglas_abiertas(cuerpo: dict[str, Any]) -> set[str]:
    return {
        excepcion["regla_id"]
        for excepcion in cuerpo["excepciones"]
        if excepcion["estado"] == "abierta"
    }


def _hallazgos_por_regla(cuerpo: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {hallazgo["regla_id"]: hallazgo for hallazgo in cuerpo["hallazgos"]}


# ------------------------------------------------------------ legajo limpio


def test_legajo_limpio_termina_listo_para_aprobacion_con_todas_las_reglas_conformes(
    tmp_path: Path,
) -> None:
    corrida = _procesar(tmp_path, gt_limpio())
    assert corrida.respuesta.status_code == 200, corrida.respuesta.text
    cuerpo = corrida.cuerpo
    assert corrida.detalle.status_code == 200
    assert corrida.detalle.json() == cuerpo

    assert cuerpo["estado"] == "listo_para_aprobacion"
    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert pasos["verificacion"]["estado"] == "completado"
    assert pasos["verificacion"]["intento"] == 1
    verif = pasos["verificacion"]["resultado"]
    assert verif["version_reglas"] == "reglas@1"
    assert verif["parametros_reglas"] == {
        "factor_ingreso_minimo": "3",
        "max_antiguedad_recibo_dias": 60,
        "tolerancia_ingreso_declarado": "0.05",
    }
    assert verif["cantidad_hallazgos"] == 14
    assert verif["por_resultado"] == {"conforme": 14, "discrepancia": 0, "no_verificable": 0}
    assert verif["excepciones_abiertas"] == 0
    assert verif["waivers_aplicados"] == []
    assert verif["por_regla"] == {regla: "conforme" for regla in REGLAS_CATALOGO}

    assert [h["regla_id"] for h in cuerpo["hallazgos"]] == list(REGLAS_CATALOGO)
    for hallazgo in cuerpo["hallazgos"]:
        assert set(hallazgo) == {
            "id",
            "regla_id",
            "version_reglas",
            "resultado",
            "explicacion",
            "referencias",
            "valores_comparados",
            "waiver_aplicado",
        }
        assert hallazgo["version_reglas"] == "reglas@1"
        assert hallazgo["resultado"] == "conforme"
        assert hallazgo["waiver_aplicado"] is False
        assert hallazgo["explicacion"]
        assert isinstance(hallazgo["valores_comparados"], dict)
        for referencia in hallazgo["referencias"]:
            assert referencia
            assert all(valor is not None for valor in referencia.values())
            assert set(referencia) <= {"documento_id", "campo", "tipo_documento"}
    assert cuerpo["excepciones"] == []
    # El Legajo queda listo para aprobación, nunca aprobado automáticamente.
    assert cuerpo["estado"] != "aprobado"

    eventos = corrida.servicios.auditoria.eventos(corrida.legajo_id)
    tipos = [evento.tipo_evento for evento in eventos]
    assert tipos.count("paso_completado") == 4
    assert "excepcion_abierta" not in tipos
    assert "waiver_aplicado" not in tipos
    evento_verif = next(
        evento
        for evento in eventos
        if evento.tipo_evento == "paso_completado"
        and evento.payload["paso"] == "verificacion"
    )
    assert evento_verif.payload["version_reglas"] == "reglas@1"
    assert evento_verif.payload["parametros_reglas"] == verif["parametros_reglas"]
    assert evento_verif.payload["por_resultado"] == verif["por_resultado"]
    assert evento_verif.payload["por_regla"] == verif["por_regla"]
    assert evento_verif.payload["excepciones_abiertas"] == 0
    assert evento_verif.payload["estado_legajo"] == "listo_para_aprobacion"
    assert evento_verif.payload["trace_id"] is None
    assert corrida.servicios.auditoria.verificar_integridad(corrida.legajo_id).valido is True

    # Un Legajo en listo_para_aprobacion no se reprocesa por API (409) y no cambia.
    with TestClient(corrida.app) as client:
        reintento = client.post(f"/api/legajos/{corrida.legajo_id}/procesar")
    assert reintento.status_code == 409
    assert reintento.json()["codigo"] == "transicion_invalida"
    assert obtener_detalle(corrida.servicios.db, corrida.legajo_id).estado.value == (
        "listo_para_aprobacion"
    )
    assert len(corrida.servicios.auditoria.eventos(corrida.legajo_id)) == len(eventos)


# ---------------------------------------------------- un defecto por regla


def _mut_r02(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "recibo", "trabajador_cuil", "20345085254"), {}


def _mut_r03(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "recibo", "trabajador_cuil", "20123456786"), {}


def _mut_r04(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "recibo", "trabajador_nombre", "Zamora Estefan"), {}


def _mut_r05(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "contrato", "ingreso_declarado", "2700000.00"), {}


def _mut_r06(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "contrato", "monto_alquiler", "900000.00"), {}


def _mut_r07(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "contrato", "fecha_fin", "2026-07-01"), {}


def _mut_r08(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "dni_dorso", "fecha_vencimiento", "2026-01-01"), {}


def _mut_r09(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return mutar_campo(gt, "recibo", "fecha_emision", "2026-04-01"), {}


def _mut_r01(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return quitar_tipo_documento(gt, "recibo_sueldo"), {}


def _mut_r10(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return gt, {"ocultar_en_ocr": frozenset({("recibo", "trabajador_cuil")})}


def _mut_r11(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return quitar_campo(gt, "recibo", "ingreso_neto"), {}


def _mut_c01(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return cambiar_documento(gt, "recibo", confianza_clasificacion="baja"), {}


def _mut_c02(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    return cambiar_documento(gt, "dni_frente", calidad="borroso"), {}


def _mut_c03(gt: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    extra: dict[str, bytes] = {}
    agregar_otro(gt, extra)
    return gt, {"archivos_extra": extra}


Mutador = Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]]
CASOS_DEFECTO: list[tuple[str, Mutador, set[str]]] = [
    (
        "R01_documento_faltante",
        _mut_r01,
        {
            "R01_paquete_completo",
            "R02_cuil_valido",
            "R03_cuil_dni_coherente",
            "R04_nombre_coherente",
            "R05_ingreso_declarado_vs_recibo",
            "R06_ingreso_minimo",
            "R09_recibo_vigente",
        },
    ),
    ("R02_cuil_invalido", _mut_r02, {"R02_cuil_valido"}),
    ("R03_cuil_dni_incoherente", _mut_r03, {"R03_cuil_dni_coherente"}),
    ("R04_nombre_incoherente", _mut_r04, {"R04_nombre_coherente"}),
    ("R05_ingreso_inflado", _mut_r05, {"R05_ingreso_declarado_vs_recibo"}),
    ("R06_ingreso_insuficiente", _mut_r06, {"R06_ingreso_minimo"}),
    ("R07_fechas_contrato", _mut_r07, {"R07_fechas_contrato"}),
    ("R08_dni_vencido", _mut_r08, {"R08_dni_vigente"}),
    ("R09_recibo_antiguo", _mut_r09, {"R09_recibo_vigente"}),
    (
        "R11_campo_faltante",
        _mut_r11,
        {
            "R11_campo_requerido_faltante",
            "R05_ingreso_declarado_vs_recibo",
            "R06_ingreso_minimo",
        },
    ),
    ("R10_confianza_baja", _mut_r10, {"R10_confianza_minima"}),
    ("C01_clasificacion_dudosa", _mut_c01, {"C01_clasificacion_dudosa"}),
    ("C02_calidad_no_legible", _mut_c02, {"C02_calidad_no_legible"}),
    ("C03_documento_otro", _mut_c03, {"C03_documento_fuera_de_paquete"}),
]


@pytest.mark.parametrize(
    ("mutador", "esperadas"),
    [pytest.param(mutador, esperadas, id=caso) for caso, mutador, esperadas in CASOS_DEFECTO],
)
def test_legajo_con_cada_tipo_de_defecto_queda_requiere_revision_con_su_regla(
    tmp_path: Path,
    mutador: Callable[[dict[str, Any]], tuple[dict[str, Any], dict[str, Any]]],
    esperadas: set[str],
) -> None:
    gt, kwargs = mutador(gt_limpio())
    corrida = _procesar(tmp_path, gt, **kwargs)
    assert corrida.respuesta.status_code == 200, corrida.respuesta.text
    cuerpo = corrida.cuerpo
    assert cuerpo["estado"] == "requiere_revision"
    assert _reglas_abiertas(cuerpo) == esperadas

    pasos = {paso["paso"]: paso for paso in cuerpo["pasos"]}
    assert pasos["verificacion"]["estado"] == "completado"
    resultado = pasos["verificacion"]["resultado"]
    assert resultado["excepciones_abiertas"] == len(esperadas)
    assert len(cuerpo["hallazgos"]) == 14
    assert len(resultado["por_regla"]) == 14

    for excepcion in cuerpo["excepciones"]:
        assert set(excepcion) == {
            "id",
            "regla_id",
            "version_reglas",
            "estado",
            "intento",
            "explicacion",
            "referencias",
            "valores_comparados",
        }
        assert excepcion["version_reglas"] == "reglas@1"
        assert excepcion["estado"] == "abierta"
        assert excepcion["intento"] == 1
        assert excepcion["explicacion"]
        assert isinstance(excepcion["valores_comparados"], dict)
        assert isinstance(excepcion["referencias"], list)

    for regla in esperadas:
        hallazgo = _hallazgos_por_regla(cuerpo)[regla]
        assert hallazgo["resultado"] in ("discrepancia", "no_verificable")
    for regla in set(REGLAS_CATALOGO) - esperadas:
        assert _hallazgos_por_regla(cuerpo)[regla]["resultado"] == "conforme"

    eventos = corrida.servicios.auditoria.eventos(corrida.legajo_id)
    assert [e.tipo_evento for e in eventos].count("excepcion_abierta") == len(esperadas)
    assert corrida.servicios.auditoria.verificar_integridad(corrida.legajo_id).valido is True


def test_r10_y_r11_no_se_reportan_dos_veces_por_el_mismo_campo(tmp_path: Path) -> None:
    gt_r10, kwargs_r10 = _mut_r10(gt_limpio())
    corrida_r10 = _procesar(tmp_path / "r10", gt_r10, **kwargs_r10)
    por_regla_r10 = _hallazgos_por_regla(corrida_r10.cuerpo)
    assert por_regla_r10["R10_confianza_minima"]["resultado"] == "discrepancia"
    assert por_regla_r10["R11_campo_requerido_faltante"]["resultado"] == "conforme"

    gt_r11, kwargs_r11 = _mut_r11(gt_limpio())
    corrida_r11 = _procesar(tmp_path / "r11", gt_r11, **kwargs_r11)
    por_regla_r11 = _hallazgos_por_regla(corrida_r11.cuerpo)
    assert por_regla_r11["R11_campo_requerido_faltante"]["resultado"] == "discrepancia"
    assert por_regla_r11["R10_confianza_minima"]["resultado"] == "conforme"
    # El valor extraído ausente aparece en el detalle con valor/confianza nulos.
    campo = next(
        campo
        for campo in corrida_r11.cuerpo["campos"]
        if campo["campo"] == "ingreso_neto"
    )
    assert campo["valor"] is None
    assert campo["confianza"] is None
    assert campo["causa_baja"] == "campo_ausente"


# ---------------------------------------------------- clave de idempotencia


def _objetos_hash() -> tuple[Documento, ClasificacionDocumento, CampoExtraido]:
    momento = datetime(2026, 7, 18, 9, 30, tzinfo=UTC)
    documento = Documento(
        id=1,
        legajo_id="legajo-x",
        nombre_original="recibo.pdf",
        tamano=100,
        sha256="a" * 64,
        tipo_archivo="pdf",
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
    campo = CampoExtraido(
        id=1,
        legajo_id="legajo-x",
        documento_id=1,
        campo="ingreso_neto",
        valor="1000000.00",
        confianza=Confianza.ALTA,
        origen=OrigenCampo.PROVEEDOR,
        creado_en=momento,
        actualizado_en=momento,
    )
    return documento, clasificacion, campo


def test_hash_de_verificacion_incluye_todas_las_entradas_y_waivers() -> None:
    from datetime import date

    documento, clasificacion, campo = _objetos_hash()
    config = ConfigReglas()
    ref = date(2026, 7, 18)
    waiver_a = WaiverActivo(
        regla_id="R06_ingreso_minimo",
        referencias=canonicalizar_referencias(
            [Referencia(documento_id=1, campo="ingreso_neto")]
        ),
    )
    waiver_b = WaiverActivo(
        regla_id="C02_calidad_no_legible",
        referencias=[Referencia(documento_id=1)],
    )

    def _hash(
        *,
        documentos: list[Documento] | None = None,
        clasificaciones: dict[int, ClasificacionDocumento] | None = None,
        campos: list[CampoExtraido] | None = None,
        fecha: date = ref,
        reglas: ConfigReglas = config,
        waivers: list[WaiverActivo] | None = None,
    ) -> str:
        return hash_entradas_verificacion(
            documentos if documentos is not None else [documento],
            clasificaciones if clasificaciones is not None else {1: clasificacion},
            campos if campos is not None else [campo],
            fecha,
            reglas,
            waivers or [],
        )

    base = _hash()
    assert len(base) == 64
    assert base == _hash()

    assert _hash(reglas=ConfigReglas(factor_ingreso_minimo=Decimal("3.00"))) == base
    assert _hash(reglas=ConfigReglas(factor_ingreso_minimo=Decimal("2.5"))) != base
    assert _hash(reglas=ConfigReglas(max_antiguedad_recibo_dias=30)) != base
    assert (
        _hash(reglas=ConfigReglas(tolerancia_ingreso_declarado=Decimal("0.10"))) != base
    )
    assert _hash(reglas=ConfigReglas(version="reglas@2")) != base
    assert _hash(fecha=date(2026, 7, 19)) != base
    assert _hash(documentos=[documento.model_copy(update={"sha256": "b" * 64})]) != base
    assert _hash(
        clasificaciones={
            1: clasificacion.model_copy(update={"confianza": Confianza.MEDIA})
        }
    ) != base
    assert _hash(campos=[campo.model_copy(update={"valor": "900000.00"})]) != base
    assert _hash(campos=[campo.model_copy(update={"confianza": Confianza.BAJA})]) != base
    assert _hash(waivers=[waiver_a]) != base
    assert _hash(waivers=[waiver_a, waiver_b]) == _hash(waivers=[waiver_b, waiver_a])
    assert _hash(waivers=[waiver_a, waiver_a]) == _hash(waivers=[waiver_a])


# ------------------------------------------- cambio de configuración/waiver


def test_cambiar_configuracion_de_reglas_cambia_el_hash_y_reejecuta_verificacion(
    tmp_path: Path,
) -> None:
    corrida = _procesar(tmp_path, gt_limpio())
    assert corrida.respuesta.status_code == 200
    cuerpo_inicial = corrida.cuerpo
    assert cuerpo_inicial["estado"] == "listo_para_aprobacion"
    pasos_iniciales = {p["paso"]: p for p in cuerpo_inicial["pasos"]}
    hash_inicial = pasos_iniciales["verificacion"]["hash_entradas"]
    llamadas_proveedor = corrida.proveedor.total_llamadas
    llamadas_ocr = corrida.ocr.total_llamadas
    eventos_iniciales = len(corrida.servicios.auditoria.eventos(corrida.legajo_id))

    procesador = _crear_procesador(
        corrida, config_reglas=ConfigReglas(factor_ingreso_minimo=Decimal("5"))
    )
    estado = procesador.reverificar(corrida.legajo_id)
    assert estado.value == "requiere_revision"
    assert corrida.proveedor.total_llamadas == llamadas_proveedor
    assert corrida.ocr.total_llamadas == llamadas_ocr

    detalle = obtener_detalle(corrida.servicios.db, corrida.legajo_id)
    assert detalle.estado.value == "requiere_revision"
    pasos = {paso.paso: paso for paso in detalle.pasos}
    verif = pasos[NombrePaso.VERIFICACION]
    assert verif.estado.value == "completado"
    assert verif.intento == 2
    assert verif.hash_entradas != hash_inicial
    assert verif.resultado is not None
    assert verif.resultado["version_reglas"] == "reglas@1"
    assert verif.resultado["parametros_reglas"]["factor_ingreso_minimo"] == "5"
    assert verif.resultado["por_regla"]["R06_ingreso_minimo"] == "discrepancia"
    assert verif.resultado["excepciones_abiertas"] == 1
    assert pasos[NombrePaso.CLASIFICACION].intento == 1
    assert pasos[NombrePaso.EXTRACCION].intento == 1

    ultimos = obtener_hallazgos_ultimo_intento(corrida.servicios.db, corrida.legajo_id)
    assert len(ultimos) == 14
    assert all(h.intento == 2 for h in ultimos)
    r06 = next(h for h in ultimos if h.regla_id == "R06_ingreso_minimo")
    assert r06.resultado is ResultadoHallazgo.DISCREPANCIA
    anteriores = obtener_hallazgos(corrida.servicios.db, corrida.legajo_id, intento=1)
    assert len(anteriores) == 14
    assert all(h.resultado is ResultadoHallazgo.CONFORME for h in anteriores)

    abiertas = obtener_excepciones_abiertas(corrida.servicios.db, corrida.legajo_id)
    assert [(e.regla_id, e.intento) for e in abiertas] == [
        ("R06_ingreso_minimo", 2)
    ]
    eventos = corrida.servicios.auditoria.eventos(corrida.legajo_id)
    assert len(eventos) > eventos_iniciales
    assert any(
        e.tipo_evento == "excepcion_abierta"
        and e.payload["regla_id"] == "R06_ingreso_minimo"
        and e.payload["intento"] == 2
        for e in eventos[eventos_iniciales:]
    )
    evento_verif = [
        e
        for e in eventos[eventos_iniciales:]
        if e.tipo_evento == "paso_completado"
        and e.payload["paso"] == "verificacion"
    ]
    assert len(evento_verif) == 1
    assert evento_verif[0].payload["parametros_reglas"]["factor_ingreso_minimo"] == "5"
    assert evento_verif[0].payload["intento"] == 2
    assert corrida.servicios.auditoria.verificar_integridad(corrida.legajo_id).valido is True

    # Re-verificar sin cambios de entradas no re-ejecuta ni agrega eventos.
    eventos_antes = len(eventos)
    estado_igual = procesador.reverificar(corrida.legajo_id)
    assert estado_igual.value == "requiere_revision"
    assert len(corrida.servicios.auditoria.eventos(corrida.legajo_id)) == eventos_antes
    assert obtener_detalle(corrida.servicios.db, corrida.legajo_id).pasos[3].intento == 2


def test_waiver_persistido_cambia_el_hash_suprime_la_excepcion_y_pasa_a_listo(
    tmp_path: Path,
) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    corrida = _procesar(tmp_path, gt)
    assert corrida.respuesta.status_code == 200
    assert corrida.cuerpo["estado"] == "requiere_revision"
    assert _reglas_abiertas(corrida.cuerpo) == {"R06_ingreso_minimo"}
    excepcion = obtener_excepciones_abiertas(corrida.servicios.db, corrida.legajo_id)[0]
    llamadas_proveedor = corrida.proveedor.total_llamadas
    eventos_iniciales = len(corrida.servicios.auditoria.eventos(corrida.legajo_id))

    waiver = crear_waiver(
        corrida.servicios.db,
        legajo_id=corrida.legajo_id,
        regla_id="R06_ingreso_minimo",
        referencias=excepcion.referencias,
        motivo="Aceptado con garante",
        operador=OPERADOR,
        momento_txt="2026-07-18T11:00:00.000000Z",
    )
    assert waiver.regla_id == "R06_ingreso_minimo"

    procesador = _crear_procesador(corrida)
    estado = procesador.reverificar(corrida.legajo_id)
    assert estado.value == "listo_para_aprobacion"
    assert corrida.proveedor.total_llamadas == llamadas_proveedor

    detalle = obtener_detalle(corrida.servicios.db, corrida.legajo_id)
    assert detalle.estado.value == "listo_para_aprobacion"
    pasos = {paso.paso: paso for paso in detalle.pasos}
    verif = pasos[NombrePaso.VERIFICACION]
    assert verif.intento == 2
    assert verif.resultado is not None
    assert verif.resultado["excepciones_abiertas"] == 0
    assert verif.resultado["waivers_aplicados"] == ["R06_ingreso_minimo"]
    assert verif.resultado["por_regla"]["R06_ingreso_minimo"] == "conforme"

    r06 = next(
        h
        for h in obtener_hallazgos_ultimo_intento(corrida.servicios.db, corrida.legajo_id)
        if h.regla_id == "R06_ingreso_minimo"
    )
    assert r06.resultado is ResultadoHallazgo.CONFORME
    assert r06.waiver_aplicado is True
    assert obtener_excepciones_abiertas(corrida.servicios.db, corrida.legajo_id) == []
    historial = obtener_excepciones(corrida.servicios.db, corrida.legajo_id)
    assert len(historial) == 1
    assert historial[0].id == excepcion.id
    assert historial[0].estado.value == "superada"
    assert historial[0].intento == 1

    eventos = corrida.servicios.auditoria.eventos(corrida.legajo_id)
    nuevos = eventos[eventos_iniciales:]
    tipos_nuevos = [e.tipo_evento for e in nuevos]
    assert "waiver_aplicado" in tipos_nuevos
    assert "excepcion_abierta" not in tipos_nuevos
    evento_waiver = next(e for e in nuevos if e.tipo_evento == "waiver_aplicado")
    assert evento_waiver.payload["regla_id"] == "R06_ingreso_minimo"
    assert evento_waiver.payload["intento"] == 2
    assert evento_waiver.payload["trace_id"] is None
    assert corrida.servicios.auditoria.verificar_integridad(corrida.legajo_id).valido is True


def test_corregir_un_campo_cambia_el_hash_y_reejecuta_verificacion(
    tmp_path: Path,
) -> None:
    corrida = _procesar(tmp_path, gt_limpio())
    assert corrida.cuerpo["estado"] == "listo_para_aprobacion"
    detalle = corrida.cuerpo
    documento_contrato = next(
        doc
        for doc in detalle["documentos"]
        if doc["clasificacion"]["tipo"] == "contrato_alquiler"
    )
    servicios = corrida.servicios
    with servicios.db.transaccion() as con:
        con.execute(
            "UPDATE campos_extraidos SET valor = ?, origen = ?, actualizado_en = ? "
            "WHERE legajo_id = ? AND documento_id = ? AND campo = 'monto_alquiler'",
            (
                "900000.00",
                OrigenCampo.CORRECCION_HUMANA.value,
                "2026-07-18T11:00:00.000000Z",
                corrida.legajo_id,
                documento_contrato["id"],
            ),
        )
    procesador = _crear_procesador(corrida)
    estado = procesador.reverificar(corrida.legajo_id)
    assert estado.value == "requiere_revision"
    actualizado = obtener_detalle(servicios.db, corrida.legajo_id)
    verif = next(p for p in actualizado.pasos if p.paso is NombrePaso.VERIFICACION)
    assert verif.intento == 2
    assert verif.resultado is not None
    assert verif.resultado["por_regla"]["R06_ingreso_minimo"] == "discrepancia"
    assert _reglas_abiertas(actualizado.model_dump(mode="json")) == {"R06_ingreso_minimo"}


# --------------------------------------------------------------- auditoría


def test_auditoria_y_logs_de_verificacion_no_contienen_valores_personales(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gt = mutar_campo(gt_limpio(), "contrato", "monto_alquiler", "900000.00")
    gt = mutar_campo(gt, "recibo", "trabajador_nombre", "Zamora Estefan")
    corrida = _procesar(tmp_path, gt)
    assert corrida.respuesta.status_code == 200
    assert corrida.cuerpo["estado"] == "requiere_revision"
    assert {"R04_nombre_coherente", "R06_ingreso_minimo"} <= _reglas_abiertas(corrida.cuerpo)

    eventos = corrida.servicios.auditoria.eventos(corrida.legajo_id)
    auditoria_json = json.dumps(
        [evento.model_dump(mode="json") for evento in eventos], ensure_ascii=False
    )
    salida = capsys.readouterr()
    logs = salida.out + salida.err
    assert "paso_completado" in logs
    assert "verificacion" in logs

    for valor_personal in (
        "Zamora",
        "Estefan",
        "20345085255",
        "20-34508525-5",
        "34508525",
        "34.508.525",
        "2476800",
        "2.476.800",
        "640000",
        "900000",
        "Av. Libertador",
        "Benítez",
        "Constructora Horizonte",
        "2026-07-22",
        "2028-08-20",
        "2030-10-25",
        "Aceptado con garante",
    ):
        assert valor_personal not in auditoria_json
        assert valor_personal not in logs

    evento_verif = next(
        e
        for e in eventos
        if e.tipo_evento == "paso_completado"
        and e.payload["paso"] == "verificacion"
    )
    assert "explicacion" not in evento_verif.payload
    assert "valores_comparados" not in evento_verif.payload
    assert evento_verif.payload["version_reglas"] == "reglas@1"
    assert "por_resultado" in evento_verif.payload

    eventos_exc = [e for e in eventos if e.tipo_evento == "excepcion_abierta"]
    assert len(eventos_exc) == len(_reglas_abiertas(corrida.cuerpo))
    for evento in eventos_exc:
        assert set(evento.payload) == {
            "excepcion_id",
            "hallazgo_id",
            "regla_id",
            "version_reglas",
            "intento",
            "resultado",
            "referencias",
            "trace_id",
        }
        for referencia in evento.payload["referencias"]:
            assert all(valor is not None for valor in referencia.values())
            assert set(referencia) <= {"documento_id", "campo", "tipo_documento"}
    assert corrida.servicios.auditoria.verificar_integridad(corrida.legajo_id).valido is True


# -------------------------------------------------------- fallo del paso


def test_fallo_de_verificacion_deja_error_procesamiento_y_el_reintento_retoma_el_paso(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import docagent.pipeline.procesador as modulo_procesador

    verificar_real = modulo_procesador.verificar
    intentos = {"n": 0}

    def verificar_que_falla_una_vez(*args: Any, **kwargs: Any) -> Any:
        intentos["n"] += 1
        if intentos["n"] == 1:
            raise RuntimeError("falla simulada de verificación con PII sintética")
        return verificar_real(*args, **kwargs)

    monkeypatch.setattr(modulo_procesador, "verificar", verificar_que_falla_una_vez)

    gt = gt_limpio()
    documentos = documentos_para_subir(gt)
    fixtures_proveedor, fixtures_ocr = fixtures_para_gt(gt)
    proveedor = ProveedorFalso(fixtures=fixtures_proveedor)
    ocr = OcrFalso(fixtures=fixtures_ocr)
    app = create_app(
        settings_de(tmp_path),
        reloj=reloj_fijo(MOMENTO_FIJO),
        proveedor=proveedor,
        ocr=ocr,
    )
    with TestClient(app) as client:
        subida = client.post(
            "/api/legajos",
            files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in documentos],
            data={"fecha_referencia": gt["fecha_referencia"]},
        )
        legajo_id = subida.json()["id"]
        fallo = client.post(f"/api/legajos/{legajo_id}/procesar")
        detalle_fallo = client.get(f"/api/legajos/{legajo_id}")
        llamadas_tras_fallo = proveedor.total_llamadas
        ocr_tras_fallo = ocr.total_llamadas
        reintento = client.post(f"/api/legajos/{legajo_id}/procesar")
        servicios = app.state.servicios
        eventos = servicios.auditoria.eventos(legajo_id)

    assert fallo.status_code == 200, fallo.text
    cuerpo_fallo = fallo.json()
    assert detalle_fallo.json() == cuerpo_fallo
    assert cuerpo_fallo["estado"] == "error_procesamiento"
    pasos_fallo = {paso["paso"]: paso for paso in cuerpo_fallo["pasos"]}
    assert pasos_fallo["clasificacion"]["estado"] == "completado"
    assert pasos_fallo["extraccion"]["estado"] == "completado"
    assert pasos_fallo["verificacion"]["estado"] == "fallido"
    assert pasos_fallo["verificacion"]["intento"] == 1
    assert pasos_fallo["verificacion"]["resultado"] is None
    assert pasos_fallo["verificacion"]["error"] == {
        "codigo": "error_interno_paso",
        "mensaje": "El Paso falló por un error interno.",
        "transitorio": False,
        "cobro_confirmado": False,
    }
    assert cuerpo_fallo["hallazgos"] == []
    assert cuerpo_fallo["excepciones"] == []
    assert llamadas_tras_fallo == 8  # 4 Clasificación + 4 Extracción
    assert ocr_tras_fallo == 4

    assert reintento.status_code == 200, reintento.text
    cuerpo_ok = reintento.json()
    assert cuerpo_ok["estado"] == "listo_para_aprobacion"
    pasos_ok = {paso["paso"]: paso for paso in cuerpo_ok["pasos"]}
    assert pasos_ok["clasificacion"]["intento"] == 1
    assert pasos_ok["extraccion"]["intento"] == 1
    assert pasos_ok["verificacion"]["estado"] == "completado"
    assert pasos_ok["verificacion"]["intento"] == 2
    assert pasos_ok["verificacion"]["error"] is None
    assert len(cuerpo_ok["hallazgos"]) == 14
    assert all(h["resultado"] == "conforme" for h in cuerpo_ok["hallazgos"])
    assert proveedor.total_llamadas == 8
    assert ocr.total_llamadas == 4
    fallidos = [e for e in eventos if e.tipo_evento == "paso_fallido"]
    assert len(fallidos) == 1
    assert fallidos[0].payload["paso"] == "verificacion"
    assert fallidos[0].payload["error"]["codigo"] == "error_interno_paso"
    assert "PII sintética" not in json.dumps(
        [e.model_dump(mode="json") for e in eventos], ensure_ascii=False
    )
    assert servicios.auditoria.verificar_integridad(legajo_id).valido is True
