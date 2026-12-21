"""Módulo de Auditoría: inserción append-only, cadena de hashes y ancla por legajo."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from conftest import url_sqlite
from docagent.auditoria import Auditoria, EventoAuditoria, ResultadoIntegridad
from docagent.db import BaseDatos, crear_base_datos
from docagent.dominio import ErrorConflicto, ErrorValidacionDominio

MOMENTO_FIJO = datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)
# Valores esperados calculados fuera del módulo (SHA-256 de un JSON canónico fijo).
HASH_PRIMER_EVENTO = "a3ef51ff481a76ff50a1c70ea913d10267542ba1a4631d6842ee94059fea2f34"
HASH_SEGUNDO_EVENTO = "35afb27ca87039414d0aa29a90b86c236eb152de10d61ecfe2a3d8887ed10f1a"


class RelojDePrueba:
    def __init__(self, momento: datetime) -> None:
        self.momento = momento

    def __call__(self) -> datetime:
        return self.momento

    def avanzar(self, **delta: float) -> None:
        self.momento = self.momento + timedelta(**delta)


@pytest.fixture
def base_migrada(tmp_path: Path) -> BaseDatos:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    return db


@pytest.fixture
def reloj() -> RelojDePrueba:
    return RelojDePrueba(MOMENTO_FIJO)


@pytest.fixture
def auditoria(base_migrada: BaseDatos, reloj: RelojDePrueba) -> Auditoria:
    return Auditoria(base_migrada, reloj=reloj)


def _desactivar_triggers(db: BaseDatos) -> None:
    with db.conexion() as con:
        con.execute("DROP TRIGGER eventos_auditoria_sin_update")
        con.execute("DROP TRIGGER eventos_auditoria_sin_delete")


def _registrar_varios(auditoria: Auditoria, cantidad: int, legajo_id: str = "legajo-1") -> None:
    for numero in range(1, cantidad + 1):
        auditoria.registrar(
            legajo_id,
            "evento_prueba",
            "operador-demo",
            {"numero": numero},
        )


def test_registrar_devuelve_evento_con_hash_canonico_conocido(
    auditoria: Auditoria,
) -> None:
    evento = auditoria.registrar(
        "legajo-1",
        "legajo_recibido",
        "operador-demo",
        {"z": 1, "a": {"y": True, "b": [3, 2, 1]}},
    )

    assert isinstance(evento, EventoAuditoria)
    assert evento.legajo_id == "legajo-1"
    assert evento.secuencia == 1
    assert evento.tipo_evento == "legajo_recibido"
    assert evento.actor == "operador-demo"
    assert evento.payload == {"z": 1, "a": {"y": True, "b": [3, 2, 1]}}
    assert evento.hash_anterior is None
    assert evento.hash_evento == HASH_PRIMER_EVENTO
    assert evento.ocurrido_en == MOMENTO_FIJO
    assert evento.ocurrido_en.tzinfo is UTC


def test_payload_canonico_ignora_el_orden_de_claves(
    tmp_path: Path, reloj: RelojDePrueba
) -> None:
    db_uno = crear_base_datos(url_sqlite(tmp_path / "uno.db"))
    db_dos = crear_base_datos(url_sqlite(tmp_path / "dos.db"))
    db_uno.aplicar_migraciones()
    db_dos.aplicar_migraciones()
    auditoria_uno = Auditoria(db_uno, reloj=reloj)
    auditoria_dos = Auditoria(db_dos, reloj=reloj)

    evento_uno = auditoria_uno.registrar(
        "legajo-1", "legajo_recibido", "operador-demo", {"z": 1, "a": {"y": True, "b": [3, 2, 1]}}
    )
    evento_dos = auditoria_dos.registrar(
        "legajo-1", "legajo_recibido", "operador-demo", {"a": {"b": [3, 2, 1], "y": True}, "z": 1}
    )

    assert evento_uno.hash_evento == evento_dos.hash_evento == HASH_PRIMER_EVENTO
    assert (
        auditoria_uno.eventos("legajo-1")[0].payload
        == auditoria_dos.eventos("legajo-1")[0].payload
    )


def test_encadenamiento_por_legajo_incluye_hash_anterior(
    auditoria: Auditoria, reloj: RelojDePrueba
) -> None:
    primero = auditoria.registrar(
        "legajo-1",
        "legajo_recibido",
        "operador-demo",
        {"z": 1, "a": {"y": True, "b": [3, 2, 1]}},
    )
    segundo = auditoria.registrar(
        "legajo-1",
        "documento_registrado",
        "operador-demo",
        {"orden": 2, "documento_sha256": "abc"},
    )
    otro_legajo = auditoria.registrar("legajo-2", "legajo_recibido", "operador-demo", {"x": 1})

    assert segundo.secuencia == 2
    assert segundo.ocurrido_en == MOMENTO_FIJO
    assert segundo.hash_anterior == primero.hash_evento
    assert segundo.hash_evento == HASH_SEGUNDO_EVENTO
    assert segundo.hash_evento != primero.hash_evento
    assert len(segundo.hash_evento) == 64
    assert otro_legajo.secuencia == 1
    assert otro_legajo.hash_anterior is None
    assert otro_legajo.hash_evento != primero.hash_evento
    reloj.avanzar(seconds=5)


def test_eventos_devuelve_la_linea_de_tiempo_ordenada_por_legajo(
    auditoria: Auditoria, reloj: RelojDePrueba
) -> None:
    auditoria.registrar("legajo-a", "primero", "operador-demo", {"n": 1})
    reloj.avanzar(seconds=1)
    auditoria.registrar("legajo-b", "ajeno", "operador-demo", {"n": 99})
    reloj.avanzar(seconds=1)
    auditoria.registrar("legajo-a", "segundo", "operador-demo", {"n": 2})
    reloj.avanzar(seconds=1)
    auditoria.registrar("legajo-a", "tercero", "operador-demo", {"n": 3})

    eventos_a = auditoria.eventos("legajo-a")
    eventos_b = auditoria.eventos("legajo-b")

    assert [evento.secuencia for evento in eventos_a] == [1, 2, 3]
    assert [evento.tipo_evento for evento in eventos_a] == ["primero", "segundo", "tercero"]
    assert [evento.ocurrido_en for evento in eventos_a] == [
        MOMENTO_FIJO,
        MOMENTO_FIJO + timedelta(seconds=2),
        MOMENTO_FIJO + timedelta(seconds=3),
    ]
    assert eventos_a[1].hash_anterior == eventos_a[0].hash_evento
    assert eventos_a[2].hash_anterior == eventos_a[1].hash_evento
    assert [evento.tipo_evento for evento in eventos_b] == ["ajeno"]
    assert auditoria.eventos("legajo-inexistente") == []


def test_verificar_integridad_valida_legajo_vacio_y_con_eventos(auditoria: Auditoria) -> None:
    vacio = auditoria.verificar_integridad("legajo-vacio")
    assert isinstance(vacio, ResultadoIntegridad)
    assert vacio.valido is True
    assert vacio.cantidad_eventos == 0
    assert vacio.motivo is None

    _registrar_varios(auditoria, 3)

    resultado = auditoria.verificar_integridad("legajo-1")
    assert resultado.valido is True
    assert resultado.cantidad_eventos == 3
    assert resultado.motivo is None
    assert resultado.legajo_id == "legajo-1"
    assert resultado.detalle


def test_triggers_rechazan_update_y_delete_sobre_eventos(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    _registrar_varios(auditoria, 2)

    with pytest.raises(sqlite3.IntegrityError), base_migrada.transaccion() as con:
        con.execute(
            "UPDATE eventos_auditoria SET payload_json = '{}' "
            "WHERE legajo_id = 'legajo-1' AND secuencia = 1"
        )
    with pytest.raises(sqlite3.IntegrityError), base_migrada.transaccion() as con:
        con.execute("DELETE FROM eventos_auditoria WHERE legajo_id = 'legajo-1' AND secuencia = 1")

    eventos = auditoria.eventos("legajo-1")
    assert [evento.payload for evento in eventos] == [{"numero": 1}, {"numero": 2}]
    assert auditoria.verificar_integridad("legajo-1").valido is True


def test_detecta_modificacion_de_un_evento(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    _registrar_varios(auditoria, 3)
    _desactivar_triggers(base_migrada)

    with base_migrada.transaccion() as con:
        con.execute(
            "UPDATE eventos_auditoria SET payload_json = ? "
            "WHERE legajo_id = 'legajo-1' AND secuencia = 2",
            ('{"numero":999}',),
        )

    resultado = auditoria.verificar_integridad("legajo-1")

    assert resultado.valido is False
    assert resultado.motivo == "hash_no_coincide"
    assert "2" in (resultado.detalle or "")
    assert resultado.cantidad_eventos == 3


def test_detecta_borrado_de_evento_intermedio(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    _registrar_varios(auditoria, 4)
    _desactivar_triggers(base_migrada)

    with base_migrada.transaccion() as con:
        con.execute("DELETE FROM eventos_auditoria WHERE legajo_id = 'legajo-1' AND secuencia = 2")

    resultado = auditoria.verificar_integridad("legajo-1")

    assert resultado.valido is False
    assert resultado.motivo == "secuencia_no_contigua"
    assert resultado.cantidad_eventos == 3


@pytest.mark.parametrize("primera_secuencia_borrada", [3, 4])
def test_detecta_borrado_de_los_ultimos_eventos_contra_el_ancla(
    auditoria: Auditoria, base_migrada: BaseDatos, primera_secuencia_borrada: int
) -> None:
    _registrar_varios(auditoria, 4)
    _desactivar_triggers(base_migrada)

    with base_migrada.transaccion() as con:
        con.execute(
            "DELETE FROM eventos_auditoria WHERE legajo_id = 'legajo-1' AND secuencia >= ?",
            (primera_secuencia_borrada,),
        )

    eventos_restantes = auditoria.eventos("legajo-1")
    assert len(eventos_restantes) == primera_secuencia_borrada - 1

    resultado = auditoria.verificar_integridad("legajo-1")

    assert resultado.valido is False
    assert resultado.motivo == "ancla_no_coincide"
    assert resultado.cantidad_eventos == primera_secuencia_borrada - 1


def test_detecta_borrado_de_todos_los_eventos_con_ancla_presente(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    _registrar_varios(auditoria, 2)
    _desactivar_triggers(base_migrada)

    with base_migrada.transaccion() as con:
        con.execute("DELETE FROM eventos_auditoria WHERE legajo_id = 'legajo-1'")

    resultado = auditoria.verificar_integridad("legajo-1")

    assert resultado.valido is False
    assert resultado.motivo == "ancla_no_coincide"
    assert resultado.cantidad_eventos == 0


def test_detecta_ancla_faltante(auditoria: Auditoria, base_migrada: BaseDatos) -> None:
    _registrar_varios(auditoria, 2)

    with base_migrada.transaccion() as con:
        con.execute("DELETE FROM anclas_auditoria WHERE legajo_id = 'legajo-1'")

    resultado = auditoria.verificar_integridad("legajo-1")

    assert resultado.valido is False
    assert resultado.motivo == "ancla_faltante"
    assert resultado.cantidad_eventos == 2


def test_registrar_compone_la_transaccion_externa_si_falla_no_deja_evento_ni_ancla(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    with (
        pytest.raises(RuntimeError, match="fallo simulado"),
        base_migrada.transaccion(),
    ):
        auditoria.registrar("legajo-1", "evento_prueba", "operador-demo", {"numero": 1})
        raise RuntimeError("fallo simulado")

    assert auditoria.eventos("legajo-1") == []
    assert auditoria.verificar_integridad("legajo-1").valido is True


def test_registrar_en_transaccion_externa_confirma_todo_junto(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    with base_migrada.transaccion():
        auditoria.registrar("legajo-1", "evento_prueba", "operador-demo", {"numero": 1})
        auditoria.registrar("legajo-1", "evento_prueba", "operador-demo", {"numero": 2})

    assert [evento.secuencia for evento in auditoria.eventos("legajo-1")] == [1, 2]
    assert auditoria.verificar_integridad("legajo-1").valido is True


def test_registrar_falla_si_hay_eventos_sin_ancla(
    auditoria: Auditoria, base_migrada: BaseDatos
) -> None:
    _registrar_varios(auditoria, 1)
    with base_migrada.transaccion() as con:
        con.execute("DELETE FROM anclas_auditoria WHERE legajo_id = 'legajo-1'")

    with pytest.raises(ErrorConflicto) as exc_info:
        auditoria.registrar("legajo-1", "evento_prueba", "operador-demo", {"numero": 2})

    assert exc_info.value.codigo == "auditoria_inconsistente"
    assert len(auditoria.eventos("legajo-1")) == 1


def test_registrar_valida_entradas(auditoria: Auditoria) -> None:
    with pytest.raises(ErrorValidacionDominio) as exc_info:
        auditoria.registrar("legajo-1", "evento_prueba", "operador-demo", {"valor": float("nan")})
    assert exc_info.value.codigo == "evento_auditoria_invalido"


@pytest.mark.parametrize(
    ("legajo_id", "tipo_evento", "actor", "payload"),
    [
        ("", "evento_prueba", "operador-demo", {}),
        ("   ", "evento_prueba", "operador-demo", {}),
        ("legajo-1", "", "operador-demo", {}),
        ("legajo-1", "evento_prueba", "   ", {}),
        ("legajo-1", "evento_prueba", "operador-demo", ["no", "es", "objeto"]),
        ("legajo-1", "evento_prueba", "operador-demo", {"no_serializable": object()}),
        ("legajo-1", "evento_prueba", "operador-demo", {1: "clave no textual"}),
        (True, "evento_prueba", "operador-demo", {}),
    ],
)
def test_registrar_rechaza_entradas_invalidas_sin_persistir(
    auditoria: Auditoria,
    legajo_id: Any,
    tipo_evento: str,
    actor: str,
    payload: Any,
) -> None:
    with pytest.raises(ErrorValidacionDominio) as exc_info:
        auditoria.registrar(legajo_id, tipo_evento, actor, payload)

    assert exc_info.value.codigo == "evento_auditoria_invalido"
    if isinstance(legajo_id, str) and legajo_id.strip():
        assert auditoria.eventos(legajo_id) == []
    else:
        assert auditoria.eventos("legajo-1") == []


def test_acepta_identificadores_enteros_y_los_normaliza_a_texto(
    auditoria: Auditoria,
) -> None:
    evento = auditoria.registrar(42, "legajo_recibido", "operador-demo", {})

    assert evento.legajo_id == "42"
    assert [e.secuencia for e in auditoria.eventos(42)] == [1]
    assert auditoria.eventos("42") == auditoria.eventos(42)
    assert auditoria.verificar_integridad(42).valido is True
