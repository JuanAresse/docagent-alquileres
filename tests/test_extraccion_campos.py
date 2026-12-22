"""Catálogo de campos v1 y normalización estricta de valores crudos."""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from docagent.dominio import TipoDocumento
from docagent.extraccion.campos import (
    CAMPOS_POR_TIPO,
    CATALOGO,
    REQUERIDOS_POR_TIPO,
    CamposContrato,
    CamposDni,
    CamposRecibo,
    campos_de_tipo,
    modelo_de_tipo,
    normalizar_valor,
)


def test_catalogo_tiene_21_campos_con_requeridos_de_la_spec() -> None:
    assert campos_de_tipo(TipoDocumento.DNI) == (
        "numero_dni",
        "apellidos",
        "nombres",
        "fecha_nacimiento",
        "fecha_vencimiento",
        "domicilio",
    )
    assert campos_de_tipo(TipoDocumento.RECIBO_SUELDO) == (
        "empleador",
        "trabajador_nombre",
        "trabajador_cuil",
        "fecha_ingreso",
        "fecha_emision",
        "ingreso_neto",
    )
    assert campos_de_tipo(TipoDocumento.CONTRATO_ALQUILER) == (
        "locador_nombre",
        "locatario_nombre",
        "inmueble_domicilio",
        "monto_alquiler",
        "moneda",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
        "ingreso_declarado",
    )
    assert campos_de_tipo(TipoDocumento.OTRO) == ()
    total = sum(len(campos) for campos in CAMPOS_POR_TIPO.values())
    assert total == 21
    assert set(CATALOGO) == {
        TipoDocumento.DNI,
        TipoDocumento.RECIBO_SUELDO,
        TipoDocumento.CONTRATO_ALQUILER,
        TipoDocumento.OTRO,
    }
    assert REQUERIDOS_POR_TIPO[TipoDocumento.DNI] == (
        "numero_dni",
        "apellidos",
        "nombres",
        "fecha_vencimiento",
    )
    assert REQUERIDOS_POR_TIPO[TipoDocumento.RECIBO_SUELDO] == (
        "empleador",
        "trabajador_nombre",
        "trabajador_cuil",
        "fecha_ingreso",
        "fecha_emision",
        "ingreso_neto",
    )
    assert len(REQUERIDOS_POR_TIPO[TipoDocumento.CONTRATO_ALQUILER]) == 9
    assert modelo_de_tipo(TipoDocumento.DNI) is CamposDni
    assert modelo_de_tipo(TipoDocumento.RECIBO_SUELDO) is CamposRecibo
    assert modelo_de_tipo(TipoDocumento.CONTRATO_ALQUILER) is CamposContrato
    assert modelo_de_tipo(TipoDocumento.OTRO) is None


def test_modelos_tipados_tienen_tipos_estrictos() -> None:
    dni = CamposDni.model_validate(
        {
            "numero_dni": "34508525",
            "apellidos": "Zamora",
            "nombres": "Esteban",
            "fecha_vencimiento": "2030-10-25",
        }
    )
    assert dni.fecha_vencimiento.isoformat() == "2030-10-25"
    assert dni.fecha_nacimiento is None
    assert dni.domicilio is None

    recibo = CamposRecibo.model_validate(
        {
            "empleador": "Constructora Horizonte Andino S.A.",
            "trabajador_nombre": "Zamora Esteban",
            "trabajador_cuil": "20345085255",
            "fecha_ingreso": "2024-08-16",
            "fecha_emision": "2026-07-10",
            "ingreso_neto": "2476800.00",
        }
    )
    assert recibo.ingreso_neto == Decimal("2476800.00")

    contrato = CamposContrato.model_validate(
        {
            "locador_nombre": "Benítez Nicolás",
            "locatario_nombre": "Zamora Esteban",
            "inmueble_domicilio": "Av. Libertador Gral. San Martín 2450",
            "monto_alquiler": "640000.00",
            "moneda": "ARS",
            "fecha_inicio": "2026-07-22",
            "fecha_fin": "2028-08-20",
            "fecha_firma": "2026-07-04",
            "ingreso_declarado": "2476800.00",
        }
    )
    assert contrato.monto_alquiler == Decimal("640000.00")
    assert contrato.moneda == "ARS"

    with pytest.raises(ValidationError):
        CamposDni.model_validate(
            {
                "numero_dni": "34.508.525",
                "apellidos": "Zamora",
                "nombres": "Esteban",
                "fecha_vencimiento": "2030-10-25",
                "extra": "no",
            }
        )
    with pytest.raises(ValidationError):
        CamposRecibo.model_validate(
            {
                "empleador": "X",
                "trabajador_nombre": "Y",
                "trabajador_cuil": "20-34508525-5",
                "fecha_ingreso": "2024-08-16",
                "fecha_emision": "2026-07-10",
                "ingreso_neto": "2476800.00",
            }
        )
    with pytest.raises(ValidationError):
        CamposContrato.model_validate(
            {
                "locador_nombre": "A",
                "locatario_nombre": "B",
                "inmueble_domicilio": "C",
                "monto_alquiler": "1.00",
                "moneda": "ars",
                "fecha_inicio": "2026-07-22",
                "fecha_fin": "2028-08-20",
                "fecha_firma": "2026-07-04",
                "ingreso_declarado": "1.00",
            }
        )


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [
        ("05/03/2027", "2027-03-05"),
        ("5/3/2027", "2027-03-05"),
        ("2027-03-05", "2027-03-05"),
        ("20 de agosto de 2028", "2028-08-20"),
        ("20 de agosto del 2028", "2028-08-20"),
        ("20 de Agosto de 2028", "2028-08-20"),
        ("20/08/2028", "2028-08-20"),
        ("20-08-2028", "2028-08-20"),
        ("  2028-08-20  ", "2028-08-20"),
        ("31/02/2028", None),
        ("2028-13-01", None),
        ("20 de agost de 2028", None),
        ("", None),
        ("sin fecha", None),
    ],
)
def test_normalizar_fechas(bruto: str, esperado: str | None) -> None:
    for campo in (
        "fecha_nacimiento",
        "fecha_vencimiento",
        "fecha_ingreso",
        "fecha_emision",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
    ):
        assert normalizar_valor(campo, bruto) == esperado


@pytest.mark.parametrize(
    ("bruto", "esperado"),
    [
        ("$ 1.234.567,89", "1234567.89"),
        ("ARS 1.234.567,89", "1234567.89"),
        ("$ 1,234,567.89", "1234567.89"),
        ("$ 2,476,800.00", "2476800.00"),
        ("ARS 2.051.400,00", "2051400.00"),
        ("$ 640.000,00", "640000.00"),
        ("1.234,56 ARS", "1234.56"),
        ("$ 45,00", "45.00"),
        ("1250000.00", "1250000.00"),
        ("1250000,00", "1250000.00"),
        ("$ 1250000", "1250000.00"),
        ("ARS 1250000.5", "1250000.50"),
        ("1.234,5", "1234.50"),
        ("1,234.5", "1234.50"),
        ("$ 0,00", "0.00"),
        ("-$ 100,00", "-100.00"),
        ("1.234", "1234.00"),
        ("1,234", "1234.00"),
        ("1.50", "1.50"),
        ("1,50", "1.50"),
        ("$ 1.234.567,891", "1234567.89"),
        ("$ 1.234.567,899", "1234567.90"),
        ("", None),
        ("$", None),
        ("ARS", None),
        ("abc", None),
        ("1.2.3,45", None),
        ("$ 12,34,567.00", None),
        ("NaN", None),
    ],
)
def test_normalizar_montos(bruto: str, esperado: str | None) -> None:
    for campo in ("ingreso_neto", "monto_alquiler", "ingreso_declarado"):
        assert normalizar_valor(campo, bruto) == esperado


@pytest.mark.parametrize(
    ("campo", "bruto", "esperado"),
    [
        ("numero_dni", "34.508.525", "34508525"),
        ("numero_dni", "34508525", "34508525"),
        ("numero_dni", " 34.508.525 ", "34508525"),
        ("numero_dni", "3450852", None),
        ("numero_dni", "345085255", None),
        ("numero_dni", "34A50825", None),
        ("trabajador_cuil", "20-34508525-5", "20345085255"),
        ("trabajador_cuil", "20345085255", "20345085255"),
        ("trabajador_cuil", "20.34508525.5", "20345085255"),
        ("trabajador_cuil", "20 - 34508525 - 5", "20345085255"),
        ("trabajador_cuil", "2034508525", None),
        ("trabajador_cuil", "2034508525A", None),
        ("moneda", "ars", "ARS"),
        ("moneda", " Ars ", "ARS"),
        ("moneda", "AR", None),
        ("moneda", "PESOS", None),
        ("moneda", "A1S", None),
    ],
)
def test_normalizar_identificadores_y_moneda(
    campo: str, bruto: str, esperado: str | None
) -> None:
    assert normalizar_valor(campo, bruto) == esperado


@pytest.mark.parametrize(
    ("campo", "bruto", "esperado"),
    [
        ("apellidos", "  Benítez   Nicolás ", "Benítez Nicolás"),
        ("nombres", "MARÍA   ELENA", "MARÍA ELENA"),
        ("empleador", "Estudio Contable Rioplatense S.A.", "Estudio Contable Rioplatense S.A."),
        ("trabajador_nombre", "Gutiérrez Tomás", "Gutiérrez Tomás"),
        ("locador_nombre", "Ñúñez Sofía Belén", "Ñúñez Sofía Belén"),
        ("locatario_nombre", "Pérez Juan Carlos", "Pérez Juan Carlos"),
        (
            "domicilio",
            "Calle 50 725,\n La Plata, Buenos Aires",
            "Calle 50 725, La Plata, Buenos Aires",
        ),
        (
            "inmueble_domicilio",
            "Av. Libertador\tGral. San Martín 2450",
            "Av. Libertador Gral. San Martín 2450",
        ),
        ("apellidos", "   ", None),
    ],
)
def test_normalizar_textos_conserva_acentos_y_mayusculas(
    campo: str, bruto: str, esperado: str | None
) -> None:
    assert normalizar_valor(campo, bruto) == esperado


def test_normalizar_valor_rechaza_campo_desconocido() -> None:
    with pytest.raises(ValueError):
        normalizar_valor("campo_inventado", "x")
