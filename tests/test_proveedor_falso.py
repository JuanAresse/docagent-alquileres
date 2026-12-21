"""Contrato del ProveedorFalso: determinismo, fixtures, contador y fallos tipados."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from docagent.proveedores import (
    DocumentoEntrada,
    ErrorProveedor,
    FixtureDocumento,
    PropuestaClasificacion,
    Proveedor,
    ProveedorFalso,
    Resultado,
)

SHA_A = "a" * 64
SHA_B = "b" * 64


def _documento(sha256: str = SHA_A, contenido: bytes = b"contenido-sintetico") -> DocumentoEntrada:
    return DocumentoEntrada(
        id=1,
        sha256=sha256,
        tipo_archivo="pdf",
        paginas=1,
        contenido=contenido,
    )


def _fixtures() -> dict[str, dict[str, Any]]:
    return {
        SHA_A: {
            "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
        },
        SHA_B: {
            "clasificacion": {"tipo": "recibo_sueldo", "calidad": "borroso", "confianza": "baja"},
            "extraccion": {"campos": {"ingreso_neto": "1000.00"}},
        },
    }


def test_proveedor_falso_cumple_el_protocolo_proveedor() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())
    assert isinstance(proveedor, Proveedor)


def test_clasificar_devuelve_la_propuesta_del_fixture_con_uso_simbolico() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())

    resultado = proveedor.clasificar(_documento(SHA_A))

    assert isinstance(resultado, Resultado)
    assert resultado.propuesta == PropuestaClasificacion(
        tipo="dni", calidad="legible", confianza="alta"
    )
    assert resultado.uso.proveedor == "falso"
    assert resultado.uso.modelo == "falso"
    assert resultado.uso.version_prompt == "clasificacion@1"
    assert resultado.uso.tokens_entrada == 0
    assert resultado.uso.tokens_salida == 0
    assert resultado.uso.costo_estimado_usd == Decimal("0")
    assert resultado.uso.latencia_ms == 0


def test_clasificar_es_determinista_y_cuenta_llamadas_por_documento() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())

    primera = proveedor.clasificar(_documento(SHA_A))
    segunda = proveedor.clasificar(_documento(SHA_A))
    proveedor.clasificar(_documento(SHA_B))

    assert primera == segunda
    assert proveedor.llamadas == {SHA_A: 2, SHA_B: 1}
    assert proveedor.llamadas_por_documento(SHA_A) == 2
    assert proveedor.total_llamadas == 3


def test_fixture_ausente_falla_con_error_tipado_legible() -> None:
    proveedor = ProveedorFalso(fixtures={})

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.clasificar(_documento(SHA_A))

    error = exc_info.value
    assert error.codigo == "fixture_ausente"
    assert error.transitorio is False
    assert error.cobro_confirmado is False
    assert error.mensaje
    assert "contenido-sintetico" not in error.mensaje
    assert proveedor.llamadas_por_documento(SHA_A) == 1


def test_fallar_en_falla_una_vez_por_documento_y_luego_responde() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures(), fallar_en={SHA_A})

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.clasificar(_documento(SHA_A))
    assert exc_info.value.codigo == "fallo_simulado"
    assert exc_info.value.transitorio is True
    assert exc_info.value.cobro_confirmado is False

    resultado = proveedor.clasificar(_documento(SHA_A))
    assert resultado.propuesta.tipo == "dni"
    assert proveedor.llamadas_por_documento(SHA_A) == 2


def test_fallar_siempre_falla_en_cada_llamada() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures(), fallar_siempre={SHA_A})

    for intento in (1, 2):
        with pytest.raises(ErrorProveedor):
            proveedor.clasificar(_documento(SHA_A))
        assert proveedor.llamadas_por_documento(SHA_A) == intento


def test_extraer_devuelve_la_extraccion_del_fixture() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())

    resultado = proveedor.extraer(_documento(SHA_B), "recibo_sueldo")

    assert resultado.propuesta.campos == {"ingreso_neto": "1000.00"}
    assert resultado.uso.version_prompt == "extraccion@1"
    assert resultado.uso.costo_estimado_usd == Decimal("0")
    assert proveedor.llamadas_por_documento(SHA_B) == 1


def test_extraer_sin_extraccion_en_el_fixture_falla_con_error_tipado() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.extraer(_documento(SHA_A), "dni")
    assert exc_info.value.codigo == "extraccion_no_disponible"
    assert exc_info.value.transitorio is False


def test_extraer_sin_fixture_falla_con_fixture_ausente() -> None:
    proveedor = ProveedorFalso(fixtures={})

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.extraer(_documento(SHA_A), "dni")
    assert exc_info.value.codigo == "fixture_ausente"


def test_fixture_valida_con_campos_extra_prohibidos() -> None:
    with pytest.raises(ValidationError):
        FixtureDocumento.model_validate(
            {
                "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
                "campo_inventado": True,
            }
        )
    with pytest.raises(ValidationError):
        ProveedorFalso(
            fixtures={
                SHA_A: {
                    "clasificacion": {
                        "tipo": "pasaporte",
                        "calidad": "legible",
                        "confianza": "alta",
                    }
                }
            }
        )
