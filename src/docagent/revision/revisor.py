"""Servicio de revisión humana (HITL): resolver Excepciones, rechazar y aprobar.

Interfaz pública:
- ``Revisor.resolver_excepcion(legajo_id, excepcion_id, accion, motivo, valor=None,
  documento_id=None, campo=None) -> ResolucionHumana``
- ``Revisor.rechazar_legajo(legajo_id, motivo) -> ResolucionHumana``
- ``Revisor.aprobar_legajo(legajo_id) -> SnapshotAprobado``

Reglas de la spec: ``asignar_valor`` solo en Excepciones de ``R10``/``R11``
(actualiza el campo canónico con origen ``correccion_humana``); ``aceptar_justificada``
solo en ``R02``-``R09`` y ``C01``-``C03`` (registra waiver por regla y
referencias canónicas); ``R01`` solo se cierra rechazando el Legajo. Toda acción
exige motivo no vacío, persiste su Resolución humana y audita en la misma
transacción. Tras resolver una Excepción se re-verifica con
``Procesador.reverificar(legajo_id)``.

``aprobar_legajo`` es la única acción que lleva un Legajo de
``listo_para_aprobacion`` a ``aprobado`` (ADR 0002). Exige cero Excepciones
abiertas y todos los Pasos hasta Verificación completados con su clave vigente;
crea el Snapshot aprobado versión 1 inmutable con hash del contenido, Audita
``legajo_aprobado`` y actualiza el Legajo en una sola transacción.

Los logs solo llevan ids, regla, acción, estado, versión y hash; nunca valores
de campos, valor anterior/nuevo ni motivo (ADR 0005).
"""

from __future__ import annotations

import logging

from docagent.auditoria import Auditoria
from docagent.db import BaseDatos
from docagent.db.base_datos import Conexion
from docagent.db.dialecto import bloquear_legajo
from docagent.dominio import (
    AccionResolucion,
    ErrorConflicto,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
    EstadoExcepcion,
    EstadoLegajo,
)
from docagent.extraccion.campos import REQUERIDOS_POR_TIPO, normalizar_valor
from docagent.extraccion.repositorio import obtener_campos_extraidos
from docagent.ingreso import documentos_de_legajo, obtener_legajo
from docagent.observabilidad import TrazadorOTel
from docagent.pipeline import Procesador, obtener_clasificaciones
from docagent.reloj import Reloj, asegurar_utc, formatear_utc
from docagent.revision.modelos import ResolucionHumana, SnapshotAprobado
from docagent.revision.repositorio import (
    actualizar_legajo,
    corregir_campo_extraido,
    guardar_resolucion,
    guardar_snapshot_aprobado,
    marcar_excepcion_resuelta,
    marcar_legajo_aprobado,
    marcar_legajo_rechazado,
    obtener_estado_legajo,
    obtener_excepcion_para_revision,
    obtener_tipo_documento,
)
from docagent.revision.snapshot import (
    calcular_hash_contenido,
    construir_contenido_snapshot,
    serializar_contenido,
)
from docagent.verificacion import admiten_waiver, guardar_waiver
from docagent.verificacion.modelos import Excepcion
from docagent.verificacion.verificador import R01, R10, R11

logger = logging.getLogger("docagent.revision")

REGLAS_ASIGNAR_VALOR: frozenset[str] = frozenset({R10, R11})
"""Reglas cuyas Excepciones solo se resuelven fijando el valor canónico."""

ESTADOS_RESOLUCION: frozenset[EstadoLegajo] = frozenset({EstadoLegajo.REQUIERE_REVISION})
ESTADOS_RECHAZO: frozenset[EstadoLegajo] = frozenset(
    {EstadoLegajo.REQUIERE_REVISION, EstadoLegajo.LISTO_PARA_APROBACION}
)
ESTADOS_APROBACION: frozenset[EstadoLegajo] = frozenset({EstadoLegajo.LISTO_PARA_APROBACION})
ACCIONES_RESOLUCION: frozenset[str] = frozenset(
    {AccionResolucion.ASIGNAR_VALOR.value, AccionResolucion.ACEPTAR_JUSTIFICADA.value}
)


class Revisor:
    """Acciones humanas persistentes sobre un Legajo (resolver y rechazar)."""

    def __init__(
        self,
        *,
        db: BaseDatos,
        auditoria: Auditoria,
        reloj: Reloj,
        operador: str,
        procesador: Procesador,
        trazador: TrazadorOTel | None = None,
        modo_durable: bool = False,
    ) -> None:
        operador_limpio = operador.strip() if isinstance(operador, str) else ""
        if not operador_limpio:
            raise ValueError("El operador activo es obligatorio para la revisión humana.")
        self._db = db
        self._auditoria = auditoria
        self._reloj = reloj
        self._operador = operador_limpio
        self._procesador = procesador
        self._trazador = trazador
        self._modo_durable = bool(modo_durable)

    # ------------------------------------------------------------------ API

    def resolver_excepcion(
        self,
        legajo_id: str,
        excepcion_id: int,
        accion: str,
        motivo: str,
        valor: str | None = None,
        documento_id: int | None = None,
        campo: str | None = None,
    ) -> ResolucionHumana:
        """Resuelve una Excepción abierta de un Legajo en ``requiere_revision``.

        En modo durable, la resolución, la re-verificación inline determinista y
        la sincronización de estado comparten la transacción con el lock de fila
        del Legajo: un ``POST /procesar`` concurrente espera ese lock y luego ve
        el estado final, sin crear tarea durable.
        """
        if not isinstance(accion, str) or accion not in ACCIONES_RESOLUCION:
            raise ErrorValidacionDominio(
                "La acción de resolución debe ser 'asignar_valor' o 'aceptar_justificada'.",
                codigo="accion_invalida",
            )
        accion_enum = AccionResolucion(accion)
        momento_txt = self._momento_txt()
        estado_final: EstadoLegajo | None = None

        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            estado_legajo = obtener_estado_legajo(con, legajo_id)
            if estado_legajo is None:
                raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
            excepcion = obtener_excepcion_para_revision(con, legajo_id, excepcion_id)
            if excepcion is None:
                raise ErrorNoEncontrado(
                    "La excepción no existe en el legajo.", codigo="excepcion_no_encontrada"
                )
            if estado_legajo not in ESTADOS_RESOLUCION:
                raise ErrorConflicto(
                    "El legajo no admite resolver excepciones en estado "
                    f"'{estado_legajo.value}'.",
                    codigo="transicion_invalida",
                )
            if excepcion.estado is not EstadoExcepcion.ABIERTA:
                raise ErrorConflicto(
                    "La excepción ya está cerrada y no se puede resolver de nuevo.",
                    codigo="excepcion_no_abierta",
                )
            self._validar_accion_para_regla(accion_enum, excepcion.regla_id)
            motivo_limpio = self._validar_motivo(motivo)
            if self._modo_durable and self._procesador.reverificacion_requiere_pasos_pagos(
                legajo_id
            ):
                # Fail-closed antes de escribir: en durable las llamadas pagas solo
                # pueden ejecutarse bajo el ledger de reservas del worker. Una
                # resolución no cambia las claves de Clasificación/Extracción, así
                # que el chequeo previo sigue siendo válido para esta transacción.
                raise ErrorConflicto(
                    "La re-verificación requiere re-ejecutar Clasificación o Extracción "
                    "con el Proveedor y en modo durable las llamadas pagas solo se hacen "
                    "a través del ledger de presupuesto del worker; no se modificó la "
                    "Excepción ni se registró la resolución.",
                    codigo="reverificacion_requiere_ledger",
                )

            valor_anterior: str | None = None
            valor_nuevo: str | None = None
            documento_destino: int | None = None
            campo_destino: str | None = None
            waiver_id: int | None = None

            if accion_enum is AccionResolucion.ASIGNAR_VALOR:
                documento_destino, campo_destino = self._resolver_referencia(
                    con,
                    legajo_id=legajo_id,
                    excepcion=excepcion,
                    documento_id=documento_id,
                    campo=campo,
                )
                valor_normalizado = self._normalizar_valor_asignado(campo_destino, valor)
                valor_anterior = corregir_campo_extraido(
                    con,
                    legajo_id=legajo_id,
                    documento_id=documento_destino,
                    campo=campo_destino,
                    valor=valor_normalizado,
                    momento_txt=momento_txt,
                )
                valor_nuevo = valor_normalizado
            else:
                waiver = guardar_waiver(
                    con,
                    legajo_id=legajo_id,
                    regla_id=excepcion.regla_id,
                    referencias=excepcion.referencias,
                    motivo=motivo_limpio,
                    operador=self._operador,
                    momento_txt=momento_txt,
                )
                waiver_id = waiver.id

            marcar_excepcion_resuelta(
                con, legajo_id=legajo_id, excepcion_id=excepcion_id, momento_txt=momento_txt
            )
            resolucion = guardar_resolucion(
                con,
                legajo_id=legajo_id,
                excepcion_id=excepcion_id,
                accion=accion_enum,
                regla_id=excepcion.regla_id,
                documento_id=documento_destino,
                campo=campo_destino,
                valor_anterior=valor_anterior,
                valor_nuevo=valor_nuevo,
                motivo=motivo_limpio,
                operador=self._operador,
                momento_txt=momento_txt,
            )
            actualizar_legajo(con, legajo_id=legajo_id, momento_txt=momento_txt)
            self._auditoria.registrar(
                legajo_id,
                "excepcion_resuelta",
                self._operador,
                {
                    "resolucion_id": resolucion.id,
                    "excepcion_id": excepcion_id,
                    "regla_id": excepcion.regla_id,
                    "accion": accion_enum.value,
                    "documento_id": documento_destino,
                    "campo": campo_destino,
                    "waiver_id": waiver_id,
                    "trace_id": None,
                },
            )
            if self._modo_durable:
                # Se mantiene el lock de fila del Legajo hasta terminar la
                # re-verificación inline (solo Verificación determinista: los
                # pasos pagos ya se rechazaron arriba) y la sincronización de
                # estado. Las transacciones internas de Procesador anidan con
                # SAVEPOINT en esta misma transacción/conexión.
                estado_final = self._procesador.reverificar(legajo_id)

        if estado_final is None:
            estado_final = self._procesador.reverificar(legajo_id)
        logger.info(
            "excepcion_resuelta",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "excepcion_id": excepcion_id,
                    "resolucion_id": resolucion.id,
                    "regla_id": resolucion.regla_id,
                    "accion": resolucion.accion.value,
                    "documento_id": resolucion.documento_id,
                    "campo": resolucion.campo,
                    "estado_legajo": estado_final.value,
                }
            },
        )
        return resolucion

    def rechazar_legajo(self, legajo_id: str, motivo: str) -> ResolucionHumana:
        """Rechaza el Legajo con motivo (terminal) desde revisión o listo para aprobar."""
        momento_txt = self._momento_txt()
        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            estado = obtener_estado_legajo(con, legajo_id)
            if estado is None:
                raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
            if estado not in ESTADOS_RECHAZO:
                raise ErrorConflicto(
                    f"El legajo no se puede rechazar en estado '{estado.value}'.",
                    codigo="transicion_invalida",
                )
            motivo_limpio = self._validar_motivo(motivo)
            resolucion = guardar_resolucion(
                con,
                legajo_id=legajo_id,
                excepcion_id=None,
                accion=AccionResolucion.RECHAZO,
                regla_id=None,
                documento_id=None,
                campo=None,
                valor_anterior=None,
                valor_nuevo=None,
                motivo=motivo_limpio,
                operador=self._operador,
                momento_txt=momento_txt,
            )
            marcar_legajo_rechazado(con, legajo_id=legajo_id, momento_txt=momento_txt)
            self._auditoria.registrar(
                legajo_id,
                "legajo_rechazado",
                self._operador,
                {
                    "resolucion_id": resolucion.id,
                    "accion": AccionResolucion.RECHAZO.value,
                    "trace_id": None,
                },
            )

        logger.info(
            "legajo_rechazado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "resolucion_id": resolucion.id,
                    "accion": resolucion.accion.value,
                    "estado_legajo": EstadoLegajo.RECHAZADO.value,
                }
            },
        )
        return resolucion

    def aprobar_legajo(self, legajo_id: str) -> SnapshotAprobado:
        """Aprueba el Legajo en ``listo_para_aprobacion`` y crea el Snapshot v1 inmutable.

        En una misma transacción valida el estado, que no haya Excepciones
        abiertas ni Snapshot previo, que todos los Pasos hasta Verificación estén
        completados con su clave vigente, inserta el Snapshot aprobado, pasa el
        Legajo a ``aprobado`` y registra ``legajo_aprobado`` en la Auditoría.
        Si hay una traza OTel activa, persiste su carrier W3C como origen
        ``aprobar``; si no la hay, no guarda nada. Cualquier fallo de compuerta
        responde 409 sin modificar nada.
        """
        momento = asegurar_utc(self._reloj())
        momento_txt = formatear_utc(momento)
        with self._db.transaccion() as con:
            bloquear_legajo(con, legajo_id)
            estado = obtener_estado_legajo(con, legajo_id)
            if estado is None:
                raise ErrorNoEncontrado("El legajo no existe.", codigo="legajo_no_encontrado")
            if estado not in ESTADOS_APROBACION:
                raise ErrorConflicto(
                    f"El legajo no se puede aprobar en estado '{estado.value}'.",
                    codigo="transicion_invalida",
                )
            fila_abiertas = con.execute(
                "SELECT COUNT(*) FROM excepciones WHERE legajo_id = ? AND estado = ?",
                (legajo_id, EstadoExcepcion.ABIERTA.value),
            ).fetchone()
            abiertas = 0 if fila_abiertas is None else int(fila_abiertas[0])
            if abiertas > 0:
                raise ErrorConflicto(
                    "El legajo tiene Excepciones abiertas: no se puede aprobar.",
                    codigo="excepciones_abiertas",
                )
            existente = con.execute(
                "SELECT 1 FROM snapshots_aprobados WHERE legajo_id = ? LIMIT 1",
                (legajo_id,),
            ).fetchone()
            if existente is not None:
                raise ErrorConflicto(
                    "El legajo ya tiene un Snapshot aprobado.",
                    codigo="snapshot_ya_existente",
                )
            if not self._procesador.pasos_vigentes(legajo_id):
                raise ErrorConflicto(
                    "El legajo no tiene todos los Pasos hasta Verificación completados "
                    "con su clave vigente: no se puede aprobar.",
                    codigo="pasos_no_vigentes",
                )
            legajo = obtener_legajo(self._db, legajo_id)
            contenido = construir_contenido_snapshot(
                fecha_referencia=legajo.fecha_referencia,
                documentos=documentos_de_legajo(self._db, legajo_id),
                clasificaciones=obtener_clasificaciones(self._db, legajo_id),
                campos=obtener_campos_extraidos(self._db, legajo_id),
            )
            snapshot = guardar_snapshot_aprobado(
                con,
                legajo_id=legajo_id,
                contenido=contenido,
                contenido_json=serializar_contenido(contenido),
                hash_contenido=calcular_hash_contenido(contenido),
                aprobado_por=self._operador,
                momento_txt=momento_txt,
            )
            marcar_legajo_aprobado(con, legajo_id=legajo_id, momento_txt=momento_txt)
            self._auditoria.registrar(
                legajo_id,
                "legajo_aprobado",
                self._operador,
                {
                    "version": snapshot.version,
                    "hash_contenido": snapshot.hash_contenido,
                    "estado": EstadoLegajo.APROBADO.value,
                    "trace_id": None,
                },
            )
            if self._trazador is not None:
                from docagent.durable.trazas import guardar_carrier_actual

                guardar_carrier_actual(
                    con,
                    legajo_id=legajo_id,
                    origen="aprobar",
                    trazador=self._trazador,
                    momento=momento,
                )

        logger.info(
            "legajo_aprobado",
            extra={
                "datos": {
                    "legajo_id": legajo_id,
                    "snapshot_id": snapshot.id,
                    "version": snapshot.version,
                    "hash_contenido": snapshot.hash_contenido,
                    "estado_legajo": EstadoLegajo.APROBADO.value,
                }
            },
        )
        return snapshot

    # ------------------------------------------------------------- internos

    def _momento_txt(self) -> str:
        return formatear_utc(asegurar_utc(self._reloj()))

    @staticmethod
    def _validar_motivo(motivo: str) -> str:
        limpio = motivo.strip() if isinstance(motivo, str) else ""
        if not limpio:
            raise ErrorValidacionDominio(
                "El motivo de la resolución es obligatorio.", codigo="motivo_obligatorio"
            )
        return limpio

    @staticmethod
    def _validar_accion_para_regla(accion: AccionResolucion, regla_id: str) -> None:
        if accion is AccionResolucion.ASIGNAR_VALOR:
            if regla_id not in REGLAS_ASIGNAR_VALOR:
                raise ErrorValidacionDominio(
                    "La acción 'asignar_valor' no se admite para Excepciones de esta regla: "
                    "solo se permite en R10_confianza_minima y R11_campo_requerido_faltante.",
                    codigo="accion_no_admitida",
                )
            return
        if accion is AccionResolucion.ACEPTAR_JUSTIFICADA:
            if not admiten_waiver(regla_id):
                if regla_id == R01:
                    detalle = (
                        "R01_paquete_completo no admite aceptación justificada: solo se "
                        "puede rechazar el Legajo."
                    )
                else:
                    detalle = (
                        "Esta regla no admite aceptación justificada: hay que asignar el "
                        "valor canónico del campo o rechazar el Legajo."
                    )
                raise ErrorValidacionDominio(detalle, codigo="accion_no_admitida")
            return
        raise ErrorValidacionDominio(
            "La acción no se admite como resolución de Excepciones.", codigo="accion_invalida"
        )

    def _resolver_referencia(
        self,
        con: Conexion,
        *,
        legajo_id: str,
        excepcion: Excepcion,
        documento_id: int | None,
        campo: str | None,
    ) -> tuple[int, str]:
        referencias = [referencia for referencia in excepcion.referencias if referencia.campo]
        if not referencias:
            raise ErrorValidacionDominio(
                "La excepción no referencia campos que se puedan corregir.",
                codigo="referencia_invalida",
            )
        documento_req: int | None = None
        if documento_id is not None:
            if isinstance(documento_id, bool) or not isinstance(documento_id, int):
                raise ErrorValidacionDominio(
                    "El documento indicado no es válido.", codigo="referencia_invalida"
                )
            documento_req = documento_id
        campo_req = campo.strip() if isinstance(campo, str) and campo.strip() else None

        documento_objetivo: int | None
        campo_objetivo: str
        if len(referencias) == 1:
            referencia = referencias[0]
            assert referencia.campo is not None
            if referencia.documento_id is not None:
                if documento_req is not None and documento_req != referencia.documento_id:
                    raise ErrorValidacionDominio(
                        "La referencia indicada no corresponde a la excepción.",
                        codigo="referencia_invalida",
                    )
                if campo_req is not None and campo_req != referencia.campo:
                    raise ErrorValidacionDominio(
                        "La referencia indicada no corresponde a la excepción.",
                        codigo="referencia_invalida",
                    )
                documento_objetivo = referencia.documento_id
                campo_objetivo = referencia.campo
            else:
                if documento_req is None:
                    raise ErrorValidacionDominio(
                        "La referencia de la excepción no identifica el documento: indicá "
                        "documento_id y campo.",
                        codigo="referencia_requerida",
                    )
                if campo_req is not None and campo_req != referencia.campo:
                    raise ErrorValidacionDominio(
                        "La referencia indicada no corresponde a la excepción.",
                        codigo="referencia_invalida",
                    )
                documento_objetivo = documento_req
                campo_objetivo = referencia.campo
        else:
            if documento_req is None or campo_req is None:
                raise ErrorValidacionDominio(
                    "La excepción referencia varios campos: indicá documento_id y campo.",
                    codigo="referencia_requerida",
                )
            coincide = any(
                referencia.documento_id == documento_req and referencia.campo == campo_req
                for referencia in referencias
            ) or any(
                referencia.documento_id is None and referencia.campo == campo_req
                for referencia in referencias
            )
            if not coincide:
                raise ErrorValidacionDominio(
                    "La referencia indicada no corresponde a las referencias de la excepción.",
                    codigo="referencia_invalida",
                )
            documento_objetivo = documento_req
            campo_objetivo = campo_req

        if documento_objetivo is None:
            raise ErrorValidacionDominio(
                "La referencia no identifica un documento.", codigo="referencia_invalida"
            )
        tipo = obtener_tipo_documento(
            con, legajo_id=legajo_id, documento_id=documento_objetivo
        )
        if tipo is None:
            raise ErrorValidacionDominio(
                "El documento indicado no pertenece al legajo.", codigo="referencia_invalida"
            )
        if campo_objetivo not in REQUERIDOS_POR_TIPO.get(tipo, ()):
            raise ErrorValidacionDominio(
                f"El campo '{campo_objetivo}' no es un campo requerido del documento indicado.",
                codigo="campo_no_requerido",
            )
        return documento_objetivo, campo_objetivo

    @staticmethod
    def _normalizar_valor_asignado(campo: str, valor: str | None) -> str:
        if not isinstance(valor, str) or not valor.strip():
            raise ErrorValidacionDominio(
                "El valor a asignar es obligatorio.", codigo="valor_obligatorio"
            )
        try:
            normalizado = normalizar_valor(campo, valor)
        except ValueError as exc:
            raise ErrorValidacionDominio(
                "El campo indicado no pertenece al catálogo de campos v1.",
                codigo="campo_no_requerido",
            ) from exc
        if normalizado is None:
            raise ErrorValidacionDominio(
                f"El valor indicado no es válido para el tipo del campo '{campo}'.",
                codigo="valor_invalido",
            )
        return normalizado


__all__ = [
    "ACCIONES_RESOLUCION",
    "ESTADOS_APROBACION",
    "ESTADOS_RECHAZO",
    "ESTADOS_RESOLUCION",
    "REGLAS_ASIGNAR_VALOR",
    "Revisor",
]
