"""Auditoría append-only con cadena de hashes y ancla por legajo (ADR 0008).

Interfaz pública:
- ``registrar(legajo_id, tipo_evento, actor, payload) -> EventoAuditoria``
- ``eventos(legajo_id) -> list[EventoAuditoria]``
- ``verificar_integridad(legajo_id) -> ResultadoIntegridad``

Cada evento guarda un payload JSON canónico y un hash SHA-256 sobre el JSON
canónico de ``{legajo_id, secuencia, tipo_evento, actor, payload, hash_anterior,
ocurrido_en}``. La inserción y la actualización del ancla
(``anclas_auditoria``: hash del último evento y cantidad) ocurren en la misma
transacción; si se llama dentro de una transacción externa de ``BaseDatos``,
se compone con ella mediante un SAVEPOINT.

Motivos estables de ``verificar_integridad`` cuando ``valido`` es ``False``:
``hash_no_coincide``, ``payload_no_canonico``, ``secuencia_no_contigua``,
``encadenamiento_roto``, ``ancla_faltante``, ``ancla_no_coincide``.

Límite conocido (ADR 0008): alguien con control total del archivo SQLite que
reescriba a la vez eventos y ancla puede simular un estado anterior coherente;
sin un ancla externa eso no se detecta.

Los eventos no deben contener valores de campos personales ni claves (ADR 0005):
solo referencias, hashes, estados y conteos.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from docagent.canonico import serializar_canonico, sha256_hex
from docagent.db import BaseDatos
from docagent.db.base_datos import Fila
from docagent.db.dialecto import bloquear_auditoria
from docagent.dominio import ErrorConflicto, ErrorValidacionDominio
from docagent.observabilidad import trace_id_actual
from docagent.reloj import Reloj, formatear_utc, parsear_utc, reloj_utc

IdLegajo = str | int

MOTIVO_HASH_NO_COINCIDE = "hash_no_coincide"
MOTIVO_PAYLOAD_NO_CANONICO = "payload_no_canonico"
MOTIVO_SECUENCIA_NO_CONTIGUA = "secuencia_no_contigua"
MOTIVO_ENCADENAMIENTO_ROTO = "encadenamiento_roto"
MOTIVO_ANCLA_FALTANTE = "ancla_faltante"
MOTIVO_ANCLA_NO_COINCIDE = "ancla_no_coincide"

CODIGO_EVENTO_INVALIDO = "evento_auditoria_invalido"
CODIGO_AUDITORIA_INCONSISTENTE = "auditoria_inconsistente"


class EventoAuditoria(BaseModel):
    """Evento de auditoría inmutable tal como quedó persistido."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    secuencia: int
    tipo_evento: str
    actor: str
    payload: dict[str, Any]
    hash_anterior: str | None
    hash_evento: str
    ocurrido_en: datetime


class ResultadoIntegridad(BaseModel):
    """Resultado de recalcular la cadena y compararla contra el ancla."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    legajo_id: str
    valido: bool
    cantidad_eventos: int
    motivo: str | None = None
    detalle: str | None = None


def _error_invalido(mensaje: str) -> ErrorValidacionDominio:
    return ErrorValidacionDominio(mensaje, codigo=CODIGO_EVENTO_INVALIDO)


def _normalizar_legajo_id(valor: IdLegajo) -> str:
    if isinstance(valor, bool) or not isinstance(valor, (str, int)):
        raise _error_invalido("El identificador de legajo debe ser texto o entero.")
    texto = str(valor).strip()
    if not texto:
        raise _error_invalido("El identificador de legajo es obligatorio.")
    return texto


def _normalizar_texto_obligatorio(valor: object, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise _error_invalido(f"El campo '{campo}' es obligatorio y no puede estar vacío.")
    return valor.strip()


def _validar_json(valor: object) -> None:
    if valor is None or isinstance(valor, (bool, str)):
        return
    if isinstance(valor, (int, float)):
        if isinstance(valor, float) and not math.isfinite(valor):
            raise _error_invalido("El payload no admite NaN ni infinitos.")
        return
    if isinstance(valor, (list, tuple)):
        for item in valor:
            _validar_json(item)
        return
    if isinstance(valor, Mapping):
        for clave, item in valor.items():
            if not isinstance(clave, str):
                raise _error_invalido("Las claves del payload deben ser texto.")
            _validar_json(item)
        return
    raise _error_invalido("El payload debe ser un objeto JSON serializable.")


def _payload_canonico(payload: object) -> str:
    if not isinstance(payload, Mapping):
        raise _error_invalido("El payload debe ser un objeto JSON.")
    _validar_json(payload)
    try:
        return serializar_canonico(dict(payload))
    except (TypeError, ValueError) as exc:
        raise _error_invalido("El payload debe ser un objeto JSON serializable.") from exc


def _calcular_hash_evento(
    *,
    legajo_id: str,
    secuencia: int,
    tipo_evento: str,
    actor: str,
    payload: dict[str, Any],
    hash_anterior: str | None,
    ocurrido_en: str,
) -> str:
    contenido: dict[str, Any] = {
        "legajo_id": legajo_id,
        "secuencia": secuencia,
        "tipo_evento": tipo_evento,
        "actor": actor,
        "payload": payload,
        "hash_anterior": hash_anterior,
        "ocurrido_en": ocurrido_en,
    }
    return sha256_hex(serializar_canonico(contenido).encode("utf-8"))


def _invalido(legajo_id: str, cantidad: int, motivo: str, detalle: str) -> ResultadoIntegridad:
    return ResultadoIntegridad(
        legajo_id=legajo_id,
        valido=False,
        cantidad_eventos=cantidad,
        motivo=motivo,
        detalle=detalle,
    )


class Auditoria:
    """Registro append-only de eventos por legajo con verificación de integridad."""

    def __init__(self, db: BaseDatos, *, reloj: Reloj = reloj_utc) -> None:
        self._db = db
        self._reloj = reloj

    def registrar(
        self,
        legajo_id: IdLegajo,
        tipo_evento: str,
        actor: str,
        payload: Mapping[str, Any],
    ) -> EventoAuditoria:
        """Inserta un evento y actualiza el ancla del legajo en una sola transacción."""
        lid = _normalizar_legajo_id(legajo_id)
        tipo = _normalizar_texto_obligatorio(tipo_evento, "tipo_evento")
        actor_norm = _normalizar_texto_obligatorio(actor, "actor")
        payload_efectivo: object = payload
        if isinstance(payload, Mapping):
            copia = dict(payload)
            if "trace_id" in copia and copia.get("trace_id") is None:
                trace_actual = trace_id_actual()
                if trace_actual is not None:
                    copia["trace_id"] = trace_actual
            payload_efectivo = copia
        payload_json = _payload_canonico(payload_efectivo)
        payload_guardado: dict[str, Any] = json.loads(payload_json)
        ocurrido_en = formatear_utc(self._reloj())

        with self._db.transaccion() as con:
            bloquear_auditoria(con, lid)
            ancla = con.execute(
                "SELECT ultimo_hash, cantidad_eventos FROM anclas_auditoria WHERE legajo_id = ?",
                (lid,),
            ).fetchone()
            if ancla is None:
                existente = con.execute(
                    "SELECT 1 FROM eventos_auditoria WHERE legajo_id = ? LIMIT 1",
                    (lid,),
                ).fetchone()
                if existente is not None:
                    raise ErrorConflicto(
                        "La cadena de auditoría del legajo está inconsistente: "
                        "hay eventos sin ancla; no se pueden agregar más eventos.",
                        codigo=CODIGO_AUDITORIA_INCONSISTENTE,
                    )
                hash_anterior: str | None = None
                secuencia = 1
            else:
                hash_anterior = str(ancla["ultimo_hash"])
                secuencia = int(ancla["cantidad_eventos"]) + 1

            hash_evento = _calcular_hash_evento(
                legajo_id=lid,
                secuencia=secuencia,
                tipo_evento=tipo,
                actor=actor_norm,
                payload=payload_guardado,
                hash_anterior=hash_anterior,
                ocurrido_en=ocurrido_en,
            )
            con.execute(
                "INSERT INTO eventos_auditoria "
                "(legajo_id, secuencia, tipo_evento, actor, payload_json, hash_anterior, "
                "hash_evento, ocurrido_en) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    lid,
                    secuencia,
                    tipo,
                    actor_norm,
                    payload_json,
                    hash_anterior,
                    hash_evento,
                    ocurrido_en,
                ),
            )
            if ancla is None:
                con.execute(
                    "INSERT INTO anclas_auditoria "
                    "(legajo_id, ultimo_hash, cantidad_eventos, actualizada_en) "
                    "VALUES (?, ?, ?, ?)",
                    (lid, hash_evento, secuencia, ocurrido_en),
                )
            else:
                con.execute(
                    "UPDATE anclas_auditoria SET ultimo_hash = ?, cantidad_eventos = ?, "
                    "actualizada_en = ? WHERE legajo_id = ?",
                    (hash_evento, secuencia, ocurrido_en, lid),
                )

        return EventoAuditoria(
            legajo_id=lid,
            secuencia=secuencia,
            tipo_evento=tipo,
            actor=actor_norm,
            payload=payload_guardado,
            hash_anterior=hash_anterior,
            hash_evento=hash_evento,
            ocurrido_en=parsear_utc(ocurrido_en),
        )

    def eventos(self, legajo_id: IdLegajo) -> list[EventoAuditoria]:
        """Eventos del legajo ordenados por secuencia ascendente."""
        lid = _normalizar_legajo_id(legajo_id)
        with self._db.lectura() as con:
            filas = con.execute(
                "SELECT legajo_id, secuencia, tipo_evento, actor, payload_json, "
                "hash_anterior, hash_evento, ocurrido_en "
                "FROM eventos_auditoria WHERE legajo_id = ? ORDER BY secuencia ASC",
                (lid,),
            ).fetchall()
        return [_evento_desde_fila(fila) for fila in filas]

    def verificar_integridad(self, legajo_id: IdLegajo) -> ResultadoIntegridad:
        """Recalcula la cadena completa y la compara contra el ancla persistida."""
        lid = _normalizar_legajo_id(legajo_id)
        with self._db.lectura() as con:
            filas = con.execute(
                "SELECT secuencia, tipo_evento, actor, payload_json, hash_anterior, "
                "hash_evento, ocurrido_en FROM eventos_auditoria "
                "WHERE legajo_id = ? ORDER BY secuencia ASC",
                (lid,),
            ).fetchall()
            ancla = con.execute(
                "SELECT ultimo_hash, cantidad_eventos FROM anclas_auditoria "
                "WHERE legajo_id = ?",
                (lid,),
            ).fetchone()

        cantidad = len(filas)
        if cantidad == 0 and ancla is None:
            return ResultadoIntegridad(
                legajo_id=lid,
                valido=True,
                cantidad_eventos=0,
                detalle="El legajo no tiene eventos de auditoría.",
            )
        if ancla is None:
            return _invalido(
                lid,
                cantidad,
                MOTIVO_ANCLA_FALTANTE,
                "Hay eventos de auditoría pero falta el ancla del legajo.",
            )

        hash_esperado: str | None = None
        for indice, fila in enumerate(filas, start=1):
            secuencia = int(fila["secuencia"])
            if secuencia != indice:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_SECUENCIA_NO_CONTIGUA,
                    f"Se esperaba la secuencia {indice} y se encontró la {secuencia}.",
                )
            hash_anterior = (
                None if fila["hash_anterior"] is None else str(fila["hash_anterior"])
            )
            if hash_anterior != hash_esperado:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_ENCADENAMIENTO_ROTO,
                    f"La secuencia {secuencia} no encadena con el hash del evento anterior.",
                )
            payload_json = str(fila["payload_json"])
            try:
                payload = json.loads(payload_json)
            except json.JSONDecodeError:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_PAYLOAD_NO_CANONICO,
                    f"El payload de la secuencia {secuencia} no es JSON válido.",
                )
            if not isinstance(payload, dict):
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_PAYLOAD_NO_CANONICO,
                    f"El payload de la secuencia {secuencia} no es un objeto JSON.",
                )
            try:
                canonico = serializar_canonico(payload)
            except (TypeError, ValueError):
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_PAYLOAD_NO_CANONICO,
                    f"El payload de la secuencia {secuencia} no es serializable en JSON canónico.",
                )
            if canonico != payload_json:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_PAYLOAD_NO_CANONICO,
                    f"El payload de la secuencia {secuencia} no está en formato canónico.",
                )
            ocurrido_en = str(fila["ocurrido_en"])
            timestamp_canonico = False
            try:
                timestamp_canonico = formatear_utc(parsear_utc(ocurrido_en)) == ocurrido_en
            except ValueError:
                timestamp_canonico = False
            if not timestamp_canonico:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_HASH_NO_COINCIDE,
                    f"La fecha/hora de la secuencia {secuencia} no es UTC ISO 8601 canónica.",
                )
            hash_evento = str(fila["hash_evento"])
            recalculado = _calcular_hash_evento(
                legajo_id=lid,
                secuencia=secuencia,
                tipo_evento=str(fila["tipo_evento"]),
                actor=str(fila["actor"]),
                payload=payload,
                hash_anterior=hash_anterior,
                ocurrido_en=ocurrido_en,
            )
            if recalculado != hash_evento:
                return _invalido(
                    lid,
                    cantidad,
                    MOTIVO_HASH_NO_COINCIDE,
                    f"El hash de la secuencia {secuencia} no coincide con su contenido.",
                )
            hash_esperado = hash_evento

        cantidad_ancla = int(ancla["cantidad_eventos"])
        if cantidad_ancla != cantidad:
            return _invalido(
                lid,
                cantidad,
                MOTIVO_ANCLA_NO_COINCIDE,
                f"El ancla registra {cantidad_ancla} eventos y la tabla contiene {cantidad}.",
            )
        if str(ancla["ultimo_hash"]) != hash_esperado:
            return _invalido(
                lid,
                cantidad,
                MOTIVO_ANCLA_NO_COINCIDE,
                "El hash del último evento no coincide con el ancla del legajo.",
            )
        return ResultadoIntegridad(
            legajo_id=lid,
            valido=True,
            cantidad_eventos=cantidad,
            detalle="La cadena de auditoría es íntegra.",
        )


def _evento_desde_fila(fila: Fila) -> EventoAuditoria:
    hash_anterior_crudo = fila["hash_anterior"]
    payload_crudo: Any = json.loads(str(fila["payload_json"]))
    return EventoAuditoria(
        legajo_id=str(fila["legajo_id"]),
        secuencia=int(fila["secuencia"]),
        tipo_evento=str(fila["tipo_evento"]),
        actor=str(fila["actor"]),
        payload=payload_crudo,
        hash_anterior=None if hash_anterior_crudo is None else str(hash_anterior_crudo),
        hash_evento=str(fila["hash_evento"]),
        ocurrido_en=parsear_utc(str(fila["ocurrido_en"])),
    )
