"""Generador determinista del Dataset sintético ``sintetico-v1``.

Produce los legajos de los splits ``dev`` y ``eval`` con documentos ficticios,
su Ground truth por legajo y un manifiesto con conteos, hashes y semillas.
Regenerar con las mismas semillas produce los mismos bytes en cada archivo y el
mismo ``hash_manifiesto``: los PDF/PNG no llevan timestamps ni IDs aleatorios y
la única fecha variable (``fecha_generacion``) queda fuera del hash.
"""

from __future__ import annotations

import json
import random
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from docagent.canonico import sha256_hex
from docagent.dataset.datos import (
    DOMICILIOS,
    EMPLEADORES,
    LEGAJOS_DEV,
    LEGAJOS_EVAL,
    LIMPIOS_DEV,
    LIMPIOS_EVAL,
    NOMBRES_OTRO,
    PERSONAS,
    PLAN_DEV,
    PLAN_EVAL,
    PREFIJOS_CUIL,
    Inyeccion,
)
from docagent.dataset.formatos import (
    FORMATOS_FECHA,
    FORMATOS_MONTO,
    cuantizar_monto,
    formatear_cuil,
    formatear_dni,
    formatear_fecha,
    formatear_monto,
    renderizar_nombre,
    serializar_monto,
)
from docagent.dataset.imagenes import (
    aplicar_calidad,
    codificar_imagen,
    codificar_jpeg_escaneo,
    render_comprobante,
    render_dni_dorso,
    render_dni_frente,
    render_pagina_escaneada,
)
from docagent.dataset.modelos import (
    CALIDADES,
    GENERADO_POR_PREFIJO,
    LEYENDA,
    REGLA_A_TIPO,
    REGLAS_INYECTABLES,
    SALIDA_POR_DEFECTO,
    SPLITS,
    TIPO_A_REGLA,
    TIPOS_DOCUMENTO,
    TIPOS_INYECTABLES,
    VERSION_POR_DEFECTO,
    ArchivoManifiesto,
    Calidad,
    DocumentoGT,
    EvidenciaGT,
    GroundTruth,
    InconsistenciaInyectada,
    Manifiesto,
    Split,
    TipoDocumento,
    calcular_hash_manifiesto,
)
from docagent.dataset.pdf import (
    CAMPOS_CONTRATO,
    CAMPOS_RECIBO,
    pdf_contrato,
    pdf_desde_imagen,
    pdf_otro_certificado,
    pdf_otro_garantia,
    pdf_recibo,
)

SEMILLA_BASE_POR_DEFECTO = 20261221
CALIDADES_CICLO: tuple[Calidad, ...] = ("rotado", "borroso", "ilegible")

PLANTILLAS_FAMILIA: dict[str, tuple[str, ...]] = {
    "dni_frente": ("dni_frente_a", "dni_frente_b", "dni_frente_c"),
    "dni_dorso": ("dni_dorso_a", "dni_dorso_b", "dni_dorso_c"),
    "recibo_sueldo": ("recibo_a", "recibo_b", "recibo_c"),
    "contrato_alquiler": ("contrato_a", "contrato_b", "contrato_c"),
    "otro": ("otro_certificado", "otro_garantia", "otro_comprobante"),
}

PLANTILLA_OTRO: dict[str, str] = {
    "certificado_trabajo": "otro_certificado",
    "garantia": "otro_garantia",
    "comprobante": "otro_comprobante",
}

PESOS_CUIL: tuple[int, ...] = (5, 4, 3, 2, 7, 6, 5, 4, 3, 2)


@dataclass(frozen=True)
class Semillas:
    """Semillas registradas en el manifiesto (una por split y una base)."""

    base: int
    dev: int
    eval: int

    @classmethod
    def desde_base(cls, base: int) -> Semillas:
        """Deriva semillas disjuntas por split a partir de una semilla base."""
        return cls(base=base, dev=base * 10 + 1, eval=base * 10 + 2)

    def como_dict(self) -> dict[str, int]:
        return {"base": self.base, "dev": self.dev, "eval": self.eval}

    def del_split(self, split: Split) -> int:
        return self.dev if split == "dev" else self.eval


@dataclass(frozen=True)
class Composicion:
    """Cantidad de legajos a generar por split (por defecto, la composición v1)."""

    legajos_dev: int = LEGAJOS_DEV
    legajos_eval: int = LEGAJOS_EVAL

    def __post_init__(self) -> None:
        if not 0 <= self.legajos_dev <= LEGAJOS_DEV:
            raise ValueError(f"legajos_dev debe estar entre 0 y {LEGAJOS_DEV}.")
        if not 0 <= self.legajos_eval <= LEGAJOS_EVAL:
            raise ValueError(f"legajos_eval debe estar entre 0 y {LEGAJOS_EVAL}.")

    @property
    def es_completa(self) -> bool:
        return self.legajos_dev == LEGAJOS_DEV and self.legajos_eval == LEGAJOS_EVAL

    def cantidad(self, split: Split) -> int:
        return self.legajos_dev if split == "dev" else self.legajos_eval


@dataclass
class _Persona:
    apellidos: str
    nombres: str

    @property
    def nombre_completo(self) -> str:
        return f"{self.apellidos} {self.nombres}"


@dataclass
class _EstadoLegajo:
    legajo_id: str
    split: Split
    indice: int
    fecha_referencia: date
    apellidos: str
    nombres: str
    dni: str
    fecha_nacimiento: date | None
    domicilio_dni: str | None
    fecha_vencimiento: date
    empleador: str
    trabajador_nombre: str
    cuil: str
    fecha_ingreso: date
    fecha_emision: date
    ingreso_neto: Decimal
    locador_nombre: str
    locatario_nombre: str
    inmueble_domicilio: str
    monto_alquiler: Decimal
    fecha_inicio: date
    fecha_fin: date
    fecha_firma: date
    ingreso_declarado: Decimal
    faltantes: set[str] = field(default_factory=set)
    otro_kind: str | None = None


@dataclass(frozen=True)
class _DocumentoSalida:
    doc_id: str
    archivo: str
    tipo: TipoDocumento
    calidad: Calidad
    paginas: int
    datos: bytes
    plantilla: str
    familia_plantilla: str
    formato_archivo: str
    escaneado: bool
    campos: dict[str, str]
    evidencias: dict[str, EvidenciaGT]
    formatos_fecha: tuple[str, ...] = ()
    formatos_monto: tuple[str, ...] = ()


@dataclass
class _Contadores:
    datos: dict[str, Any]

    @classmethod
    def nuevos(cls) -> _Contadores:
        return cls(
            datos={
                "legajos_por_split": {s: 0 for s in SPLITS},
                "legajos_limpios_por_split": {s: 0 for s in SPLITS},
                "legajos_con_inconsistencias_por_split": {s: 0 for s in SPLITS},
                "pares_legajo_regla_por_split": {
                    s: {r: 0 for r in REGLAS_INYECTABLES} for s in SPLITS
                },
                "pares_tipo_inconsistencia_por_split": {
                    s: {t: 0 for t in TIPOS_INYECTABLES} for s in SPLITS
                },
                "inconsistencias_inyectadas_por_split": {s: 0 for s in SPLITS},
                "documentos_por_split": {s: 0 for s in SPLITS},
                "documentos_por_tipo_y_split": {
                    t: {s: 0 for s in SPLITS} for t in TIPOS_DOCUMENTO
                },
                "documentos_por_calidad_y_split": {
                    s: {c: 0 for c in CALIDADES} for s in SPLITS
                },
                "documentos_no_legibles_por_split": {s: 0 for s in SPLITS},
                "legajos_con_calidad_no_legible_por_split": {s: 0 for s in SPLITS},
                "legajos_con_documento_otro_por_split": {s: 0 for s in SPLITS},
                "documentos_pdf_escaneados_por_split": {s: 0 for s in SPLITS},
                "documentos_por_extension_y_split": {
                    s: {"pdf": 0, "png": 0, "jpg": 0} for s in SPLITS
                },
                "plantillas_por_tipo_y_split": {
                    familia: {
                        s: {plantilla: 0 for plantilla in plantillas} for s in SPLITS
                    }
                    for familia, plantillas in PLANTILLAS_FAMILIA.items()
                },
                "formatos_fecha_por_split": {
                    s: {f: 0 for f in FORMATOS_FECHA} for s in SPLITS
                },
                "formatos_monto_por_split": {
                    s: {m: 0 for m in FORMATOS_MONTO} for s in SPLITS
                },
            }
        )


def _calcular_cuil(dni: str, prefijo: str) -> str | None:
    """CUIL módulo 11 estándar; ``None`` si el dígito verificador sería 10."""
    base = prefijo + dni
    if len(base) != 10 or not base.isdigit():
        raise ValueError("Base de CUIL inválida.")
    suma = sum(int(digito) * peso for digito, peso in zip(base, PESOS_CUIL, strict=True))
    verificador = 11 - (suma % 11)
    if verificador == 11:
        verificador = 0
    if verificador == 10:
        return None
    return base + str(verificador)


def _elegir_cuil(dni: str, rng: random.Random) -> str:
    inicio = rng.randrange(len(PREFIJOS_CUIL))
    for desplazamiento in range(len(PREFIJOS_CUIL)):
        prefijo = PREFIJOS_CUIL[(inicio + desplazamiento) % len(PREFIJOS_CUIL)]
        cuil = _calcular_cuil(dni, prefijo)
        if cuil is not None:
            return cuil
    raise RuntimeError("No se pudo calcular un CUIL válido para el DNI sintético.")


def _plan_de_legajo(
    split: Split, indice: int
) -> tuple[Inyeccion, ...]:
    if split == "dev":
        limpios, plan = LIMPIOS_DEV, PLAN_DEV
    else:
        limpios, plan = LIMPIOS_EVAL, PLAN_EVAL
    posicion = indice - limpios
    if posicion < 0 or posicion >= len(plan):
        return ()
    return plan[posicion]


def _mapa_calidades(composicion: Composicion) -> dict[tuple[Split, int, str], Calidad]:
    """Asigna calidad no legible (rotado/borroso/ilegible) de forma balanceada."""
    mapa: dict[tuple[Split, int, str], Calidad] = {}
    for split in SPLITS:
        turno = 0
        for indice in range(composicion.cantidad(split)):
            for inyeccion in _plan_de_legajo(split, indice):
                if inyeccion.tipo == "C02_calidad_no_legible" and inyeccion.variante:
                    mapa[(split, indice, inyeccion.variante)] = CALIDADES_CICLO[
                        turno % len(CALIDADES_CICLO)
                    ]
                    turno += 1
    return mapa


def _construir_estado(
    split: Split,
    indice: int,
    semilla: int,
    dnis_usados: set[str],
) -> tuple[_EstadoLegajo, random.Random]:
    legajo_id = f"{split}-{indice + 1:03d}"
    rng = random.Random(f"{semilla}:{split}:{indice}")
    persona_idx = rng.randrange(len(PERSONAS))
    persona = _Persona(*PERSONAS[persona_idx])

    dni = f"{rng.randint(28_000_000, 45_999_999):08d}"
    while dni in dnis_usados:
        dni = f"{rng.randint(28_000_000, 45_999_999):08d}"
    dnis_usados.add(dni)
    cuil = _elegir_cuil(dni, rng)

    fecha_referencia = date(2026, 3, 1) + timedelta(days=rng.randint(0, 180))
    fecha_nacimiento: date | None = None
    if indice <= 1 or rng.random() >= 0.14:
        fecha_nacimiento = date(rng.randint(1965, 2002), rng.randint(1, 12), rng.randint(1, 28))
    domicilio_dni: str | None = None
    if indice <= 1 or rng.random() >= 0.14:
        domicilio_dni = rng.choice(DOMICILIOS)

    fecha_vencimiento = fecha_referencia + timedelta(days=rng.randint(450, 2200))
    empleador = rng.choice(EMPLEADORES)
    fecha_emision = fecha_referencia - timedelta(days=rng.randint(3, 25))
    fecha_ingreso = fecha_emision - timedelta(days=rng.randint(400, 3500))

    monto_alquiler = cuantizar_monto(Decimal(rng.randint(420, 980)) * Decimal("1000"))
    factor_ingreso = Decimal(rng.randint(380, 520)) / Decimal(100)
    ingreso_neto = cuantizar_monto(monto_alquiler * factor_ingreso)

    locador_idx = (persona_idx + rng.randint(1, len(PERSONAS) - 1)) % len(PERSONAS)
    locador = _Persona(*PERSONAS[locador_idx])
    inmueble = rng.choice(DOMICILIOS)
    if domicilio_dni is not None and inmueble == domicilio_dni:
        inmueble = DOMICILIOS[(DOMICILIOS.index(inmueble) + 1) % len(DOMICILIOS)]

    fecha_inicio = fecha_referencia + timedelta(days=rng.randint(3, 25))
    fecha_firma = fecha_referencia - timedelta(days=rng.randint(5, 20))
    fecha_fin = fecha_inicio + timedelta(days=rng.choice((730, 760, 900, 1095)))

    estado = _EstadoLegajo(
        legajo_id=legajo_id,
        split=split,
        indice=indice,
        fecha_referencia=fecha_referencia,
        apellidos=persona.apellidos,
        nombres=persona.nombres,
        dni=dni,
        fecha_nacimiento=fecha_nacimiento,
        domicilio_dni=domicilio_dni,
        fecha_vencimiento=fecha_vencimiento,
        empleador=empleador,
        trabajador_nombre=persona.nombre_completo,
        cuil=cuil,
        fecha_ingreso=fecha_ingreso,
        fecha_emision=fecha_emision,
        ingreso_neto=ingreso_neto,
        locador_nombre=locador.nombre_completo,
        locatario_nombre=persona.nombre_completo,
        inmueble_domicilio=inmueble,
        monto_alquiler=monto_alquiler,
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        fecha_firma=fecha_firma,
        ingreso_declarado=ingreso_neto,
    )
    return estado, rng


def _persona_alternativa(apellidos: str, nombres: str, rng: random.Random) -> str:
    indice_actual = next(
        (
            i
            for i, (a, n) in enumerate(PERSONAS)
            if a == apellidos and n == nombres
        ),
        0,
    )
    desplazamiento = rng.randint(1, len(PERSONAS) - 1)
    apellidos_alt, nombres_alt = PERSONAS[(indice_actual + desplazamiento) % len(PERSONAS)]
    return f"{apellidos_alt} {nombres_alt}"


def _aplicar_inyecciones(
    estado: _EstadoLegajo,
    plan: Sequence[Inyeccion],
    rng: random.Random,
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> list[InconsistenciaInyectada]:
    inconsistencias: list[InconsistenciaInyectada] = []
    objetivo_c02 = {
        iny.variante
        for iny in plan
        if iny.tipo == "C02_calidad_no_legible" and iny.variante is not None
    }
    ref = estado.fecha_referencia

    for inyeccion in plan:
        tipo = inyeccion.tipo
        regla_id = TIPO_A_REGLA[tipo]
        variante = inyeccion.variante

        if tipo == "R01_documento_faltante":
            if variante not in {"recibo", "contrato", "dni"}:
                raise ValueError(f"Variante inválida de R01: {variante!r}")
            estado.faltantes.add(variante)
            descripciones = {
                "recibo": "Falta el recibo de sueldo completo (paquete documental incompleto).",
                "contrato": (
                    "Falta el contrato de alquiler completo (paquete documental incompleto)."
                ),
                "dni": (
                    "Faltan los dos documentos de DNI (frente y dorso; "
                    "paquete documental incompleto)."
                ),
            }
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=descripciones[variante],
                )
            )
        elif tipo == "R02_cuil_invalido":
            digito_valido = int(estado.cuil[-1])
            digito_invalido = (digito_valido + 3) % 10
            estado.cuil = estado.cuil[:-1] + str(digito_invalido)
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "El dígito verificador del CUIL del recibo fue alterado y no cumple "
                        "el algoritmo módulo 11."
                    ),
                    doc_id="recibo",
                    campo="trabajador_cuil",
                )
            )
        elif tipo == "R03_cuil_dni_incoherente":
            dni_alternativo = f"{rng.randint(28_000_000, 45_999_999):08d}"
            while dni_alternativo == estado.dni:
                dni_alternativo = f"{rng.randint(28_000_000, 45_999_999):08d}"
            estado.cuil = _elegir_cuil(dni_alternativo, rng)
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "El CUIL del recibo es válido pero corresponde a otro DNI sintético: "
                        "sus 8 dígitos centrales no coinciden con el número de DNI."
                    ),
                    doc_id="recibo",
                    campo="trabajador_cuil",
                )
            )
        elif tipo == "R04_nombre_incoherente":
            if variante not in {"recibo", "contrato"}:
                raise ValueError(f"Variante inválida de R04: {variante!r}")
            nombre_alternativo = _persona_alternativa(estado.apellidos, estado.nombres, rng)
            if variante == "recibo":
                estado.trabajador_nombre = nombre_alternativo
                inconsistencias.append(
                    InconsistenciaInyectada(
                        regla_id=regla_id,
                        descripcion=(
                            "El nombre del trabajador en el recibo no coincide con el DNI "
                            "ni con el locatario del contrato."
                        ),
                        doc_id="recibo",
                        campo="trabajador_nombre",
                    )
                )
            else:
                estado.locatario_nombre = nombre_alternativo
                inconsistencias.append(
                    InconsistenciaInyectada(
                        regla_id=regla_id,
                        descripcion=(
                            "El locatario del contrato no coincide con el trabajador del recibo "
                            "ni con el DNI."
                        ),
                        doc_id="contrato",
                        campo="locatario_nombre",
                    )
                )
        elif tipo == "R05_ingreso_declarado_inflado":
            factor_inflado = Decimal(rng.randint(120, 145)) / Decimal(100)
            estado.ingreso_declarado = cuantizar_monto(estado.ingreso_neto * factor_inflado)
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "El ingreso declarado en el contrato supera en más del 5 % al ingreso "
                        "neto del recibo de sueldo."
                    ),
                    doc_id="contrato",
                    campo="ingreso_declarado",
                )
            )
        elif tipo == "R06_ingreso_insuficiente":
            ratio = Decimal(rng.randint(220, 260)) / Decimal(100)
            estado.monto_alquiler = cuantizar_monto(estado.ingreso_neto / ratio)
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "El ingreso neto del recibo es inferior a 3 veces el monto del alquiler "
                        "del contrato."
                    ),
                    doc_id="contrato",
                    campo="monto_alquiler",
                )
            )
        elif tipo == "R07_fechas_contrato_incoherentes":
            if variante == "fin_antes_de_inicio":
                estado.fecha_inicio = ref + timedelta(days=rng.randint(40, 70))
                estado.fecha_fin = estado.fecha_inicio - timedelta(days=rng.randint(10, 25))
                descripcion = "La fecha de fin del contrato es anterior a la fecha de inicio."
                campo = "fecha_fin"
            elif variante == "firma_posterior_a_inicio":
                estado.fecha_firma = estado.fecha_inicio + timedelta(days=rng.randint(5, 20))
                descripcion = "La fecha de firma del contrato es posterior a la fecha de inicio."
                campo = "fecha_firma"
            elif variante == "fin_no_posterior_a_referencia":
                estado.fecha_inicio = ref - timedelta(days=rng.randint(90, 120))
                estado.fecha_firma = estado.fecha_inicio - timedelta(days=rng.randint(5, 15))
                estado.fecha_fin = ref - timedelta(days=rng.randint(2, 30))
                descripcion = (
                    "La fecha de fin del contrato no es posterior a la fecha de referencia "
                    "(contrato vencido)."
                )
                campo = "fecha_fin"
            else:
                raise ValueError(f"Variante inválida de R07: {variante!r}")
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=descripcion,
                    doc_id="contrato",
                    campo=campo,
                )
            )
        elif tipo == "R08_dni_vencido":
            estado.fecha_vencimiento = ref - timedelta(days=rng.randint(20, 400))
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "La fecha de vencimiento del DNI es anterior a la fecha de referencia."
                    ),
                    doc_id="dni_dorso",
                    campo="fecha_vencimiento",
                )
            )
        elif tipo == "R09_recibo_antiguo":
            estado.fecha_emision = ref - timedelta(days=rng.randint(75, 150))
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "La fecha de emisión del recibo tiene más de 60 días de antigüedad "
                        "respecto de la fecha de referencia."
                    ),
                    doc_id="recibo",
                    campo="fecha_emision",
                )
            )
        elif tipo == "C02_calidad_no_legible":
            if variante is None:
                raise ValueError("C02 requiere doc_id en la variante.")
            calidad = calidades[(estado.split, estado.indice, variante)]
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        f"El documento {variante} tiene calidad {calidad} (no legible)."
                    ),
                    doc_id=variante,
                )
            )
        elif tipo == "C03_documento_otro":
            if variante is not None:
                kind = variante
            elif "otro_1" in objetivo_c02:
                kind = "comprobante"
            else:
                kind = "comprobante"
            if kind not in NOMBRES_OTRO:
                raise ValueError(f"Tipo de documento otro inválido: {kind!r}")
            estado.otro_kind = kind
            inconsistencias.append(
                InconsistenciaInyectada(
                    regla_id=regla_id,
                    descripcion=(
                        "Documento extra fuera del paquete documental: "
                        f"{NOMBRES_OTRO[kind]} (otro_1)."
                    ),
                    doc_id="otro_1",
                )
            )
        else:
            raise ValueError(f"Tipo de inconsistencia desconocido: {tipo!r}")

    return inconsistencias


def _evidencias_de(
    archivo: str, frags: Mapping[str, str]
) -> dict[str, EvidenciaGT]:
    return {
        campo: EvidenciaGT(archivo=archivo, pagina=1, fragmento=fragmento)
        for campo, fragmento in frags.items()
    }


def _doc_dni_frente(
    estado: _EstadoLegajo,
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> _DocumentoSalida:
    indice = estado.indice
    plantilla_idx = indice % 3
    plantilla = PLANTILLAS_FAMILIA["dni_frente"][plantilla_idx]
    formato_fecha = FORMATOS_FECHA[plantilla_idx]
    mayusculas = plantilla_idx != 1
    puntos = plantilla_idx != 1

    campos: dict[str, str] = {
        "numero_dni": estado.dni,
        "apellidos": estado.apellidos,
        "nombres": estado.nombres,
    }
    frags: dict[str, str] = {
        "numero_dni": formatear_dni(estado.dni, con_puntos=puntos),
        "apellidos": renderizar_nombre(estado.apellidos, mayusculas),
        "nombres": renderizar_nombre(estado.nombres, mayusculas),
    }
    formatos_fecha: list[str] = []
    if estado.fecha_nacimiento is not None:
        campos["fecha_nacimiento"] = estado.fecha_nacimiento.isoformat()
        frags["fecha_nacimiento"] = formatear_fecha(estado.fecha_nacimiento, formato_fecha)
        formatos_fecha.append(formato_fecha)

    calidad = calidades.get((estado.split, indice, "dni_frente"), "legible")
    imagen = render_dni_frente(plantilla_idx, frags)
    imagen = aplicar_calidad(imagen, calidad)
    extension = "png" if indice % 2 == 0 else "jpg"
    archivo = f"dni_frente.{extension}"
    datos = codificar_imagen(imagen, extension)
    return _DocumentoSalida(
        doc_id="dni_frente",
        archivo=archivo,
        tipo="dni",
        calidad=calidad,
        paginas=1,
        datos=datos,
        plantilla=plantilla,
        familia_plantilla="dni_frente",
        formato_archivo=extension,
        escaneado=False,
        campos=campos,
        evidencias=_evidencias_de(archivo, frags),
        formatos_fecha=tuple(formatos_fecha),
    )


def _doc_dni_dorso(
    estado: _EstadoLegajo,
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> _DocumentoSalida:
    indice = estado.indice
    plantilla_idx = (indice + 1) % 3
    plantilla = PLANTILLAS_FAMILIA["dni_dorso"][plantilla_idx]
    formato_fecha = FORMATOS_FECHA[plantilla_idx]
    puntos = plantilla_idx != 1

    campos: dict[str, str] = {"fecha_vencimiento": estado.fecha_vencimiento.isoformat()}
    frags: dict[str, str] = {
        "fecha_vencimiento": formatear_fecha(estado.fecha_vencimiento, formato_fecha)
    }
    if estado.domicilio_dni is not None:
        campos["domicilio"] = estado.domicilio_dni
        frags["domicilio"] = estado.domicilio_dni

    calidad = calidades.get((estado.split, indice, "dni_dorso"), "legible")
    imagen = render_dni_dorso(
        plantilla_idx, frags, formatear_dni(estado.dni, con_puntos=puntos)
    )
    imagen = aplicar_calidad(imagen, calidad)
    extension = "jpg" if indice % 2 == 0 else "png"
    archivo = f"dni_dorso.{extension}"
    datos = codificar_imagen(imagen, extension)
    return _DocumentoSalida(
        doc_id="dni_dorso",
        archivo=archivo,
        tipo="dni",
        calidad=calidad,
        paginas=1,
        datos=datos,
        plantilla=plantilla,
        familia_plantilla="dni_dorso",
        formato_archivo=extension,
        escaneado=False,
        campos=campos,
        evidencias=_evidencias_de(archivo, frags),
        formatos_fecha=(formato_fecha,),
    )


def _doc_recibo(estado: _EstadoLegajo) -> _DocumentoSalida:
    indice = estado.indice
    plantilla_idx = (indice + 2) % 3
    plantilla = PLANTILLAS_FAMILIA["recibo_sueldo"][plantilla_idx]
    formato_fecha = FORMATOS_FECHA[plantilla_idx]
    formato_monto = FORMATOS_MONTO[(plantilla_idx + 1) % 3]
    mayusculas = plantilla_idx != 1

    campos: dict[str, str] = {
        "empleador": estado.empleador,
        "trabajador_nombre": estado.trabajador_nombre,
        "trabajador_cuil": estado.cuil,
        "fecha_ingreso": estado.fecha_ingreso.isoformat(),
        "fecha_emision": estado.fecha_emision.isoformat(),
        "ingreso_neto": serializar_monto(estado.ingreso_neto),
    }
    frags: dict[str, str] = {
        "empleador": estado.empleador,
        "trabajador_nombre": renderizar_nombre(estado.trabajador_nombre, mayusculas),
        "trabajador_cuil": formatear_cuil(estado.cuil),
        "fecha_ingreso": formatear_fecha(estado.fecha_ingreso, formato_fecha),
        "fecha_emision": formatear_fecha(estado.fecha_emision, formato_fecha),
        "ingreso_neto": formatear_monto(estado.ingreso_neto, formato_monto),
    }
    escaneado = indice % 5 == 3
    archivo = "recibo_sueldo.pdf"
    if escaneado:
        filas = [(etiqueta, frags[clave]) for clave, etiqueta in CAMPOS_RECIBO]
        imagen = render_pagina_escaneada(
            plantilla_idx,
            "RECIBO DE SUELDO",
            filas,
            "Recibo de sueldo sintético — copia escaneada sin capa de texto.",
        )
        datos = pdf_desde_imagen(
            codificar_jpeg_escaneo(imagen), "Recibo de sueldo escaneado sintético"
        )
    else:
        datos = pdf_recibo(plantilla_idx, frags)
    return _DocumentoSalida(
        doc_id="recibo",
        archivo=archivo,
        tipo="recibo_sueldo",
        calidad="legible",
        paginas=1,
        datos=datos,
        plantilla=plantilla,
        familia_plantilla="recibo_sueldo",
        formato_archivo="pdf",
        escaneado=escaneado,
        campos=campos,
        evidencias=_evidencias_de(archivo, frags),
        formatos_fecha=(formato_fecha, formato_fecha),
        formatos_monto=(formato_monto,),
    )


def _doc_contrato(estado: _EstadoLegajo) -> _DocumentoSalida:
    indice = estado.indice
    plantilla_idx = indice % 3
    plantilla = PLANTILLAS_FAMILIA["contrato_alquiler"][plantilla_idx]
    formato_fecha = FORMATOS_FECHA[(plantilla_idx + 1) % 3]
    formato_monto = FORMATOS_MONTO[(plantilla_idx + 2) % 3]
    mayusculas = plantilla_idx == 1

    campos: dict[str, str] = {
        "locador_nombre": estado.locador_nombre,
        "locatario_nombre": estado.locatario_nombre,
        "inmueble_domicilio": estado.inmueble_domicilio,
        "monto_alquiler": serializar_monto(estado.monto_alquiler),
        "moneda": "ARS",
        "fecha_inicio": estado.fecha_inicio.isoformat(),
        "fecha_fin": estado.fecha_fin.isoformat(),
        "fecha_firma": estado.fecha_firma.isoformat(),
        "ingreso_declarado": serializar_monto(estado.ingreso_declarado),
    }
    frags: dict[str, str] = {
        "locador_nombre": renderizar_nombre(estado.locador_nombre, mayusculas),
        "locatario_nombre": renderizar_nombre(estado.locatario_nombre, mayusculas),
        "inmueble_domicilio": estado.inmueble_domicilio,
        "monto_alquiler": formatear_monto(estado.monto_alquiler, formato_monto),
        "moneda": "ARS",
        "fecha_inicio": formatear_fecha(estado.fecha_inicio, formato_fecha),
        "fecha_fin": formatear_fecha(estado.fecha_fin, formato_fecha),
        "fecha_firma": formatear_fecha(estado.fecha_firma, formato_fecha),
        "ingreso_declarado": formatear_monto(estado.ingreso_declarado, formato_monto),
    }
    escaneado = indice % 5 == 2
    archivo = "contrato_alquiler.pdf"
    if escaneado:
        filas = [(etiqueta, frags[clave]) for clave, etiqueta in CAMPOS_CONTRATO]
        imagen = render_pagina_escaneada(
            plantilla_idx,
            "CONTRATO DE ALQUILER",
            filas,
            "Contrato de alquiler sintético — copia escaneada sin capa de texto.",
        )
        datos = pdf_desde_imagen(
            codificar_jpeg_escaneo(imagen), "Contrato de alquiler escaneado sintético"
        )
    else:
        datos = pdf_contrato(plantilla_idx, frags)
    return _DocumentoSalida(
        doc_id="contrato",
        archivo=archivo,
        tipo="contrato_alquiler",
        calidad="legible",
        paginas=1,
        datos=datos,
        plantilla=plantilla,
        familia_plantilla="contrato_alquiler",
        formato_archivo="pdf",
        escaneado=escaneado,
        campos=campos,
        evidencias=_evidencias_de(archivo, frags),
        formatos_fecha=(formato_fecha, formato_fecha, formato_fecha),
        formatos_monto=(formato_monto, formato_monto),
    )


def _doc_otro(
    estado: _EstadoLegajo,
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> _DocumentoSalida:
    if estado.otro_kind is None:
        raise ValueError("El legajo no tiene documento extra otro planificado.")
    kind = estado.otro_kind
    plantilla = PLANTILLA_OTRO[kind]
    indice = estado.indice
    calidad = calidades.get((estado.split, indice, "otro_1"), "legible")
    if calidad != "legible" and kind != "comprobante":
        raise ValueError("Solo los documentos otro de tipo comprobante pueden degradarse.")
    if kind == "certificado_trabajo":
        datos = pdf_otro_certificado(
            estado.empleador,
            estado.trabajador_nombre,
            formatear_fecha(estado.fecha_referencia, "dd/mm/yyyy"),
        )
        archivo = "otro_1.pdf"
        extension = "pdf"
        escaneado = False
    elif kind == "garantia":
        datos = pdf_otro_garantia(
            estado.locador_nombre, estado.locatario_nombre, estado.inmueble_domicilio
        )
        archivo = "otro_1.pdf"
        extension = "pdf"
        escaneado = False
    else:
        lineas = (
            "Comprobante de servicio sintético N° 000418",
            f"Titular: {estado.trabajador_nombre}",
            f"Importe: {formatear_monto(estado.monto_alquiler, 'es_ar')}",
            f"Fecha: {formatear_fecha(estado.fecha_referencia, 'dd/mm/yyyy')}",
        )
        imagen = aplicar_calidad(render_comprobante(lineas), calidad)
        extension = "png" if indice % 2 == 0 else "jpg"
        datos = codificar_imagen(imagen, extension)
        archivo = f"otro_1.{extension}"
        escaneado = False
    return _DocumentoSalida(
        doc_id="otro_1",
        archivo=archivo,
        tipo="otro",
        calidad=calidad,
        paginas=1,
        datos=datos,
        plantilla=plantilla,
        familia_plantilla="otro",
        formato_archivo=extension,
        escaneado=escaneado,
        campos={},
        evidencias={},
    )


def _documentos_del_legajo(
    estado: _EstadoLegajo,
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> list[_DocumentoSalida]:
    documentos: list[_DocumentoSalida] = []
    if "dni" not in estado.faltantes:
        documentos.append(_doc_dni_frente(estado, calidades))
        documentos.append(_doc_dni_dorso(estado, calidades))
    if "recibo" not in estado.faltantes:
        documentos.append(_doc_recibo(estado))
    if "contrato" not in estado.faltantes:
        documentos.append(_doc_contrato(estado))
    if estado.otro_kind is not None:
        documentos.append(_doc_otro(estado, calidades))
    return documentos


def _escribir_archivo(
    raiz: Path,
    ruta_relativa: str,
    datos: bytes,
    archivos: list[ArchivoManifiesto],
) -> None:
    ruta = raiz / ruta_relativa
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_bytes(datos)
    archivos.append(
        ArchivoManifiesto(ruta=ruta_relativa, sha256=sha256_hex(datos), bytes=len(datos))
    )


def _render_readme(
    version: str,
    conteos: Mapping[str, Any],
    semillas: Semillas,
    bytes_datos: int,
) -> str:
    legajos = conteos["legajos_por_split"]
    limpios = conteos["legajos_limpios_por_split"]
    con_inc = conteos["legajos_con_inconsistencias_por_split"]
    pares_tipo = conteos["pares_tipo_inconsistencia_por_split"]
    calidad = conteos["documentos_por_calidad_y_split"]
    docs_tipo = conteos["documentos_por_tipo_y_split"]
    escaneados = conteos["documentos_pdf_escaneados_por_split"]
    otro_legajos = conteos["legajos_con_documento_otro_por_split"]
    c02_legajos = conteos["legajos_con_calidad_no_legible_por_split"]
    no_legibles = conteos["documentos_no_legibles_por_split"]
    plantillas = conteos["plantillas_por_tipo_y_split"]
    formatos_fecha = conteos["formatos_fecha_por_split"]
    formatos_monto = conteos["formatos_monto_por_split"]
    mb = bytes_datos / (1024 * 1024)

    filas_composicion = [
        "| Split | Legajos | Limpios | Con inconsistencias |",
        "|---|---:|---:|---:|",
        f"| `dev` | {legajos['dev']} | {limpios['dev']} | {con_inc['dev']} |",
        f"| `eval` | {legajos['eval']} | {limpios['eval']} | {con_inc['eval']} |",
    ]

    filas_tipos = [
        "| Tipo inyectable | Regla `reglas@1` | Pares `dev` | Pares `eval` |",
        "|---|---|---:|---:|",
    ]
    for tipo, regla in TIPO_A_REGLA.items():
        filas_tipos.append(
            f"| `{tipo}` | `{regla}` | {pares_tipo['dev'].get(tipo, 0)} "
            f"| {pares_tipo['eval'].get(tipo, 0)} |"
        )

    filas_calidad = [
        "| Split | legible | rotado | borroso | ilegible | Docs no legibles | Legajos con C02 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for split in SPLITS:
        c = calidad[split]
        filas_calidad.append(
            f"| `{split}` | {c['legible']} | {c['rotado']} | {c['borroso']} | {c['ilegible']} "
            f"| {no_legibles[split]} | {c02_legajos[split]} |"
        )

    filas_docs = [
        "| Tipo de documento | `dev` | `eval` |",
        "|---|---:|---:|",
    ]
    for tipo in TIPOS_DOCUMENTO:
        filas_docs.append(
            f"| `{tipo}` | {docs_tipo[tipo]['dev']} | {docs_tipo[tipo]['eval']} |"
        )

    filas_plantillas = []
    for familia, por_split in plantillas.items():
        for plantilla, _ in por_split["dev"].items():
            filas_plantillas.append(
                f"| `{familia}` | `{plantilla}` | {por_split['dev'].get(plantilla, 0)} "
                f"| {por_split['eval'].get(plantilla, 0)} |"
            )

    filas_formatos = [
        "| Formato | Tipo | `dev` | `eval` |",
        "|---|---|---:|---:|",
    ]
    for formato in FORMATOS_FECHA:
        filas_formatos.append(
            f"| `{formato}` | fecha | {formatos_fecha['dev'].get(formato, 0)} "
            f"| {formatos_fecha['eval'].get(formato, 0)} |"
        )
    for formato in FORMATOS_MONTO:
        filas_formatos.append(
            f"| `{formato}` | monto | {formatos_monto['dev'].get(formato, 0)} "
            f"| {formatos_monto['eval'].get(formato, 0)} |"
        )

    partes = [
        f"# Dataset sintético DocAgent — `{version}`",
        "",
        "Dataset abierto y reproducible de **Legajos** ficticios para DocAgent.",
        "Todos los documentos son **sintéticos**, no contienen PII real y llevan la",
        f"leyenda visible «{LEYENDA}» en cada página (y en la metadata de PDF/PNG).",
        "Ningún nombre, DNI, CUIL, domicilio o empleador corresponde a una persona o",
        "empresa real: el pool es inventado y los CUIL se calculan con módulo 11 a",
        "partir de los DNI sintéticos.",
        "",
        "> Archivo generado por el generador del repo. Si se edita a mano, el",
        "> `hash_manifiesto` y los hashes del manifiesto dejan de coincidir.",
        "",
        "## Composición",
        "",
        *filas_composicion,
        "",
        f"- Semillas: base `{semillas.base}`, `dev` `{semillas.dev}`, `eval` `{semillas.eval}`.",
        "- `dev` = 20 legajos (14 limpios, 6 con inconsistencias), `eval` = 30 legajos",
        "  (10 limpios, 20 con inconsistencias).",
        "- Cada legajo trae `fecha_referencia` ISO, DNI frente y dorso en imagen",
        "  (PNG/JPG), recibo de sueldo y contrato de alquiler en PDF (algunos PDF",
        "  escaneados sin capa de texto) y, en los legajos con `C03`, un documento",
        "  extra `otro_1` (certificado de trabajo, garantía o comprobante).",
        "- En los legajos con `R01` se omite un tipo requerido completo (recibo,",
        "  contrato o ambos DNI).",
        "",
        "### Pares (legajo, regla) por tipo de inconsistencia inyectada",
        "",
        *filas_tipos,
        "",
        "Cada entrada de `inconsistencias_inyectadas` lleva `regla_id` (el id de",
        "`reglas@1` que debe detectarla), `descripcion` y, cuando aplica, `doc_id` y",
        "`campo`. La relación 1:1 entre la taxonomía de tipos inyectables y `regla_id`",
        "es la de la tabla anterior; los conteos del manifiesto se calculan sobre el",
        "dataset generado, no se escriben a mano.",
        "",
        "### Calidad no legible (`C02`)",
        "",
        *filas_calidad,
        "",
        "`rotado`, `borroso` e `ilegible` se aplican con transformaciones reales de",
        "imagen (rotación 90°, blur gaussiano y baja resolución + blur). La leyenda",
        "visible se dibuja antes de la degradación; la metadata conserva la leyenda.",
        "Solo se degradan copias de DNI (nunca ambas del mismo legajo) o el documento",
        "extra `otro_1`, para no romper `R01_paquete_completo` por accidente.",
        "",
        "### Documentos, plantillas y formatos",
        "",
        *filas_docs,
        "",
        f"- Legajos con documento extra `otro`: `dev` {otro_legajos['dev']}, "
        f"`eval` {otro_legajos['eval']}.",
        f"- PDFs escaneados sin capa de texto: `dev` {escaneados['dev']}, "
        f"`eval` {escaneados['eval']}.",
        "- Plantillas visuales por documento lógico (≥ 3 por tipo):",
        "",
        "| Familia | Plantilla | `dev` | `eval` |",
        "|---|---|---:|---:|",
        *filas_plantillas,
        "",
        "Formatos visibles de fechas y montos (cantidad de campos dibujados con cada",
        "formato; los montos canónicos del Ground truth son siempre string decimal con",
        "dos decimales):",
        "",
        *filas_formatos,
        "",
        "Nombres con acentos y mayúsculas variables según plantilla (por ejemplo",
        "`PÉREZ JUAN CARLOS` y `Pérez Juan Carlos`); el valor canónico es el nombre",
        "capitalizado con acentos y el fragmento de Evidencia es exactamente el texto",
        "visible dibujado.",
        "",
        "## Estructura y esquema",
        "",
        "```text",
        f"{version}/",
        "  README.md",
        "  manifiesto.json",
        "  dev/",
        "    dev-001/",
        "      ground_truth.json",
        "      dni_frente.png        # o .jpg",
        "      dni_dorso.jpg         # o .png",
        "      recibo_sueldo.pdf",
        "      contrato_alquiler.pdf",
        "      otro_1.pdf            # o .png/.jpg, solo si hay C03",
        "    ...",
        "  eval/",
        "    eval-001/ ...",
        "```",
        "",
        "`ground_truth.json` (uno por legajo):",
        "",
        "- `legajo_id`, `split` (`dev`|`eval`), `fecha_referencia` (`YYYY-MM-DD`).",
        "- `documentos`: lista de `{doc_id, archivo, tipo, calidad, paginas, sha256}`;",
        "  `doc_id` es `dni_frente`, `dni_dorso`, `recibo`, `contrato` u `otro_1`;",
        "  `archivo` es relativo al directorio del legajo; `tipo` es `dni`,",
        "  `recibo_sueldo`, `contrato_alquiler` u `otro`; `calidad` es `legible`,",
        "  `rotado`, `borroso` o `ilegible`.",
        "- `campos`: `{doc_id: {campo: valor canónico}}` con el catálogo de la spec",
        "  (fechas `YYYY-MM-DD`, montos string decimal con 2 decimales como",
        "  `\"1250000.00\"`, `moneda` `\"ARS\"`, DNI/CUIL como dígitos). `otro_1` tiene",
        "  `campos` vacío; los campos opcionales del DNI (`fecha_nacimiento`,",
        "  `domicilio`) se omiten en algunos legajos.",
        "- Reparto de campos del DNI: `dni_frente` tiene `numero_dni`, `apellidos`,",
        "  `nombres` y `fecha_nacimiento` (opcional); `dni_dorso` tiene",
        "  `fecha_vencimiento` y `domicilio` (opcional).",
        "- `evidencias`: `{doc_id: {campo: {archivo, pagina, fragmento}}}`; `pagina` es",
        "  1-based y `fragmento` es el texto visible de ese campo (para PDFs con texto",
        "  aparece en la página; para imágenes/escaneados es el texto que se dibujó).",
        "- `inconsistencias_inyectadas`: lista de `{regla_id, descripcion, doc_id?,",
        "  campo?}`; vacía en legajos limpios.",
        "",
        "`manifiesto.json`:",
        "",
        "- `version`, `generado_por`, `fecha_generacion` (ISO UTC, fuera del hash),",
        "  `semillas` (`base`, `dev`, `eval`), `conteos` (por split, regla/tipo,",
        "  calidad, plantilla y formato), `archivos` (`[{ruta, sha256, bytes}]` de",
        "  todos los archivos generados excepto el propio manifiesto) y",
        "  `hash_manifiesto`.",
        "- `hash_manifiesto` = SHA-256 del JSON canónico (claves ordenadas, sin",
        "  espacios, UTF-8, `ensure_ascii=False`) del manifiesto sin",
        "  `fecha_generacion` ni `hash_manifiesto`, usando la misma serialización que",
        "  `docagent.canonico.serializar_canonico`.",
        "- Regenerar con las mismas semillas reproduce los mismos bytes y el mismo",
        "  `hash_manifiesto`; cambiar la semilla base produce otro dataset.",
        "",
        "## Reglas de negocio de demo usadas para los legajos limpios",
        "",
        "- Ingreso neto ≥ 3 veces el monto del alquiler, con margen amplio (factor 3,8 a 5,2).",
        "- `ingreso_declarado` = `ingreso_neto` (tolerancia de `R05`: 5 %).",
        "- Recibo reciente: emisión ≤ fecha de referencia y antigüedad ≤ 60 días",
        "  (holgura: 3 a 25 días), con `fecha_ingreso` ≤ `fecha_emision`.",
        "- DNI vigente: `fecha_vencimiento` ≥ fecha de referencia (holgura ≥ 450 días).",
        "- Contrato: `fecha_firma` ≤ `fecha_inicio` < `fecha_fin` y `fecha_fin` >",
        "  fecha de referencia, con holgura.",
        "- Las inyecciones se reparten entre documentos y evitan romper otras reglas",
        "  (por ejemplo, `R02` altera solo el dígito verificador; `R03` usa un CUIL",
        "  válido de otro DNI; `R05` no toca `ingreso_neto`; `R06` mantiene",
        "  `ingreso_declarado` = `ingreso_neto` cuando no se inyecta `R05`).",
        "",
        "## Regeneración",
        "",
        "```bash",
        "docagent dataset generar --salida data/sintetico/v1 --version sintetico-v1",
        "make dataset",
        "```",
        "",
        "En Windows PowerShell sin `make`:",
        "",
        "```powershell",
        ".venv\\Scripts\\python -m docagent dataset generar `",
        "  --salida data/sintetico/v1 --version sintetico-v1",
        "```",
        "",
        "Opciones: `--semilla BASE` (por defecto `20261221`) y `--legajos-dev` /",
        "`--legajos-eval` para generar subconjuntos acotados (fixtures y tests; no",
        "reproducen la composición completa). El generador es determinista y no usa",
        "red. Dependencias: `reportlab` (PDF y fuentes Vera), `Pillow` (imágenes) y",
        "`pypdf` en desarrollo/tests para leer PDFs.",
        "",
        "## Fixture rápido para tests",
        "",
        "Los dos primeros legajos de `dev` (`dev/dev-001` y `dev/dev-002`) están",
        "versionados como fixture rápido: son legajos **limpios**, con paquete",
        "completo, campos opcionales presentes, recibos/contratos con capa de texto y",
        "sin documentos extra. Sirven para tests de tickets posteriores sin regenerar",
        "el dataset completo. Para determinismo acotado se puede llamar a",
        "`docagent.dataset.generar(..., composicion=Composicion(legajos_dev=2,",
        "legajos_eval=0))`.",
        "",
        "## Tamaño",
        "",
        f"Archivos de legajos (documentos + `ground_truth.json`): **{bytes_datos} bytes**",
        f"(≈ {mb:.2f} MB). El manifiesto registra `bytes` y `sha256` de cada archivo",
        "generado (incluido este README); el tamaño total en disco suma además",
        "`manifiesto.json`.",
        "",
        "## Límites conocidos",
        "",
        "- Los PDFs escaneados no tienen capa de texto: la leyenda y los campos se",
        "  verifican por metadata y por la imagen embebida, no con extracción de texto.",
        "- En documentos no legibles las transformaciones se aplican sobre la página",
        "  completa (incluida la leyenda); la metadata conserva la leyenda exacta.",
        "- El dataset es de demostración: reglas y valores son params de demo, no",
        "  asesoramiento legal; no usar con documentos reales.",
        "",
    ]
    return "\n".join(partes)


def _validar_composicion_completa(conteos: Mapping[str, Any]) -> None:
    pares_tipo = conteos["pares_tipo_inconsistencia_por_split"]
    for tipo in TIPOS_INYECTABLES:
        if pares_tipo["eval"].get(tipo, 0) < 5:
            raise RuntimeError(f"Composición inválida: {tipo} tiene menos de 5 pares en eval.")
        if pares_tipo["dev"].get(tipo, 0) < 1:
            raise RuntimeError(f"Composición inválida: {tipo} no aparece en dev.")
    if conteos["legajos_limpios_por_split"]["dev"] != LIMPIOS_DEV:
        raise RuntimeError("Composición inválida: limpios de dev.")
    if conteos["legajos_limpios_por_split"]["eval"] != LIMPIOS_EVAL:
        raise RuntimeError("Composición inválida: limpios de eval.")
    if conteos["documentos_no_legibles_por_split"]["eval"] < 15:
        raise RuntimeError("Composición inválida: menos de 15 documentos no legibles en eval.")
    for calidad in CALIDADES[1:]:
        if conteos["documentos_por_calidad_y_split"]["eval"].get(calidad, 0) < 3:
            raise RuntimeError(f"Composición inválida: calidad {calidad} poco representada.")
    if conteos["legajos_con_documento_otro_por_split"]["eval"] < 5:
        raise RuntimeError("Composición inválida: menos de 5 legajos con otro en eval.")


def _preparar_directorio(raiz: Path) -> None:
    raiz.mkdir(parents=True, exist_ok=True)
    for nombre in ("dev", "eval"):
        carpeta = raiz / nombre
        if carpeta.exists():
            shutil.rmtree(carpeta)
    for nombre in ("README.md", "manifiesto.json"):
        archivo = raiz / nombre
        if archivo.exists():
            archivo.unlink()


def _actualizar_conteos_legajo(
    contadores: Mapping[str, Any],
    split: Split,
    documentos: Sequence[_DocumentoSalida],
    inconsistencias: Sequence[InconsistenciaInyectada],
) -> None:
    contadores["legajos_por_split"][split] += 1
    if inconsistencias:
        contadores["legajos_con_inconsistencias_por_split"][split] += 1
        contadores["inconsistencias_inyectadas_por_split"][split] += len(inconsistencias)
        for regla in {i.regla_id for i in inconsistencias}:
            contadores["pares_legajo_regla_por_split"][split][regla] += 1
            contadores["pares_tipo_inconsistencia_por_split"][split][REGLA_A_TIPO[regla]] += 1
    else:
        contadores["legajos_limpios_por_split"][split] += 1

    hay_no_legible = any(doc.calidad != "legible" for doc in documentos)
    hay_otro = any(doc.tipo == "otro" for doc in documentos)
    if hay_no_legible:
        contadores["legajos_con_calidad_no_legible_por_split"][split] += 1
    if hay_otro:
        contadores["legajos_con_documento_otro_por_split"][split] += 1

    for doc in documentos:
        contadores["documentos_por_split"][split] += 1
        contadores["documentos_por_tipo_y_split"][doc.tipo][split] += 1
        contadores["documentos_por_calidad_y_split"][split][doc.calidad] += 1
        contadores["documentos_por_extension_y_split"][split][doc.formato_archivo] += 1
        if doc.escaneado:
            contadores["documentos_pdf_escaneados_por_split"][split] += 1
        if doc.calidad != "legible":
            contadores["documentos_no_legibles_por_split"][split] += 1
        contadores["plantillas_por_tipo_y_split"][doc.familia_plantilla][split][
            doc.plantilla
        ] += 1
        for formato in doc.formatos_fecha:
            contadores["formatos_fecha_por_split"][split][formato] += 1
        for formato in doc.formatos_monto:
            contadores["formatos_monto_por_split"][split][formato] += 1


def _procesar_legajo(
    raiz: Path,
    split: Split,
    indice: int,
    semilla: int,
    dnis_usados: set[str],
    calidades: Mapping[tuple[Split, int, str], Calidad],
) -> tuple[
    GroundTruth,
    list[_DocumentoSalida],
    list[InconsistenciaInyectada],
    list[ArchivoManifiesto],
]:
    estado, rng = _construir_estado(split, indice, semilla, dnis_usados)
    plan = _plan_de_legajo(split, indice)
    inconsistencias = _aplicar_inyecciones(estado, plan, rng, calidades)
    documentos = _documentos_del_legajo(estado, calidades)

    archivos_legajo: list[ArchivoManifiesto] = []
    docs_gt: list[DocumentoGT] = []
    campos: dict[str, dict[str, str]] = {}
    evidencias: dict[str, dict[str, EvidenciaGT]] = {}
    for doc in sorted(documentos, key=lambda d: d.doc_id):
        ruta_relativa = f"{split}/{estado.legajo_id}/{doc.archivo}"
        _escribir_archivo(raiz, ruta_relativa, doc.datos, archivos_legajo)
        docs_gt.append(
            DocumentoGT(
                doc_id=doc.doc_id,
                archivo=doc.archivo,
                tipo=doc.tipo,
                calidad=doc.calidad,
                paginas=doc.paginas,
                sha256=sha256_hex(doc.datos),
            )
        )
        campos[doc.doc_id] = doc.campos
        evidencias[doc.doc_id] = doc.evidencias

    gt = GroundTruth(
        legajo_id=estado.legajo_id,
        split=split,
        fecha_referencia=estado.fecha_referencia.isoformat(),
        documentos=docs_gt,
        campos=campos,
        evidencias=evidencias,
        inconsistencias_inyectadas=list(inconsistencias),
    )
    ruta_gt = f"{split}/{estado.legajo_id}/ground_truth.json"
    datos_gt = (
        json.dumps(gt.como_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    _escribir_archivo(raiz, ruta_gt, datos_gt, archivos_legajo)
    return gt, documentos, inconsistencias, archivos_legajo


def generar(
    version: str = VERSION_POR_DEFECTO,
    semillas: Semillas | None = None,
    directorio: str | Path = SALIDA_POR_DEFECTO,
    *,
    composicion: Composicion | None = None,
    fecha_generacion: datetime | None = None,
) -> Manifiesto:
    """Genera el Dataset sintético en ``directorio`` y devuelve su manifiesto."""
    if not version.strip():
        raise ValueError("La versión del dataset no puede estar vacía.")
    semillas_efectivas = semillas or Semillas.desde_base(SEMILLA_BASE_POR_DEFECTO)
    composicion_efectiva = composicion or Composicion()
    raiz = Path(directorio)
    _preparar_directorio(raiz)

    calidades = _mapa_calidades(composicion_efectiva)
    contadores = _Contadores.nuevos()
    todos_archivos: list[ArchivoManifiesto] = []
    bytes_datos = 0

    for split in SPLITS:
        semilla_split = semillas_efectivas.del_split(split)
        dnis_usados: set[str] = set()
        for indice in range(composicion_efectiva.cantidad(split)):
            _, documentos, inconsistencias, archivos_legajo = _procesar_legajo(
                raiz,
                split,
                indice,
                semilla_split,
                dnis_usados,
                calidades,
            )
            _actualizar_conteos_legajo(contadores.datos, split, documentos, inconsistencias)
            todos_archivos.extend(archivos_legajo)
            bytes_datos += sum(archivo.bytes for archivo in archivos_legajo)

    conteos = contadores.datos
    if composicion_efectiva.es_completa:
        _validar_composicion_completa(conteos)

    readme = _render_readme(version, conteos, semillas_efectivas, bytes_datos).encode("utf-8")
    _escribir_archivo(raiz, "README.md", readme, todos_archivos)

    if fecha_generacion is None:
        momento = datetime.now(UTC)
    elif fecha_generacion.tzinfo is None:
        momento = fecha_generacion.replace(tzinfo=UTC)
    else:
        momento = fecha_generacion.astimezone(UTC)
    fecha_iso = momento.replace(microsecond=0).isoformat()

    archivos_ordenados = sorted(todos_archivos, key=lambda a: a.ruta)
    datos_manifiesto: dict[str, Any] = {
        "version": version,
        "generado_por": f"{GENERADO_POR_PREFIJO} --version {version}",
        "fecha_generacion": fecha_iso,
        "semillas": semillas_efectivas.como_dict(),
        "conteos": conteos,
        "archivos": [a.model_dump(mode="json") for a in archivos_ordenados],
    }
    hash_manifiesto = calcular_hash_manifiesto(datos_manifiesto)
    manifiesto_dict = {**datos_manifiesto, "hash_manifiesto": hash_manifiesto}
    texto_manifiesto = (
        json.dumps(manifiesto_dict, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )
    (raiz / "manifiesto.json").write_text(texto_manifiesto, encoding="utf-8", newline="\n")
    manifiesto = Manifiesto.model_validate(manifiesto_dict)
    return manifiesto
