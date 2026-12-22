"""Contrato de estimación máxima y errores con costo de los Proveedores (ticket 19).

Tests sin red: ``ProveedorFalso`` con costos sintéticos y ``ProveedorOpenCodeGo``
contra el servidor HTTP falso local.
"""

from __future__ import annotations

import io
import json
from decimal import Decimal
from typing import Any

import pytest
from PIL import Image

from ayudas_recepcion import PNG_1X1
from docagent.config import PrecioModelo
from docagent.dominio import ErrorNoDisponible
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorProveedor,
    ProveedorFalso,
    ProveedorOpenCodeGo,
)
from servidor_http_falso import RespuestaGuionada, ServidorFalso, cuerpo_chat

CLAVE_FALSA = "clave-sintetica-presupuesto-19"
SHA_A = "a" * 64


def _documento(paginas: int = 1, contenido: bytes | None = None) -> DocumentoEntrada:
    return DocumentoEntrada(
        id=1,
        sha256=SHA_A,
        tipo_archivo="png",
        paginas=paginas,
        contenido=PNG_1X1 if contenido is None else contenido,
    )


def _imagen_png(ancho: int, alto: int) -> bytes:
    buffer = io.BytesIO()
    with Image.new("1", (ancho, alto)) as imagen:
        imagen.save(buffer, format="PNG")
    return buffer.getvalue()


def _pdf_tamano_pagina(ancho_pt: float, alto_pt: float) -> bytes:
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(ancho_pt, alto_pt))
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _fixtures() -> dict[str, dict[str, Any]]:
    return {
        SHA_A: {
            "clasificacion": {"tipo": "dni", "calidad": "legible", "confianza": "alta"},
            "extraccion": {
                "campos": {
                    "numero_dni": {
                        "valor": "44505717",
                        "evidencia": {"pagina": 1, "fragmento": "44.505.717"},
                    }
                }
            },
        }
    }


def _clasificacion() -> str:
    return json.dumps({"tipo": "dni", "calidad": "legible", "confianza": "alta"})


def _proveedor_http(servidor: ServidorFalso, **overrides: Any) -> ProveedorOpenCodeGo:
    opciones: dict[str, Any] = {
        "api_key": CLAVE_FALSA,
        "base_url": servidor.base_url,
        "sesion_id": "sesion-presupuesto-19",
    }
    opciones.update(overrides)
    return ProveedorOpenCodeGo(**opciones)


def test_proveedor_falso_por_defecto_conserva_costo_cero_y_estima_cero() -> None:
    proveedor = ProveedorFalso(fixtures=_fixtures())
    documento = _documento()

    assert proveedor.estimar_costo_maximo("clasificar", documento) == Decimal("0")
    assert proveedor.estimar_costo_maximo("extraer", documento, "dni") == Decimal("0")
    resultado = proveedor.clasificar(documento)
    assert resultado.uso.costo_estimado_usd == Decimal("0")
    assert resultado.uso.tokens_entrada == 0
    assert resultado.uso.tokens_salida == 0


def test_proveedor_falso_acepta_costos_y_estimaciones_sinteticas_por_operacion_y_llamada() -> None:
    proveedor = ProveedorFalso(
        fixtures=_fixtures(),
        costo_estimado_usd=Decimal("0.003"),
        estimacion_maxima_usd=Decimal("0.005"),
        costos_por_operacion={"clasificar": [Decimal("0.001"), Decimal("0.002")]},
        estimaciones_por_operacion={"clasificar": [Decimal("0.004"), Decimal("0.006")]},
    )
    documento = _documento()

    assert proveedor.estimar_costo_maximo("clasificar", documento) == Decimal("0.004")
    primera = proveedor.clasificar(documento)
    assert primera.uso.costo_estimado_usd == Decimal("0.001")
    assert primera.uso.costo_origen == "sintetico"

    assert proveedor.estimar_costo_maximo("clasificar", documento) == Decimal("0.006")
    segunda = proveedor.clasificar(documento)
    assert segunda.uso.costo_estimado_usd == Decimal("0.002")

    # Extraer usa los valores base configurados (sin secuencia por operación).
    assert proveedor.estimar_costo_maximo("extraer", documento, "dni") == Decimal("0.005")
    extraccion = proveedor.extraer(documento, "dni")
    assert extraccion.uso.costo_estimado_usd == Decimal("0.003")


def test_proveedor_falso_permite_anomalia_sintetica_real_mayor_que_estimacion() -> None:
    proveedor = ProveedorFalso(
        fixtures=_fixtures(),
        costo_estimado_usd=Decimal("0.02"),
        estimacion_maxima_usd=Decimal("0.01"),
    )
    documento = _documento()
    assert proveedor.estimar_costo_maximo("clasificar", documento) == Decimal("0.01")
    assert proveedor.clasificar(documento).uso.costo_estimado_usd == Decimal("0.02")


def test_proveedor_opencode_estima_por_maximos_configurados_y_versiona_precios() -> None:
    with ServidorFalso() as servidor:
        from docagent.config import PrecioModelo

        precios = {"modelo-x": PrecioModelo(entrada=Decimal("1"), salida=Decimal("2"))}
        proveedor = _proveedor_http(
            servidor,
            modelo_clasificacion="modelo-x",
            modelo_extraccion="modelo-x",
            max_paginas_envio=2,
            max_tokens=100,
            precios_usd_por_millon=precios,
        )
        # Cota por intento: (2 * 5120 + 4096) tokens de entrada * USD 1/M
        # + 100 tokens de salida * USD 2/M = 0.014536 USD; x3 intentos JSON.
        esperado = Decimal("0.043608")
        assert proveedor.estimar_costo_maximo("clasificar", _documento()) == esperado
        assert proveedor.estimar_costo_maximo("extraer", _documento(), "dni") == esperado
        assert proveedor.version_precio.startswith("precios@")

        otro = _proveedor_http(
            servidor,
            modelo_clasificacion="modelo-x",
            max_paginas_envio=2,
            max_tokens=100,
            precios_usd_por_millon={
                "modelo-x": PrecioModelo(entrada=Decimal("1.5"), salida=Decimal("2"))
            },
        )
        assert otro.version_precio != proveedor.version_precio
        proveedor.cerrar()
        otro.cerrar()


def test_proveedor_opencode_sin_precio_del_modelo_no_puede_estimar() -> None:
    with ServidorFalso() as servidor:
        proveedor = _proveedor_http(
            servidor,
            modelo_clasificacion="modelo-sin-precio",
            modelo_extraccion="modelo-sin-precio",
        )
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.estimar_costo_maximo("clasificar", _documento())
        assert exc_info.value.codigo == "proveedor_sin_precio"
        assert exc_info.value.transitorio is False
        assert exc_info.value.cobro_confirmado is False
        assert len(servidor.peticiones) == 0
        proveedor.cerrar()


def test_proveedor_opencode_costo_real_de_exito_no_supera_estimacion_y_versiona_uso() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion(),
            prompt_tokens=100,
            completion_tokens=20,
            opencode={"billing_source": "go-plus"},
        )
        proveedor = _proveedor_http(servidor)
        documento = _documento()
        estimado = proveedor.estimar_costo_maximo("clasificar", documento)
        resultado = proveedor.clasificar(documento)

        # Tabla por defecto: (100 * 0.15 + 20 * 0.60) / 1_000_000 = 0.000027 USD.
        assert resultado.uso.costo_estimado_usd == Decimal("0.000027")
        assert resultado.uso.costo_estimado_usd <= estimado
        assert resultado.uso.version_precio == proveedor.version_precio
        assert resultado.uso.costo_origen == "tabla"
        assert resultado.uso.costo_conocido is True
        assert proveedor.llamadas_http == 1
        proveedor.cerrar()


def test_proveedor_opencode_respuesta_invalida_persistente_informa_costo_real_y_uso() -> None:
    with ServidorFalso() as servidor:
        for _ in range(3):
            servidor.encolar_chat(
                "no es json",
                prompt_tokens=100,
                completion_tokens=10,
                opencode={"billing_source": "go-plus", "list_cost": 0.0001},
            )
        proveedor = _proveedor_http(servidor)
        documento = _documento()
        estimado = proveedor.estimar_costo_maximo("clasificar", documento)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(documento)
        error = exc_info.value
        assert error.codigo == "respuesta_invalida"
        assert error.transitorio is False
        assert error.cobro_confirmado is True
        assert error.cobro_incierto is False
        assert error.costo_real_usd == Decimal("0.0003")
        assert error.uso is not None
        assert error.uso.tokens_entrada == 300
        assert error.uso.tokens_salida == 30
        assert error.uso.costo_estimado_usd == Decimal("0.0003")
        assert error.uso.version_precio == proveedor.version_precio
        assert error.uso.costo_conocido is True
        assert error.costo_real_usd <= estimado
        assert proveedor.llamadas_http == 3
        proveedor.cerrar()


def test_proveedor_opencode_distingue_sin_cobro_429_de_cobro_incierto_5xx_y_conexion() -> None:
    with ServidorFalso() as servidor:
        proveedor = _proveedor_http(servidor)
        documento = _documento()

        servidor.encolar(
            RespuestaGuionada(status=429, cuerpo={"error": "rate"}, headers={"Retry-After": "7"})
        )
        with pytest.raises(ErrorProveedor) as rate_info:
            proveedor.clasificar(documento)
        rate = rate_info.value
        assert rate.codigo == "proveedor_rate_limit"
        assert rate.transitorio is True
        assert rate.cobro_confirmado is False
        assert rate.cobro_incierto is False
        assert rate.retry_after_segundos == 7.0

        servidor.encolar(RespuestaGuionada(status=503, cuerpo={"error": "servidor"}))
        with pytest.raises(ErrorProveedor) as server_info:
            proveedor.clasificar(documento)
        server = server_info.value
        assert server.codigo == "proveedor_error_servidor"
        assert server.transitorio is True
        assert server.cobro_confirmado is False
        assert server.cobro_incierto is True

        servidor.encolar(RespuestaGuionada(cerrar=True))
        with pytest.raises(ErrorProveedor) as conn_info:
            proveedor.clasificar(documento)
        conn = conn_info.value
        assert conn.codigo == "proveedor_conexion"
        assert conn.transitorio is True
        assert conn.cobro_confirmado is False
        assert conn.cobro_incierto is True
        proveedor.cerrar()


def test_proveedor_opencode_5xx_con_usage_y_list_cost_adjunta_costo_conocido() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=500,
                cuerpo=cuerpo_chat(
                    _clasificacion(),
                    prompt_tokens=100,
                    completion_tokens=20,
                    opencode={"billing_source": "go-plus", "list_cost": 0.01},
                ),
            )
        )
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.codigo == "proveedor_error_servidor"
        assert error.transitorio is True
        assert error.cobro_confirmado is True
        assert error.cobro_incierto is False
        assert error.retry_after_segundos is None
        assert error.uso is not None
        assert error.uso.tokens_entrada == 100
        assert error.uso.tokens_salida == 20
        assert error.uso.costo_estimado_usd == Decimal("0.01")
        assert error.uso.costo_conocido is True
        assert error.uso.version_precio == proveedor.version_precio
        assert error.costo_real_usd == Decimal("0.01")
        assert error.costo_conocido is True
        assert set(error.a_dict()) == {
            "codigo",
            "mensaje",
            "transitorio",
            "cobro_confirmado",
        }
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.01")
        proveedor.cerrar()


def test_proveedor_opencode_503_con_retry_after_y_usage_conserva_ambos() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=503,
                cuerpo=cuerpo_chat(
                    _clasificacion(),
                    prompt_tokens=50,
                    completion_tokens=10,
                    opencode={"billing_source": "go-plus", "list_cost": 0.005},
                ),
                headers={"Retry-After": "4"},
            )
        )
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.codigo == "proveedor_error_servidor"
        assert error.transitorio is True
        assert error.cobro_confirmado is True
        assert error.cobro_incierto is False
        assert error.retry_after_segundos == 4.0
        assert error.uso is not None
        assert error.uso.tokens_entrada == 50
        assert error.uso.tokens_salida == 10
        assert error.uso.costo_estimado_usd == Decimal("0.005")
        assert error.costo_real_usd == Decimal("0.005")
        assert error.costo_conocido is True
        proveedor.cerrar()


def test_proveedor_opencode_5xx_sin_usage_sigue_siendo_cobro_incierto() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(RespuestaGuionada(status=500, cuerpo={"error": "servidor"}))
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.codigo == "proveedor_error_servidor"
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert error.cobro_incierto is True
        assert error.uso is None
        assert error.costo_real_usd is None
        assert proveedor.costo_corrida_usd == Decimal("0")
        proveedor.cerrar()


def test_proveedor_opencode_json_invalido_con_cargo_y_final_valido_sin_usage() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.02},
        )
        sin_usage = cuerpo_chat(_clasificacion())
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        proveedor = _proveedor_http(servidor)
        resultado = proveedor.clasificar(_documento())
        assert resultado.propuesta.tipo == "dni"
        assert resultado.uso.costo_estimado_usd == Decimal("0.02")
        assert resultado.uso.tokens_entrada == 100
        assert resultado.uso.tokens_salida == 10
        assert resultado.uso.costo_conocido is False
        assert proveedor.llamadas_http == 2
        proveedor.cerrar()


def test_proveedor_opencode_json_invalido_con_cargo_y_luego_429_conserva_uso_previo() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
        )
        servidor.encolar(
            RespuestaGuionada(
                status=429,
                cuerpo={"error": "rate"},
                headers={"Retry-After": "3"},
            )
        )
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.codigo == "proveedor_rate_limit"
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert error.cobro_incierto is False
        assert error.retry_after_segundos == 3.0
        assert error.uso is not None
        assert error.uso.tokens_entrada == 100
        assert error.uso.tokens_salida == 10
        assert error.uso.costo_estimado_usd == Decimal("0.01")
        assert error.uso.costo_conocido is True
        assert error.costo_real_usd == Decimal("0.01")
        assert error.costo_conocido is True
        assert proveedor.llamadas_http == 2
        assert proveedor.costo_corrida_usd == Decimal("0.01")
        proveedor.cerrar()


def test_proveedor_opencode_429_con_usage_conocido_adjunta_costo() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=429,
                cuerpo=cuerpo_chat(
                    _clasificacion(),
                    prompt_tokens=100,
                    completion_tokens=10,
                    opencode={"billing_source": "go-plus", "list_cost": 0.01},
                ),
                headers={"Retry-After": "3"},
            )
        )
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.codigo == "proveedor_rate_limit"
        assert error.transitorio is True
        assert error.cobro_confirmado is True
        assert error.cobro_incierto is False
        assert error.retry_after_segundos == 3.0
        assert error.uso is not None
        assert error.uso.costo_estimado_usd == Decimal("0.01")
        assert error.uso.costo_conocido is True
        assert error.costo_conocido_usd == Decimal("0.01")
        assert proveedor.costo_corrida_usd == Decimal("0.01")
        proveedor.cerrar()


def test_proveedor_opencode_uso_agregado_desconocido_conserva_subtotal_conocido() -> None:
    with ServidorFalso() as servidor:
        sin_usage = cuerpo_chat("no es json")
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        servidor.encolar(
            RespuestaGuionada(
                status=503,
                cuerpo=cuerpo_chat(
                    _clasificacion(),
                    prompt_tokens=100,
                    completion_tokens=10,
                    opencode={"billing_source": "go-plus", "list_cost": 0.02},
                ),
            )
        )
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.uso is not None
        assert error.uso.costo_conocido is False
        assert error.uso.costo_estimado_usd == Decimal("0.02")
        assert error.uso.costo_conocido_usd == Decimal("0.02")
        assert error.costo_conocido is False
        assert error.costo_real_usd is None
        assert error.costo_conocido_usd == Decimal("0.02")
        proveedor.cerrar()


@pytest.mark.parametrize(
    "segunda",
    [
        RespuestaGuionada(status=503, cuerpo={"error": "servidor"}),
        RespuestaGuionada(cerrar=True),
    ],
)
def test_proveedor_opencode_json_invalido_con_cargo_y_luego_incierto_conserva_uso_previo(
    segunda: RespuestaGuionada,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.01},
        )
        servidor.encolar(segunda)
        proveedor = _proveedor_http(servidor)
        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_documento())
        error = exc_info.value
        assert error.cobro_incierto is True
        assert error.cobro_confirmado is False
        assert error.uso is not None
        assert error.uso.costo_estimado_usd == Decimal("0.01")
        assert error.uso.costo_conocido is True
        assert error.costo_real_usd == Decimal("0.01")
        assert error.costo_conocido is True
        assert proveedor.llamadas_http == 2
        proveedor.cerrar()


def test_proveedor_opencode_costo_desconocido_sin_usage_o_sin_precio_y_cero_explicito() -> None:
    with ServidorFalso() as servidor:
        proveedor = _proveedor_http(servidor)
        documento = _documento()

        # 200 con JSON válido pero sin metadata de usage: costo desconocido.
        sin_usage = cuerpo_chat(_clasificacion())
        sin_usage.pop("usage", None)
        servidor.encolar(RespuestaGuionada(status=200, cuerpo=sin_usage))
        resultado = proveedor.clasificar(documento)
        assert resultado.uso.costo_estimado_usd == Decimal("0")
        assert resultado.uso.costo_conocido is False
        assert resultado.uso.costo_origen == "desconocido"

        # list_cost=0 explícito y confirmado sigue siendo costo conocido 0.
        servidor.encolar_chat(
            _clasificacion(),
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0},
        )
        cero = proveedor.clasificar(documento)
        assert cero.uso.costo_estimado_usd == Decimal("0")
        assert cero.uso.costo_conocido is True
        assert cero.uso.costo_origen == "proveedor"

        # Usage válida + precio de tabla sigue siendo costo conocido.
        servidor.encolar_chat(_clasificacion(), prompt_tokens=100, completion_tokens=20)
        tabla = proveedor.clasificar(documento)
        assert tabla.uso.costo_estimado_usd == Decimal("0.000027")
        assert tabla.uso.costo_conocido is True
        assert tabla.uso.costo_origen == "tabla"
        proveedor.cerrar()

    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion(), prompt_tokens=100, completion_tokens=20
        )
        sin_precio = _proveedor_http(
            servidor,
            modelo_clasificacion="modelo-sin-precio",
            precios_usd_por_millon={},
        )
        resultado = sin_precio.clasificar(_documento())
        assert resultado.uso.costo_estimado_usd == Decimal("0")
        assert resultado.uso.costo_conocido is False
        assert resultado.uso.costo_origen == "desconocido"
        sin_precio.cerrar()


def test_proveedor_opencode_permite_desactivar_presupuesto_corrida() -> None:
    with ServidorFalso() as servidor:
        for _ in range(2):
            servidor.encolar_chat(
                _clasificacion(),
                prompt_tokens=100,
                completion_tokens=10,
                opencode={"billing_source": "go-plus", "list_cost": 0.02},
            )
        proveedor = _proveedor_http(
            servidor,
            presupuesto_usd_corrida=Decimal("0.01"),
            aplicar_presupuesto_corrida=False,
        )
        assert proveedor.aplicar_presupuesto_corrida is False
        primera = proveedor.clasificar(_documento())
        segunda = proveedor.clasificar(_documento())
        assert primera.uso.costo_estimado_usd == Decimal("0.02")
        assert segunda.uso.costo_estimado_usd == Decimal("0.02")
        assert proveedor.costo_corrida_usd == Decimal("0.04")
        assert proveedor.llamadas_http == 2
        proveedor.cerrar()


def test_crear_proveedor_propaga_aplicar_presupuesto_corrida() -> None:
    from docagent.config import Settings
    from docagent.proveedores import crear_proveedor

    settings = Settings(
        _env_file=None,
        proveedor="opencode-go",
        opencode_api_key="clave-sintetica-fabrica",
        presupuesto_usd_corrida=Decimal("0.01"),
        presupuesto_usd_legajo=Decimal("0.01"),
    )
    por_defecto = crear_proveedor(settings)
    assert isinstance(por_defecto, ProveedorOpenCodeGo)
    assert por_defecto.aplicar_presupuesto_corrida is True
    sin_corrida = crear_proveedor(settings, aplicar_presupuesto_corrida=False)
    assert isinstance(sin_corrida, ProveedorOpenCodeGo)
    assert sin_corrida.aplicar_presupuesto_corrida is False
    por_defecto.cerrar()
    sin_corrida.cerrar()


def test_proveedor_opencode_rechaza_imagen_y_pdf_fuera_de_limites_sin_llamar() -> None:
    with ServidorFalso() as servidor:
        proveedor = _proveedor_http(servidor)

        grande = _documento(contenido=_imagen_png(10000, 10000))
        with pytest.raises(ErrorProveedor) as estimado_info:
            proveedor.estimar_costo_maximo("clasificar", grande)
        assert estimado_info.value.codigo == "documento_excede_limite"
        assert estimado_info.value.transitorio is False
        assert estimado_info.value.cobro_confirmado is False
        with pytest.raises(ErrorProveedor) as envio_info:
            proveedor.clasificar(grande)
        assert envio_info.value.codigo == "documento_excede_limite"

        invalida = _documento(contenido=b"\x89PNG\r\n\x1a\nfake")
        with pytest.raises(ErrorProveedor) as invalida_info:
            proveedor.estimar_costo_maximo("clasificar", invalida)
        assert invalida_info.value.codigo == "documento_invalido"

        pdf_grande = DocumentoEntrada(
            id=2,
            sha256="b" * 64,
            tipo_archivo="pdf",
            paginas=1,
            contenido=_pdf_tamano_pagina(5000, 5000),
        )
        with pytest.raises(ErrorProveedor) as pdf_info:
            proveedor.estimar_costo_maximo("clasificar", pdf_grande)
        assert pdf_info.value.codigo == "documento_excede_limite"

        assert servidor.peticiones == []
        assert proveedor.llamadas_http == 0
        proveedor.cerrar()

    with ServidorFalso() as servidor:
        with pytest.raises(ErrorNoDisponible) as dpi_info:
            _proveedor_http(servidor, resolucion_dpi=600)
        assert dpi_info.value.codigo == "proveedor_configuracion_invalida"
        proveedor = _proveedor_http(servidor)
        # Configuración extrema: la cota crece con max_paginas_envio/max_tokens.
        extremo = _proveedor_http(
            servidor,
            modelo_clasificacion="modelo-x",
            max_paginas_envio=1000,
            max_tokens=10_000_000,
            precios_usd_por_millon={
                "modelo-x": PrecioModelo(entrada=Decimal("1"), salida=Decimal("1"))
            },
        )
        # (1000 * 5120 + 4096 + 10_000_000) / 1e6 * 3 = 45.372288
        assert extremo.estimar_costo_maximo("clasificar", _documento()) == Decimal(
            "45.372288"
        )
        proveedor.cerrar()
        extremo.cerrar()
