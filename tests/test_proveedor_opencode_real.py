"""Prueba de humo real de OpenCode Go (marcada ``real``; requiere clave y opt-in).

No corre en el camino por defecto: ``pyproject.toml`` excluye ``real`` e
``integracion`` con ``-m 'not integracion and not real'`` y el fixture autouse
de ``conftest.py`` limpia ``OPENCODE_API_KEY`` salvo para tests marcados
``real``. Además exige ``DOCAGENT_RUN_REAL=1`` explícito y la clave en el
entorno del proceso para no disparar gasto real por accidente. Para ejecutarlo,
exportar la clave desde ``.env.local`` sin imprimirla y correr:

    DOCAGENT_RUN_REAL=1 pytest -m real tests/test_proveedor_opencode_real.py -q -s

Hace una clasificación y una extracción mínimas sobre una imagen sintética del
dataset versionado (``dev-001/dni_frente.png``, sin poppler), con presupuesto
acotado (USD 0,05), y solo imprime metadatos: modelo, tokens, ``usage.opencode``
observado, latencia y validez del resultado. Nunca imprime la clave ni valores
de campos del documento.
"""

from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from docagent.config import Settings
from docagent.proveedores import (
    DocumentoEntrada,
    PropuestaClasificacion,
    PropuestaExtraccion,
    ProveedorOpenCodeGo,
    crear_proveedor,
)

RAIZ_REPO = Path(__file__).resolve().parents[1]
DOCUMENTO_SMOKE = RAIZ_REPO / "data" / "sintetico" / "v1" / "dev" / "dev-001" / "dni_frente.png"


@pytest.mark.real
def test_smoke_real_clasificacion_y_extraccion_sobre_dni_sintetico() -> None:
    if os.environ.get("DOCAGENT_RUN_REAL") != "1":
        pytest.skip(
            "smoke real desactivado: definir DOCAGENT_RUN_REAL=1 y OPENCODE_API_KEY explícitamente"
        )
    clave = os.environ.get("OPENCODE_API_KEY")
    if clave is None or not clave.strip():
        pytest.skip(
            "pendiente de clave OpenCode Go: definir OPENCODE_API_KEY para el smoke real"
        )
    assert DOCUMENTO_SMOKE.is_file(), f"falta el documento sintético {DOCUMENTO_SMOKE}"
    contenido = DOCUMENTO_SMOKE.read_bytes()

    settings = Settings(
        _env_file=None,
        proveedor="opencode-go",
        opencode_api_key=clave,
        opencode_go_base_url="https://opencode.ai/inference/go/openai/v1",
        modelo_clasificacion="deepseek-v4.1-flash",
        modelo_extraccion="deepseek-v4.1-flash",
        max_paginas_envio=1,
        max_tokens_respuesta=1024,
        presupuesto_usd_corrida=Decimal("0.05"),
        presupuesto_usd_legajo=Decimal("0.05"),
    )
    proveedor = crear_proveedor(settings)
    assert isinstance(proveedor, ProveedorOpenCodeGo)

    documento = DocumentoEntrada(
        id=1,
        sha256=hashlib.sha256(contenido).hexdigest(),
        tipo_archivo="png",
        paginas=1,
        contenido=contenido,
    )

    try:
        clasificacion = proveedor.clasificar(documento)
        assert isinstance(clasificacion.propuesta, PropuestaClasificacion)
        uso_opencode_clasificacion: dict[str, Any] | None = proveedor.ultimo_usage_opencode

        extraccion = proveedor.extraer(documento, "dni")
        assert isinstance(extraccion.propuesta, PropuestaExtraccion)
        uso_opencode_extraccion: dict[str, Any] | None = proveedor.ultimo_usage_opencode

        assert clasificacion.propuesta.tipo.value == "dni"
        assert clasificacion.uso.proveedor == "opencode-go"
        assert clasificacion.uso.modelo == "deepseek-v4.1-flash"
        assert clasificacion.uso.version_prompt == "clasificacion@1"
        assert clasificacion.uso.tokens_entrada > 0
        assert clasificacion.uso.tokens_salida > 0
        assert clasificacion.uso.costo_estimado_usd >= 0
        assert extraccion.uso.version_prompt == "extraccion@1"
        assert extraccion.uso.tokens_entrada > 0
        assert extraccion.uso.tokens_salida > 0
        assert extraccion.uso.costo_estimado_usd >= 0
        assert extraccion.propuesta.campos, "la extracción real no devolvió campos"
        assert proveedor.costo_corrida_usd <= Decimal("0.05")

        metadatos: dict[str, Any] = {
            "documento": "data/sintetico/v1/dev/dev-001/dni_frente.png",
            "proveedor": proveedor.nombre,
            "sesion_id": proveedor.sesion_id,
            "clasificacion": {
                "modelo": clasificacion.uso.modelo,
                "version_prompt": clasificacion.uso.version_prompt,
                "tokens_entrada": clasificacion.uso.tokens_entrada,
                "tokens_salida": clasificacion.uso.tokens_salida,
                "costo_estimado_usd": str(clasificacion.uso.costo_estimado_usd),
                "latencia_ms": clasificacion.uso.latencia_ms,
                "resultado_valido": True,
                "tipo": clasificacion.propuesta.tipo.value,
                "calidad": clasificacion.propuesta.calidad.value,
                "confianza": clasificacion.propuesta.confianza.value,
                "usage_opencode": uso_opencode_clasificacion,
            },
            "extraccion": {
                "modelo": extraccion.uso.modelo,
                "version_prompt": extraccion.uso.version_prompt,
                "tokens_entrada": extraccion.uso.tokens_entrada,
                "tokens_salida": extraccion.uso.tokens_salida,
                "costo_estimado_usd": str(extraccion.uso.costo_estimado_usd),
                "latencia_ms": extraccion.uso.latencia_ms,
                "resultado_valido": True,
                "campos_extraidos": len(extraccion.propuesta.campos),
                "campos_con_evidencia": sorted(
                    nombre
                    for nombre, campo in extraccion.propuesta.campos.items()
                    if campo.evidencia.fragmento.strip()
                ),
                "usage_opencode": uso_opencode_extraccion,
            },
            "costo_corrida_usd": str(proveedor.costo_corrida_usd),
            "llamadas_http": proveedor.llamadas_http,
        }
        print("SMOKE_REAL " + json.dumps(metadatos, ensure_ascii=False, sort_keys=True))
    finally:
        proveedor.cerrar()
