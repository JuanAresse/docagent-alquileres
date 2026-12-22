"""Prompts versionados del Proveedor real (``clasificacion@1`` y ``extraccion@1``).

Cada prompt pide un único objeto JSON estricto, sin texto extra, e incluye el
esquema exacto esperado. El de Extracción lista el catálogo de campos del tipo
de documento desde ``docagent.extraccion.campos`` (fuente única) y exige que
``fragmento`` sea texto literal visible en la página citada, ``pagina``
1-based y ``bbox`` opcional (``null`` si no se sabe).
"""

from __future__ import annotations

from docagent.dominio import TipoDocumento

_DESCRIPCIONES_CAMPOS: dict[str, str] = {
    "numero_dni": "número de documento de 8 dígitos tal como figura en el DNI",
    "apellidos": "apellidos de la persona",
    "nombres": "nombres de la persona",
    "fecha_nacimiento": "fecha de nacimiento visible",
    "fecha_vencimiento": "fecha de vencimiento del DNI visible",
    "domicilio": "domicilio declarado en el DNI",
    "empleador": "razón social del empleador",
    "trabajador_nombre": "nombre y apellido del trabajador",
    "trabajador_cuil": "CUIL del trabajador de 11 dígitos tal como figura (con o sin guiones)",
    "fecha_ingreso": "fecha de ingreso del trabajador",
    "fecha_emision": "fecha de emisión del recibo",
    "ingreso_neto": "ingreso neto del recibo (monto)",
    "locador_nombre": "nombre del locador",
    "locatario_nombre": "nombre del locatario",
    "inmueble_domicilio": "domicilio del inmueble alquilado",
    "monto_alquiler": "monto del alquiler (monto)",
    "moneda": "código de moneda de tres letras (v1: ARS)",
    "fecha_inicio": "fecha de inicio del contrato",
    "fecha_fin": "fecha de fin del contrato",
    "fecha_firma": "fecha de firma del contrato",
    "ingreso_declarado": "ingreso declarado por el locatario (monto)",
}


def _nota_paginas(paginas_enviadas: int, paginas_totales: int) -> str:
    if paginas_enviadas < paginas_totales:
        return (
            f"El documento tiene {paginas_totales} páginas; se adjuntan las primeras "
            f"{paginas_enviadas} como imágenes, en orden (la primera imagen es la página 1)."
        )
    return (
        f"El documento tiene {paginas_totales} página(s); se adjuntan todas como imágenes, "
        "en orden (la primera imagen es la página 1)."
    )


def construir_prompt_clasificacion(
    *, paginas_enviadas: int = 1, paginas_totales: int = 1
) -> tuple[str, str]:
    """Devuelve ``(sistema, usuario)`` del prompt ``clasificacion@1``."""
    sistema = (
        "Sos un clasificador documental de DocAgent para legajos de alquiler en Argentina.\n"
        "Recibís las páginas de un documento como imágenes, en orden (la primera imagen es "
        "la página 1).\n"
        'Clasificá el documento en uno de estos tipos: "dni", "recibo_sueldo", '
        '"contrato_alquiler" u "otro".\n'
        'Determiná la calidad visual: "legible", "rotado", "borroso" o "ilegible".\n'
        'Determiná tu confianza en la clasificación: "alta", "media" o "baja".\n'
        "Respondé ÚNICAMENTE con un objeto JSON válido, sin texto adicional, sin markdown "
        "y sin explicaciones, con exactamente este esquema (sin campos extra):\n"
        '{"tipo": "dni" | "recibo_sueldo" | "contrato_alquiler" | "otro", '
        '"calidad": "legible" | "rotado" | "borroso" | "ilegible", '
        '"confianza": "alta" | "media" | "baja"}'
    )
    usuario = (
        f"{_nota_paginas(paginas_enviadas, paginas_totales)} "
        "Clasificá el documento y devolvé únicamente el objeto JSON."
    )
    return sistema, usuario


def construir_prompt_extraccion(
    tipo: TipoDocumento, *, paginas_enviadas: int = 1, paginas_totales: int = 1
) -> tuple[str, str]:
    """Devuelve ``(sistema, usuario)`` del prompt ``extraccion@1`` para ``tipo``."""
    # Import local para evitar un ciclo de importación con docagent.ocr.
    from docagent.extraccion.campos import REQUERIDOS_POR_TIPO, campos_de_tipo

    tipo_doc = tipo if isinstance(tipo, TipoDocumento) else TipoDocumento(tipo)
    tipo_valor = tipo_doc.value
    catalogo = campos_de_tipo(tipo_doc)
    requeridos = set(REQUERIDOS_POR_TIPO[tipo_doc])
    if catalogo:
        lineas_catalogo = []
        ejemplo_campos = []
        for campo in catalogo:
            obligatoriedad = "obligatorio" if campo in requeridos else "opcional"
            descripcion = _DESCRIPCIONES_CAMPOS.get(campo, "campo del documento")
            lineas_catalogo.append(f'- "{campo}" ({obligatoriedad}): {descripcion}')
            ejemplo_campos.append(
                f'    "{campo}": {{"valor": "<texto literal>", '
                '"evidencia": {"pagina": 1, "fragmento": "<texto literal visible>", '
                '"bbox": null}}'
            )
        esquema = '{\n  "campos": {\n' + ",\n".join(ejemplo_campos) + "\n  }\n}"
        listado = "\n".join(lineas_catalogo)
    else:
        esquema = '{"campos": {}}'
        listado = "(este tipo de documento no tiene campos en el catálogo v1; devolvé campos vacío)"
    sistema = (
        "Sos un extractor de datos de DocAgent para legajos de alquiler en Argentina.\n"
        f'Recibís las páginas de un documento de tipo "{tipo_valor}" como imágenes, en '
        "orden (la primera imagen es la página 1).\n"
        "Extraé los campos del catálogo con su valor literal visible y su evidencia.\n\n"
        "Catálogo de campos (nombre canónico: descripción; obligatoriedad):\n"
        f"{listado}\n\n"
        "Reglas obligatorias:\n"
        "- Devolvé ÚNICAMENTE un objeto JSON válido, sin markdown, sin texto adicional y "
        "sin claves extra, con exactamente este esquema:\n"
        f"{esquema}\n"
        "- Reemplazá los marcadores <texto literal> por el texto real; el ejemplo muestra "
        "todos los campos admitidos para este tipo y podés omitir los que no aparezcan.\n"
        '- "valor" es el valor tal como se ve en el documento (texto literal, sin normalizar '
        "fechas ni montos; no inventes valores).\n"
        '- "evidencia.pagina" es el número de página 1-based donde aparece el campo.\n'
        '- "evidencia.fragmento" debe ser texto literal visible en la página citada, copiado '
        "tal cual aparece en la imagen (el valor o la línea que lo contiene).\n"
        '- "evidencia.bbox" es [x0, y0, x1, y1] en píxeles de la página citada o null si no '
        "lo sabés con certeza.\n"
        "- Incluí solo campos del catálogo que aparezcan efectivamente en el documento; si "
        "un campo no está, omitilo. No agregues campos extra ni claves adicionales.\n"
        "- Si un campo obligatorio no aparece, no lo inventes."
    )
    usuario = (
        f"{_nota_paginas(paginas_enviadas, paginas_totales)} "
        f"Extraé los campos del catálogo de {tipo_valor} y devolvé únicamente el objeto JSON."
    )
    return sistema, usuario
