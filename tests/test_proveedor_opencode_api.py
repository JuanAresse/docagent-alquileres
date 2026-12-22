"""Integración de ProveedorOpenCodeGo: pipeline, presupuesto y redacción (servidor falso)."""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ayudas_recepcion import JPG_1X1, MOMENTO_FIJO, PNG_1X1, reloj_fijo, settings_de
from docagent.api import create_app
from docagent.config import Settings
from docagent.db import crear_base_datos
from docagent.dominio import NombrePaso
from docagent.ocr import OcrFalso
from docagent.pipeline import obtener_uso
from docagent.proveedores import ProveedorOpenCodeGo
from servidor_http_falso import RespuestaGuionada, ServidorFalso

CLAVE_FALSA = "clave-sintetica-redaccion-9f8e7d"


def _subir(
    client: TestClient, archivos: list[tuple[str, bytes, str]]
) -> dict[str, Any]:
    respuesta = client.post(
        "/api/legajos",
        files=[("archivos", (nombre, datos, tipo)) for nombre, datos, tipo in archivos],
    )
    assert respuesta.status_code == 201, respuesta.text
    cuerpo: dict[str, Any] = respuesta.json()
    return cuerpo


def _proveedor(servidor: ServidorFalso, **overrides: Any) -> ProveedorOpenCodeGo:
    opciones: dict[str, Any] = {
        "api_key": CLAVE_FALSA,
        "base_url": servidor.base_url,
        "sesion_id": "sesion-api-1",
    }
    opciones.update(overrides)
    return ProveedorOpenCodeGo(**opciones)


def _clasificacion(tipo: str = "dni") -> str:
    return json.dumps({"tipo": tipo, "calidad": "legible", "confianza": "alta"})


def test_presupuesto_por_legajo_corta_extraccion_sin_llamada_cuando_ya_alcanzo_el_tope(
    tmp_path: Path,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion("dni"),
            prompt_tokens=100,
            completion_tokens=20,
            opencode={"billing_source": "go-plus", "list_cost": 0.25},
        )
        settings = settings_de(
            tmp_path,
            presupuesto_usd_legajo=Decimal("0.25"),
            presupuesto_usd_corrida=Decimal("3.00"),
        )
        proveedor = _proveedor(
            servidor, presupuesto_usd_corrida=settings.presupuesto_usd_corrida
        )
        app = create_app(
            settings,
            reloj=reloj_fijo(MOMENTO_FIJO),
            proveedor=proveedor,
            ocr=OcrFalso(fixtures={}),
        )
        with TestClient(app) as client:
            creado = _subir(client, [("dni.png", PNG_1X1, "image/png")])
            legajo_id = creado["id"]
            respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
            reintento = client.post(f"/api/legajos/{legajo_id}/procesar")

        assert respuesta.status_code == 200, respuesta.text
        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "error_procesamiento"
        pasos = {p["paso"]: p for p in cuerpo["pasos"]}
        assert pasos["clasificacion"]["estado"] == "completado"
        assert pasos["extraccion"]["estado"] == "fallido"
        error = pasos["extraccion"]["error"]
        assert error["codigo"] == "presupuesto_excedido"
        assert error["transitorio"] is False
        assert error["cobro_confirmado"] is False
        assert error["mensaje"]

        assert cuerpo["documentos"][0]["clasificacion"]["tipo"] == "dni"
        assert cuerpo["campos"] == []
        assert cuerpo["uso_proveedor"]["llamadas"] == 1
        assert Decimal(cuerpo["uso_proveedor"]["costo_estimado_usd"]) == Decimal("0.25")
        # La clasificación se llamó una vez; la extracción se cortó antes del HTTP.
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1

        # Reintentar el Paso fallido tampoco llama al Proveedor: el acumulado ya alcanzó el tope.
        assert reintento.status_code == 200
        cuerpo_reintento = reintento.json()
        assert cuerpo_reintento["estado"] == "error_procesamiento"
        pasos_reintento = {p["paso"]: p for p in cuerpo_reintento["pasos"]}
        assert pasos_reintento["extraccion"]["estado"] == "fallido"
        assert pasos_reintento["extraccion"]["error"]["codigo"] == "presupuesto_excedido"
        assert pasos_reintento["extraccion"]["intento"] == 2
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.25")
        proveedor.cerrar()


def test_presupuesto_por_corrida_corta_el_segundo_legajo_con_presupuesto_excedido(
    tmp_path: Path,
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion("otro"),
            prompt_tokens=50,
            completion_tokens=10,
            opencode={"billing_source": "go-plus", "list_cost": 0.25},
        )
        servidor.encolar_chat(_clasificacion("dni"))
        settings = settings_de(
            tmp_path,
            presupuesto_usd_legajo=Decimal("0.25"),
            presupuesto_usd_corrida=Decimal("0.25"),
        )
        proveedor = _proveedor(
            servidor, presupuesto_usd_corrida=settings.presupuesto_usd_corrida
        )
        app = create_app(
            settings,
            reloj=reloj_fijo(MOMENTO_FIJO),
            proveedor=proveedor,
            ocr=OcrFalso(fixtures={}),
        )
        with TestClient(app) as client:
            legajo_uno = _subir(client, [("otro.png", PNG_1X1, "image/png")])
            respuesta_uno = client.post(f"/api/legajos/{legajo_uno['id']}/procesar")
            legajo_dos = _subir(client, [("dni.jpg", JPG_1X1, "image/jpeg")])
            respuesta_dos = client.post(f"/api/legajos/{legajo_dos['id']}/procesar")

        assert respuesta_uno.status_code == 200, respuesta_uno.text
        cuerpo_uno = respuesta_uno.json()
        assert cuerpo_uno["estado"] == "requiere_revision"
        pasos_uno = {p["paso"]: p for p in cuerpo_uno["pasos"]}
        assert pasos_uno["clasificacion"]["estado"] == "completado"
        assert pasos_uno["extraccion"]["estado"] == "completado"
        assert pasos_uno["verificacion"]["estado"] == "completado"
        assert cuerpo_uno["uso_proveedor"]["llamadas"] == 1
        assert Decimal(cuerpo_uno["uso_proveedor"]["costo_estimado_usd"]) == Decimal("0.25")

        assert respuesta_dos.status_code == 200, respuesta_dos.text
        cuerpo_dos = respuesta_dos.json()
        assert cuerpo_dos["estado"] == "error_procesamiento"
        pasos_dos = {p["paso"]: p for p in cuerpo_dos["pasos"]}
        assert pasos_dos["clasificacion"]["estado"] == "fallido"
        error = pasos_dos["clasificacion"]["error"]
        assert error["codigo"] == "presupuesto_excedido"
        assert error["transitorio"] is False
        assert error["cobro_confirmado"] is False
        assert pasos_dos["extraccion"]["estado"] == "pendiente"
        assert cuerpo_dos["uso_proveedor"]["llamadas"] == 0

        # La segunda llamada HTTP nunca se hizo: la guardia de corrida cortó antes.
        assert len(servidor.peticiones) == 1
        assert proveedor.llamadas_http == 1
        assert proveedor.costo_corrida_usd == Decimal("0.25")
        proveedor.cerrar()


def test_redaccion_de_clave_en_logs_errores_auditoria_uso_y_base(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion("recibo_sueldo"),
            prompt_tokens=111,
            completion_tokens=22,
            opencode={"billing_source": "go-plus", "list_cost": 0.001},
        )
        # La extracción responde 401 con un cuerpo que repite la clave: nada de eso
        # debe llegar al error, a los logs, a la Auditoría ni al uso.
        servidor.encolar(
            RespuestaGuionada(
                status=401,
                cuerpo={"error": f"clave inválida {CLAVE_FALSA} contenido-sintetico-secreto"},
            )
        )
        settings = settings_de(
            tmp_path,
            proveedor="opencode-go",
            opencode_api_key=CLAVE_FALSA,
            opencode_go_base_url=servidor.base_url,
            opencode_session_id="sesion-redaccion",
            modelo_clasificacion="modelo-clas",
            modelo_extraccion="modelo-extr",
        )
        app = create_app(
            settings,
            reloj=reloj_fijo(MOMENTO_FIJO),
            ocr=OcrFalso(fixtures={}),
        )
        proveedor = app.state.servicios.proveedor
        assert isinstance(proveedor, ProveedorOpenCodeGo)
        assert proveedor.nombre == "opencode-go"
        assert proveedor.modelo_clasificacion == "modelo-clas"
        assert proveedor.modelo_extraccion == "modelo-extr"
        assert proveedor.sesion_id == "sesion-redaccion"
        assert CLAVE_FALSA not in repr(settings)
        assert CLAVE_FALSA not in str(settings)
        assert CLAVE_FALSA not in repr(proveedor)

        with TestClient(app) as client:
            creado = _subir(client, [("recibo.png", PNG_1X1, "image/png")])
            legajo_id = creado["id"]
            respuesta = client.post(f"/api/legajos/{legajo_id}/procesar")
            detalle = client.get(f"/api/legajos/{legajo_id}")

        salida = capsys.readouterr()
        texto_expuesto = "\n".join(
            [salida.out, salida.err, respuesta.text, detalle.text]
        )
        assert CLAVE_FALSA not in texto_expuesto
        assert "contenido-sintetico-secreto" not in texto_expuesto
        assert "clave inválida" not in texto_expuesto
        # Los logs estructurados no incluyen contenido de documentos ni prompts.
        assert "proveedor_llamada" in salida.out
        assert "proveedor_error" in salida.out
        assert "data:image" not in salida.out
        assert "Sos un clasificador" not in salida.out
        assert "Sos un extractor" not in salida.out
        assert base64.b64encode(PNG_1X1).decode("ascii") not in salida.out
        for linea in salida.out.splitlines():
            if linea.strip().startswith("{"):
                json.loads(linea)

        cuerpo = respuesta.json()
        assert cuerpo["estado"] == "error_procesamiento"
        pasos = {p["paso"]: p for p in cuerpo["pasos"]}
        assert pasos["clasificacion"]["estado"] == "completado"
        assert pasos["extraccion"]["estado"] == "fallido"
        error = pasos["extraccion"]["error"]
        assert error["codigo"] == "proveedor_no_autorizado"
        assert error["transitorio"] is False
        assert error["cobro_confirmado"] is False
        assert CLAVE_FALSA not in json.dumps(error, ensure_ascii=False)

        # Uso registrado por la clasificación (una fila) con modelo configurado.
        db = crear_base_datos(settings.db_url)
        usos = obtener_uso(db, legajo_id)
        assert len(usos) == 1
        uso = usos[0]
        assert uso.proveedor == "opencode-go"
        assert uso.modelo == "modelo-clas"
        assert uso.version_prompt == "clasificacion@1"
        assert uso.tokens_entrada == 111
        assert uso.tokens_salida == 22
        assert uso.costo_estimado_usd == Decimal("0.001")
        assert uso.paso is NombrePaso.CLASIFICACION
        assert uso.latencia_ms >= 0
        with db.lectura() as con:
            filas_auditoria = con.execute(
                "SELECT payload_json FROM eventos_auditoria WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchall()
            filas_uso = con.execute(
                "SELECT proveedor, modelo, version_prompt, costo_estimado_usd "
                "FROM uso_proveedor WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchall()
            filas_pasos = con.execute(
                "SELECT error_json, resultado_json FROM pasos WHERE legajo_id = ?",
                (legajo_id,),
            ).fetchall()
        texto_db = " ".join(
            [str(fila["payload_json"]) for fila in filas_auditoria]
            + [str(tuple(fila)) for fila in filas_uso]
            + [
                f"{fila['error_json']} {fila['resultado_json']}"
                for fila in filas_pasos
            ]
        )
        assert CLAVE_FALSA not in texto_db
        assert "contenido-sintetico-secreto" not in texto_db
        archivo_db = tmp_path / "var" / "docagent.db"
        assert CLAVE_FALSA.encode("utf-8") not in archivo_db.read_bytes()

        # Headers reales y modelo configurado por llamada.
        assert len(servidor.peticiones) == 2
        for peticion in servidor.peticiones:
            assert peticion.headers["authorization"] == f"Bearer {CLAVE_FALSA}"
            assert peticion.headers["x-opencode-session"] == "sesion-redaccion"
            assert peticion.headers["user-agent"].startswith("docagent/")
        assert servidor.peticiones[0].cuerpo["model"] == "modelo-clas"
        assert servidor.peticiones[0].cuerpo["messages"][0]["content"].count(
            "clasificador"
        ) == 1
        assert servidor.peticiones[1].cuerpo["model"] == "modelo-extr"
        proveedor.cerrar()


def test_create_app_lee_clave_y_config_del_env_local_del_padre(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with ServidorFalso() as servidor:
        servidor.encolar_chat(
            _clasificacion("otro"),
            opencode={"billing_source": "go-plus", "list_cost": 0.0001},
        )
        clave = "clave-padre-sintetica-4411"
        repo = tmp_path / "docagent-alquileres"
        repo.mkdir()
        db_path = tmp_path / "var" / "docagent.db"
        data_dir = tmp_path / "var" / "datos"
        (tmp_path / ".env.local").write_text(
            "\n".join(
                [
                    f"OPENCODE_API_KEY={clave}",
                    f"OPENCODE_GO_BASE_URL={servidor.base_url}",
                    "DOCAGENT_PROVEEDOR=opencode-go",
                    f"DOCAGENT_DB_URL=sqlite:///{db_path.as_posix()}",
                    f"DOCAGENT_DATA_DIR={data_dir}",
                    "DOCAGENT_OCR=falso",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        monkeypatch.chdir(repo)

        settings = Settings()
        assert settings.opencode_api_key is not None
        assert settings.opencode_api_key.get_secret_value() == clave
        assert settings.proveedor == "opencode-go"
        app = create_app(
            settings,
            reloj=reloj_fijo(MOMENTO_FIJO),
            ocr=OcrFalso(fixtures={}),
        )
        proveedor = app.state.servicios.proveedor
        assert isinstance(proveedor, ProveedorOpenCodeGo)
        with TestClient(app) as client:
            creado = _subir(client, [("otro.png", PNG_1X1, "image/png")])
            respuesta = client.post(f"/api/legajos/{creado['id']}/procesar")

        salida = capsys.readouterr()
        assert respuesta.status_code == 200, respuesta.text
        assert respuesta.json()["estado"] == "requiere_revision"
        assert len(servidor.peticiones) == 1
        assert servidor.peticiones[0].headers["authorization"] == f"Bearer {clave}"
        assert clave not in salida.out + salida.err + respuesta.text
        assert clave not in repr(settings) + str(settings)
        assert clave not in repr(proveedor)
        proveedor.cerrar()
