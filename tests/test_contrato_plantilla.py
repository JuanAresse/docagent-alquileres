"""Costura del Generador de contrato: plantilla, contexto, DOCX y conversores PDF."""

from __future__ import annotations

import hashlib
import io
import sys
from datetime import date

import pytest
from docx import Document
from pypdf import PdfReader

from ayudas_contrato import (
    VALORES_ESPERADOS_DEV001,
    contenido_snapshot_fijo,
    contexto_dev001,
    texto_golden,
)
from docagent.contrato import (
    LEYENDA_SINTETICA,
    MARCADORES_PLANTILLA,
    VERSION_PLANTILLA,
    ContextoContrato,
    ConvertidorPdfFalso,
    ErrorConversionPdf,
    LibreOfficeConvertidor,
    construir_contexto,
    extraer_texto_docx,
    extraer_texto_pdf,
    formatear_fecha,
    formatear_monto,
    normalizar_texto,
    renderizar_docx,
    renderizar_parrafos,
)
from docagent.dominio import ErrorDominio, ErrorValidacionDominio
from docagent.revision import DocumentoSnapshot

MARCADORES_ESPERADOS = (
    "locador_nombre",
    "locatario_nombre",
    "numero_dni",
    "inmueble_domicilio",
    "monto_alquiler",
    "moneda",
    "fecha_inicio",
    "fecha_fin",
    "fecha_firma",
    "ingreso_neto",
    "empleador",
    "ingreso_declarado",
    "fecha_emision",
)


def test_formato_visible_de_fechas_y_montos_es_determinista() -> None:
    assert formatear_fecha("2026-07-22") == "22/07/2026"
    assert formatear_fecha("2028-08-20") == "20/08/2028"
    assert formatear_fecha("2026-01-05") == "05/01/2026"
    assert formatear_monto("640000.00") == "$ 640.000,00"
    assert formatear_monto("2476800.00") == "$ 2.476.800,00"
    assert formatear_monto("0") == "$ 0,00"
    assert formatear_monto("1234.5") == "$ 1.234,50"

    for bruto in ("22/07/2026", "2026-13-01", "no-es-fecha", ""):
        with pytest.raises(ErrorValidacionDominio) as exc_fecha:
            formatear_fecha(bruto)
        assert exc_fecha.value.codigo == "dato_invalido"
    for bruto in ("abc", "", "NaN"):
        with pytest.raises(ErrorValidacionDominio) as exc_monto:
            formatear_monto(bruto)
        assert exc_monto.value.codigo == "dato_invalido"


def test_plantilla_versionada_declara_los_trece_marcadores_y_la_leyenda() -> None:
    assert VERSION_PLANTILLA == "contrato_locacion@1"
    assert LEYENDA_SINTETICA == "DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL"
    assert tuple(sorted(MARCADORES_PLANTILLA)) == tuple(sorted(MARCADORES_ESPERADOS))
    parrafos = "\n".join(renderizar_parrafos(contexto_dev001()))
    for seccion in (
        "PRIMERA — PARTES",
        "SEGUNDA — OBJETO",
        "TERCERA — PLAZO",
        "CUARTA — PRECIO",
        "QUINTA — FIRMA",
        "ANEXO — SOLVENCIA",
    ):
        assert seccion in parrafos
    assert parrafos.count(LEYENDA_SINTETICA) >= 1
    assert "Fecha de emisión: 10/03/2026" in parrafos


def test_construir_contexto_mapea_por_tipo_formatea_y_solo_usa_el_snapshot() -> None:
    contexto = construir_contexto(contenido_snapshot_fijo(), date(2026, 3, 10))
    assert isinstance(contexto, ContextoContrato)
    assert set(ContextoContrato.model_fields) == set(MARCADORES_ESPERADOS)
    volcado = contexto.model_dump()
    assert volcado == VALORES_ESPERADOS_DEV001
    # Campos canónicos fuera de la plantilla (apellidos, CUIL, etc.) no se exponen.
    texto = " ".join(renderizar_parrafos(contexto))
    assert "34508525" in texto
    assert "20345085255" not in texto
    assert "2026-07-10" not in texto


def test_construir_contexto_falla_ruidosamente_si_falta_un_dato_requerido() -> None:
    base = contenido_snapshot_fijo()
    sin_dni = base.model_copy(
        update={
            "documentos": [
                documento.model_copy(
                    update={"campos": {"fecha_vencimiento": "2030-10-25"}}
                )
                if documento.tipo == "dni"
                else documento
                for documento in base.documentos
            ]
        }
    )
    with pytest.raises(ErrorValidacionDominio) as exc_info:
        construir_contexto(sin_dni, date(2026, 3, 10))
    assert exc_info.value.codigo == "dato_requerido_faltante"
    assert "numero_dni" in exc_info.value.mensaje
    assert exc_info.value.estado_http == 422
    campos = [detalle["campo"] for detalle in exc_info.value.detalles]
    assert campos == ["numero_dni"]

    sin_recibo = base.model_copy(
        update={
            "documentos": [
                documento for documento in base.documentos if documento.tipo != "recibo_sueldo"
            ]
        }
    )
    with pytest.raises(ErrorValidacionDominio) as exc_recibo:
        construir_contexto(sin_recibo, date(2026, 3, 10))
    assert exc_recibo.value.codigo == "dato_requerido_faltante"
    assert "empleador" in exc_recibo.value.mensaje
    assert "ingreso_neto" in exc_recibo.value.mensaje


def test_construir_contexto_unifica_duplicados_coincidentes_y_falla_en_conflicto() -> None:
    base = contenido_snapshot_fijo()
    contrato = next(
        documento for documento in base.documentos if documento.tipo == "contrato_alquiler"
    )
    copia = DocumentoSnapshot(
        documento_id=99,
        tipo="contrato_alquiler",
        campos=dict(contrato.campos),
    )
    coincidente = base.model_copy(update={"documentos": [*base.documentos, copia]})
    contexto = construir_contexto(coincidente, date(2026, 3, 10))
    assert contexto.monto_alquiler == "$ 640.000,00"

    campos_conflictivos = dict(contrato.campos)
    campos_conflictivos["monto_alquiler"] = "700000.00"
    conflictivo = base.model_copy(
        update={
            "documentos": [
                *base.documentos,
                DocumentoSnapshot(
                    documento_id=99, tipo="contrato_alquiler", campos=campos_conflictivos
                ),
            ]
        }
    )
    with pytest.raises(ErrorValidacionDominio) as exc_info:
        construir_contexto(conflictivo, date(2026, 3, 10))
    assert exc_info.value.codigo == "valor_en_conflicto"
    assert "monto_alquiler" in exc_info.value.mensaje


def test_renderizar_falla_si_falta_un_valor_o_queda_un_marcador_residual() -> None:
    datos = contexto_dev001().model_dump()
    datos_vacios = dict(datos)
    datos_vacios["locador_nombre"] = "   "
    with pytest.raises(ErrorValidacionDominio) as exc_vacio:
        renderizar_parrafos(ContextoContrato.model_validate(datos_vacios))
    assert exc_vacio.value.codigo == "dato_requerido_faltante"
    assert "locador_nombre" in exc_vacio.value.mensaje

    for valor in ("ACME {{otro}}", "ACME }}", "ACME <<x", "ACME >>"):
        datos_raros = dict(datos)
        datos_raros["locador_nombre"] = valor
        with pytest.raises(ErrorValidacionDominio) as exc_residual:
            renderizar_parrafos(ContextoContrato.model_validate(datos_raros))
        assert exc_residual.value.codigo == "marcador_residual"


def test_render_texto_y_docx_son_deterministas_sin_marcadores_y_con_todos_los_valores() -> None:
    contexto = contexto_dev001()
    parrafos = renderizar_parrafos(contexto)
    texto = " ".join(parrafos)
    for marcador in ("{{", "}}", "<<", ">>"):
        assert marcador not in texto
    for valor in VALORES_ESPERADOS_DEV001.values():
        assert valor in texto

    docx_uno = renderizar_docx(contexto)
    docx_dos = renderizar_docx(contexto)
    assert docx_uno == docx_dos
    assert hashlib.sha256(docx_uno).hexdigest() == hashlib.sha256(docx_dos).hexdigest()
    assert extraer_texto_docx(docx_uno) == "\n".join(parrafos)
    assert normalizar_texto(extraer_texto_docx(docx_uno)) == normalizar_texto(texto)
    documento = Document(io.BytesIO(docx_uno))
    assert documento.core_properties.author == "DocAgent (demo sintética)"
    assert documento.core_properties.title == "Contrato de locación — contrato_locacion@1"
    assert documento.core_properties.created is not None


def test_convertidor_falso_genera_el_mismo_pdf_determinista_y_cuenta_llamadas() -> None:
    docx = renderizar_docx(contexto_dev001())
    convertidor = ConvertidorPdfFalso()
    pdf_uno = convertidor.convertir(docx)
    pdf_dos = convertidor.convertir(docx)
    assert convertidor.total_llamadas == 2
    assert pdf_uno == pdf_dos
    assert pdf_uno.startswith(b"%PDF-")
    assert len(PdfReader(io.BytesIO(pdf_uno)).pages) >= 1
    texto_pdf = extraer_texto_pdf(pdf_uno)
    assert normalizar_texto(texto_pdf) == normalizar_texto(extraer_texto_docx(docx))
    for marcador in ("{{", "}}", "<<", ">>"):
        assert marcador not in texto_pdf
    for valor in VALORES_ESPERADOS_DEV001.values():
        assert valor in normalizar_texto(texto_pdf)


def test_convertidor_falso_puede_fallar_de_forma_tipificada_y_luego_recuperarse() -> None:
    docx = renderizar_docx(contexto_dev001())
    convertidor = ConvertidorPdfFalso(fallar_siempre=True)
    with pytest.raises(ErrorConversionPdf) as exc_info:
        convertidor.convertir(docx)
    assert exc_info.value.codigo == "pdf_conversion_fallida"
    assert exc_info.value.estado_http == 500
    assert convertidor.total_llamadas == 1
    convertidor.fallar_siempre = False
    assert convertidor.convertir(docx).startswith(b"%PDF-")
    assert convertidor.total_llamadas == 2


def test_libreoffice_convertidor_falla_claro_si_falta_el_binario_o_la_conversion_falla() -> None:
    docx = renderizar_docx(contexto_dev001())
    inexistente = LibreOfficeConvertidor(soffice="binario-inexistente-docagent-08")
    with pytest.raises(ErrorDominio) as exc_info:
        inexistente.convertir(docx)
    assert isinstance(exc_info.value, ErrorConversionPdf)
    assert exc_info.value.codigo == "pdf_no_disponible"
    assert "LibreOffice" in exc_info.value.mensaje or "soffice" in exc_info.value.mensaje
    assert exc_info.value.estado_http == 500

    # Un ejecutable que existe pero no convierte nada falla con código estable.
    falso_binario = LibreOfficeConvertidor(soffice=sys.executable, timeout_segundos=10.0)
    with pytest.raises(ErrorConversionPdf) as exc_fallida:
        falso_binario.convertir(docx)
    assert exc_fallida.value.codigo == "pdf_conversion_fallida"


def test_texto_del_docx_y_del_pdf_falso_coinciden_con_el_golden_fijo() -> None:
    contexto = contexto_dev001()
    docx = renderizar_docx(contexto)
    pdf = ConvertidorPdfFalso().convertir(docx)
    golden = texto_golden()

    texto_docx = normalizar_texto(extraer_texto_docx(docx))
    texto_pdf = normalizar_texto(extraer_texto_pdf(pdf))
    assert texto_docx == golden
    assert texto_pdf == golden
    assert texto_docx == texto_pdf
    for valor in VALORES_ESPERADOS_DEV001.values():
        assert valor in golden
    assert LEYENDA_SINTETICA in golden


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
