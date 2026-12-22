"""Configuración versionada de reglas ``reglas@1`` (ADR 0011)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from docagent.verificacion.config import ConfigReglas, decimal_canonico


def test_defaults_de_reglas_coinciden_con_la_spec() -> None:
    config = ConfigReglas()

    assert config.version == "reglas@1"
    assert config.factor_ingreso_minimo == Decimal("3")
    assert config.max_antiguedad_recibo_dias == 60
    assert config.tolerancia_ingreso_declarado == Decimal("0.05")
    assert config.parametros_canonicos() == {
        "factor_ingreso_minimo": "3",
        "max_antiguedad_recibo_dias": 60,
        "tolerancia_ingreso_declarado": "0.05",
    }
    assert config.como_dict() == {
        "version": "reglas@1",
        **config.parametros_canonicos(),
    }


def test_valores_de_decimal_se_canonicalizan_para_el_hash() -> None:
    assert decimal_canonico(Decimal("3")) == "3"
    assert decimal_canonico(Decimal("3.00")) == "3"
    assert decimal_canonico(Decimal("0.050")) == "0.05"
    assert decimal_canonico(Decimal("10.0")) == "10"

    a = ConfigReglas(
        factor_ingreso_minimo=Decimal("4"), tolerancia_ingreso_declarado=Decimal("0.10")
    )
    b = ConfigReglas(
        factor_ingreso_minimo=Decimal("4.00"), tolerancia_ingreso_declarado=Decimal("0.1")
    )
    assert a.parametros_canonicos() == b.parametros_canonicos()
    assert a.serializar() == b.serializar()


def test_cambiar_parametros_no_cambia_la_version_pero_si_la_configuracion_registrada() -> None:
    base = ConfigReglas()
    otro = ConfigReglas(factor_ingreso_minimo=Decimal("2.5"))

    assert base.version == otro.version == "reglas@1"
    assert base.serializar() != otro.serializar()
    assert otro.parametros_canonicos()["factor_ingreso_minimo"] == "2.5"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"factor_ingreso_minimo": Decimal("0")},
        {"factor_ingreso_minimo": Decimal("-1")},
        {"factor_ingreso_minimo": Decimal("NaN")},
        {"factor_ingreso_minimo": Decimal("Infinity")},
        {"tolerancia_ingreso_declarado": Decimal("-0.01")},
        {"tolerancia_ingreso_declarado": Decimal("NaN")},
        {"max_antiguedad_recibo_dias": -1},
        {"version": "  "},
    ],
)
def test_config_de_reglas_invalida_falla(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ConfigReglas(**kwargs)  # type: ignore[arg-type]


def test_config_de_reglas_rechaza_campos_extra() -> None:
    with pytest.raises(ValidationError):
        ConfigReglas(desconocido=1)  # type: ignore[call-arg]


def test_config_reglas_es_inmutable() -> None:
    config = ConfigReglas()
    with pytest.raises(ValidationError):
        config.factor_ingreso_minimo = Decimal("2")  # type: ignore[misc]


def test_settings_expone_config_de_reglas_e_inyecta_por_entorno(
    entorno_limpio: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import url_sqlite
    from docagent.config import Settings

    base = Settings(
        _env_file=None,
        db_url=url_sqlite(entorno_limpio / "var" / "docagent.db"),
        data_dir=entorno_limpio / "var" / "datos",
    )
    assert base.config_reglas() == ConfigReglas()

    monkeypatch.setenv("DOCAGENT_FACTOR_INGRESO_MINIMO", "2.5")
    monkeypatch.setenv("DOCAGENT_MAX_ANTIGUEDAD_RECIBO_DIAS", "30")
    monkeypatch.setenv("DOCAGENT_TOLERANCIA_INGRESO_DECLARADO", "0.10")
    configurada = Settings(
        _env_file=None,
        db_url=url_sqlite(entorno_limpio / "var" / "docagent.db"),
        data_dir=entorno_limpio / "var" / "datos",
    )
    assert configurada.config_reglas() == ConfigReglas(
        factor_ingreso_minimo=Decimal("2.5"),
        max_antiguedad_recibo_dias=30,
        tolerancia_ingreso_declarado=Decimal("0.10"),
    )
