"""Plantilla versionada ``contrato_locacion@1`` y construcción pura de su contexto.

La plantilla son cláusulas fijas sintéticas en español con marcadores
``{{campo}}``; el texto visible se construye exclusivamente desde el
``ContenidoSnapshot`` aprobado (nunca desde ``campos_extraidos``). Formatos
visibles deterministas:

- fechas: ``dd/mm/yyyy`` (``2026-07-22`` -> ``22/07/2026``);
- montos: ``$ 1.234.567,89`` (``2476800.00`` -> ``$ 2.476.800,00``);
- ``moneda``: código ISO de tres letras tal cual (``ARS``);
- ``numero_dni``: ocho dígitos sin separadores;
- textos: valor canónico del Snapshot;
- ``fecha_emision``: fecha UTC del reloj inyectado al generar.

Cualquier dato faltante o en conflicto entre Documentos del mismo tipo produce
un error de dominio claro antes de renderizar; ningún marcador puede quedar en
el texto final.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

from docx import Document
from docx.shared import Pt

from docagent.contrato.modelos import ContextoContrato
from docagent.dominio import ErrorValidacionDominio, TipoDocumento
from docagent.revision.modelos import ContenidoSnapshot

VERSION_PLANTILLA = "contrato_locacion@1"
LEYENDA_SINTETICA = "DOCUMENTO DE DEMOSTRACIÓN — SIN VALIDEZ LEGAL"

MARCADORES_PLANTILLA: tuple[str, ...] = (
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

# Mapeo explícito por tipo de documento del Snapshot: los campos canónicos que
# alimentan cada marcador de la plantilla (los demás campos del Snapshot se
# ignoran para el contrato).
CAMPOS_POR_TIPO_PLANTILLA: dict[TipoDocumento, tuple[str, ...]] = {
    TipoDocumento.DNI: ("numero_dni",),
    TipoDocumento.RECIBO_SUELDO: ("empleador", "ingreso_neto"),
    TipoDocumento.CONTRATO_ALQUILER: (
        "locador_nombre",
        "locatario_nombre",
        "inmueble_domicilio",
        "monto_alquiler",
        "moneda",
        "fecha_inicio",
        "fecha_fin",
        "fecha_firma",
        "ingreso_declarado",
    ),
    TipoDocumento.OTRO: (),
}

_CAMPOS_DEL_SNAPSHOT: tuple[str, ...] = tuple(
    marcador for marcador in MARCADORES_PLANTILLA if marcador != "fecha_emision"
)
_CAMPOS_FECHA: frozenset[str] = frozenset({"fecha_inicio", "fecha_fin", "fecha_firma"})
_CAMPOS_MONTO: frozenset[str] = frozenset(
    {"monto_alquiler", "ingreso_neto", "ingreso_declarado"}
)
_CAMPOS_TEXTO: frozenset[str] = frozenset(
    {
        "locador_nombre",
        "locatario_nombre",
        "inmueble_domicilio",
        "empleador",
    }
)

_PATRON_MARCADOR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")
_DELIMITADORES_PROHIBIDOS: tuple[str, ...] = ("{{", "}}", "<<", ">>")
_RE_MONEDA = re.compile(r"^[A-Z]{3}$")
_RE_DNI = re.compile(r"^\d{8}$")

EstiloBloque = Literal["titulo", "leyenda", "seccion", "parrafo"]


@dataclass(frozen=True)
class BloquePlantilla:
    """Bloque visible de la plantilla: estilo de render y texto con marcadores."""

    estilo: EstiloBloque
    texto: str


PLANTILLA: tuple[BloquePlantilla, ...] = (
    BloquePlantilla("titulo", "CONTRATO DE LOCACIÓN — DOCUMENTO DE DEMOSTRACIÓN"),
    BloquePlantilla("leyenda", LEYENDA_SINTETICA),
    BloquePlantilla(
        "parrafo",
        "El presente contrato de locación se celebra con fines exclusivamente "
        "demostrativos, con datos sintéticos y sin validez legal.",
    ),
    BloquePlantilla("seccion", "PRIMERA — PARTES"),
    BloquePlantilla(
        "parrafo",
        "Entre {{locador_nombre}}, en adelante «el locador», y {{locatario_nombre}}, "
        "titular del Documento Nacional de Identidad N° {{numero_dni}}, en adelante "
        "«el locatario», se celebra el presente contrato de locación.",
    ),
    BloquePlantilla("seccion", "SEGUNDA — OBJETO"),
    BloquePlantilla(
        "parrafo",
        "El locador da en locación al locatario el inmueble ubicado en "
        "{{inmueble_domicilio}}, destinado exclusivamente a vivienda.",
    ),
    BloquePlantilla("seccion", "TERCERA — PLAZO"),
    BloquePlantilla(
        "parrafo",
        "El plazo de la locación se extiende desde el {{fecha_inicio}} hasta el "
        "{{fecha_fin}}, y fue suscripto el {{fecha_firma}}.",
    ),
    BloquePlantilla("seccion", "CUARTA — PRECIO"),
    BloquePlantilla(
        "parrafo",
        "El monto mensual del alquiler es de {{monto_alquiler}} (moneda {{moneda}}), "
        "pagadero por mes adelantado.",
    ),
    BloquePlantilla("seccion", "QUINTA — FIRMA"),
    BloquePlantilla(
        "parrafo",
        "En prueba de conformidad, las partes firman el presente contrato en la fecha "
        "de firma indicada. El presente documento se emite el {{fecha_emision}} con "
        "fines de demostración.",
    ),
    BloquePlantilla("seccion", "ANEXO — SOLVENCIA"),
    BloquePlantilla(
        "parrafo",
        "A los fines de acreditar solvencia, el locatario declara un ingreso mensual de "
        "{{ingreso_declarado}}, respaldado por el recibo de sueldo emitido por "
        "{{empleador}}, con un ingreso neto de {{ingreso_neto}}.",
    ),
    BloquePlantilla("parrafo", "Fecha de emisión: {{fecha_emision}}"),
    BloquePlantilla("leyenda", LEYENDA_SINTETICA),
)


def normalizar_texto(texto: str) -> str:
    """Normaliza texto visible para comparar DOCX, PDF y golden (espacios colapsados)."""
    return " ".join(texto.split())


def formatear_fecha(valor: str) -> str:
    """Fecha ISO canónica ``YYYY-MM-DD`` -> visible ``dd/mm/yyyy``."""
    try:
        fecha = date.fromisoformat(valor)
    except (TypeError, ValueError) as exc:
        raise ErrorValidacionDominio(
            "El valor de fecha no es una fecha ISO válida para el contrato.",
            codigo="dato_invalido",
        ) from exc
    return f"{fecha.day:02d}/{fecha.month:02d}/{fecha.year:04d}"


def formatear_monto(valor: str) -> str:
    """Monto decimal canónico -> visible ``$ 1.234.567,89``."""
    try:
        monto = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ErrorValidacionDominio(
            "El valor de monto no es un decimal válido para el contrato.",
            codigo="dato_invalido",
        ) from exc
    if not monto.is_finite():
        raise ErrorValidacionDominio(
            "El valor de monto no es un decimal válido para el contrato.",
            codigo="dato_invalido",
        )
    cuantizado = monto.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    signo = "-" if cuantizado < 0 else ""
    entero, decimales = f"{abs(cuantizado):.2f}".split(".")
    entero_agrupado = f"{int(entero):,}".replace(",", ".")
    return f"{signo}$ {entero_agrupado},{decimales}"


def _error_faltante(campos: Sequence[str], mensaje: str | None = None) -> ErrorValidacionDominio:
    lista = ", ".join(campos)
    return ErrorValidacionDominio(
        mensaje
        or f"Faltan datos requeridos en el Snapshot aprobado para generar el contrato: {lista}.",
        codigo="dato_requerido_faltante",
        detalles=[{"campo": campo} for campo in campos],
    )


def _formatear_campo(campo: str, valor: str) -> str:
    if campo in _CAMPOS_FECHA:
        return formatear_fecha(valor)
    if campo in _CAMPOS_MONTO:
        return formatear_monto(valor)
    if campo == "moneda":
        if not _RE_MONEDA.fullmatch(valor):
            raise ErrorValidacionDominio(
                "El valor de moneda no es un código ISO de tres letras para el contrato.",
                codigo="dato_invalido",
            )
        return valor
    if campo == "numero_dni":
        if not _RE_DNI.fullmatch(valor):
            raise ErrorValidacionDominio(
                "El número de DNI no es válido para el contrato.",
                codigo="dato_invalido",
            )
        return valor
    if campo in _CAMPOS_TEXTO:
        return valor.strip()
    raise ErrorValidacionDominio(
        "El campo de plantilla no está soportado por el contrato.",
        codigo="dato_invalido",
    )


def construir_contexto(contenido: ContenidoSnapshot, fecha_emision: date) -> ContextoContrato:
    """Arma el contexto visible del contrato desde el Contenido del Snapshot aprobado.

    Mapea campos por tipo de documento (``dni`` -> ``numero_dni``;
    ``recibo_sueldo`` -> ``empleador``, ``ingreso_neto``; ``contrato_alquiler``
    -> el resto). Si hay varios Documentos del mismo tipo con el mismo campo,
    los valores coincidentes se unifican y los conflictivos fallan con
    ``valor_en_conflicto``. Un campo requerido ausente falla con
    ``dato_requerido_faltante``.
    """
    brutos: dict[str, str] = {}
    for documento in sorted(contenido.documentos, key=lambda item: item.documento_id):
        campos_mapeados = CAMPOS_POR_TIPO_PLANTILLA.get(documento.tipo, ())
        for campo in campos_mapeados:
            valor = documento.campos.get(campo)
            if valor is None or not valor.strip():
                continue
            existente = brutos.get(campo)
            if existente is not None and existente != valor:
                raise ErrorValidacionDominio(
                    f"El Snapshot aprobado contiene valores en conflicto para el campo "
                    f"'{campo}'.",
                    codigo="valor_en_conflicto",
                    detalles=[{"campo": campo}],
                )
            brutos[campo] = valor

    faltantes = [campo for campo in _CAMPOS_DEL_SNAPSHOT if campo not in brutos]
    if faltantes:
        raise _error_faltante(faltantes)

    formateados: dict[str, str] = {
        campo: _formatear_campo(campo, brutos[campo]) for campo in _CAMPOS_DEL_SNAPSHOT
    }
    formateados["fecha_emision"] = formatear_fecha(fecha_emision.isoformat())
    return ContextoContrato(
        locador_nombre=formateados["locador_nombre"],
        locatario_nombre=formateados["locatario_nombre"],
        numero_dni=formateados["numero_dni"],
        inmueble_domicilio=formateados["inmueble_domicilio"],
        monto_alquiler=formateados["monto_alquiler"],
        moneda=formateados["moneda"],
        fecha_inicio=formateados["fecha_inicio"],
        fecha_fin=formateados["fecha_fin"],
        fecha_firma=formateados["fecha_firma"],
        ingreso_neto=formateados["ingreso_neto"],
        empleador=formateados["empleador"],
        ingreso_declarado=formateados["ingreso_declarado"],
        fecha_emision=formateados["fecha_emision"],
    )


def _sustituir_marcadores(texto: str, valores: Mapping[str, str]) -> str:
    def _reemplazo(coincidencia: re.Match[str]) -> str:
        nombre = coincidencia.group(1)
        if nombre not in valores:
            raise ErrorValidacionDominio(
                f"El marcador '{nombre}' no tiene un dato en el contexto del contrato.",
                codigo="dato_requerido_faltante",
                detalles=[{"campo": nombre}],
            )
        valor = valores[nombre]
        if not isinstance(valor, str) or not valor.strip():
            raise ErrorValidacionDominio(
                f"Falta el dato requerido '{nombre}' para renderizar el contrato.",
                codigo="dato_requerido_faltante",
                detalles=[{"campo": nombre}],
            )
        return valor

    resultado = _PATRON_MARCADOR.sub(_reemplazo, texto)
    for delimitador in _DELIMITADORES_PROHIBIDOS:
        if delimitador in resultado:
            raise ErrorValidacionDominio(
                "El texto del contrato contiene un marcador residual o un delimitador "
                "prohibido.",
                codigo="marcador_residual",
            )
    return resultado


def renderizar_bloques(
    contexto: ContextoContrato,
) -> list[tuple[EstiloBloque, str]]:
    """Renderiza todos los bloques de la plantilla con los valores del contexto."""
    valores = contexto.model_dump()
    return [
        (bloque.estilo, _sustituir_marcadores(bloque.texto, valores))
        for bloque in PLANTILLA
    ]


def renderizar_parrafos(contexto: ContextoContrato) -> list[str]:
    """Texto visible del contrato, un párrafo por bloque de la plantilla."""
    return [texto for _, texto in renderizar_bloques(contexto)]


def renderizar_docx(contexto: ContextoContrato) -> bytes:
    """Genera el DOCX en memoria con metadatos y ZIP deterministas."""
    documento: Any = Document()
    propiedades = documento.core_properties
    propiedades.author = "DocAgent (demo sintética)"
    propiedades.category = ""
    propiedades.comments = LEYENDA_SINTETICA
    propiedades.content_status = ""
    propiedades.created = datetime(2000, 1, 1, 0, 0, 0)
    propiedades.identifier = ""
    propiedades.keywords = ""
    propiedades.language = "es-AR"
    propiedades.last_modified_by = "DocAgent"
    propiedades.modified = datetime(2000, 1, 1, 0, 0, 0)
    propiedades.revision = 1
    propiedades.subject = "Contrato de locación sintético"
    propiedades.title = f"Contrato de locación — {VERSION_PLANTILLA}"
    propiedades.version = "1"

    for estilo, texto in renderizar_bloques(contexto):
        parrafo: Any = documento.add_paragraph()
        run: Any = parrafo.add_run(texto)
        if estilo == "titulo":
            run.bold = True
            run.font.size = Pt(14)
        elif estilo == "seccion":
            run.bold = True
            run.font.size = Pt(11)
        elif estilo == "leyenda":
            run.bold = True
            run.font.size = Pt(10)
        else:
            run.font.size = Pt(10.5)

    buffer = io.BytesIO()
    documento.save(buffer)
    return _normalizar_zip_docx(buffer.getvalue())


def _normalizar_zip_docx(datos: bytes) -> bytes:
    """Reescribe el ZIP del DOCX con fechas fijas para que los bytes sean deterministas."""
    salida = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(datos), "r") as entrada,
        zipfile.ZipFile(salida, "w", compression=zipfile.ZIP_DEFLATED) as destino,
    ):
        for info in entrada.infolist():
            contenido = entrada.read(info.filename)
            nueva = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            nueva.compress_type = zipfile.ZIP_DEFLATED
            nueva.external_attr = 0o600 << 16
            nueva.create_system = 0
            destino.writestr(nueva, contenido)
    return salida.getvalue()


__all__ = [
    "CAMPOS_POR_TIPO_PLANTILLA",
    "LEYENDA_SINTETICA",
    "MARCADORES_PLANTILLA",
    "PLANTILLA",
    "VERSION_PLANTILLA",
    "BloquePlantilla",
    "construir_contexto",
    "formatear_fecha",
    "formatear_monto",
    "normalizar_texto",
    "renderizar_bloques",
    "renderizar_docx",
    "renderizar_parrafos",
]
