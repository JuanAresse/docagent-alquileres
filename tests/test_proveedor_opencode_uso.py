"""Resumen agregado de ``usage.opencode`` por modelo en ProveedorOpenCodeGo."""

from __future__ import annotations

import json
from decimal import Decimal

from ayudas_recepcion import PNG_1X1
from docagent.proveedores import ProveedorOpenCodeGo
from servidor_http_falso import ServidorFalso

CLAVE_FALSA = "clave-sintetica-uso-opencode"


def _clasificacion() -> str:
    return json.dumps({"tipo": "dni", "calidad": "legible", "confianza": "alta"})


def _extraccion() -> str:
    return json.dumps(
        {
            "campos": {
                "numero_dni": {
                    "valor": "44505717",
                    "evidencia": {"pagina": 1, "fragmento": "44.505.717", "bbox": None},
                }
            }
        },
        ensure_ascii=False,
    )


def test_resumen_uso_opencode_agrega_por_modelo_tokens_list_cost_allowance_y_http() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion(),
            prompt_tokens=1200,
            completion_tokens=300,
            opencode={
                "billing_source": "go-plus",
                "list_cost": 0.0005,
                "allowance": 0.0006,
                "tokens": {
                    "input": 1200,
                    "output": 300,
                    "reasoning": 40,
                    "cache_read": 10,
                    "cache_write_5m": 5,
                    "cache_write_1h": 0,
                },
            },
        )
        servidor.encolar_chat(
            _extraccion(),
            prompt_tokens=1500,
            completion_tokens=400,
            opencode={
                "billing_source": "go-plus",
                "list_cost": 0.0009,
                "allowance": 0.00108,
                "tokens": {
                    "input": 1500,
                    "output": 400,
                    "reasoning": 20,
                    "cache_read": 0,
                    "cache_write_5m": 0,
                    "cache_write_1h": 0,
                },
            },
        )
        proveedor = ProveedorOpenCodeGo(
            api_key=CLAVE_FALSA,
            base_url=servidor.base_url,
            sesion_id="sesion-uso-1",
            modelo_clasificacion="modelo-clasificacion",
            modelo_extraccion="modelo-extraccion",
        )
        from docagent.proveedores import DocumentoEntrada

        documento = DocumentoEntrada(
            id=1,
            sha256="a" * 64,
            tipo_archivo="png",
            paginas=1,
            contenido=PNG_1X1,
        )
        proveedor.clasificar(documento)
        proveedor.extraer(documento, "dni")

        resumen = proveedor.resumen_uso_opencode()
        assert resumen["sesion_id"] == "sesion-uso-1"
        assert resumen["proveedor"] == "opencode-go"
        assert set(resumen["por_modelo"]) == {"modelo-clasificacion", "modelo-extraccion"}

        clasificacion = resumen["por_modelo"]["modelo-clasificacion"]
        assert clasificacion["proveedor"] == "opencode-go"
        assert clasificacion["modelo"] == "modelo-clasificacion"
        assert clasificacion["llamadas_http"] == 1
        assert clasificacion["tokens_entrada"] == 1200
        assert clasificacion["tokens_salida"] == 300
        assert clasificacion["tokens_opencode"] == {
            "cache_read": 10,
            "cache_write_1h": 0,
            "cache_write_5m": 5,
            "input": 1200,
            "output": 300,
            "reasoning": 40,
        }
        assert clasificacion["list_cost_usd"] == "0.0005"
        assert clasificacion["allowance_usd"] == "0.0006"
        assert clasificacion["billing_source"] == "go-plus"

        extraccion = resumen["por_modelo"]["modelo-extraccion"]
        assert extraccion["llamadas_http"] == 1
        assert extraccion["tokens_entrada"] == 1500
        assert extraccion["tokens_salida"] == 400
        assert extraccion["tokens_opencode"]["reasoning"] == 20
        assert extraccion["list_cost_usd"] == "0.0009"
        assert extraccion["allowance_usd"] == "0.00108"
        assert extraccion["billing_source"] == "go-plus"

        total = resumen["total"]
        assert total["llamadas_http"] == 2
        assert total["tokens_entrada"] == 2700
        assert total["tokens_salida"] == 700
        assert total["list_cost_usd"] == "0.0014"
        assert total["allowance_usd"] == "0.00168"
        assert total["tokens_opencode"]["reasoning"] == 60
        assert total["tokens_opencode"]["cache_read"] == 10
        assert proveedor.costo_corrida_usd == Decimal("0.0014")


def test_resumen_uso_opencode_cuenta_reintentos_y_llamadas_sin_usage() -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            "no es json",
            prompt_tokens=100,
            completion_tokens=10,
            opencode={
                "billing_source": "go-plus",
                "list_cost": 0.0001,
                "allowance": 0.00012,
                "tokens": {"input": 100, "output": 10},
            },
        )
        servidor.encolar_chat(
            _clasificacion(),
            prompt_tokens=200,
            completion_tokens=20,
            opencode={
                "billing_source": "go-plus",
                "list_cost": 0.0002,
                "allowance": 0.00024,
                "tokens": {"input": 200, "output": 20},
            },
        )
        servidor.encolar(
            status=500,
            cuerpo={"error": "fallo"},
        )
        proveedor = ProveedorOpenCodeGo(
            api_key=CLAVE_FALSA,
            base_url=servidor.base_url,
            sesion_id="sesion-uso-2",
        )
        from docagent.proveedores import DocumentoEntrada, ErrorProveedor

        documento = DocumentoEntrada(
            id=1,
            sha256="a" * 64,
            tipo_archivo="png",
            paginas=1,
            contenido=PNG_1X1,
        )
        proveedor.clasificar(documento)
        try:
            proveedor.clasificar(documento)
        except ErrorProveedor:
            pass
        else:  # pragma: no cover - el guion siempre falla
            raise AssertionError("se esperaba ErrorProveedor")

        resumen = proveedor.resumen_uso_opencode()
        modelo = resumen["por_modelo"]["deepseek-v4.1-flash"]
        assert modelo["llamadas_http"] == 3
        assert modelo["llamadas_con_usage_opencode"] == 2
        assert modelo["tokens_entrada"] == 300
        assert modelo["tokens_salida"] == 30
        assert modelo["list_cost_usd"] == "0.0003"
        assert modelo["allowance_usd"] == "0.00036"
        assert modelo["billing_source"] == "go-plus"
        assert resumen["total"]["llamadas_http"] == 3
