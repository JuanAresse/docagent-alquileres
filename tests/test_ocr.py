"""Motor OCR: contrato de OcrFalso, perturbación sembrada y Tesseract unitario."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from docagent.ocr import (
    ErrorOcr,
    MotorOcr,
    OcrFalso,
    PaginaOcr,
    TesseractOcr,
    TextoPorPagina,
    crear_ocr,
)
from docagent.proveedores import DocumentoEntrada

SHA_A = "a" * 64
SHA_B = "b" * 64


def _documento(sha256: str = SHA_A, tipo_archivo: str = "png") -> DocumentoEntrada:
    return DocumentoEntrada(
        id=1,
        sha256=sha256,
        tipo_archivo=tipo_archivo,  # type: ignore[arg-type]
        paginas=1,
        contenido=b"contenido-sintetico",
    )


def _fixtures() -> dict[str, dict[str, Any]]:
    return {
        SHA_A: {
            "paginas": [
                {
                    "numero": 1,
                    "texto": "APELLIDOS\nZamora\nNOMBRES\nEsteban",
                    "ancho": 640,
                    "alto": 400,
                }
            ]
        },
        SHA_B: {
            "paginas": [
                {"numero": 1, "texto": "Página 1 sin dimensiones"},
                {"numero": 2, "texto": "Página 2", "ancho": 800, "alto": 1130},
            ]
        },
    }


def test_ocr_falso_cumple_el_protocolo_motor_ocr() -> None:
    motor = OcrFalso(fixtures=_fixtures())
    assert isinstance(motor, MotorOcr)
    assert motor.nombre == "falso"
    assert motor.version == "falso@1"


def test_ocr_falso_devuelve_fixture_por_sha256_con_dimensiones_opcionales() -> None:
    motor = OcrFalso(fixtures=_fixtures())

    resultado = motor.ocr(_documento(SHA_B, "pdf"))

    assert isinstance(resultado, TextoPorPagina)
    assert [pagina.numero for pagina in resultado.paginas] == [1, 2]
    assert resultado.paginas[0].ancho is None
    assert resultado.paginas[1].ancho == 800
    assert resultado.paginas[1].alto == 1130
    assert motor.llamadas == {SHA_B: 1}
    assert motor.llamadas_por_documento(SHA_B) == 1
    assert motor.total_llamadas == 1

    motor.ocr(_documento(SHA_B, "pdf"))
    assert motor.llamadas == {SHA_B: 2}
    assert motor.total_llamadas == 2


def test_ocr_falso_sin_fixture_devuelve_texto_vacio_y_cuenta_la_llamada() -> None:
    motor = OcrFalso(fixtures={})

    resultado = motor.ocr(_documento(SHA_A))

    assert resultado == TextoPorPagina(paginas=[])
    assert motor.total_llamadas == 1


def test_ocr_falso_valida_el_formato_de_fixtures() -> None:
    with pytest.raises(ValidationError):
        OcrFalso(fixtures={SHA_A: {"paginas": [{"numero": 0, "texto": "x"}]}})
    with pytest.raises(ValidationError):
        OcrFalso(fixtures={SHA_A: {"paginas": [], "extra": 1}})
    with pytest.raises(ValidationError):
        OcrFalso(fixtures={SHA_A: {"paginas": [{"numero": 1, "texto": "x", "otro": 1}]}})
    motor = OcrFalso(fixtures={SHA_A: TextoPorPagina(paginas=[PaginaOcr(numero=1, texto="ok")])})
    assert motor.ocr(_documento(SHA_A)).paginas[0].texto == "ok"


def test_ocr_falso_perturbacion_sembrada_es_determinista() -> None:
    base = _fixtures()
    primero = OcrFalso(fixtures=base, semilla=7, tasa_error=1.0)
    segundo = OcrFalso(fixtures=base, semilla=7, tasa_error=1.0)

    salida_primero = primero.ocr(_documento(SHA_A))
    salida_segundo = segundo.ocr(_documento(SHA_A))

    assert salida_primero == salida_segundo
    assert salida_primero.paginas[0].texto == ""
    assert salida_primero.paginas[0].ancho == 640
    assert salida_primero.paginas[0].alto == 400

    sin_error = OcrFalso(fixtures=base, semilla=7, tasa_error=0.0)
    assert sin_error.ocr(_documento(SHA_A)) == OcrFalso(fixtures=base).ocr(_documento(SHA_A))


def test_ocr_falso_perturbacion_parcial_es_reproducible_por_semilla() -> None:
    base = {
        SHA_A: {
            "paginas": [
                {"numero": numero, "texto": f"texto {numero}", "ancho": 10, "alto": 10}
                for numero in range(1, 21)
            ]
        }
    }
    motor = OcrFalso(fixtures=base, semilla=123, tasa_error=0.5)
    resultado = motor.ocr(_documento(SHA_A))
    vacias = [pagina.numero for pagina in resultado.paginas if pagina.texto == ""]
    assert 0 < len(vacias) < 20
    assert motor.ocr(_documento(SHA_A)) == resultado


def test_ocr_falso_perturbacion_invalida_falla_al_construir() -> None:
    with pytest.raises(ValueError):
        OcrFalso(fixtures=_fixtures(), tasa_error=1.2, semilla=1)
    with pytest.raises(ValueError):
        OcrFalso(fixtures=_fixtures(), tasa_error=0.2)
    with pytest.raises(ValueError):
        OcrFalso(fixtures=_fixtures(), tasa_error=-0.1, semilla=1)


def test_ocr_falso_fallar_en_falla_una_vez_y_luego_responde() -> None:
    motor = OcrFalso(fixtures=_fixtures(), fallar_en={SHA_A})

    with pytest.raises(ErrorOcr) as exc_info:
        motor.ocr(_documento(SHA_A))
    assert exc_info.value.codigo == "fallo_simulado_ocr"
    assert exc_info.value.transitorio is True
    assert "contenido-sintetico" not in exc_info.value.mensaje
    assert motor.llamadas_por_documento(SHA_A) == 1

    resultado = motor.ocr(_documento(SHA_A))
    assert resultado.paginas[0].texto.startswith("APELLIDOS")
    assert motor.llamadas_por_documento(SHA_A) == 2


def test_ocr_falso_fallar_siempre_falla_en_cada_llamada() -> None:
    motor = OcrFalso(fixtures=_fixtures(), fallar_siempre={SHA_A})
    for intento in (1, 2):
        with pytest.raises(ErrorOcr):
            motor.ocr(_documento(SHA_A))
        assert motor.llamadas_por_documento(SHA_A) == intento


def test_tesseract_cumple_protocolo_y_construye_sin_binario() -> None:
    motor = TesseractOcr(idioma="spa")
    assert isinstance(motor, MotorOcr)
    assert motor.nombre == "tesseract"
    assert motor.version == "tesseract-spa@1"
    with pytest.raises(ValueError):
        TesseractOcr(idioma="spa; rm -rf /")
    with pytest.raises(ValueError):
        TesseractOcr(timeout_segundos=0)
    with pytest.raises(ValueError):
        TesseractOcr(resolucion_dpi=0)


def test_tesseract_binario_ausente_lanza_error_tipado_y_claro() -> None:
    motor = TesseractOcr(binario="tesseract-inexistente-ticket04")

    with pytest.raises(ErrorOcr) as exc_info:
        motor.ocr(_documento(SHA_A, "png"))

    error = exc_info.value
    assert error.codigo == "ocr_no_disponible"
    assert error.transitorio is False
    assert "tesseract-inexistente-ticket04" in error.mensaje
    assert error.a_dict() == {
        "codigo": "ocr_no_disponible",
        "mensaje": error.mensaje,
        "transitorio": False,
        "cobro_confirmado": False,
    }


def test_tesseract_pdf_requiere_pdftoppm_y_lo_reporta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _which(nombre: str) -> str | None:
        return "tesseract" if nombre == "tesseract" else None

    monkeypatch.setattr("docagent.ocr.tesseract.shutil.which", _which)
    motor = TesseractOcr()

    with pytest.raises(ErrorOcr) as exc_info:
        motor.ocr(_documento(SHA_B, "pdf"))

    assert exc_info.value.codigo == "ocr_no_disponible"
    assert "pdftoppm" in exc_info.value.mensaje


def test_crear_ocr_segun_settings(crear_settings: Any) -> None:
    from docagent.config import Settings

    por_defecto = crear_ocr(Settings(_env_file=None))
    assert isinstance(por_defecto, TesseractOcr)
    assert por_defecto.version == "tesseract-spa@1"

    falso = crear_ocr(Settings(_env_file=None, ocr="falso"))
    assert isinstance(falso, OcrFalso)

    con_idioma = crear_ocr(Settings(_env_file=None, ocr="tesseract", ocr_idioma="spa+eng"))
    assert con_idioma.version == "tesseract-spa+eng@1"
