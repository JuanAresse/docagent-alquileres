"""Contrato del ProveedorOpenCodeGo contra un servidor HTTP falso local (sin red externa)."""

from __future__ import annotations

import base64
import json
import logging
import re
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Any

import pytest

from ayudas_recepcion import JPG_1X1, PNG_1X1
from docagent.config import PrecioModelo
from docagent.dominio import ErrorNoDisponible
from docagent.durable.errores import ErrorArriendoVencido
from docagent.proveedores import (
    DocumentoEntrada,
    ErrorPresupuestoExcedido,
    ErrorProveedor,
    PropuestaClasificacion,
    PropuestaExtraccion,
    Proveedor,
    ProveedorOpenCodeGo,
)
from docagent.proveedores.arriendo import con_verificador_arriendo
from servidor_http_falso import RespuestaGuionada, ServidorFalso, cuerpo_chat

CLAVE_FALSA = "clave-sintetica-opencode-go-para-tests"


def _doc(
    *,
    doc_id: int = 1,
    contenido: bytes = PNG_1X1,
    tipo_archivo: str = "png",
    paginas: int = 1,
) -> DocumentoEntrada:
    return DocumentoEntrada(
        id=doc_id,
        sha256="a" * 64,
        tipo_archivo=tipo_archivo,  # type: ignore[arg-type]
        paginas=paginas,
        contenido=contenido,
    )


def _proveedor(servidor: ServidorFalso, **overrides: Any) -> ProveedorOpenCodeGo:
    opciones: dict[str, Any] = {
        "api_key": CLAVE_FALSA,
        "base_url": servidor.base_url,
        "sesion_id": "sesion-prueba-1",
    }
    opciones.update(overrides)
    return ProveedorOpenCodeGo(**opciones)


def _clasificacion_json(
    tipo: str = "dni", calidad: str = "legible", confianza: str = "alta"
) -> str:
    return json.dumps({"tipo": tipo, "calidad": calidad, "confianza": confianza})


def _extraccion_json(campos: dict[str, Any]) -> str:
    return json.dumps({"campos": campos}, ensure_ascii=False)


def _campo(
    valor: str, fragmento: str, *, pagina: int = 1, bbox: list[float] | None = None
) -> dict[str, Any]:
    return {
        "valor": valor,
        "evidencia": {"pagina": pagina, "fragmento": fragmento, "bbox": bbox},
    }


class _CapturaLogs(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.registros: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.registros.append(record)


@contextmanager
def _capturar_logs() -> Iterator[_CapturaLogs]:
    logger = logging.getLogger("docagent")
    captura = _CapturaLogs()
    nivel_previo = logger.level
    logger.setLevel(logging.INFO)
    logger.addHandler(captura)
    try:
        yield captura
    finally:
        logger.removeHandler(captura)
        logger.setLevel(nivel_previo)


def _datos_de(captura: _CapturaLogs) -> list[dict[str, Any]]:
    return [
        dict(registro.datos)  # type: ignore[attr-defined]
        for registro in captura.registros
        if isinstance(getattr(registro, "datos", None), dict)
    ]


def _puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# --------------------------------------------------------------- slice 1: éxito


@pytest.mark.parametrize("clave", [None, "", "   "])
def test_sin_clave_falla_al_construir_con_error_claro_sin_exponer_nada(
    clave: str | None,
) -> None:
    with pytest.raises(ErrorNoDisponible) as exc_info:
        ProveedorOpenCodeGo(api_key=clave, base_url="http://127.0.0.1:9/v1")

    error = exc_info.value
    assert error.codigo == "proveedor_sin_clave"
    assert error.estado_http == 503
    assert "OPENCODE_API_KEY" in error.mensaje


def test_url_de_la_console_paga_por_uso_se_rechaza_en_construccion() -> None:
    with pytest.raises(ErrorNoDisponible) as exc_info:
        ProveedorOpenCodeGo(
            api_key=CLAVE_FALSA,
            base_url="https://opencode.ai/inference/openai/v1",
        )

    assert exc_info.value.codigo == "proveedor_configuracion_invalida"
    assert "/inference/go/openai/v1" in exc_info.value.mensaje


def test_base_url_http_a_host_remoto_se_rechaza_en_construccion() -> None:
    with pytest.raises(ErrorNoDisponible) as exc_info:
        ProveedorOpenCodeGo(
            api_key=CLAVE_FALSA,
            base_url="http://ejemplo.invalid/inference/go/openai/v1",
        )

    assert exc_info.value.codigo == "proveedor_configuracion_invalida"
    assert "https://" in exc_info.value.mensaje
    assert CLAVE_FALSA not in exc_info.value.mensaje


def test_base_url_http_loopback_se_permite_para_servidor_local() -> None:
    proveedor = ProveedorOpenCodeGo(
        api_key=CLAVE_FALSA, base_url="http://localhost:9/inference/go/openai/v1"
    )
    assert proveedor.nombre == "opencode-go"
    proveedor.cerrar()


def test_modelos_de_razonamiento_envian_reasoning_effort_low() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor, modelo_clasificacion="claude-haiku-5-5")

        proveedor.clasificar(_doc())

        cuerpo = servidor.peticiones[0].cuerpo
        assert cuerpo["model"] == "claude-haiku-5-5"
        assert cuerpo["reasoning_effort"] == "low"
        assert cuerpo["temperature"] == 0


def test_proveedor_opencode_go_cumple_el_protocolo_y_expone_sus_propiedades() -> None:
    proveedor = ProveedorOpenCodeGo(
        api_key=CLAVE_FALSA,
        base_url="http://127.0.0.1:9/inference/go/openai/v1",
        modelo_clasificacion="modelo-clasificacion",
        modelo_extraccion="modelo-extraccion",
        sesion_id="sesion-x",
    )

    assert isinstance(proveedor, Proveedor)
    assert proveedor.nombre == "opencode-go"
    assert proveedor.modelo_clasificacion == "modelo-clasificacion"
    assert proveedor.modelo_extraccion == "modelo-extraccion"
    assert proveedor.version_prompt_clasificacion == "clasificacion@1"
    assert proveedor.version_prompt_extraccion == "extraccion@1"
    assert proveedor.sesion_id == "sesion-x"
    assert CLAVE_FALSA not in repr(proveedor)
    assert CLAVE_FALSA not in str(proveedor)


def test_clasificar_exitoso_devuelve_propuesta_uso_y_envia_headers_y_body_esperados() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json("dni", "legible", "alta"),
            prompt_tokens=1200,
            completion_tokens=300,
            opencode={
                "billing_source": "go-plus",
                "list_cost": 0.0005,
                "allowance": 0.0123,
            },
        )
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        assert resultado.propuesta == PropuestaClasificacion(
            tipo="dni", calidad="legible", confianza="alta"
        )
        uso = resultado.uso
        assert uso.proveedor == "opencode-go"
        assert uso.modelo == "deepseek-v4.1-flash"
        assert uso.version_prompt == "clasificacion@1"
        assert uso.tokens_entrada == 1200
        assert uso.tokens_salida == 300
        assert uso.costo_estimado_usd == Decimal("0.0005")
        assert isinstance(uso.costo_estimado_usd, Decimal)
        assert isinstance(uso.latencia_ms, int) and uso.latencia_ms >= 0

        assert len(servidor.peticiones) == 1
        peticion = servidor.peticiones[0]
        assert peticion.metodo == "POST"
        assert peticion.ruta == "/inference/go/openai/v1/chat/completions"
        assert peticion.headers["authorization"] == f"Bearer {CLAVE_FALSA}"
        assert peticion.headers["user-agent"].startswith("docagent/")
        assert peticion.headers["x-opencode-session"] == "sesion-prueba-1"
        assert peticion.headers["content-type"].startswith("application/json")

        cuerpo = peticion.cuerpo
        assert cuerpo["model"] == "deepseek-v4.1-flash"
        assert cuerpo["temperature"] == 0
        assert cuerpo["max_tokens"] == 2048
        mensajes = cuerpo["messages"]
        assert [m["role"] for m in mensajes] == ["system", "user"]
        texto_sistema = mensajes[0]["content"]
        assert "JSON" in texto_sistema
        for pieza in ('"tipo"', '"calidad"', '"confianza"', "dni", "otro"):
            assert pieza in texto_sistema
        contenido_usuario = mensajes[1]["content"]
        partes_texto = [p for p in contenido_usuario if p["type"] == "text"]
        partes_imagen = [p for p in contenido_usuario if p["type"] == "image_url"]
        assert len(partes_texto) == 1
        assert len(partes_imagen) == 1
        esperado = "data:image/png;base64," + base64.b64encode(PNG_1X1).decode("ascii")
        assert partes_imagen[0]["image_url"]["url"] == esperado
        # El prompt de usuario menciona el documento y el JSON, sin contenido binario.
        assert "JSON" in partes_texto[0]["text"]

        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.0005")
        assert proveedor.ultimo_usage_opencode == {
            "billing_source": "go-plus",
            "list_cost": 0.0005,
            "allowance": 0.0123,
        }


def test_imagen_jpg_se_envia_como_data_url_jpeg() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(_clasificacion_json("dni", "rotado", "media"))
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc(contenido=JPG_1X1, tipo_archivo="jpg"))

        assert resultado.propuesta.calidad == "rotado"
        cuerpo = servidor.peticiones[0].cuerpo
        imagenes = [
            p
            for p in cuerpo["messages"][1]["content"]
            if p["type"] == "image_url"
        ]
        esperado = "data:image/jpeg;base64," + base64.b64encode(JPG_1X1).decode("ascii")
        assert imagenes[0]["image_url"]["url"] == esperado


def test_sesion_se_genera_estable_por_instancia_si_no_se_define() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(_clasificacion_json())
        servidor.encolar_chat(_clasificacion_json())
        proveedor = ProveedorOpenCodeGo(api_key=CLAVE_FALSA, base_url=servidor.base_url)
        otro = ProveedorOpenCodeGo(api_key=CLAVE_FALSA, base_url=servidor.base_url)

        proveedor.clasificar(_doc(doc_id=1))
        proveedor.clasificar(_doc(doc_id=2))

        sesiones = [p.headers["x-opencode-session"] for p in servidor.peticiones]
        assert len(sesiones) == 2
        assert sesiones[0] == sesiones[1] == proveedor.sesion_id
        assert re.fullmatch(r"docagent-[0-9a-f]{32}", sesiones[0])
        assert otro.sesion_id != proveedor.sesion_id


def test_extraer_exitoso_devuelve_campos_con_evidencia_y_prompt_con_catalogo_del_tipo() -> None:
    campos = {
        "ingreso_neto": _campo(
            "$ 2.476.800,00",
            "$ 2.476.800,00",
            pagina=1,
            bbox=[10.0, 20.0, 120.0, 45.0],
        ),
        "fecha_emision": _campo("10/07/2026", "10/07/2026", pagina=1),
    }
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _extraccion_json(campos),
            prompt_tokens=1500,
            completion_tokens=400,
            opencode={"billing_source": "go-plus", "list_cost": 0.0006, "allowance": 0.5},
        )
        proveedor = _proveedor(
            servidor,
            modelo_clasificacion="modelo-clasificacion",
            modelo_extraccion="modelo-extraccion",
            max_tokens=900,
        )

        resultado = proveedor.extraer(_doc(doc_id=7), "recibo_sueldo")

        assert isinstance(resultado.propuesta, PropuestaExtraccion)
        ingreso = resultado.propuesta.campos["ingreso_neto"]
        assert ingreso.valor == "$ 2.476.800,00"
        assert ingreso.evidencia.pagina == 1
        assert ingreso.evidencia.fragmento == "$ 2.476.800,00"
        assert ingreso.evidencia.bbox == (10.0, 20.0, 120.0, 45.0)
        emision = resultado.propuesta.campos["fecha_emision"]
        assert emision.evidencia.bbox is None
        uso = resultado.uso
        assert uso.modelo == "modelo-extraccion"
        assert uso.version_prompt == "extraccion@1"
        assert uso.tokens_entrada == 1500
        assert uso.tokens_salida == 400
        assert uso.costo_estimado_usd == Decimal("0.0006")

        cuerpo = servidor.peticiones[0].cuerpo
        assert cuerpo["model"] == "modelo-extraccion"
        assert cuerpo["max_tokens"] == 900
        texto = (
            cuerpo["messages"][0]["content"]
            + "\n"
            + cuerpo["messages"][1]["content"][0]["text"]
        )
        for campo in (
            "empleador",
            "trabajador_nombre",
            "trabajador_cuil",
            "fecha_ingreso",
            "fecha_emision",
            "ingreso_neto",
        ):
            assert campo in texto, f"falta {campo} en el prompt de extracción"
        assert "numero_dni" not in texto
        for pieza in ("fragmento", "pagina", "bbox", "literal", "JSON", "recibo_sueldo"):
            assert pieza in texto


def test_json_entre_fences_markdown_se_acepta() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "```json\n"
            + _clasificacion_json("recibo_sueldo", "borroso", "media")
            + "\n```"
        )
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        assert resultado.propuesta == PropuestaClasificacion(
            tipo="recibo_sueldo", calidad="borroso", confianza="media"
        )


def test_costo_se_estima_con_tabla_si_la_respuesta_no_trae_list_cost() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(),
            prompt_tokens=1200,
            completion_tokens=300,
            opencode={"billing_source": "go-plus", "allowance": 0.5},
        )
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        # 1200 * 0.15 / 1e6 + 300 * 0.60 / 1e6 = 0.00018 + 0.00018
        assert resultado.uso.costo_estimado_usd == Decimal("0.00036")


@pytest.mark.parametrize(
    "list_cost",
    [
        0.0005,
        "0.0005",
        "$0.0005",
        "USD 0.0005",
        {"moneda": "USD", "monto": 0.0005},
        {"usd": "0.0005"},
    ],
)
def test_list_cost_informado_se_usa_como_costo_si_es_interpretable_como_usd(
    list_cost: object,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(),
            prompt_tokens=1200,
            completion_tokens=300,
            opencode={"billing_source": "go-plus", "list_cost": list_cost},
        )
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        assert resultado.uso.costo_estimado_usd == Decimal("0.0005")


def test_costo_usa_tabla_configurable_para_otro_modelo() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(),
            prompt_tokens=1000,
            completion_tokens=500,
        )
        proveedor = _proveedor(
            servidor,
            modelo_clasificacion="modelo-x",
            precios_usd_por_millon={
                "modelo-x": PrecioModelo(entrada=Decimal("1.00"), salida=Decimal("2.00"))
            },
        )

        resultado = proveedor.clasificar(_doc())

        assert resultado.uso.modelo == "modelo-x"
        assert resultado.uso.costo_estimado_usd == Decimal("0.002")


def test_list_cost_con_moneda_distinta_de_usd_cae_a_la_tabla() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(),
            prompt_tokens=1000,
            completion_tokens=500,
            opencode={
                "billing_source": "go-plus",
                "list_cost": {"moneda": "ARS", "monto": 5000},
            },
        )
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        # 1000 * 0.15 / 1e6 + 500 * 0.60 / 1e6 = 0.00015 + 0.0003
        assert resultado.uso.costo_estimado_usd == Decimal("0.00045")


# ------------------------------------------- slice 2: reintentos de JSON inválido


def test_json_invalido_reintenta_y_si_el_segundo_intento_valida_devuelve_uso_agregado() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "esto no es JSON",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.0001},
        )
        servidor.encolar_chat(
            _clasificacion_json("dni", "legible", "alta"),
            prompt_tokens=200,
            completion_tokens=20,
            opencode={"billing_source": "go-plus", "list_cost": 0.0002},
        )
        proveedor = _proveedor(servidor)

        with _capturar_logs() as captura:
            resultado = proveedor.clasificar(_doc())

        assert resultado.propuesta.tipo == "dni"
        assert resultado.uso.tokens_entrada == 300
        assert resultado.uso.tokens_salida == 30
        assert resultado.uso.costo_estimado_usd == Decimal("0.0003")
        assert len(servidor.peticiones) == 2
        assert proveedor.llamadas_http == 2
        assert proveedor.costo_corrida_usd == Decimal("0.0003")
        assert all(
            p.headers["x-opencode-session"] == "sesion-prueba-1"
            for p in servidor.peticiones
        )
        llamadas = [d for d in _datos_de(captura) if "valida" in d]
        assert [d["valida"] for d in llamadas] == [False, True]
        assert all(d["temperatura"] == 0 for d in llamadas)
        assert all(d["version_prompt"] == "clasificacion@1" for d in llamadas)


def test_verificador_de_arriendo_impide_reintento_http_interno_tras_json_invalido() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "esto no es JSON",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.0001},
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)
        comprobaciones = 0

        def verificar() -> None:
            nonlocal comprobaciones
            comprobaciones += 1
            if comprobaciones == 2:
                raise ErrorArriendoVencido()

        with con_verificador_arriendo(verificar), pytest.raises(ErrorArriendoVencido):
            proveedor.clasificar(_doc())

        # Se comprobó antes del 1er intento y falló antes del 2do: 1 solo HTTP.
        assert comprobaciones == 2
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


def test_tres_intentos_internos_completan_con_verificador_de_arriendo_activo() -> None:
    with ServidorFalso() as servidor:
        for _ in range(2):
            servidor.encolar_chat(
                "esto no es JSON",
                prompt_tokens=100,
                completion_tokens=10,
                opencode={"billing_source": "go-plus", "list_cost": 0.0001},
            )
        servidor.encolar_chat(
            _clasificacion_json("dni", "legible", "alta"),
            prompt_tokens=200,
            completion_tokens=20,
            opencode={"billing_source": "go-plus", "list_cost": 0.0002},
        )
        proveedor = _proveedor(servidor)
        comprobaciones = 0

        def verificar() -> None:
            nonlocal comprobaciones
            comprobaciones += 1

        with con_verificador_arriendo(verificar):
            resultado = proveedor.clasificar(_doc())

        assert resultado.propuesta.tipo == "dni"
        assert comprobaciones == 3
        assert len(servidor.peticiones) == 3
        assert proveedor.llamadas_http == 3


def test_json_valido_pero_que_no_cumple_el_esquema_se_reintenta() -> None:
    invalida = json.dumps(
        {"tipo": "dni", "calidad": "legible", "confianza": "alta", "campo_extra": 1}
    )
    with ServidorFalso() as servidor:
        servidor.encolar_chat(invalida)
        servidor.encolar_chat(_clasificacion_json("dni", "legible", "media"))
        proveedor = _proveedor(servidor)

        resultado = proveedor.clasificar(_doc())

        assert resultado.propuesta.confianza == "media"
        assert len(servidor.peticiones) == 2


@pytest.mark.parametrize(
    "contenido_invalido",
    [
        "esto no es JSON",
        json.dumps({"tipo": "pasaporte", "calidad": "legible", "confianza": "alta"}),
        json.dumps({"tipo": "dni", "calidad": "legible", "confianza": "alta", "extra": 1}),
        json.dumps({"tipo": "dni", "calidad": "legible"}),
    ],
)
def test_json_invalido_persistente_falla_tras_tres_llamadas_con_cobro_confirmado(
    contenido_invalido: str,
) -> None:
    with ServidorFalso() as servidor:
        for _ in range(3):
            servidor.encolar_chat(
                contenido_invalido,
                prompt_tokens=100,
                completion_tokens=10,
                opencode={"billing_source": "go-plus", "list_cost": 0.0001},
            )
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == "respuesta_invalida"
        assert error.transitorio is False
        assert error.cobro_confirmado is True
        assert error.mensaje
        assert CLAVE_FALSA not in error.mensaje
        assert "esto no es JSON" not in error.mensaje
        assert len(servidor.peticiones) == 3
        assert proveedor.llamadas_http == 3
        # Los 3 intentos se cobraron y se acumulan para el presupuesto de corrida.
        assert proveedor.costo_corrida_usd == Decimal("0.0003")


def test_respuesta_200_con_cuerpo_no_json_se_reintenta_y_falla_tipado() -> None:
    with ServidorFalso() as servidor:
        for _ in range(3):
            servidor.encolar(RespuestaGuionada(status=200, texto="<html>no json</html>"))
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        assert exc_info.value.codigo == "respuesta_invalida"
        assert exc_info.value.cobro_confirmado is True
        assert len(servidor.peticiones) == 3


def test_extraccion_con_salida_invalida_persistente_falla_con_respuesta_invalida() -> None:
    with ServidorFalso() as servidor:
        for _ in range(3):
            servidor.encolar_chat(json.dumps({"campos": {"x": {"valor": "1"}}}))
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.extraer(_doc(), "recibo_sueldo")

        assert exc_info.value.codigo == "respuesta_invalida"
        assert exc_info.value.transitorio is False
        assert exc_info.value.cobro_confirmado is True
        assert len(servidor.peticiones) == 3


# ------------------------------------------------------ slice 3: errores tipados


@pytest.mark.parametrize(
    ("status", "codigo_esperado"),
    [
        (429, "proveedor_rate_limit"),
        (500, "proveedor_error_servidor"),
        (503, "proveedor_error_servidor"),
    ],
)
def test_429_y_5xx_son_transitorios_sin_reintento_y_una_sola_llamada(
    status: int, codigo_esperado: str
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(RespuestaGuionada(status=status, cuerpo={"error": "fallo"}))
        # Si el Proveedor reintentara, esta respuesta válida lo haría pasar.
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == codigo_esperado
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert error.retry_after_segundos is None
        assert error.mensaje
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0")


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retry_after_numerico_se_adjunta_sin_reintentos_de_transporte(
    status: int,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=status,
                cuerpo={"error": "fallo"},
                headers={"Retry-After": "2.5"},
            )
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        assert exc_info.value.transitorio is True
        assert exc_info.value.retry_after_segundos == 2.5
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


def test_retry_after_fecha_http_se_convierte_a_segundos_relativos() -> None:
    from datetime import UTC, datetime, timedelta
    from email.utils import format_datetime

    ahora = datetime.now(UTC)
    header = format_datetime(ahora + timedelta(seconds=30), usegmt=True)
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=429,
                cuerpo={"error": "rate limit"},
                headers={"Retry-After": header},
            )
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        retry_after = exc_info.value.retry_after_segundos
        assert retry_after is not None
        assert 25.0 <= retry_after <= 30.0
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


@pytest.mark.parametrize(
    ("header", "esperado"),
    [
        ("-5", 0.0),
        ("0", 0.0),
        ("no-es-fecha", None),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
    ],
)
def test_retry_after_invalido_o_en_el_pasado_se_sanea(
    header: str, esperado: float | None
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=500,
                cuerpo={"error": "fallo"},
                headers={"Retry-After": header},
            )
        )
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        assert exc_info.value.retry_after_segundos == esperado


@pytest.mark.parametrize("status", [429, 500, 503])
def test_retry_after_fecha_http_fuera_de_rango_no_rompe_el_error_transitorio(
    status: int,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=status,
                cuerpo={"error": "fallo"},
                headers={"Retry-After": "Fri, 31 Dec 9999 23:59:59 -0100"},
            )
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == (
            "proveedor_rate_limit" if status == 429 else "proveedor_error_servidor"
        )
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert error.retry_after_segundos is None
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


def test_retry_after_en_error_4xx_no_transitorio_se_ignora() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=400,
                cuerpo={"error": "bad request"},
                headers={"Retry-After": "9"},
            )
        )
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        assert exc_info.value.codigo == "proveedor_solicitud_invalida"
        assert exc_info.value.transitorio is False
        assert exc_info.value.retry_after_segundos is None


def test_parsear_retry_after_con_reloj_inyectado_es_determinista() -> None:
    from datetime import UTC, datetime

    from docagent.proveedores.opencode import parsear_retry_after

    ahora = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    assert parsear_retry_after("3", ahora=ahora) == 3.0
    assert parsear_retry_after("1.5", ahora=ahora) == 1.5
    assert parsear_retry_after("-2", ahora=ahora) == 0.0
    assert parsear_retry_after("  ", ahora=ahora) is None
    assert parsear_retry_after("NaN", ahora=ahora) is None
    assert parsear_retry_after("texto", ahora=ahora) is None
    assert (
        parsear_retry_after("Tue, 22 Dec 2026 12:00:07 GMT", ahora=ahora) == 7.0
    )
    assert (
        parsear_retry_after("Tue, 22 Dec 2026 11:59:50 GMT", ahora=ahora) == 0.0
    )
    assert (
        parsear_retry_after("Fri, 31 Dec 9999 23:59:59 -0100", ahora=ahora)
        is None
    )
    assert parsear_retry_after(None, ahora=ahora) is None


@pytest.mark.parametrize(
    ("status", "codigo_esperado"),
    [
        (401, "proveedor_no_autorizado"),
        (403, "proveedor_no_autorizado"),
        (404, "proveedor_no_encontrado"),
        (400, "proveedor_solicitud_invalida"),
        (402, "proveedor_pago_requerido"),
    ],
)
def test_errores_4xx_de_configuracion_o_clave_son_no_transitorios_sin_reintento(
    status: int, codigo_esperado: str
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                status=status,
                cuerpo={"error": f"rechazado con {CLAVE_FALSA}"},
            )
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with _capturar_logs() as captura, pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == codigo_esperado
        assert error.transitorio is False
        assert error.cobro_confirmado is False
        assert error.mensaje
        assert CLAVE_FALSA not in error.mensaje
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert captura.registros
        assert all(CLAVE_FALSA not in str(getattr(r, "datos", "")) for r in captura.registros)
        assert all(CLAVE_FALSA not in r.getMessage() for r in captura.registros)


def test_timeout_es_transitorio_sin_reintento_y_una_sola_llamada() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(
            RespuestaGuionada(
                cuerpo=cuerpo_chat(_clasificacion_json()), demora=0.8
            )
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor, timeout_segundos=0.2)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == "proveedor_timeout"
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert error.mensaje
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


def test_puerto_cerrado_es_error_transitorio_sin_reintento_y_una_sola_llamada() -> None:
    puerto = _puerto_libre()
    proveedor = ProveedorOpenCodeGo(
        api_key=CLAVE_FALSA,
        base_url=f"http://127.0.0.1:{puerto}/inference/go/openai/v1",
        sesion_id="sesion-prueba-1",
        timeout_segundos=0.3,
    )

    with pytest.raises(ErrorProveedor) as exc_info:
        proveedor.clasificar(_doc())

    error = exc_info.value
    # En Windows un puerto cerrado agota el timeout de conexión (ConnectTimeout);
    # en otros sistemas llega como ConnectError. Ambos son transitorios sin cobro.
    assert error.codigo in {"proveedor_conexion", "proveedor_timeout"}
    assert error.transitorio is True
    assert error.cobro_confirmado is False
    assert proveedor.llamadas_http == 1


def test_conexion_cortada_por_el_servidor_es_transitoria_sin_reintento() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar(RespuestaGuionada(cerrar=True))
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor)

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(_doc())

        error = exc_info.value
        assert error.codigo == "proveedor_conexion"
        assert error.transitorio is True
        assert error.cobro_confirmado is False
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1


def test_pdf_sin_pdftoppm_falla_tipado_claro_sin_llamadas_http() -> None:
    with ServidorFalso() as servidor:
        proveedor = _proveedor(
            servidor, binario_pdftoppm="pdftoppm-inexistente-docagent"
        )
        documento = _doc(
            contenido=b"%PDF-1.4\n% sintetico\n", tipo_archivo="pdf", paginas=1
        )

        with pytest.raises(ErrorProveedor) as exc_info:
            proveedor.clasificar(documento)

        error = exc_info.value
        assert error.codigo == "pdftoppm_no_disponible"
        assert error.transitorio is False
        assert error.cobro_confirmado is False
        assert "pdftoppm" in error.mensaje
        assert servidor.peticiones == []
        assert proveedor.llamadas_http == 0


# --------------------------------------------------- slice 4: presupuesto corrida


def test_presupuesto_de_corrida_corta_antes_de_la_siguiente_llamada_http() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(),
            opencode={"billing_source": "go-plus", "list_cost": 0.25},
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(
            servidor, presupuesto_usd_corrida=Decimal("0.25")
        )

        primera = proveedor.clasificar(_doc(doc_id=1))
        with pytest.raises(ErrorPresupuestoExcedido) as exc_info:
            proveedor.clasificar(_doc(doc_id=2))

        error = exc_info.value
        assert error.codigo == "presupuesto_excedido"
        assert error.transitorio is False
        assert error.cobro_confirmado is False
        assert primera.uso.costo_estimado_usd == Decimal("0.25")
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.25")


def test_presupuesto_de_corrida_tambien_corta_reintentos_internos_de_json() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "json invalido",
            opencode={"billing_source": "go-plus", "list_cost": 0.25},
        )
        servidor.encolar_chat(_clasificacion_json())
        proveedor = _proveedor(servidor, presupuesto_usd_corrida=Decimal("0.25"))

        with pytest.raises(ErrorPresupuestoExcedido) as exc_info:
            proveedor.clasificar(_doc())

        assert exc_info.value.codigo == "presupuesto_excedido"
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.25")


def test_modelo_sin_list_cost_ni_tabla_registra_costo_cero_y_advierte() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion_json(), prompt_tokens=1000, completion_tokens=100
        )
        proveedor = _proveedor(
            servidor,
            modelo_clasificacion="modelo-desconocido",
            precios_usd_por_millon={},
        )

        with _capturar_logs() as captura:
            resultado = proveedor.clasificar(_doc())

        assert resultado.uso.costo_estimado_usd == Decimal("0")
        assert any(
            registro.getMessage() == "costo_proveedor_no_disponible"
            for registro in captura.registros
        )
        llamada = next(
            d for d in _datos_de(captura) if d.get("costo_origen") == "desconocido"
        )
        assert llamada["costo_estimado_usd"] == "0"
        assert llamada["modelo"] == "modelo-desconocido"
