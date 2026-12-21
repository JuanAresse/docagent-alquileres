"""Datos ficticios y planes de Inconsistencias inyectadas de ``sintetico-v1``.

Todo el contenido es inventado: nombres, domicilios, empleadores, DNI y CUIL
derivados de ellos. Ningún dato corresponde a personas reales. Los planes fijan
qué inconsistencias se inyectan en cada legajo con inconsistencias de cada split
y evitan combinaciones que rompan reglas no previstas (por ejemplo, un
documento faltante y una regla que dependa de sus campos).
"""

from __future__ import annotations

from dataclasses import dataclass

# (apellidos, nombres) ficticios, con acentos y nombres compuestos.
PERSONAS: tuple[tuple[str, str], ...] = (
    ("Pérez", "Juan Carlos"),
    ("Gómez", "María Elena"),
    ("Fernández", "Lucas Martín"),
    ("Núñez", "Sofía Belén"),
    ("Ríos", "Diego Alejandro"),
    ("Córdoba", "Camila Rocío"),
    ("Márquez", "Julián Andrés"),
    ("Ibáñez", "Valentina"),
    ("Sosa", "Matías Ezequiel"),
    ("Álvarez", "Lucía Fernanda"),
    ("Benítez", "Nicolás"),
    ("Cáceres", "Agustina"),
    ("Domínguez", "Federico"),
    ("Espinoza", "Micaela"),
    ("Gutiérrez", "Tomás"),
    ("Herrera", "Florencia"),
    ("Juárez", "Gonzalo"),
    ("Ledesma", "Daniela"),
    ("Molina", "Emiliano"),
    ("Navarro", "Rocío"),
    ("Ojeda", "Sebastián"),
    ("Paredes", "Martina"),
    ("Quiroga", "Leandro"),
    ("Ramírez", "Julieta"),
    ("Sánchez", "Iván"),
    ("Toledo", "Paula"),
    ("Urquiza", "Ramiro"),
    ("Vega", "Noelia"),
    ("Zamora", "Esteban"),
    ("Acosta", "Carla"),
)

EMPLEADORES: tuple[str, ...] = (
    "Estudio Contable Rioplatense S.A.",
    "Logística del Sur S.R.L.",
    "Constructora Horizonte Andino S.A.",
    "Servicios Médicos del Litoral S.R.L.",
    "Tecnología Austral S.A.",
    "Alimentos Patagonia Sur S.R.L.",
    "Consultora Puerto Nuevo S.A.",
    "Transportes Cordillera S.R.L.",
)

DOMICILIOS: tuple[str, ...] = (
    "Av. Libertador Gral. San Martín 2450, Piso 4 B, Ciudad de Buenos Aires",
    "Calle Belgrano 812, Rosario, Santa Fe",
    "Av. Colón 1330, 3° A, Córdoba",
    "Pasaje Los Álamos 47, Mendoza",
    "Bv. Oroño 560, Rosario, Santa Fe",
    "Av. Rivadavia 5120, 7° C, Ciudad de Buenos Aires",
    "Calle 50 725, La Plata, Buenos Aires",
    "Av. San Martín 980, San Miguel de Tucumán",
    "Calle Mitre 455, Salta",
    "Av. Argentina 2210, Neuquén",
    "Calle Sarmiento 610, Mar del Plata, Buenos Aires",
    "Av. España 1125, Mendoza",
    "Calle 9 de Julio 240, Santa Fe",
    "Av. Vélez Sarsfield 380, Córdoba",
    "Calle Güemes 735, San Salvador de Jujuy",
)

PREFIJOS_CUIL: tuple[str, ...] = ("20", "23", "24", "27")

NOMBRES_OTRO: dict[str, str] = {
    "certificado_trabajo": "certificado de trabajo",
    "garantia": "garantía de alquiler",
    "comprobante": "comprobante de servicio",
}


@dataclass(frozen=True)
class Inyeccion:
    """Una Inconsistencia inyectada planificada sobre un legajo."""

    tipo: str
    variante: str | None = None


def _iny(tipo: str, variante: str | None = None) -> Inyeccion:
    return Inyeccion(tipo=tipo, variante=variante)


# Split dev: 6 legajos con inconsistencias (dev-015..dev-020). Cubren los 11
# tipos al menos una vez.
PLAN_DEV: tuple[tuple[Inyeccion, ...], ...] = (
    (
        _iny("R01_documento_faltante", "dni"),
        _iny("R02_cuil_invalido"),
        _iny("R06_ingreso_insuficiente"),
        _iny("R09_recibo_antiguo"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
    ),
    (
        _iny("R01_documento_faltante", "contrato"),
        _iny("R03_cuil_dni_incoherente"),
        _iny("R08_dni_vencido"),
        _iny("C02_calidad_no_legible", "dni_frente"),
    ),
    (
        _iny("R04_nombre_incoherente", "recibo"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R07_fechas_contrato_incoherentes", "fin_antes_de_inicio"),
        _iny("C03_documento_otro", "certificado_trabajo"),
    ),
    (
        _iny("R01_documento_faltante", "recibo"),
        _iny("R07_fechas_contrato_incoherentes", "firma_posterior_a_inicio"),
        _iny("R08_dni_vencido"),
        _iny("C03_documento_otro", "garantia"),
    ),
    (
        _iny("R02_cuil_invalido"),
        _iny("R04_nombre_incoherente", "contrato"),
        _iny("R05_ingreso_declarado_inflado"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R08_dni_vencido"),
        _iny("R09_recibo_antiguo"),
        _iny("C02_calidad_no_legible", "dni_dorso"),
    ),
)

# Split eval: 20 legajos con inconsistencias (eval-011..eval-030). Cada tipo
# produce ≥ 5 pares (legajo, regla) y hay ≥ 15 documentos no legibles.
PLAN_EVAL: tuple[tuple[Inyeccion, ...], ...] = (
    (
        _iny("R01_documento_faltante", "recibo"),
        _iny("R07_fechas_contrato_incoherentes", "fin_no_posterior_a_referencia"),
        _iny("R08_dni_vencido"),
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C03_documento_otro", "garantia"),
    ),
    (
        _iny("R01_documento_faltante", "recibo"),
        _iny("R07_fechas_contrato_incoherentes", "fin_antes_de_inicio"),
        _iny("C02_calidad_no_legible", "dni_dorso"),
    ),
    (
        _iny("R01_documento_faltante", "contrato"),
        _iny("R02_cuil_invalido"),
        _iny("R08_dni_vencido"),
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C03_documento_otro", "certificado_trabajo"),
    ),
    (
        _iny("R01_documento_faltante", "contrato"),
        _iny("R03_cuil_dni_incoherente"),
        _iny("R09_recibo_antiguo"),
        _iny("C02_calidad_no_legible", "dni_dorso"),
    ),
    (
        _iny("R01_documento_faltante", "dni"),
        _iny("R02_cuil_invalido"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R07_fechas_contrato_incoherentes", "firma_posterior_a_inicio"),
        _iny("R09_recibo_antiguo"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
    ),
    (
        _iny("R01_documento_faltante", "dni"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R06_ingreso_insuficiente"),
        _iny("R07_fechas_contrato_incoherentes", "fin_antes_de_inicio"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
    ),
    (
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
        _iny("R02_cuil_invalido"),
        _iny("R04_nombre_incoherente", "recibo"),
        _iny("R09_recibo_antiguo"),
    ),
    (
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
        _iny("R02_cuil_invalido"),
        _iny("R04_nombre_incoherente", "contrato"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R06_ingreso_insuficiente"),
    ),
    (
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
        _iny("R02_cuil_invalido"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R06_ingreso_insuficiente"),
        _iny("R08_dni_vencido"),
    ),
    (
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
        _iny("R02_cuil_invalido"),
        _iny("R07_fechas_contrato_incoherentes", "fin_antes_de_inicio"),
        _iny("R08_dni_vencido"),
        _iny("R09_recibo_antiguo"),
    ),
    (
        _iny("C02_calidad_no_legible", "dni_frente"),
        _iny("C02_calidad_no_legible", "otro_1"),
        _iny("C03_documento_otro"),
        _iny("R03_cuil_dni_incoherente"),
        _iny("R04_nombre_incoherente", "recibo"),
        _iny("R06_ingreso_insuficiente"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R04_nombre_incoherente", "contrato"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R09_recibo_antiguo"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R04_nombre_incoherente", "recibo"),
        _iny("R06_ingreso_insuficiente"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R07_fechas_contrato_incoherentes", "firma_posterior_a_inicio"),
        _iny("R08_dni_vencido"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R06_ingreso_insuficiente"),
        _iny("R08_dni_vencido"),
        _iny("R09_recibo_antiguo"),
    ),
    (
        _iny("R04_nombre_incoherente", "contrato"),
        _iny("R09_recibo_antiguo"),
    ),
    (
        _iny("R05_ingreso_declarado_inflado"),
        _iny("R06_ingreso_insuficiente"),
    ),
    (
        _iny("R07_fechas_contrato_incoherentes", "fin_no_posterior_a_referencia"),
        _iny("R08_dni_vencido"),
    ),
    (
        _iny("R02_cuil_invalido"),
        _iny("R09_recibo_antiguo"),
        _iny("C02_calidad_no_legible", "dni_dorso"),
    ),
    (
        _iny("R03_cuil_dni_incoherente"),
        _iny("R06_ingreso_insuficiente"),
        _iny("R07_fechas_contrato_incoherentes", "firma_posterior_a_inicio"),
        _iny("R09_recibo_antiguo"),
        _iny("C03_documento_otro", "garantia"),
    ),
)

# Cantidades fijas de la composición v1.
LEGAJOS_DEV = 20
LEGAJOS_EVAL = 30
LIMPIOS_DEV = 14
LIMPIOS_EVAL = 10
