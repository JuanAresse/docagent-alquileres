"""Consultas de lectura de la API: arma ``DetalleLegajo`` desde la base."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from docagent.api.modelos import (
    CampoExtraidoDetalle,
    ClasificacionDetalle,
    ContratoGeneradoDetalle,
    DetalleLegajo,
    DocumentoDetalle,
    EvidenciaDetalle,
    ExcepcionDetalle,
    HallazgoDetalle,
    PasoDetalle,
    ResumenLegajo,
    SnapshotAprobadoDetalle,
    UsoAcumulado,
    UsoPorPaso,
)
from docagent.contrato import ContratoGenerado, obtener_contratos
from docagent.db import BaseDatos
from docagent.dominio import EstadoExcepcion, EstadoLegajo, NombrePaso
from docagent.extraccion.repositorio import obtener_campos_extraidos
from docagent.ingreso import documentos_de_legajo, obtener_legajo
from docagent.pipeline.modelos import UsoProveedorRegistrado
from docagent.pipeline.repositorio import (
    obtener_clasificaciones,
    obtener_pasos,
    obtener_uso,
)
from docagent.reloj import parsear_utc
from docagent.revision import obtener_snapshot_aprobado
from docagent.verificacion.repositorio import (
    obtener_excepciones,
    obtener_hallazgos_ultimo_intento,
)

_ORDEN_PASOS = (
    NombrePaso.RECEPCION,
    NombrePaso.CLASIFICACION,
    NombrePaso.EXTRACCION,
    NombrePaso.VERIFICACION,
    NombrePaso.GENERACION,
)


def contrato_a_detalle(contrato: ContratoGenerado) -> ContratoGeneradoDetalle:
    """Proyecta el modelo de dominio ``ContratoGenerado`` al detalle de la API."""
    return ContratoGeneradoDetalle(
        id=contrato.id,
        version=contrato.version,
        plantilla=contrato.plantilla,
        snapshot_version=contrato.snapshot_version,
        snapshot_hash=contrato.snapshot_hash,
        docx_sha256=contrato.docx_sha256,
        pdf_sha256=contrato.pdf_sha256,
        generado_por=contrato.generado_por,
        generado_en=contrato.generado_en,
    )


def resumir_uso(registros: list[UsoProveedorRegistrado]) -> UsoAcumulado:
    """Agrega las filas de ``uso_proveedor`` en totales y desglose por Paso."""
    por_paso: list[UsoPorPaso] = []
    for paso in _ORDEN_PASOS:
        del_paso = [registro for registro in registros if registro.paso == paso]
        if not del_paso:
            continue
        por_paso.append(
            UsoPorPaso(
                paso=paso,
                llamadas=len(del_paso),
                tokens_entrada=sum(registro.tokens_entrada for registro in del_paso),
                tokens_salida=sum(registro.tokens_salida for registro in del_paso),
                costo_estimado_usd=sum(
                    (registro.costo_estimado_usd for registro in del_paso), Decimal("0")
                ),
                latencia_ms=sum(registro.latencia_ms for registro in del_paso),
            )
        )
    return UsoAcumulado(
        llamadas=len(registros),
        tokens_entrada=sum(registro.tokens_entrada for registro in registros),
        tokens_salida=sum(registro.tokens_salida for registro in registros),
        costo_estimado_usd=sum(
            (registro.costo_estimado_usd for registro in registros), Decimal("0")
        ),
        latencia_ms=sum(registro.latencia_ms for registro in registros),
        por_paso=por_paso,
    )


def listar_legajos(
    db: BaseDatos, estado: EstadoLegajo | None = None
) -> list[ResumenLegajo]:
    """Lista resumida de Legajos: prioriza ``requiere_revision`` y ordena estable.

    Orden: prioridad de estados de revisión (``requiere_revision`` primero,
    ``listo_para_aprobacion`` luego, seguidos por el resto en orden de la máquina
    de estados), fecha de recepción descendente e id ascendente. El filtro
    opcional por estado se aplica en SQL.
    """
    consulta = (
        "SELECT l.id, l.estado, l.fecha_recepcion, l.fecha_referencia, "
        "(SELECT COUNT(*) FROM documentos d WHERE d.legajo_id = l.id) "
        "AS cantidad_documentos, "
        "(SELECT COUNT(*) FROM excepciones e WHERE e.legajo_id = l.id AND e.estado = ?) "
        "AS excepciones_abiertas FROM legajos l"
    )
    parametros: list[object] = [EstadoExcepcion.ABIERTA.value]
    if estado is not None:
        consulta += " WHERE l.estado = ?"
        parametros.append(estado.value)
    consulta += (
        " ORDER BY CASE l.estado "
        "WHEN 'requiere_revision' THEN 0 "
        "WHEN 'listo_para_aprobacion' THEN 1 "
        "WHEN 'error_procesamiento' THEN 2 "
        "WHEN 'en_procesamiento' THEN 3 "
        "WHEN 'ingresado' THEN 4 "
        "WHEN 'aprobado' THEN 5 "
        "WHEN 'contrato_generado' THEN 6 "
        "WHEN 'rechazado' THEN 7 "
        "ELSE 8 END, l.fecha_recepcion DESC, l.id ASC"
    )
    with db.lectura() as con:
        filas = con.execute(consulta, parametros).fetchall()
    return [
        ResumenLegajo(
            id=str(fila["id"]),
            estado=EstadoLegajo(str(fila["estado"])),
            fecha_recepcion=parsear_utc(str(fila["fecha_recepcion"])),
            fecha_referencia=date.fromisoformat(str(fila["fecha_referencia"])),
            cantidad_documentos=int(fila["cantidad_documentos"]),
            excepciones_abiertas=int(fila["excepciones_abiertas"]),
        )
        for fila in filas
    ]


def obtener_detalle(db: BaseDatos, legajo_id: str) -> DetalleLegajo:
    """Detalle del Legajo; lanza 404 de dominio si no existe."""
    legajo = obtener_legajo(db, legajo_id)
    clasificaciones = obtener_clasificaciones(db, legajo_id)
    documentos = [
        DocumentoDetalle(
            id=documento.id,
            nombre_original=documento.nombre_original,
            tamano=documento.tamano,
            sha256=documento.sha256,
            tipo_archivo=documento.tipo_archivo,
            paginas=documento.paginas,
            operador=documento.operador,
            creado_en=documento.creado_en,
            clasificacion=(
                ClasificacionDetalle(
                    tipo=clasificacion.tipo,
                    calidad=clasificacion.calidad,
                    confianza=clasificacion.confianza,
                    proveedor=clasificacion.proveedor,
                    modelo=clasificacion.modelo,
                    version_prompt=clasificacion.version_prompt,
                )
                if (clasificacion := clasificaciones.get(documento.id)) is not None
                else None
            ),
        )
        for documento in documentos_de_legajo(db, legajo_id)
    ]
    pasos = [
        PasoDetalle(
            paso=paso.paso,
            estado=paso.estado,
            version_paso=paso.version_paso,
            hash_entradas=paso.hash_entradas,
            intento=paso.intento,
            iniciado_en=paso.iniciado_en,
            terminado_en=paso.terminado_en,
            error=paso.error,
            resultado=paso.resultado,
        )
        for paso in obtener_pasos(db, legajo_id)
    ]
    campos = [
        CampoExtraidoDetalle(
            documento_id=campo.documento_id,
            campo=campo.campo,
            valor=campo.valor,
            confianza=campo.confianza,
            origen=campo.origen,
            causa_baja=campo.causa_baja,
            candidatos=campo.candidatos,
            evidencia=(
                EvidenciaDetalle(
                    pagina=campo.evidencia.pagina,
                    fragmento=campo.evidencia.fragmento,
                    bbox=(
                        None
                        if campo.evidencia.bbox is None
                        else list(campo.evidencia.bbox)
                    ),
                )
                if campo.evidencia is not None
                else None
            ),
        )
        for campo in obtener_campos_extraidos(db, legajo_id)
    ]
    hallazgos = [
        HallazgoDetalle(
            id=hallazgo.id,
            regla_id=hallazgo.regla_id,
            resultado=hallazgo.resultado,
            explicacion=hallazgo.explicacion,
            referencias=hallazgo.referencias,
            valores_comparados=hallazgo.valores_comparados,
            waiver_aplicado=hallazgo.waiver_aplicado,
            version_reglas=hallazgo.version_reglas,
        )
        for hallazgo in obtener_hallazgos_ultimo_intento(db, legajo_id)
    ]
    excepciones = [
        ExcepcionDetalle(
            id=excepcion.id,
            regla_id=excepcion.regla_id,
            estado=excepcion.estado,
            intento=excepcion.intento,
            explicacion=excepcion.explicacion,
            referencias=excepcion.referencias,
            valores_comparados=excepcion.valores_comparados,
            version_reglas=excepcion.version_reglas,
        )
        for excepcion in obtener_excepciones(db, legajo_id)
    ]
    snapshot_persistido = obtener_snapshot_aprobado(db, legajo_id)
    snapshot = (
        None
        if snapshot_persistido is None
        else SnapshotAprobadoDetalle(
            id=snapshot_persistido.id,
            version=snapshot_persistido.version,
            hash_contenido=snapshot_persistido.hash_contenido,
            aprobado_por=snapshot_persistido.aprobado_por,
            aprobado_en=snapshot_persistido.aprobado_en,
            contenido=snapshot_persistido.contenido,
        )
    )
    contratos = [
        contrato_a_detalle(contrato) for contrato in obtener_contratos(db, legajo_id)
    ]
    return DetalleLegajo(
        id=legajo.id,
        estado=legajo.estado,
        operador=legajo.operador,
        fecha_recepcion=legajo.fecha_recepcion,
        fecha_referencia=legajo.fecha_referencia,
        creado_en=legajo.creado_en,
        actualizado_en=legajo.actualizado_en,
        documentos=documentos,
        pasos=pasos,
        uso_proveedor=resumir_uso(obtener_uso(db, legajo_id)),
        campos=campos,
        hallazgos=hallazgos,
        excepciones=excepciones,
        snapshot=snapshot,
        contratos=contratos,
    )
