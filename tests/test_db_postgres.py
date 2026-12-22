"""Backend PostgreSQL real: migraciones, restricciones, triggers, filas y lectura."""

from __future__ import annotations

import threading

import psycopg
import pytest

from docagent.db import BaseDatos, crear_base_datos
from docagent.db.base_datos_pg import traducir_placeholders
from docagent.db.migraciones import versiones_migraciones_postgres

pytestmark = pytest.mark.postgres


def test_traducir_placeholders_respeta_literales_y_comentarios() -> None:
    sql = (
        "SELECT '?' AS literal, \"col?\" FROM t -- ?\n"
        "/* ? */ WHERE a = ? AND b = 'it''s ?' AND c = $tag$?$tag$"
    )
    traducido = traducir_placeholders(sql)
    assert traducido.count("%s") == 1
    assert "'?'" in traducido
    assert "-- ?" in traducido
    assert "$tag$?$tag$" in traducido


def test_migraciones_postgres_aplican_todo_y_son_idempotentes(pg_url: str) -> None:
    db = crear_base_datos(pg_url)
    assert isinstance(db, BaseDatos)
    assert db.es_postgresql is True

    esperadas = versiones_migraciones_postgres()
    assert esperadas == list(range(1, 18))
    assert db.aplicar_migraciones() == esperadas
    assert db.aplicar_migraciones() == []
    assert db.ping() is True

    with db.conexion() as con:
        filas = con.execute(
            "SELECT version FROM migraciones ORDER BY version"
        ).fetchall()
        assert [int(fila[0]) for fila in filas] == esperadas
        columnas_uso = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'uso_proveedor'"
        ).fetchall()
        assert {
            "reserva_id",
            "version_precio",
            "costo_origen",
            "costo_conocido",
        } <= {str(fila["column_name"]) for fila in columnas_uso}
        columnas_tareas = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'tareas_durables'"
        ).fetchall()
        assert "fecha_emision" in {
            str(fila["column_name"]) for fila in columnas_tareas
        }
        triggers = con.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal ORDER BY tgname"
        ).fetchall()
        nombres = {str(fila["tgname"]) for fila in triggers}
        assert {
            "eventos_auditoria_sin_update",
            "eventos_auditoria_sin_delete",
            "snapshots_aprobados_sin_update",
            "snapshots_aprobados_sin_delete",
            "contratos_generados_sin_update",
            "contratos_generados_sin_delete",
        } <= nombres
        tablas = con.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema()"
        ).fetchall()
        nombres_tablas = {str(fila["table_name"]) for fila in tablas}
        assert {
            "tareas_durables",
            "intentos_tarea",
            "trazas_legajo",
            "reservas_presupuesto",
        } <= nombres_tablas
        columnas_intentos = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'intentos_tarea'"
        ).fetchall()
        assert {
            "resultado",
            "paso",
            "disponible_en",
            "codigo_error",
            "paso_iniciado",
            "span_id",
        } <= {str(fila["column_name"]) for fila in columnas_intentos}
        columnas_tareas = con.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'tareas_durables'"
        ).fetchall()
        assert "causa" in {str(fila["column_name"]) for fila in columnas_tareas}


def test_triggers_de_inmutabilidad_y_append_only_rechazan_updates_y_deletes(
    pg_url: str,
) -> None:
    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO eventos_auditoria (legajo_id, secuencia, tipo_evento, actor, "
            "payload_json, hash_anterior, hash_evento, ocurrido_en) "
            "VALUES ('legajo-1', 1, 'x', 'sistema', '{}', NULL, ?, ?)",
            ("a" * 64, momento),
        )
        with (
            pytest.raises(psycopg.IntegrityError, match=r"append-only|prohibido"),
            db.transaccion() as sp,
        ):
            sp.execute(
                "UPDATE eventos_auditoria SET actor = 'otro' WHERE legajo_id = 'legajo-1'"
            )
        with (
            pytest.raises(psycopg.IntegrityError, match=r"append-only|prohibido"),
            db.transaccion() as sp,
        ):
            sp.execute("DELETE FROM eventos_auditoria WHERE legajo_id = 'legajo-1'")
        con.execute(
            "INSERT INTO snapshots_aprobados (legajo_id, version, hash_contenido, "
            "contenido_json, aprobado_por, aprobado_en, creado_en) "
            "VALUES ('legajo-1', 1, ?, '{}', 'operador-demo', ?, ?)",
            ("b" * 64, momento, momento),
        )
        with (
            pytest.raises(psycopg.IntegrityError, match=r"inmutable|prohibido"),
            db.transaccion() as sp,
        ):
            sp.execute("UPDATE snapshots_aprobados SET aprobado_por = 'otro'")
        with (
            pytest.raises(psycopg.IntegrityError, match=r"inmutable|prohibido"),
            db.transaccion() as sp,
        ):
            sp.execute("DELETE FROM snapshots_aprobados")
    with db.lectura() as con:
        assert con.execute("SELECT actor FROM eventos_auditoria").fetchone()["actor"] == (
            "sistema"
        )


def test_lastrowid_upsert_y_filas_hibridas_en_postgres(pg_url: str) -> None:
    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        cursor = con.execute(
            "INSERT INTO documentos (legajo_id, nombre_original, tamano, sha256, "
            "tipo_archivo, paginas, operador, creado_en) "
            "VALUES ('legajo-1', 'a.pdf', 10, ?, 'pdf', 1, 'operador-demo', ?)",
            ("a" * 64, momento),
        )
        assert cursor.lastrowid == 1
        fila = con.execute(
            "SELECT id, nombre_original FROM documentos WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        assert fila is not None
        assert fila["nombre_original"] == "a.pdf"
        assert fila[1] == "a.pdf"
        assert dict(fila) == {"id": 1, "nombre_original": "a.pdf"}
        assert tuple(fila) == (1, "a.pdf")

        cache_sql = (
            "INSERT INTO cache_clasificacion (sha256, proveedor, modelo, version_prompt, "
            "propuesta_json, uso_json, creado_en) VALUES (?, 'falso', 'falso', 'v1', ?, '{}', ?) "
            "ON CONFLICT (sha256, proveedor, modelo, version_prompt) DO UPDATE SET "
            "propuesta_json = excluded.propuesta_json"
        )
        con.execute(cache_sql, ("a" * 64, '{"a":1}', momento))
        con.execute(cache_sql, ("a" * 64, '{"a":2}', momento))
        fila_cache = con.execute("SELECT propuesta_json FROM cache_clasificacion").fetchone()
        assert fila_cache is not None and fila_cache["propuesta_json"] == '{"a":2}'

        with pytest.raises(psycopg.IntegrityError), db.transaccion() as sp:
            sp.execute(
                "INSERT INTO documentos (legajo_id, nombre_original, tamano, sha256, "
                "tipo_archivo, paginas, creado_en) "
                "VALUES ('legajo-1', 'b.pdf', 10, ?, 'pdf', 1, ?)",
                ("a" * 64, momento),
            )


def test_lectura_es_snapshot_consistente_repeatable_read(pg_url: str) -> None:
    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )

    with db.lectura() as con_lectura:
        primera = con_lectura.execute(
            "SELECT estado FROM legajos WHERE id = 'legajo-1'"
        ).fetchone()
        assert primera is not None and primera["estado"] == "ingresado"
        with db.transaccion() as con_escritura:
            con_escritura.execute(
                "UPDATE legajos SET estado = 'en_procesamiento' WHERE id = 'legajo-1'"
            )
        segunda = con_lectura.execute(
            "SELECT estado FROM legajos WHERE id = 'legajo-1'"
        ).fetchone()
        assert segunda is not None and segunda["estado"] == "ingresado"
        with pytest.raises(psycopg.Error):
            con_lectura.execute(
                "UPDATE legajos SET estado = 'aprobado' WHERE id = 'legajo-1'"
            )


def test_transaccion_anidada_con_savepoint_y_rollback_externo(pg_url: str) -> None:
    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        with pytest.raises(RuntimeError, match="interno"), db.transaccion() as interna:
            interna.execute(
                "INSERT INTO legajos (id, estado, operador, fecha_recepcion, "
                "fecha_referencia, creado_en, actualizado_en) "
                "VALUES ('legajo-2', 'ingresado', 'operador-demo', ?, '2026-03-10', ?, ?)",
                (momento, momento, momento),
            )
            raise RuntimeError("interno")
    with db.lectura() as con:
        assert con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0] == 1

    with pytest.raises(RuntimeError, match="externo"), db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-3', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        raise RuntimeError("externo")
    with db.lectura() as con:
        assert con.execute("SELECT COUNT(*) FROM legajos").fetchone()[0] == 1


def test_auditoria_concurrente_en_postgres_mantiene_secuencia_y_cadena(pg_url: str) -> None:
    from docagent.auditoria import Auditoria
    from docagent.reloj import reloj_utc

    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
    auditoria = Auditoria(db, reloj=reloj_utc)
    errores: list[BaseException] = []
    barrera = threading.Barrier(4)

    def _escribir(indice: int) -> None:
        try:
            barrera.wait(timeout=5)
            for numero in range(5):
                auditoria.registrar(
                    "legajo-1",
                    "evento_concurrente",
                    f"actor-{indice}",
                    {"orden": numero, "trace_id": None},
                )
        except BaseException as exc:  # pragma: no cover - se reporta abajo
            errores.append(exc)

    hilos = [threading.Thread(target=_escribir, args=(i,)) for i in range(4)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=30)
    assert errores == []
    resultado = auditoria.verificar_integridad("legajo-1")
    assert resultado.valido is True
    assert resultado.cantidad_eventos == 20
    eventos = auditoria.eventos("legajo-1")
    assert [evento.secuencia for evento in eventos] == list(range(1, 21))


def test_migraciones_postgres_concurrentes_no_chocan(pg_url: str) -> None:
    """API y worker (o varios workers) pueden migrar a la vez sin ErrorMigracion."""
    esperadas = versiones_migraciones_postgres()
    resultados: list[list[int]] = []
    errores: list[BaseException] = []
    barrera = threading.Barrier(4)

    def _migrar() -> None:
        try:
            barrera.wait(timeout=10)
            db = crear_base_datos(pg_url)
            resultados.append(db.aplicar_migraciones())
        except BaseException as exc:  # pragma: no cover - se reporta abajo
            errores.append(exc)

    hilos = [threading.Thread(target=_migrar) for _ in range(4)]
    for hilo in hilos:
        hilo.start()
    for hilo in hilos:
        hilo.join(timeout=120)
    assert errores == []
    assert sorted(version for aplicadas in resultados for version in aplicadas) == esperadas
    db = crear_base_datos(pg_url)
    assert db.aplicar_migraciones() == []
    with db.lectura() as con:
        versiones = [
            int(fila[0])
            for fila in con.execute("SELECT version FROM migraciones ORDER BY version")
        ]
    assert versiones == esperadas


def test_for_update_skip_locked_y_guardia_en_transaccion(pg_url: str) -> None:
    db = crear_base_datos(pg_url)
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, "
            "'2026-03-10', ?, ?)",
            (momento, momento, momento),
        )

    listo = threading.Event()
    seguir = threading.Event()
    resultado: list[str] = []

    def _trabajador() -> None:
        with db.transaccion() as con:
            fila = con.execute(
                "SELECT id FROM legajos WHERE id = 'legajo-1' FOR UPDATE"
            ).fetchone()
            resultado.append(str(fila["id"]))
            listo.set()
            seguir.wait(timeout=5)

    hilo = threading.Thread(target=_trabajador)
    hilo.start()
    assert listo.wait(timeout=5)
    with db.transaccion() as con:
        fila = con.execute(
            "SELECT id FROM legajos WHERE id = 'legajo-1' FOR UPDATE SKIP LOCKED"
        ).fetchone()
        assert fila is None
    seguir.set()
    hilo.join(timeout=5)
    assert resultado == ["legajo-1"]

    def guardia(_con: object) -> None:
        raise RuntimeError("guardia")

    with (
        pytest.raises(RuntimeError, match="guardia"),
        db.con_guardia(guardia),
        db.transaccion() as con,
    ):
        con.execute(
            "UPDATE legajos SET estado = 'requiere_revision' WHERE id = 'legajo-1'"
        )
    with db.lectura() as con:
        assert con.execute(
            "SELECT estado FROM legajos WHERE id = 'legajo-1'"
        ).fetchone()["estado"] == "ingresado"
