"""Verificador puro de las reglas ``reglas@1`` (sin base, sin red y sin reloj propio).

Interfaz pública:
- ``verificar(hechos, config_reglas, fecha_referencia, waivers) -> list[Hallazgo]``

Devuelve exactamente un Hallazgo por cada regla del catálogo (``R01``-``R11`` y
``C01``-``C03``), en orden de catálogo, con resultado ``conforme``,
``discrepancia`` o ``no_verificable``, explicación legible en español,
referencias canónicas y valores comparados. Nunca lanza excepciones no
controladas por documentos o campos faltantes (devuelve ``no_verificable``).

Un waiver activo para la misma regla y referencias canónicas convierte un
resultado no conforme en ``conforme`` con ``waiver_aplicado=True``. Las reglas
``R01_paquete_completo``, ``R10_confianza_minima`` y
``R11_campo_requerido_faltante`` no admiten waiver: se ignoran aunque exista uno.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from docagent.dominio import (
    CalidadDocumento,
    CausaConfianzaBaja,
    Confianza,
    OrigenHallazgo,
    ResultadoHallazgo,
    TipoDocumento,
)
from docagent.extraccion.campos import REQUERIDOS_POR_TIPO
from docagent.verificacion.config import ConfigReglas, decimal_canonico
from docagent.verificacion.modelos import (
    CampoHecho,
    DocumentoHecho,
    Hallazgo,
    Hechos,
    Referencia,
    WaiverActivo,
    canonicalizar_referencias,
    clave_referencias,
)

R01 = "R01_paquete_completo"
R02 = "R02_cuil_valido"
R03 = "R03_cuil_dni_coherente"
R04 = "R04_nombre_coherente"
R05 = "R05_ingreso_declarado_vs_recibo"
R06 = "R06_ingreso_minimo"
R07 = "R07_fechas_contrato"
R08 = "R08_dni_vigente"
R09 = "R09_recibo_vigente"
R10 = "R10_confianza_minima"
R11 = "R11_campo_requerido_faltante"
C01 = "C01_clasificacion_dudosa"
C02 = "C02_calidad_no_legible"
C03 = "C03_documento_fuera_de_paquete"

REGLAS_CATALOGO: tuple[str, ...] = (
    R01,
    R02,
    R03,
    R04,
    R05,
    R06,
    R07,
    R08,
    R09,
    R10,
    R11,
    C01,
    C02,
    C03,
)

REGLAS_SIN_WAIVER: frozenset[str] = frozenset({R01, R10, R11})

REGLAS_CLASIFICACION: frozenset[str] = frozenset({C01, C02, C03})

ORIGEN_POR_REGLA: dict[str, OrigenHallazgo] = {
    regla_id: (
        OrigenHallazgo.CLASIFICACION
        if regla_id in REGLAS_CLASIFICACION
        else OrigenHallazgo.VERIFICACION
    )
    for regla_id in REGLAS_CATALOGO
}

TIPOS_PAQUETE: tuple[TipoDocumento, ...] = (
    TipoDocumento.DNI,
    TipoDocumento.RECIBO_SUELDO,
    TipoDocumento.CONTRATO_ALQUILER,
)

NOMBRE_TIPO: dict[TipoDocumento, str] = {
    TipoDocumento.DNI: "DNI",
    TipoDocumento.RECIBO_SUELDO: "recibo de sueldo",
    TipoDocumento.CONTRATO_ALQUILER: "contrato de alquiler",
    TipoDocumento.OTRO: "otro",
}

NOMBRE_CAUSA: dict[CausaConfianzaBaja, str] = {
    CausaConfianzaBaja.DISCREPANCIA_FUENTES: "discrepancia entre fuentes",
    CausaConfianzaBaja.EVIDENCIA_NO_VERIFICABLE: "evidencia no verificable",
    CausaConfianzaBaja.CAMPO_AUSENTE: "campo ausente",
}

# Mismos pesos y algoritmo módulo 11 que el generador del dataset sintético.
PESOS_CUIL: tuple[int, ...] = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)


def admiten_waiver(regla_id: str) -> bool:
    """True si la regla del catálogo admite aceptación justificada (waiver)."""
    return regla_id in ORIGEN_POR_REGLA and regla_id not in REGLAS_SIN_WAIVER


def _evaluar_cuil(cuil: str) -> tuple[bool, str | None]:
    """Valida formato de 11 dígitos y dígito verificador módulo 11 estándar."""
    if len(cuil) != 11 or not cuil.isdigit():
        return False, "formato_invalido"
    base = cuil[:10]
    suma = sum(int(digito) * peso for digito, peso in zip(base, PESOS_CUIL, strict=True))
    verificador = 11 - (suma % 11)
    if verificador == 11:
        verificador = 0
    if verificador == 10:
        return False, "digito_verificador_invalido"
    if int(cuil[10]) != verificador:
        return False, "digito_verificador_invalido"
    return True, None


def cuil_valido(cuil: str) -> bool:
    """True si ``cuil`` tiene 11 dígitos y dígito verificador módulo 11 válido."""
    valido, _motivo = _evaluar_cuil(cuil)
    return valido


def normalizar_nombre_tokens(texto: str) -> frozenset[str]:
    """Normaliza un nombre a conjunto de tokens (mayúsculas, sin acentos, espacios colapsados)."""
    descompuesto = unicodedata.normalize("NFKD", texto)
    sin_acentos = "".join(c for c in descompuesto if not unicodedata.combining(c))
    limpio = re.sub(r"[^a-z0-9]+", " ", sin_acentos.casefold())
    return frozenset(limpio.split())


def _docs_ordenados(hechos: Hechos) -> list[DocumentoHecho]:
    return sorted(hechos.documentos, key=lambda documento: documento.id)


def _docs_de_tipo(hechos: Hechos, tipo: TipoDocumento) -> list[DocumentoHecho]:
    return [documento for documento in _docs_ordenados(hechos) if documento.tipo is tipo]


def _buscar_campo(
    hechos: Hechos, tipo: TipoDocumento, campo: str
) -> tuple[DocumentoHecho, str] | None:
    """Primer Documento del tipo (por id) con valor no vacío para el campo."""
    for documento in _docs_de_tipo(hechos, tipo):
        campo_hecho = documento.campos.get(campo)
        if campo_hecho is None or campo_hecho.valor is None:
            continue
        valor = campo_hecho.valor.strip()
        if not valor:
            continue
        return documento, valor
    return None


def _ref_campo(documento: DocumentoHecho, campo: str) -> Referencia:
    return Referencia(documento_id=documento.id, campo=campo)


def _ref_campo_ausente(hechos: Hechos, tipo: TipoDocumento, campo: str) -> Referencia:
    documentos = _docs_de_tipo(hechos, tipo)
    if not documentos:
        return Referencia(tipo_documento=tipo)
    if len(documentos) == 1:
        return Referencia(documento_id=documentos[0].id, campo=campo)
    return Referencia(campo=campo)


def _armar(
    regla_id: str,
    config_reglas: ConfigReglas,
    resultado: ResultadoHallazgo,
    explicacion: str,
    referencias: Sequence[Referencia],
    valores_comparados: dict[str, Any],
) -> Hallazgo:
    return Hallazgo(
        regla_id=regla_id,
        version_reglas=config_reglas.version,
        resultado=resultado,
        explicacion=explicacion,
        referencias=canonicalizar_referencias(referencias),
        valores_comparados=valores_comparados,
        waiver_aplicado=False,
        origen=ORIGEN_POR_REGLA[regla_id],
    )


def _no_verificable(
    regla_id: str,
    config_reglas: ConfigReglas,
    descripcion: str,
    faltantes: list[tuple[TipoDocumento, str]],
    hechos: Hechos,
) -> Hallazgo:
    referencias = [_ref_campo_ausente(hechos, tipo, campo) for tipo, campo in faltantes]
    texto = ", ".join(f"{tipo.value}.{campo}" for tipo, campo in faltantes)
    valores = {
        "campos_faltantes": [
            {"tipo_documento": tipo.value, "campo": campo} for tipo, campo in faltantes
        ]
    }
    return _armar(
        regla_id,
        config_reglas,
        ResultadoHallazgo.NO_VERIFICABLE,
        f"No se puede verificar {descripcion}: faltan datos ({texto}).",
        referencias,
        valores,
    )


def _decimal(valor: str) -> Decimal | None:
    try:
        numero = Decimal(valor)
    except (InvalidOperation, ValueError):
        return None
    if not numero.is_finite():
        return None
    return numero


def _fecha(valor: str) -> date | None:
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return None


def _porcentaje(config_reglas: ConfigReglas) -> str:
    return decimal_canonico(config_reglas.tolerancia_ingreso_declarado * 100)


# ---------------------------------------------------------------- reglas


def _r01(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    docs = _docs_ordenados(hechos)
    tipos_legibles = sorted(
        {doc.tipo.value for doc in docs if doc.calidad is CalidadDocumento.LEGIBLE}
    )
    legibles = {doc.tipo for doc in docs if doc.calidad is CalidadDocumento.LEGIBLE}
    faltantes = [tipo for tipo in TIPOS_PAQUETE if tipo not in legibles]
    valores = {
        "tipos_requeridos": [tipo.value for tipo in TIPOS_PAQUETE],
        "tipos_legibles": tipos_legibles,
        "tipos_faltantes": [tipo.value for tipo in faltantes],
    }
    if not faltantes:
        return _armar(
            R01,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "El paquete documental está completo: hay documentos legibles de DNI, "
            "recibo de sueldo y contrato de alquiler.",
            [Referencia(tipo_documento=tipo) for tipo in TIPOS_PAQUETE],
            valores,
        )
    nombres = ", ".join(NOMBRE_TIPO[tipo] for tipo in faltantes)
    return _armar(
        R01,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"El paquete documental está incompleto: falta al menos un documento legible de {nombres}.",
        [Referencia(tipo_documento=tipo) for tipo in faltantes],
        valores,
    )


def _r02(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    encontrado = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "trabajador_cuil")
    if encontrado is None:
        return _no_verificable(
            R02,
            config_reglas,
            "la validez del CUIL del recibo",
            [(TipoDocumento.RECIBO_SUELDO, "trabajador_cuil")],
            hechos,
        )
    documento, cuil = encontrado
    valido, motivo = _evaluar_cuil(cuil)
    valores = {"trabajador_cuil": cuil, "longitud": len(cuil), "valido": valido, "motivo": motivo}
    referencias = [_ref_campo(documento, "trabajador_cuil")]
    if valido:
        return _armar(
            R02,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "El CUIL del recibo tiene 11 dígitos y dígito verificador válido.",
            referencias,
            valores,
        )
    if motivo == "formato_invalido":
        explicacion = "El CUIL del recibo no tiene 11 dígitos numéricos."
    else:
        explicacion = "El CUIL del recibo tiene un dígito verificador inválido (módulo 11)."
    return _armar(
        R02, config_reglas, ResultadoHallazgo.DISCREPANCIA, explicacion, referencias, valores
    )


def _r03(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    recibo = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "trabajador_cuil")
    dni = _buscar_campo(hechos, TipoDocumento.DNI, "numero_dni")
    faltantes: list[tuple[TipoDocumento, str]] = []
    if recibo is None:
        faltantes.append((TipoDocumento.RECIBO_SUELDO, "trabajador_cuil"))
    if dni is None:
        faltantes.append((TipoDocumento.DNI, "numero_dni"))
    if faltantes or recibo is None or dni is None:
        return _no_verificable(
            R03,
            config_reglas,
            "la coherencia entre el CUIL del recibo y el DNI",
            faltantes,
            hechos,
        )
    doc_recibo, cuil = recibo
    doc_dni, numero_dni = dni
    referencias = [
        _ref_campo(doc_recibo, "trabajador_cuil"),
        _ref_campo(doc_dni, "numero_dni"),
    ]
    valores: dict[str, Any] = {"trabajador_cuil": cuil, "numero_dni": numero_dni}
    if len(cuil) != 11 or not cuil.isdigit() or len(numero_dni) != 8 or not numero_dni.isdigit():
        valores["campos_faltantes"] = [
            {"tipo_documento": TipoDocumento.RECIBO_SUELDO.value, "campo": "trabajador_cuil"},
            {"tipo_documento": TipoDocumento.DNI.value, "campo": "numero_dni"},
        ]
        return _armar(
            R03,
            config_reglas,
            ResultadoHallazgo.NO_VERIFICABLE,
            "No se puede verificar la coherencia entre el CUIL y el DNI: "
            "alguno de los valores no tiene el formato esperado.",
            referencias,
            valores,
        )
    centrales = cuil[2:10]
    valores["digitos_centrales_cuil"] = centrales
    if centrales == numero_dni:
        return _armar(
            R03,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Los 8 dígitos centrales del CUIL del recibo coinciden con el número de DNI.",
            referencias,
            valores,
        )
    return _armar(
        R03,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "Los 8 dígitos centrales del CUIL del recibo no coinciden con el número de DNI.",
        referencias,
        valores,
    )


def _r04(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    fuentes: tuple[tuple[str, TipoDocumento, str], ...] = (
        ("trabajador_nombre", TipoDocumento.RECIBO_SUELDO, "trabajador_nombre"),
        ("apellidos", TipoDocumento.DNI, "apellidos"),
        ("nombres", TipoDocumento.DNI, "nombres"),
        ("locatario_nombre", TipoDocumento.CONTRATO_ALQUILER, "locatario_nombre"),
    )
    encontrados: dict[str, tuple[DocumentoHecho, str]] = {}
    faltantes: list[tuple[TipoDocumento, str]] = []
    for clave, tipo, campo in fuentes:
        resultado = _buscar_campo(hechos, tipo, campo)
        if resultado is None:
            faltantes.append((tipo, campo))
        else:
            encontrados[clave] = resultado
    if faltantes:
        return _no_verificable(
            R04,
            config_reglas,
            "la coherencia de nombres entre recibo, DNI y contrato",
            faltantes,
            hechos,
        )
    doc_recibo, nombre_recibo = encontrados["trabajador_nombre"]
    doc_apellidos, apellidos = encontrados["apellidos"]
    doc_nombres, nombres = encontrados["nombres"]
    doc_contrato, locatario = encontrados["locatario_nombre"]
    tokens_recibo = normalizar_nombre_tokens(nombre_recibo)
    tokens_dni = normalizar_nombre_tokens(f"{apellidos} {nombres}")
    tokens_contrato = normalizar_nombre_tokens(locatario)
    referencias = [
        _ref_campo(doc_recibo, "trabajador_nombre"),
        _ref_campo(doc_apellidos, "apellidos"),
        _ref_campo(doc_nombres, "nombres"),
        _ref_campo(doc_contrato, "locatario_nombre"),
    ]
    valores = {
        "trabajador_nombre": sorted(tokens_recibo),
        "dni": sorted(tokens_dni),
        "locatario_nombre": sorted(tokens_contrato),
    }
    if tokens_recibo == tokens_dni == tokens_contrato:
        return _armar(
            R04,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Los nombres del recibo, del DNI y del locatario del contrato coinciden tras "
            "normalizar.",
            referencias,
            valores,
        )
    return _armar(
        R04,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "Los nombres del recibo, del DNI y del locatario del contrato no coinciden tras normalizar "
        "(se comparan sin mayúsculas, sin acentos, con espacios colapsados y sin importar el orden "
        "de las palabras).",
        referencias,
        valores,
    )


def _r05(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    recibo = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "ingreso_neto")
    contrato = _buscar_campo(hechos, TipoDocumento.CONTRATO_ALQUILER, "ingreso_declarado")
    faltantes: list[tuple[TipoDocumento, str]] = []
    if recibo is None:
        faltantes.append((TipoDocumento.RECIBO_SUELDO, "ingreso_neto"))
    if contrato is None:
        faltantes.append((TipoDocumento.CONTRATO_ALQUILER, "ingreso_declarado"))
    if faltantes or recibo is None or contrato is None:
        return _no_verificable(
            R05,
            config_reglas,
            "la diferencia entre el ingreso declarado y el ingreso neto del recibo",
            faltantes,
            hechos,
        )
    doc_recibo, bruto_neto = recibo
    doc_contrato, bruto_declarado = contrato
    referencias = [
        _ref_campo(doc_recibo, "ingreso_neto"),
        _ref_campo(doc_contrato, "ingreso_declarado"),
    ]
    neto = _decimal(bruto_neto)
    declarado = _decimal(bruto_declarado)
    if neto is None or declarado is None:
        invalidos: list[tuple[TipoDocumento, str]] = []
        if neto is None:
            invalidos.append((TipoDocumento.RECIBO_SUELDO, "ingreso_neto"))
        if declarado is None:
            invalidos.append((TipoDocumento.CONTRATO_ALQUILER, "ingreso_declarado"))
        return _no_verificable(
            R05,
            config_reglas,
            "la diferencia entre el ingreso declarado y el ingreso neto del recibo",
            invalidos,
            hechos,
        )
    valores: dict[str, Any] = {
        "ingreso_declarado": decimal_canonico(declarado),
        "ingreso_neto": decimal_canonico(neto),
        "tolerancia": decimal_canonico(config_reglas.tolerancia_ingreso_declarado),
    }
    if neto <= 0:
        return _armar(
            R05,
            config_reglas,
            ResultadoHallazgo.NO_VERIFICABLE,
            "El ingreso neto del recibo es menor o igual a cero; no se puede evaluar la "
            "diferencia relativa con el ingreso declarado.",
            [_ref_campo(doc_recibo, "ingreso_neto")],
            valores,
        )
    diferencia = abs(declarado - neto)
    diferencia_maxima = config_reglas.tolerancia_ingreso_declarado * neto
    valores["diferencia"] = decimal_canonico(diferencia)
    valores["diferencia_maxima"] = decimal_canonico(diferencia_maxima)
    if diferencia <= diferencia_maxima:
        return _armar(
            R05,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "La diferencia entre el ingreso declarado y el ingreso neto del recibo está dentro "
            f"de la tolerancia ({_porcentaje(config_reglas)} %).",
            referencias,
            valores,
        )
    return _armar(
        R05,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "La diferencia entre el ingreso declarado en el contrato y el ingreso neto del recibo "
        f"supera la tolerancia configurada ({_porcentaje(config_reglas)} %).",
        referencias,
        valores,
    )


def _r06(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    moneda = _buscar_campo(hechos, TipoDocumento.CONTRATO_ALQUILER, "moneda")
    if moneda is not None:
        doc_contrato, codigo = moneda
        if codigo.upper() != "ARS":
            return _armar(
                R06,
                config_reglas,
                ResultadoHallazgo.NO_VERIFICABLE,
                f"La moneda del contrato es {codigo}; la regla de ingreso mínimo solo "
                "aplica a ARS.",
                [_ref_campo(doc_contrato, "moneda")],
                {"moneda": codigo},
            )
    recibo = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "ingreso_neto")
    monto = _buscar_campo(hechos, TipoDocumento.CONTRATO_ALQUILER, "monto_alquiler")
    faltantes: list[tuple[TipoDocumento, str]] = []
    if moneda is None:
        faltantes.append((TipoDocumento.CONTRATO_ALQUILER, "moneda"))
    if monto is None:
        faltantes.append((TipoDocumento.CONTRATO_ALQUILER, "monto_alquiler"))
    if recibo is None:
        faltantes.append((TipoDocumento.RECIBO_SUELDO, "ingreso_neto"))
    if faltantes or recibo is None or monto is None or moneda is None:
        return _no_verificable(
            R06,
            config_reglas,
            "el ingreso mínimo requerido",
            faltantes,
            hechos,
        )
    doc_recibo, bruto_neto = recibo
    doc_monto, bruto_monto = monto
    referencias = [
        _ref_campo(doc_recibo, "ingreso_neto"),
        _ref_campo(doc_monto, "monto_alquiler"),
        _ref_campo(doc_contrato, "moneda"),
    ]
    neto = _decimal(bruto_neto)
    alquiler = _decimal(bruto_monto)
    if neto is None or alquiler is None:
        invalidos: list[tuple[TipoDocumento, str]] = []
        if neto is None:
            invalidos.append((TipoDocumento.RECIBO_SUELDO, "ingreso_neto"))
        if alquiler is None:
            invalidos.append((TipoDocumento.CONTRATO_ALQUILER, "monto_alquiler"))
        return _no_verificable(
            R06, config_reglas, "el ingreso mínimo requerido", invalidos, hechos
        )
    factor = config_reglas.factor_ingreso_minimo
    minimo = factor * alquiler
    valores = {
        "ingreso_neto": decimal_canonico(neto),
        "monto_alquiler": decimal_canonico(alquiler),
        "factor": decimal_canonico(factor),
        "moneda": "ARS",
        "ingreso_minimo_requerido": decimal_canonico(minimo),
    }
    factor_txt = decimal_canonico(factor)
    if neto >= minimo:
        return _armar(
            R06,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            f"El ingreso neto del recibo alcanza el mínimo requerido ({factor_txt} veces el "
            "monto del alquiler).",
            referencias,
            valores,
        )
    return _armar(
        R06,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"El ingreso neto del recibo no alcanza el mínimo requerido ({factor_txt} veces el "
        "monto del alquiler).",
        referencias,
        valores,
    )


def _r07(hechos: Hechos, config_reglas: ConfigReglas, fecha_referencia: date) -> Hallazgo:
    campos = ("fecha_inicio", "fecha_fin", "fecha_firma")
    encontrados: dict[str, tuple[DocumentoHecho, str]] = {}
    faltantes: list[tuple[TipoDocumento, str]] = []
    for campo in campos:
        resultado = _buscar_campo(hechos, TipoDocumento.CONTRATO_ALQUILER, campo)
        if resultado is None:
            faltantes.append((TipoDocumento.CONTRATO_ALQUILER, campo))
        else:
            encontrados[campo] = resultado
    if faltantes:
        return _no_verificable(
            R07,
            config_reglas,
            "las fechas del contrato",
            faltantes,
            hechos,
        )
    doc_inicio, bruto_inicio = encontrados["fecha_inicio"]
    doc_fin, bruto_fin = encontrados["fecha_fin"]
    doc_firma, bruto_firma = encontrados["fecha_firma"]
    inicio = _fecha(bruto_inicio)
    fin = _fecha(bruto_fin)
    firma = _fecha(bruto_firma)
    invalidos: list[tuple[TipoDocumento, str]] = []
    if inicio is None:
        invalidos.append((TipoDocumento.CONTRATO_ALQUILER, "fecha_inicio"))
    if fin is None:
        invalidos.append((TipoDocumento.CONTRATO_ALQUILER, "fecha_fin"))
    if firma is None:
        invalidos.append((TipoDocumento.CONTRATO_ALQUILER, "fecha_firma"))
    referencias = [
        _ref_campo(doc_inicio, "fecha_inicio"),
        _ref_campo(doc_fin, "fecha_fin"),
        _ref_campo(doc_firma, "fecha_firma"),
    ]
    if invalidos or inicio is None or fin is None or firma is None:
        return _no_verificable(
            R07,
            config_reglas,
            "las fechas del contrato",
            invalidos,
            hechos,
        )
    inicio_antes_de_fin = inicio < fin
    firma_no_posterior_a_inicio = firma <= inicio
    fin_posterior_a_referencia = fin > fecha_referencia
    valores = {
        "fecha_inicio": inicio.isoformat(),
        "fecha_fin": fin.isoformat(),
        "fecha_firma": firma.isoformat(),
        "fecha_referencia": fecha_referencia.isoformat(),
        "inicio_antes_de_fin": inicio_antes_de_fin,
        "firma_no_posterior_a_inicio": firma_no_posterior_a_inicio,
        "fin_posterior_a_referencia": fin_posterior_a_referencia,
    }
    problemas: list[str] = []
    if not inicio_antes_de_fin:
        problemas.append("la fecha de inicio no es anterior a la fecha de fin")
    if not firma_no_posterior_a_inicio:
        problemas.append("la fecha de firma es posterior a la fecha de inicio")
    if not fin_posterior_a_referencia:
        problemas.append("la fecha de fin no es posterior a la fecha de referencia")
    if not problemas:
        return _armar(
            R07,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Las fechas del contrato son coherentes: inicio anterior a fin, firma no posterior al "
            "inicio y fin posterior a la fecha de referencia.",
            referencias,
            valores,
        )
    return _armar(
        R07,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "Las fechas del contrato son incoherentes: " + "; ".join(problemas) + ".",
        referencias,
        valores,
    )


def _r08(hechos: Hechos, config_reglas: ConfigReglas, fecha_referencia: date) -> Hallazgo:
    vencimiento = _buscar_campo(hechos, TipoDocumento.DNI, "fecha_vencimiento")
    if vencimiento is None:
        return _no_verificable(
            R08,
            config_reglas,
            "la vigencia del DNI",
            [(TipoDocumento.DNI, "fecha_vencimiento")],
            hechos,
        )
    documento, bruto = vencimiento
    fecha = _fecha(bruto)
    referencias = [_ref_campo(documento, "fecha_vencimiento")]
    if fecha is None:
        return _no_verificable(
            R08,
            config_reglas,
            "la vigencia del DNI",
            [(TipoDocumento.DNI, "fecha_vencimiento")],
            hechos,
        )
    valores = {
        "fecha_vencimiento": fecha.isoformat(),
        "fecha_referencia": fecha_referencia.isoformat(),
    }
    if fecha >= fecha_referencia:
        return _armar(
            R08,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "El DNI está vigente: su fecha de vencimiento es igual o posterior a la fecha de "
            "referencia.",
            referencias,
            valores,
        )
    return _armar(
        R08,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "El DNI está vencido: su fecha de vencimiento es anterior a la fecha de referencia.",
        referencias,
        valores,
    )


def _r09(hechos: Hechos, config_reglas: ConfigReglas, fecha_referencia: date) -> Hallazgo:
    emision = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "fecha_emision")
    ingreso = _buscar_campo(hechos, TipoDocumento.RECIBO_SUELDO, "fecha_ingreso")
    faltantes: list[tuple[TipoDocumento, str]] = []
    if emision is None:
        faltantes.append((TipoDocumento.RECIBO_SUELDO, "fecha_emision"))
    if ingreso is None:
        faltantes.append((TipoDocumento.RECIBO_SUELDO, "fecha_ingreso"))
    if faltantes or emision is None or ingreso is None:
        return _no_verificable(
            R09,
            config_reglas,
            "la vigencia del recibo de sueldo",
            faltantes,
            hechos,
        )
    doc_emision, bruto_emision = emision
    doc_ingreso, bruto_ingreso = ingreso
    fecha_emision = _fecha(bruto_emision)
    fecha_ingreso = _fecha(bruto_ingreso)
    referencias = [
        _ref_campo(doc_emision, "fecha_emision"),
        _ref_campo(doc_ingreso, "fecha_ingreso"),
    ]
    invalidos: list[tuple[TipoDocumento, str]] = []
    if fecha_emision is None:
        invalidos.append((TipoDocumento.RECIBO_SUELDO, "fecha_emision"))
    if fecha_ingreso is None:
        invalidos.append((TipoDocumento.RECIBO_SUELDO, "fecha_ingreso"))
    if invalidos or fecha_emision is None or fecha_ingreso is None:
        return _no_verificable(
            R09,
            config_reglas,
            "la vigencia del recibo de sueldo",
            invalidos,
            hechos,
        )
    antiguedad_dias = (fecha_referencia - fecha_emision).days
    emision_no_posterior = fecha_emision <= fecha_referencia
    antiguedad_valida = (
        emision_no_posterior
        and antiguedad_dias <= config_reglas.max_antiguedad_recibo_dias
    )
    ingreso_no_posterior = fecha_ingreso <= fecha_emision
    valores = {
        "fecha_emision": fecha_emision.isoformat(),
        "fecha_ingreso": fecha_ingreso.isoformat(),
        "fecha_referencia": fecha_referencia.isoformat(),
        "antiguedad_dias": antiguedad_dias,
        "max_antiguedad_recibo_dias": config_reglas.max_antiguedad_recibo_dias,
        "emision_no_posterior_a_referencia": emision_no_posterior,
        "antiguedad_valida": antiguedad_valida,
        "ingreso_no_posterior_a_emision": ingreso_no_posterior,
    }
    problemas: list[str] = []
    if not emision_no_posterior:
        problemas.append("la fecha de emisión es posterior a la fecha de referencia")
    elif not antiguedad_valida:
        problemas.append(
            "la antigüedad del recibo supera la máxima permitida "
            f"({config_reglas.max_antiguedad_recibo_dias} días)"
        )
    if not ingreso_no_posterior:
        problemas.append("la fecha de ingreso es posterior a la fecha de emisión")
    if not problemas:
        return _armar(
            R09,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "El recibo de sueldo está vigente: emisión no posterior a la fecha de referencia, "
            "antigüedad dentro del máximo y fecha de ingreso no posterior a la emisión.",
            referencias,
            valores,
        )
    return _armar(
        R09,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        "El recibo de sueldo no es válido: " + "; ".join(problemas) + ".",
        referencias,
        valores,
    )


def _r10(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    violaciones: list[dict[str, Any]] = []
    referencias: list[Referencia] = []
    explicaciones: list[str] = []
    docs_paquete = [
        documento for documento in _docs_ordenados(hechos) if documento.tipo in TIPOS_PAQUETE
    ]
    for documento in docs_paquete:
        for campo in REQUERIDOS_POR_TIPO[documento.tipo]:
            campo_hecho: CampoHecho | None = documento.campos.get(campo)
            if campo_hecho is None or campo_hecho.valor is None or not campo_hecho.valor.strip():
                continue
            if campo_hecho.confianza in (Confianza.ALTA, Confianza.MEDIA):
                continue
            causa_txt = (
                NOMBRE_CAUSA[campo_hecho.causa_baja]
                if campo_hecho.causa_baja is not None
                else "causa no informada"
            )
            confianza_valor = (
                None if campo_hecho.confianza is None else campo_hecho.confianza.value
            )
            violaciones.append(
                {
                    "documento_id": documento.id,
                    "tipo_documento": documento.tipo.value,
                    "campo": campo,
                    "confianza": confianza_valor,
                    "causa": (
                        None if campo_hecho.causa_baja is None else campo_hecho.causa_baja.value
                    ),
                    "candidatos": campo_hecho.candidatos,
                }
            )
            referencias.append(_ref_campo(documento, campo))
            if confianza_valor is None:
                explicaciones.append(
                    f"El campo '{campo}' del documento {documento.id} "
                    f"({NOMBRE_TIPO[documento.tipo]}) no tiene confianza informada."
                )
            else:
                explicaciones.append(
                    f"El campo '{campo}' del documento {documento.id} "
                    f"({NOMBRE_TIPO[documento.tipo]}) tiene confianza baja: {causa_txt}."
                )
    if not violaciones:
        return _armar(
            R10,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Todos los campos requeridos con valor presente tienen confianza alta o media.",
            [Referencia(documento_id=documento.id) for documento in docs_paquete],
            {"campos_confianza_baja": []},
        )
    return _armar(
        R10,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        " ".join(explicaciones),
        referencias,
        {"campos_confianza_baja": violaciones},
    )


def _r11(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    faltantes: list[dict[str, str]] = []
    referencias: list[Referencia] = []
    docs_paquete = [
        documento for documento in _docs_ordenados(hechos) if documento.tipo in TIPOS_PAQUETE
    ]
    for tipo in TIPOS_PAQUETE:
        documentos = [documento for documento in docs_paquete if documento.tipo is tipo]
        if not documentos:
            continue
        for campo in REQUERIDOS_POR_TIPO[tipo]:
            presente = any(
                (campo_hecho := documento.campos.get(campo)) is not None
                and campo_hecho.valor is not None
                and bool(campo_hecho.valor.strip())
                for documento in documentos
            )
            if presente:
                continue
            faltantes.append({"tipo_documento": tipo.value, "campo": campo})
            if len(documentos) == 1:
                referencias.append(Referencia(documento_id=documentos[0].id, campo=campo))
            else:
                referencias.append(Referencia(campo=campo))
    if not faltantes:
        return _armar(
            R11,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Todos los campos requeridos de los documentos existentes fueron extraídos.",
            [Referencia(documento_id=documento.id) for documento in docs_paquete],
            {"campos_faltantes": []},
        )
    texto = ", ".join(f"{item['tipo_documento']}.{item['campo']}" for item in faltantes)
    return _armar(
        R11,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"Faltan campos requeridos en documentos existentes: {texto}.",
        referencias,
        {"campos_faltantes": faltantes},
    )


def _c01(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    dudosos = [
        documento
        for documento in _docs_ordenados(hechos)
        if documento.confianza_clasificacion is Confianza.BAJA
    ]
    valores = {
        "documentos_confianza_baja": [
            {"documento_id": documento.id, "tipo_documento": documento.tipo.value}
            for documento in dudosos
        ]
    }
    if not dudosos:
        return _armar(
            C01,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Ninguna clasificación de documento tiene confianza baja.",
            [],
            valores,
        )
    ids = ", ".join(str(documento.id) for documento in dudosos)
    return _armar(
        C01,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"La clasificación de los documentos {ids} tiene confianza baja.",
        [Referencia(documento_id=documento.id) for documento in dudosos],
        valores,
    )


def _c02(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    no_legibles = [
        documento
        for documento in _docs_ordenados(hechos)
        if documento.calidad is not CalidadDocumento.LEGIBLE
    ]
    valores = {
        "documentos_no_legibles": [
            {
                "documento_id": documento.id,
                "tipo_documento": documento.tipo.value,
                "calidad": documento.calidad.value,
            }
            for documento in no_legibles
        ]
    }
    if not no_legibles:
        return _armar(
            C02,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "Todos los documentos tienen calidad legible.",
            [],
            valores,
        )
    detalles = ", ".join(
        f"{documento.id} ({documento.calidad.value})" for documento in no_legibles
    )
    return _armar(
        C02,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"Hay documentos con calidad no legible: {detalles}.",
        [Referencia(documento_id=documento.id) for documento in no_legibles],
        valores,
    )


def _c03(hechos: Hechos, config_reglas: ConfigReglas) -> Hallazgo:
    fuera = [
        documento
        for documento in _docs_ordenados(hechos)
        if documento.tipo is TipoDocumento.OTRO
    ]
    valores = {
        "documentos_fuera_de_paquete": [
            {"documento_id": documento.id, "tipo_documento": documento.tipo.value}
            for documento in fuera
        ]
    }
    if not fuera:
        return _armar(
            C03,
            config_reglas,
            ResultadoHallazgo.CONFORME,
            "No hay documentos fuera del paquete documental.",
            [],
            valores,
        )
    ids = ", ".join(str(documento.id) for documento in fuera)
    return _armar(
        C03,
        config_reglas,
        ResultadoHallazgo.DISCREPANCIA,
        f"Hay documentos fuera del paquete documental (tipo 'otro'): {ids}.",
        [Referencia(documento_id=documento.id) for documento in fuera],
        valores,
    )


# --------------------------------------------------------------- fachada


def _claves_waivers(waivers: Sequence[WaiverActivo]) -> set[tuple[str, str]]:
    claves: set[tuple[str, str]] = set()
    for waiver in waivers:
        if not admiten_waiver(waiver.regla_id):
            continue
        claves.add((waiver.regla_id, clave_referencias(waiver.referencias)))
    return claves


def verificar(
    hechos: Hechos,
    config_reglas: ConfigReglas,
    fecha_referencia: date,
    waivers: Sequence[WaiverActivo] = (),
) -> list[Hallazgo]:
    """Aplica las reglas ``reglas@1`` como función pura y devuelve un Hallazgo por regla.

    Sin base, sin red y sin reloj propio: la Fecha de referencia y la
    configuración de reglas se inyectan. Los waivers activos se comparan por
    ``(regla_id, referencias canónicas)`` y convierten un resultado no conforme
    en ``conforme`` con ``waiver_aplicado=True``; ``R01``, ``R10`` y ``R11`` los
    ignoran.
    """
    hallazgos: list[Hallazgo] = [
        _r01(hechos, config_reglas),
        _r02(hechos, config_reglas),
        _r03(hechos, config_reglas),
        _r04(hechos, config_reglas),
        _r05(hechos, config_reglas),
        _r06(hechos, config_reglas),
        _r07(hechos, config_reglas, fecha_referencia),
        _r08(hechos, config_reglas, fecha_referencia),
        _r09(hechos, config_reglas, fecha_referencia),
        _r10(hechos, config_reglas),
        _r11(hechos, config_reglas),
        _c01(hechos, config_reglas),
        _c02(hechos, config_reglas),
        _c03(hechos, config_reglas),
    ]
    claves = _claves_waivers(waivers)
    if not claves:
        return hallazgos
    efectivos: list[Hallazgo] = []
    for hallazgo in hallazgos:
        if (
            hallazgo.resultado is not ResultadoHallazgo.CONFORME
            and admiten_waiver(hallazgo.regla_id)
            and (hallazgo.regla_id, clave_referencias(hallazgo.referencias)) in claves
        ):
            efectivos.append(
                hallazgo.model_copy(
                    update={
                        "resultado": ResultadoHallazgo.CONFORME,
                        "waiver_aplicado": True,
                        "explicacion": (
                            "Condición no conforme aceptada por waiver activo. "
                            f"{hallazgo.explicacion}"
                        ),
                    }
                )
            )
        else:
            efectivos.append(hallazgo)
    return efectivos


__all__ = [
    "C01",
    "C02",
    "C03",
    "NOMBRE_CAUSA",
    "NOMBRE_TIPO",
    "ORIGEN_POR_REGLA",
    "PESOS_CUIL",
    "R01",
    "R02",
    "R03",
    "R04",
    "R05",
    "R06",
    "R07",
    "R08",
    "R09",
    "R10",
    "R11",
    "REGLAS_CATALOGO",
    "REGLAS_CLASIFICACION",
    "REGLAS_SIN_WAIVER",
    "TIPOS_PAQUETE",
    "admiten_waiver",
    "cuil_valido",
    "normalizar_nombre_tokens",
    "verificar",
]
