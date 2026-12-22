"""Contrato del ProveedorFalso: determinismo, fixtures, contador y fallos tipados."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from docagent.proveedores import (
    CampoPropuesto,
    DocumentoEntrada,
    ErrorProveedor,
    EvidenciaPropuesta,
    FixtureDocumento,
    PropuestaClasificacion,
    PropuestaExtraccion,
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


def _extraccion(ingreso_neto: str = "1000.00") -> dict[str, Any]:
    return {
        "campos": {
            "ingreso_neto": {
                "valor": ingreso_neto,
                "evidencia": {
                    "pagina": 1,
                    "fragmento": "$ 1.000,00",
                    "bbox": [10.0, 20.0, 120.0, 45.0],
                },
            }
        }
    }


def _fixtures() -> dict[str, dict[str, Any]]:
    return {
        SHA_A: {
            "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
        },
        SHA_B: {
            "clasificacion": {"tipo": "recibo_sueldo", "calidad": "borroso", "confianza": "baja"},
            "extraccion": _extraccion(),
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


def test_error_tipado_conserva_retry_after_sin_cambiar_a_dict() -> None:
    error = ErrorProveedor(
        "limitado",
        codigo="proveedor_rate_limit",
        transitorio=True,
        cobro_confirmado=False,
        retry_after_segundos=2.5,
    )

    assert error.retry_after_segundos == 2.5
    assert error.a_dict() == {
        "codigo": "proveedor_rate_limit",
        "mensaje": "limitado",
        "transitorio": True,
        "cobro_confirmado": False,
    }
    sin_header = ErrorProveedor("x", codigo="x", transitorio=False)
    assert sin_header.retry_after_segundos is None
    assert set(sin_header.a_dict()) == {
        "codigo",
        "mensaje",
        "transitorio",
        "cobro_confirmado",
    }


def test_errores_configurables_en_secuencia_y_permanentes_por_hash() -> None:
    timeout = ErrorProveedor(
        "timeout sintético",
        codigo="proveedor_timeout",
        transitorio=True,
        cobro_confirmado=False,
    )
    rate_limit = ErrorProveedor(
        "rate limit sintético",
        codigo="proveedor_rate_limit",
        transitorio=True,
        cobro_confirmado=False,
        retry_after_segundos=4.0,
    )
    permanente = ErrorProveedor(
        "rechazo sintético",
        codigo="proveedor_solicitud_invalida",
        transitorio=False,
        cobro_confirmado=False,
    )
    proveedor = ProveedorFalso(
        fixtures=_fixtures(),
        errores={
            SHA_A: [timeout, rate_limit],
            SHA_B: permanente,
        },
    )

    with pytest.raises(ErrorProveedor) as primero:
        proveedor.clasificar(_documento(SHA_A))
    assert primero.value is timeout
    with pytest.raises(ErrorProveedor) as segundo:
        proveedor.clasificar(_documento(SHA_A))
    assert segundo.value is rate_limit
    assert segundo.value.retry_after_segundos == 4.0

    # Agotada la secuencia, el hash responde normal.
    assert proveedor.clasificar(_documento(SHA_A)).propuesta.tipo == "dni"
    # El error permanente se repite en cada llamada y también en extraer.
    for _ in range(2):
        with pytest.raises(ErrorProveedor) as permanente_exc:
            proveedor.clasificar(_documento(SHA_B))
        assert permanente_exc.value is permanente
    with pytest.raises(ErrorProveedor) as permanente_extraer:
        proveedor.extraer(_documento(SHA_B), "recibo_sueldo")
    assert permanente_extraer.value is permanente
    assert proveedor.llamadas_por_documento(SHA_A) == 3
    assert proveedor.llamadas_por_documento(SHA_B) == 3


def test_errores_acotados_a_operacion_no_afectan_a_la_otra() -> None:
    extraccion_falla = ErrorProveedor(
        "extracción rechazada",
        codigo="proveedor_error_servidor",
        transitorio=True,
        cobro_confirmado=False,
    )
    proveedor = ProveedorFalso(
        fixtures=_fixtures(),
        errores={("extraer", SHA_B): [extraccion_falla]},
    )

    assert proveedor.clasificar(_documento(SHA_B)).propuesta.tipo == "recibo_sueldo"
    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.extraer(_documento(SHA_B), "recibo_sueldo")
    assert exc_info.value is extraccion_falla
    assert proveedor.extraer(_documento(SHA_B), "recibo_sueldo").propuesta.campos


def test_errores_valida_operacion_desconocida() -> None:
    with pytest.raises(ValueError):
        ProveedorFalso(fixtures=_fixtures(), errores={("borrar", SHA_A): []})


def test_errores_no_configurados_mantienen_comportamiento_por_defecto() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures(), fallar_en={SHA_A})

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.clasificar(_documento(SHA_A))
    assert exc_info.value.codigo == "fallo_simulado"
    assert exc_info.value.transitorio is True
    assert proveedor.clasificar(_documento(SHA_A)).propuesta.tipo == "dni"


def test_extraer_devuelve_campos_crudos_con_evidencia_del_fixture() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())

    resultado = proveedor.extraer(_documento(SHA_B), "recibo_sueldo")

    assert isinstance(resultado.propuesta, PropuestaExtraccion)
    campo = resultado.propuesta.campos["ingreso_neto"]
    assert isinstance(campo, CampoPropuesto)
    assert campo.valor == "1000.00"
    assert campo.evidencia == EvidenciaPropuesta(
        pagina=1,
        fragmento="$ 1.000,00",
        bbox=(10.0, 20.0, 120.0, 45.0),
    )
    assert resultado.uso.proveedor == "falso"
    assert resultado.uso.modelo == "falso"
    assert resultado.uso.version_prompt == "extraccion@1"
    assert resultado.uso.costo_estimado_usd == Decimal("0")
    assert proveedor.llamadas_por_documento(SHA_B) == 1


def test_extraer_acepta_evidencia_sin_bbox() -> None:
    fixtures = {
        SHA_B: {
            "clasificacion": {"tipo": "recibo_sueldo", "calidad": "legible", "confianza": "alta"},
            "extraccion": {
                "campos": {
                    "ingreso_neto": {
                        "valor": "$ 1.000,00",
                        "evidencia": {"pagina": 1, "fragmento": "$ 1.000,00"},
                    }
                }
            },
        }
    }
    proveedor = ProveedorFalso(fixtures=fixtures)

    campo = proveedor.extraer(_documento(SHA_B), "recibo_sueldo").propuesta.campos["ingreso_neto"]

    assert campo.evidencia.bbox is None
    assert campo.evidencia.pagina == 1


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


@pytest.mark.parametrize(
    "extraccion",
    [
        {"campos": {"ingreso_neto": "1000.00"}},
        {"campos": {"ingreso_neto": {"valor": "1000.00"}}},
        {
            "campos": {
                "ingreso_neto": {
                    "valor": "1000.00",
                    "evidencia": {"pagina": 1, "fragmento": "x"},
                    "extra": 1,
                }
            }
        },
        {
            "campos": {
                "ingreso_neto": {
                    "valor": "1000.00",
                    "evidencia": {"pagina": 1, "fragmento": "x", "extra": 1},
                }
            }
        },
        {
            "campos": {
                "ingreso_neto": {
                    "valor": "1000.00",
                    "evidencia": {"pagina": 0, "fragmento": "x"},
                }
            }
        },
        {
            "campos": {
                "ingreso_neto": {
                    "valor": "1000.00",
                    "evidencia": {"pagina": 1, "fragmento": "x", "bbox": [1, 2, 3]},
                }
            }
        },
        {"campos": {}, "extra": True},
    ],
)
def test_extraccion_valida_el_nuevo_contrato_con_campos_extra_prohibidos(
    extraccion: dict[str, Any],
) -> None:
    with pytest.raises(ValidationError):
        FixtureDocumento.model_validate(
            {
                "clasificacion": {
                    "tipo": "recibo_sueldo",
                    "calidad": "legible",
                    "confianza": "alta",
                },
                "extraccion": extraccion,
            }
        )
