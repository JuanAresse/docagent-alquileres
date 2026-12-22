"""Tests puros del Verificador ``reglas@1``: reglas, fronteras, normalización, waivers."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from docagent.dominio import (
    CalidadDocumento,
    CausaConfianzaBaja,
    Confianza,
    OrigenHallazgo,
    ResultadoHallazgo,
    TipoDocumento,
)
from docagent.verificacion.config import ConfigReglas
from docagent.verificacion.modelos import (
    CampoHecho,
    DocumentoHecho,
    Hallazgo,
    Hechos,
    Referencia,
    WaiverActivo,
    canonicalizar_referencias,
    clave_referencias,
    normalizar_referencias,
    referencias_desde_json,
    serializar_referencias,
)
from docagent.verificacion.verificador import (
    C01,
    C02,
    C03,
    R01,
    R02,
    R03,
    R04,
    R05,
    R06,
    R07,
    R08,
    R09,
    R10,
    R11,
    REGLAS_CATALOGO,
    REGLAS_SIN_WAIVER,
    admiten_waiver,
    cuil_valido,
    normalizar_nombre_tokens,
    verificar,
)

FECHA_REF = date(2026, 7, 18)
CONFIG = ConfigReglas()


def _campo(
    valor: str | None = "x",
    *,
    confianza: Confianza | None = Confianza.ALTA,
    causa_baja: CausaConfianzaBaja | None = None,
    candidatos: dict[str, str] | None = None,
) -> CampoHecho:
    return CampoHecho(
        valor=valor,
        confianza=confianza,
        causa_baja=causa_baja,
        candidatos=candidatos,
    )


def hechos_limpios() -> Hechos:
    """Legajo sintético limpio con un DNI, un recibo y un contrato."""
    dni = DocumentoHecho(
        id=1,
        tipo=TipoDocumento.DNI,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
        campos={
            "numero_dni": _campo("34508525"),
            "apellidos": _campo("Zamora"),
            "nombres": _campo("Esteban"),
            "fecha_vencimiento": _campo("2030-10-25"),
        },
    )
    recibo = DocumentoHecho(
        id=2,
        tipo=TipoDocumento.RECIBO_SUELDO,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
        campos={
            "empleador": _campo("Constructora Horizonte Andino S.A."),
            "trabajador_nombre": _campo("Zamora Esteban"),
            "trabajador_cuil": _campo("20345085255"),
            "fecha_ingreso": _campo("2024-08-16"),
            "fecha_emision": _campo("2026-07-10"),
            "ingreso_neto": _campo("2476800.00"),
        },
    )
    contrato = DocumentoHecho(
        id=3,
        tipo=TipoDocumento.CONTRATO_ALQUILER,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
        campos={
            "locador_nombre": _campo("Benítez Nicolás"),
            "locatario_nombre": _campo("Zamora Esteban"),
            "inmueble_domicilio": _campo("Av. Libertador 2450"),
            "monto_alquiler": _campo("640000.00"),
            "moneda": _campo("ARS"),
            "fecha_inicio": _campo("2026-07-22"),
            "fecha_fin": _campo("2028-08-20"),
            "fecha_firma": _campo("2026-07-04"),
            "ingreso_declarado": _campo("2476800.00"),
        },
    )
    return Hechos(documentos=[dni, recibo, contrato])


def _reemplazar_doc(hechos: Hechos, doc_id: int, **cambios: Any) -> Hechos:
    return Hechos(
        documentos=[
            doc.model_copy(update=cambios) if doc.id == doc_id else doc
            for doc in hechos.documentos
        ]
    )


def _modificar_campo(hechos: Hechos, doc_id: int, campo: str, **cambios: Any) -> Hechos:
    for doc in hechos.documentos:
        if doc.id == doc_id:
            campos = dict(doc.campos)
            campos[campo] = campos.get(campo, CampoHecho()).model_copy(update=cambios)
            return _reemplazar_doc(hechos, doc_id, campos=campos)
    raise AssertionError(f"documento {doc_id} inexistente")


def _quitar_campo(hechos: Hechos, doc_id: int, campo: str) -> Hechos:
    for doc in hechos.documentos:
        if doc.id == doc_id:
            campos = dict(doc.campos)
            del campos[campo]
            return _reemplazar_doc(hechos, doc_id, campos=campos)
    raise AssertionError(f"documento {doc_id} inexistente")


def _sin_documento(hechos: Hechos, doc_id: int) -> Hechos:
    return Hechos(documentos=[doc for doc in hechos.documentos if doc.id != doc_id])


def _agregar_documento(hechos: Hechos, documento: DocumentoHecho) -> Hechos:
    return Hechos(documentos=[*hechos.documentos, documento])


def _verificar(
    hechos: Hechos,
    *,
    config: ConfigReglas = CONFIG,
    fecha: date = FECHA_REF,
    waivers: list[WaiverActivo] | None = None,
) -> dict[str, Hallazgo]:
    resultado = verificar(hechos, config, fecha, waivers or [])
    return {hallazgo.regla_id: hallazgo for hallazgo in resultado}


def _uno(
    hechos: Hechos,
    regla_id: str,
    *,
    config: ConfigReglas = CONFIG,
    fecha: date = FECHA_REF,
) -> Hallazgo:
    return _verificar(hechos, config=config, fecha=fecha)[regla_id]


def test_verificador_devuelve_un_hallazgo_por_regla_en_orden_de_catalogo() -> None:
    hallazgos = verificar(hechos_limpios(), CONFIG, FECHA_REF)

    assert [h.regla_id for h in hallazgos] == list(REGLAS_CATALOGO)
    assert [h.regla_id for h in hallazgos] == [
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
    ]
    assert len(hallazgos) == 14
    assert all(h.version_reglas == "reglas@1" for h in hallazgos)
    assert all(h.resultado is ResultadoHallazgo.CONFORME for h in hallazgos)
    assert all(h.waiver_aplicado is False for h in hallazgos)
    assert all(h.explicacion for h in hallazgos)
    for regla in (C01, C02, C03):
        assert _uno(hechos_limpios(), regla).origen is OrigenHallazgo.CLASIFICACION
    for regla in (R01, R02, R11):
        assert _uno(hechos_limpios(), regla).origen is OrigenHallazgo.VERIFICACION
    # Determinismo: dos corridas producen exactamente lo mismo.
    assert verificar(hechos_limpios(), CONFIG, FECHA_REF) == hallazgos


def test_hechos_vacios_no_lanzan_excepciones_y_degradan_a_no_verificable() -> None:
    resultado = verificar(Hechos(), CONFIG, FECHA_REF)
    por_regla = {h.regla_id: h for h in resultado}

    assert len(resultado) == 14
    assert por_regla[R01].resultado is ResultadoHallazgo.DISCREPANCIA
    assert {r.tipo_documento for r in por_regla[R01].referencias} == {
        TipoDocumento.DNI,
        TipoDocumento.RECIBO_SUELDO,
        TipoDocumento.CONTRATO_ALQUILER,
    }
    for regla in (R02, R03, R04, R05, R06, R07, R08, R09):
        assert por_regla[regla].resultado is ResultadoHallazgo.NO_VERIFICABLE
        assert por_regla[regla].referencias
    for regla in (R10, R11, C01, C02, C03):
        assert por_regla[regla].resultado is ResultadoHallazgo.CONFORME


# ----------------------------------------------------------- R01 paquete


def test_r01_conforme_si_hay_al_menos_un_legible_de_cada_tipo() -> None:
    hallazgo = _uno(hechos_limpios(), R01)
    assert hallazgo.resultado is ResultadoHallazgo.CONFORME
    assert hallazgo.valores_comparados["tipos_faltantes"] == []


def test_r01_discrepancia_si_falta_un_tipo_legible_y_referencia_el_tipo() -> None:
    sin_recibo = _sin_documento(hechos_limpios(), 2)
    hallazgo = _uno(sin_recibo, R01)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(tipo_documento=TipoDocumento.RECIBO_SUELDO)]
    assert hallazgo.valores_comparados["tipos_faltantes"] == ["recibo_sueldo"]
    assert "recibo de sueldo" in hallazgo.explicacion

    dni_borroso = _reemplazar_doc(hechos_limpios(), 1, calidad=CalidadDocumento.BORROSO)
    hallazgo_dni = _uno(dni_borroso, R01)
    assert hallazgo_dni.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo_dni.referencias == [Referencia(tipo_documento=TipoDocumento.DNI)]
    assert _uno(dni_borroso, C02).resultado is ResultadoHallazgo.DISCREPANCIA


# --------------------------------------------------------------- R02/R03


@pytest.mark.parametrize(
    ("cuil", "esperado"),
    [
        ("20345085255", True),
        ("20123456786", True),
        ("20345085254", False),
        ("20345085250", False),
        ("2034508525", False),
        ("2034508525a", False),
        ("", False),
    ],
)
def test_cuil_valido_algoritmo_modulo_11(cuil: str, esperado: bool) -> None:
    assert cuil_valido(cuil) is esperado


def test_r02_conforme_discrepancia_y_no_verificable() -> None:
    assert _uno(hechos_limpios(), R02).resultado is ResultadoHallazgo.CONFORME

    invalido = _modificar_campo(hechos_limpios(), 2, "trabajador_cuil", valor="20345085254")
    discrepancia = _uno(invalido, R02)
    assert discrepancia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia.referencias == [Referencia(documento_id=2, campo="trabajador_cuil")]
    assert discrepancia.valores_comparados["valido"] is False
    assert discrepancia.valores_comparados["motivo"] == "digito_verificador_invalido"

    formato = _modificar_campo(hechos_limpios(), 2, "trabajador_cuil", valor="123")
    assert _uno(formato, R02).resultado is ResultadoHallazgo.DISCREPANCIA
    assert _uno(formato, R02).valores_comparados["motivo"] == "formato_invalido"

    ausente = _quitar_campo(hechos_limpios(), 2, "trabajador_cuil")
    no_verificable = _uno(ausente, R02)
    assert no_verificable.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert no_verificable.referencias == [Referencia(documento_id=2, campo="trabajador_cuil")]

    sin_recibo = _sin_documento(hechos_limpios(), 2)
    assert _uno(sin_recibo, R02).resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert _uno(sin_recibo, R02).referencias == [
        Referencia(tipo_documento=TipoDocumento.RECIBO_SUELDO)
    ]


def test_r03_coherente_discrepante_y_no_verificable() -> None:
    assert _uno(hechos_limpios(), R03).resultado is ResultadoHallazgo.CONFORME

    # Un DV inválido no cambia los 8 dígitos centrales: R03 sigue conforme.
    dv_invalido = _modificar_campo(hechos_limpios(), 2, "trabajador_cuil", valor="20345085254")
    assert _uno(dv_invalido, R02).resultado is ResultadoHallazgo.DISCREPANCIA
    assert _uno(dv_invalido, R03).resultado is ResultadoHallazgo.CONFORME

    otro_dni = _modificar_campo(hechos_limpios(), 1, "numero_dni", valor="12345678")
    discrepancia = _uno(otro_dni, R03)
    assert discrepancia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia.referencias == canonicalizar_referencias(
        [
            Referencia(documento_id=2, campo="trabajador_cuil"),
            Referencia(documento_id=1, campo="numero_dni"),
        ]
    )
    assert discrepancia.valores_comparados["digitos_centrales_cuil"] == "34508525"

    sin_dni = _sin_documento(hechos_limpios(), 1)
    no_verificable = _uno(sin_dni, R03)
    assert no_verificable.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert Referencia(tipo_documento=TipoDocumento.DNI) in no_verificable.referencias

    formato = _modificar_campo(hechos_limpios(), 2, "trabajador_cuil", valor="123")
    assert _uno(formato, R03).resultado is ResultadoHallazgo.NO_VERIFICABLE


# ----------------------------------------------------------------- R04


def test_r04_normaliza_mayusculas_acentos_espacios_y_orden_de_tokens() -> None:
    assert normalizar_nombre_tokens("  Pérez   JUAN  ") == {"perez", "juan"}
    assert normalizar_nombre_tokens("Juan Pérez") == normalizar_nombre_tokens("PÉREZ, juan")

    hechos = _modificar_campo(hechos_limpios(), 1, "apellidos", valor="PÉREZ")
    hechos = _modificar_campo(hechos, 1, "nombres", valor="Juan   Carlos")
    hechos = _modificar_campo(hechos, 2, "trabajador_nombre", valor="carlos juan perez")
    hechos = _modificar_campo(hechos, 3, "locatario_nombre", valor="PÉREZ, JUAN CARLOS")
    hallazgo = _uno(hechos, R04)
    assert hallazgo.resultado is ResultadoHallazgo.CONFORME
    assert hallazgo.valores_comparados["dni"] == ["carlos", "juan", "perez"]


def test_r04_discrepancia_por_nombre_distinto_y_no_verificable_si_falta_dato() -> None:
    distinto = _modificar_campo(hechos_limpios(), 2, "trabajador_nombre", valor="Zamora Estefan")
    discrepancia = _uno(distinto, R04)
    assert discrepancia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia.valores_comparados["trabajador_nombre"] == ["estefan", "zamora"]

    distinto_contrato = _modificar_campo(
        hechos_limpios(), 3, "locatario_nombre", valor="Otra Persona"
    )
    assert _uno(distinto_contrato, R04).resultado is ResultadoHallazgo.DISCREPANCIA

    sin_apellidos = _quitar_campo(hechos_limpios(), 1, "apellidos")
    no_verificable = _uno(sin_apellidos, R04)
    assert no_verificable.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert Referencia(documento_id=1, campo="apellidos") in no_verificable.referencias

    sin_dni = _sin_documento(hechos_limpios(), 1)
    assert _uno(sin_dni, R04).resultado is ResultadoHallazgo.NO_VERIFICABLE


# --------------------------------------------------------------- R05/R06


def _hechos_ingreso(neto: str, declarado: str, monto: str = "640000.00") -> Hechos:
    hechos = _modificar_campo(hechos_limpios(), 2, "ingreso_neto", valor=neto)
    hechos = _modificar_campo(hechos, 3, "ingreso_declarado", valor=declarado)
    return _modificar_campo(hechos, 3, "monto_alquiler", valor=monto)


def test_r05_tolerancia_exacta_es_conforme_y_un_centavo_mas_es_discrepancia() -> None:
    exacto = _uno(_hechos_ingreso("1000000.00", "1050000.00"), R05)
    assert exacto.resultado is ResultadoHallazgo.CONFORME
    assert exacto.valores_comparados["diferencia"] == "50000"
    assert exacto.valores_comparados["diferencia_maxima"] == "50000"

    excedido = _uno(_hechos_ingreso("1000000.00", "1050000.01"), R05)
    assert excedido.resultado is ResultadoHallazgo.DISCREPANCIA
    assert excedido.valores_comparados["diferencia"] == "50000.01"

    infradeclarado = _uno(_hechos_ingreso("1000000.00", "950000.00"), R05)
    assert infradeclarado.resultado is ResultadoHallazgo.CONFORME


def test_r05_ingreso_neto_cero_o_negativo_es_no_verificable() -> None:
    for neto in ("0.00", "-10.00"):
        hallazgo = _uno(_hechos_ingreso(neto, "0.00"), R05)
        assert hallazgo.resultado is ResultadoHallazgo.NO_VERIFICABLE
        assert hallazgo.referencias == [Referencia(documento_id=2, campo="ingreso_neto")]

    faltante = _quitar_campo(hechos_limpios(), 3, "ingreso_declarado")
    assert _uno(faltante, R05).resultado is ResultadoHallazgo.NO_VERIFICABLE

    sin_neto = _quitar_campo(hechos_limpios(), 2, "ingreso_neto")
    assert _uno(sin_neto, R05).resultado is ResultadoHallazgo.NO_VERIFICABLE


def test_r05_usa_la_tolerancia_configurada() -> None:
    hechos = _hechos_ingreso("1000000.00", "1100000.00")
    assert _uno(hechos, R05, config=ConfigReglas()).resultado is ResultadoHallazgo.DISCREPANCIA
    tolerante = ConfigReglas(tolerancia_ingreso_declarado=Decimal("0.10"))
    assert _uno(hechos, R05, config=tolerante).resultado is ResultadoHallazgo.CONFORME


def test_r06_frontera_3x_exacto_conforme_y_3x_menos_un_centavo_discrepancia() -> None:
    exacto = _uno(_hechos_ingreso("1920000.00", "1920000.00", monto="640000.00"), R06)
    assert exacto.resultado is ResultadoHallazgo.CONFORME
    assert exacto.valores_comparados["ingreso_minimo_requerido"] == "1920000"
    assert exacto.valores_comparados["factor"] == "3"

    un_centavo_menos = _uno(_hechos_ingreso("1919999.99", "1919999.99"), R06)
    assert un_centavo_menos.resultado is ResultadoHallazgo.DISCREPANCIA


def test_r06_moneda_distinta_de_ars_es_no_verificable_y_faltantes_tambien() -> None:
    usd = _modificar_campo(hechos_limpios(), 3, "moneda", valor="USD")
    hallazgo = _uno(usd, R06)
    assert hallazgo.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert hallazgo.referencias == [Referencia(documento_id=3, campo="moneda")]
    assert "USD" in hallazgo.explicacion

    faltante = _quitar_campo(hechos_limpios(), 3, "monto_alquiler")
    assert _uno(faltante, R06).resultado is ResultadoHallazgo.NO_VERIFICABLE

    sin_contrato = _sin_documento(hechos_limpios(), 3)
    assert _uno(sin_contrato, R06).resultado is ResultadoHallazgo.NO_VERIFICABLE


def test_r06_usa_el_factor_configurado() -> None:
    hechos = _hechos_ingreso("1280000.00", "1280000.00", monto="640000.00")
    assert _uno(hechos, R06).resultado is ResultadoHallazgo.DISCREPANCIA
    config = ConfigReglas(factor_ingreso_minimo=Decimal("2"))
    assert _uno(hechos, R06, config=config).resultado is ResultadoHallazgo.CONFORME


# ----------------------------------------------------------------- R07


def _hechos_fechas_contrato(
    inicio: str = "2026-07-22",
    fin: str = "2028-08-20",
    firma: str = "2026-07-04",
) -> Hechos:
    hechos = _modificar_campo(hechos_limpios(), 3, "fecha_inicio", valor=inicio)
    hechos = _modificar_campo(hechos, 3, "fecha_fin", valor=fin)
    return _modificar_campo(hechos, 3, "fecha_firma", valor=firma)


def test_r07_fronteras_fechas_iguales_y_fin_igual_a_referencia() -> None:
    assert _uno(_hechos_fechas_contrato(), R07).resultado is ResultadoHallazgo.CONFORME

    inicio_igual_fin = _uno(_hechos_fechas_contrato(fin="2026-07-22"), R07)
    assert inicio_igual_fin.resultado is ResultadoHallazgo.DISCREPANCIA
    assert inicio_igual_fin.valores_comparados["inicio_antes_de_fin"] is False

    firma_igual_inicio = _uno(_hechos_fechas_contrato(firma="2026-07-22"), R07)
    assert firma_igual_inicio.resultado is ResultadoHallazgo.CONFORME

    firma_posterior = _uno(_hechos_fechas_contrato(firma="2026-07-23"), R07)
    assert firma_posterior.resultado is ResultadoHallazgo.DISCREPANCIA
    assert firma_posterior.valores_comparados["firma_no_posterior_a_inicio"] is False

    fin_igual_referencia = _uno(_hechos_fechas_contrato(fin=FECHA_REF.isoformat()), R07)
    assert fin_igual_referencia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert fin_igual_referencia.valores_comparados["fin_posterior_a_referencia"] is False

    fin_antes_inicio = _uno(_hechos_fechas_contrato(fin="2026-07-01"), R07)
    assert fin_antes_inicio.resultado is ResultadoHallazgo.DISCREPANCIA
    assert "inicio" in fin_antes_inicio.explicacion


def test_r07_no_verificable_si_falta_contrato_o_fecha() -> None:
    faltante = _quitar_campo(hechos_limpios(), 3, "fecha_firma")
    hallazgo = _uno(faltante, R07)
    assert hallazgo.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert hallazgo.referencias == [Referencia(documento_id=3, campo="fecha_firma")]

    sin_contrato = _sin_documento(hechos_limpios(), 3)
    assert _uno(sin_contrato, R07).resultado is ResultadoHallazgo.NO_VERIFICABLE

    invalida = _modificar_campo(hechos_limpios(), 3, "fecha_inicio", valor="no-es-fecha")
    assert _uno(invalida, R07).resultado is ResultadoHallazgo.NO_VERIFICABLE


# --------------------------------------------------------------- R08/R09


def test_r08_vencimiento_igual_a_referencia_es_conforme_y_anterior_discrepancia() -> None:
    igual = _modificar_campo(
        hechos_limpios(), 1, "fecha_vencimiento", valor=FECHA_REF.isoformat()
    )
    assert _uno(igual, R08).resultado is ResultadoHallazgo.CONFORME

    vencido = _modificar_campo(hechos_limpios(), 1, "fecha_vencimiento", valor="2026-07-17")
    discrepancia = _uno(vencido, R08)
    assert discrepancia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia.referencias == [Referencia(documento_id=1, campo="fecha_vencimiento")]

    faltante = _quitar_campo(hechos_limpios(), 1, "fecha_vencimiento")
    assert _uno(faltante, R08).resultado is ResultadoHallazgo.NO_VERIFICABLE

    sin_dni = _sin_documento(hechos_limpios(), 1)
    no_verificable = _uno(sin_dni, R08)
    assert no_verificable.resultado is ResultadoHallazgo.NO_VERIFICABLE
    assert no_verificable.referencias == [Referencia(tipo_documento=TipoDocumento.DNI)]


def test_r09_fronteras_60_dias_emision_e_ingreso() -> None:
    # Referencia 2026-07-18: 60 días antes es 2026-05-19; 61 días es 2026-05-18.
    a_60 = _modificar_campo(hechos_limpios(), 2, "fecha_emision", valor="2026-05-19")
    assert _uno(a_60, R09).resultado is ResultadoHallazgo.CONFORME
    assert _uno(a_60, R09).valores_comparados["antiguedad_dias"] == 60

    a_61 = _modificar_campo(hechos_limpios(), 2, "fecha_emision", valor="2026-05-18")
    discrepancia = _uno(a_61, R09)
    assert discrepancia.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia.valores_comparados["antiguedad_dias"] == 61
    assert discrepancia.valores_comparados["antiguedad_valida"] is False

    emision_hoy = _modificar_campo(
        hechos_limpios(), 2, "fecha_emision", valor=FECHA_REF.isoformat()
    )
    emision_hoy = _modificar_campo(emision_hoy, 2, "fecha_ingreso", valor=FECHA_REF.isoformat())
    assert _uno(emision_hoy, R09).resultado is ResultadoHallazgo.CONFORME

    posterior = _modificar_campo(hechos_limpios(), 2, "fecha_emision", valor="2026-07-19")
    assert _uno(posterior, R09).resultado is ResultadoHallazgo.DISCREPANCIA

    ingreso_igual_emision = _modificar_campo(
        hechos_limpios(), 2, "fecha_ingreso", valor="2026-07-10"
    )
    assert _uno(ingreso_igual_emision, R09).resultado is ResultadoHallazgo.CONFORME

    ingreso_posterior = _modificar_campo(
        hechos_limpios(), 2, "fecha_ingreso", valor="2026-07-11"
    )
    discrepancia_ingreso = _uno(ingreso_posterior, R09)
    assert discrepancia_ingreso.resultado is ResultadoHallazgo.DISCREPANCIA
    assert discrepancia_ingreso.valores_comparados["ingreso_no_posterior_a_emision"] is False


def test_r09_no_verificable_si_falta_dato_y_usa_antiguedad_configurada() -> None:
    faltante = _quitar_campo(hechos_limpios(), 2, "fecha_ingreso")
    assert _uno(faltante, R09).resultado is ResultadoHallazgo.NO_VERIFICABLE

    sin_recibo = _sin_documento(hechos_limpios(), 2)
    assert _uno(sin_recibo, R09).resultado is ResultadoHallazgo.NO_VERIFICABLE

    config = ConfigReglas(max_antiguedad_recibo_dias=5)
    # La emisión 2026-07-10 tiene 8 días de antigüedad respecto de 2026-07-18.
    hallazgo = _uno(hechos_limpios(), R09, config=config)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.valores_comparados["max_antiguedad_recibo_dias"] == 5


# --------------------------------------------------------------- R10/R11


def test_r10_confianza_baja_en_requerido_discrepancia_con_candidatos_y_causa() -> None:
    hechos = _modificar_campo(
        hechos_limpios(),
        2,
        "fecha_emision",
        confianza=Confianza.BAJA,
        causa_baja=CausaConfianzaBaja.DISCREPANCIA_FUENTES,
        candidatos={"proveedor": "2026-07-10", "ocr": "2026-07-11"},
    )
    hallazgo = _uno(hechos, R10)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(documento_id=2, campo="fecha_emision")]
    violacion = hallazgo.valores_comparados["campos_confianza_baja"][0]
    assert violacion["causa"] == "discrepancia_fuentes"
    assert violacion["candidatos"] == {"proveedor": "2026-07-10", "ocr": "2026-07-11"}
    assert "discrepancia entre fuentes" in hallazgo.explicacion


def test_r10_acepta_confianza_media_e_ignora_opcionales_y_ausentes() -> None:
    media = _modificar_campo(hechos_limpios(), 2, "empleador", confianza=Confianza.MEDIA)
    assert _uno(media, R10).resultado is ResultadoHallazgo.CONFORME

    opcional_baja = _modificar_campo(
        hechos_limpios(),
        3,
        "locador_nombre",
        confianza=Confianza.BAJA,
    )
    # locador_nombre es requerido; usamos un campo opcional del DNI.
    opcional = _modificar_campo(hechos_limpios(), 1, "domicilio", valor="Calle 1")
    opcional = _modificar_campo(
        opcional,
        1,
        "domicilio",
        confianza=Confianza.BAJA,
        causa_baja=CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE,
    )
    assert _uno(opcional, R10).resultado is ResultadoHallazgo.CONFORME
    assert _uno(opcional_baja, R10).resultado is ResultadoHallazgo.DISCREPANCIA

    # Ausente (valor None) no lo reporta R10: lo cubre R11.
    ausente = _modificar_campo(
        hechos_limpios(),
        2,
        "trabajador_cuil",
        valor=None,
        confianza=None,
        causa_baja=CausaConfianzaBaja.CAMPO_AUSENTE,
    )
    assert _uno(ausente, R10).resultado is ResultadoHallazgo.CONFORME
    r11 = _uno(ausente, R11)
    assert r11.resultado is ResultadoHallazgo.DISCREPANCIA
    assert r11.referencias == [Referencia(documento_id=2, campo="trabajador_cuil")]


def test_r11_detecta_campos_requeridos_ausentes_por_tipo_y_no_opcionales() -> None:
    faltante = _quitar_campo(hechos_limpios(), 3, "moneda")
    hallazgo = _uno(faltante, R11)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(documento_id=3, campo="moneda")]
    assert hallazgo.valores_comparados["campos_faltantes"] == [
        {"tipo_documento": "contrato_alquiler", "campo": "moneda"}
    ]

    # fecha_nacimiento y domicilio son opcionales y no están en los hechos limpios.
    assert _uno(hechos_limpios(), R11).resultado is ResultadoHallazgo.CONFORME


def test_r11_agrupa_campos_del_dni_repartidos_entre_frente_y_dorso() -> None:
    limpio = hechos_limpios()
    docs = [
        doc.model_copy(
            update={
                "campos": {
                    k: v
                    for k, v in doc.campos.items()
                    if k != "fecha_vencimiento"
                }
            }
        )
        if doc.id == 1
        else doc
        for doc in limpio.documentos
    ]
    dorso = DocumentoHecho(
        id=4,
        tipo=TipoDocumento.DNI,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
        campos={"fecha_vencimiento": _campo("2030-10-25")},
    )
    hechos = Hechos(documentos=[*docs, dorso])
    assert _uno(hechos, R01).resultado is ResultadoHallazgo.CONFORME
    assert _uno(hechos, R11).resultado is ResultadoHallazgo.CONFORME
    assert _uno(hechos, R10).resultado is ResultadoHallazgo.CONFORME

    # Si el campo falta en ambos documentos del DNI, R11 lo reporta sin documento_id.
    sin_vencimiento = Hechos(
        documentos=[
            doc.model_copy(
                update={
                    "campos": {
                        k: v
                        for k, v in doc.campos.items()
                        if k != "fecha_vencimiento"
                    }
                }
            )
            for doc in hechos.documentos
        ]
    )
    r11 = _uno(sin_vencimiento, R11)
    assert r11.resultado is ResultadoHallazgo.DISCREPANCIA
    assert r11.referencias == [Referencia(campo="fecha_vencimiento")]
    # R08 no verificable por falta de vencimiento.
    assert _uno(sin_vencimiento, R08).resultado is ResultadoHallazgo.NO_VERIFICABLE


def test_r11_no_reclama_campos_de_un_tipo_cuyo_documento_no_existe() -> None:
    sin_recibo = _sin_documento(hechos_limpios(), 2)
    hallazgo = _uno(sin_recibo, R11)
    assert hallazgo.resultado is ResultadoHallazgo.CONFORME


# --------------------------------------------------------------- C01-C03


def test_c01_clasificacion_dudosa() -> None:
    hechos = _reemplazar_doc(hechos_limpios(), 2, confianza_clasificacion=Confianza.BAJA)
    hallazgo = _uno(hechos, C01)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(documento_id=2)]
    assert hallazgo.valores_comparados["documentos_confianza_baja"] == [
        {"documento_id": 2, "tipo_documento": "recibo_sueldo"}
    ]
    # Se permite confianza media.
    media = _reemplazar_doc(hechos_limpios(), 2, confianza_clasificacion=Confianza.MEDIA)
    assert _uno(media, C01).resultado is ResultadoHallazgo.CONFORME


def test_c02_calidad_no_legible_referencia_documento() -> None:
    hechos = _reemplazar_doc(hechos_limpios(), 1, calidad=CalidadDocumento.ROTADO)
    hallazgo = _uno(hechos, C02)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(documento_id=1)]
    assert hallazgo.valores_comparados["documentos_no_legibles"] == [
        {"documento_id": 1, "tipo_documento": "dni", "calidad": "rotado"}
    ]
    assert "rotado" in hallazgo.explicacion


def test_c03_documento_otro_fuera_de_paquete() -> None:
    otro = DocumentoHecho(
        id=4,
        tipo=TipoDocumento.OTRO,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
    )
    hechos = _agregar_documento(hechos_limpios(), otro)
    hallazgo = _uno(hechos, C03)
    assert hallazgo.resultado is ResultadoHallazgo.DISCREPANCIA
    assert hallazgo.referencias == [Referencia(documento_id=4)]
    assert _uno(hechos, R01).resultado is ResultadoHallazgo.CONFORME
    assert _uno(hechos, C01).resultado is ResultadoHallazgo.CONFORME
    assert _uno(hechos, C02).resultado is ResultadoHallazgo.CONFORME


# --------------------------------------------------------------- waivers


def _waiver(regla_id: str, referencias: list[Referencia]) -> WaiverActivo:
    return WaiverActivo(regla_id=regla_id, referencias=referencias)


@pytest.mark.parametrize(
    ("regla_id", "mutador"),
    [
        (R06, lambda h: _hechos_ingreso("1000000.00", "1000000.00", monto="640000.00")),
        (
            R04,
            lambda h: _modificar_campo(h, 2, "trabajador_nombre", valor="Zamora Estefan"),
        ),
        (C02, lambda h: _reemplazar_doc(h, 1, calidad=CalidadDocumento.BORROSO)),
        (
            C03,
            lambda h: _agregar_documento(
                h,
                DocumentoHecho(
                    id=4,
                    tipo=TipoDocumento.OTRO,
                    calidad=CalidadDocumento.LEGIBLE,
                    confianza_clasificacion=Confianza.ALTA,
                ),
            ),
        ),
    ],
)
def test_waiver_suprime_el_resultado_no_conforme_de_reglas_que_lo_admiten(
    regla_id: str, mutador: Any
) -> None:
    hechos = mutador(hechos_limpios())
    sin_waiver = _uno(hechos, regla_id)
    assert sin_waiver.resultado is ResultadoHallazgo.DISCREPANCIA

    waiver = _waiver(regla_id, sin_waiver.referencias)
    con_waiver = _verificar(hechos, waivers=[waiver])[regla_id]
    assert con_waiver.resultado is ResultadoHallazgo.CONFORME
    assert con_waiver.waiver_aplicado is True
    assert "waiver" in con_waiver.explicacion.lower()
    # Las demás reglas no se alteran.
    assert _verificar(hechos, waivers=[waiver])[R01] == _verificar(hechos)[R01]


def test_waiver_tambien_suprime_no_verificable_de_regla_admitida() -> None:
    hechos = _quitar_campo(hechos_limpios(), 2, "trabajador_cuil")
    sin_waiver = _uno(hechos, R02)
    assert sin_waiver.resultado is ResultadoHallazgo.NO_VERIFICABLE

    waiver = _waiver(R02, sin_waiver.referencias)
    con_waiver = _verificar(hechos, waivers=[waiver])[R02]
    assert con_waiver.resultado is ResultadoHallazgo.CONFORME
    assert con_waiver.waiver_aplicado is True


def test_waiver_match_es_por_regla_y_referencias_canonicas() -> None:
    hechos = _hechos_ingreso("1000000.00", "1000000.00", monto="640000.00")
    discrepancia = _uno(hechos, R06)
    refs = discrepancia.referencias
    assert len(refs) == 3

    # Mismo conjunto de referencias en otro orden y con duplicados: aplica.
    waiver = _waiver(R06, [refs[2], refs[0], refs[1], refs[0]])
    assert _verificar(hechos, waivers=[waiver])[R06].waiver_aplicado is True

    # Distinta regla o distintas referencias: no aplica.
    otra_regla = _waiver(R05, refs)
    assert _verificar(hechos, waivers=[otra_regla])[R06].resultado is ResultadoHallazgo.DISCREPANCIA
    otras_refs = _waiver(R06, [Referencia(documento_id=2, campo="ingreso_neto")])
    assert _verificar(hechos, waivers=[otras_refs])[R06].resultado is ResultadoHallazgo.DISCREPANCIA


def test_reglas_r01_r10_r11_ignoran_waivers() -> None:
    for regla_id in REGLAS_SIN_WAIVER:
        assert admiten_waiver(regla_id) is False
    for regla_id in REGLAS_CATALOGO:
        if regla_id not in REGLAS_SIN_WAIVER:
            assert admiten_waiver(regla_id) is True

    r01_hechos = _sin_documento(hechos_limpios(), 2)
    r01 = _uno(r01_hechos, R01)
    waiver_r01 = _waiver(R01, r01.referencias)
    r01_con = _verificar(r01_hechos, waivers=[waiver_r01])[R01]
    assert r01_con.resultado is ResultadoHallazgo.DISCREPANCIA
    assert r01_con.waiver_aplicado is False

    r10_hechos = _modificar_campo(
        hechos_limpios(),
        2,
        "fecha_emision",
        confianza=Confianza.BAJA,
        causa_baja=CausaConfianzaBaja.DISCREPANCIA_FUENTES,
    )
    r10 = _uno(r10_hechos, R10)
    waiver_r10 = _waiver(R10, r10.referencias)
    r10_con = _verificar(r10_hechos, waivers=[waiver_r10])[R10]
    assert r10_con.resultado is ResultadoHallazgo.DISCREPANCIA
    assert r10_con.waiver_aplicado is False

    r11_hechos = _quitar_campo(hechos_limpios(), 3, "moneda")
    r11 = _uno(r11_hechos, R11)
    waiver_r11 = _waiver(R11, r11.referencias)
    r11_con = _verificar(r11_hechos, waivers=[waiver_r11])[R11]
    assert r11_con.resultado is ResultadoHallazgo.DISCREPANCIA
    assert r11_con.waiver_aplicado is False


def test_waiver_sobre_regla_conforme_no_se_marca_aplicado() -> None:
    hechos = hechos_limpios()
    r06 = _uno(hechos, R06)
    waiver = _waiver(R06, r06.referencias)
    con_waiver = _verificar(hechos, waivers=[waiver])[R06]
    assert con_waiver.resultado is ResultadoHallazgo.CONFORME
    assert con_waiver.waiver_aplicado is False


# ------------------------------------------------------ referencias/clave


def test_referencias_canonicas_y_clave_estable_para_waivers() -> None:
    a = Referencia(documento_id=3, campo="moneda")
    b = Referencia(tipo_documento=TipoDocumento.DNI)
    c = Referencia(campo="fecha_vencimiento")

    assert a.como_dict() == {"documento_id": 3, "campo": "moneda"}
    assert a.model_dump() == {"documento_id": 3, "campo": "moneda"}
    assert b.como_dict() == {"tipo_documento": "dni"}
    assert c.como_dict() == {"campo": "fecha_vencimiento"}

    canon = canonicalizar_referencias([b, a, c, a, b])
    assert [r.como_dict() for r in canon] == sorted(
        [a.como_dict(), b.como_dict(), c.como_dict()],
        key=lambda d: serializar_referencias([d]),
    )
    assert clave_referencias([a, b, c]) == clave_referencias([c, a, b, b])
    assert clave_referencias([a, b, c]) != clave_referencias([a, b])
    assert len(clave_referencias([a, b, c])) == 64

    serializada = serializar_referencias([b, a])
    assert referencias_desde_json(serializada) == canonicalizar_referencias([a, b])
    assert normalizar_referencias([a]) == [{"documento_id": 3, "campo": "moneda"}]


def test_referencia_invalida_y_hechos_con_ids_duplicados_fallan() -> None:
    with pytest.raises(ValidationError):
        Referencia()
    with pytest.raises(ValidationError):
        Referencia(tipo_documento=TipoDocumento.DNI, documento_id=1)
    with pytest.raises(ValidationError):
        Referencia(campo="  ")
    doc = DocumentoHecho(
        id=1,
        tipo=TipoDocumento.DNI,
        calidad=CalidadDocumento.LEGIBLE,
        confianza_clasificacion=Confianza.ALTA,
    )
    with pytest.raises(ValidationError):
        Hechos(documentos=[doc, doc])
