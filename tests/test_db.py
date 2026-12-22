"""Capa de base portable (SQLite en v1), migraciones versionadas y transacciones."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from conftest import url_sqlite
from docagent.db import (
    BaseDatos,
    ErrorMigracion,
    UrlBaseDatosInvalida,
    crear_base_datos,
)


def _objetos(db: BaseDatos) -> set[str]:
    with db.conexion() as con:
        filas = con.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')"
        ).fetchall()
    return {str(fila["name"]) for fila in filas}


def test_crear_base_datos_sqlite_expone_la_ruta_del_archivo(tmp_path: Path) -> None:
    ruta = tmp_path / "sub" / "docagent.db"
    db = crear_base_datos(url_sqlite(ruta))
    assert isinstance(db, BaseDatos)
    assert db.ruta == ruta


@pytest.mark.parametrize(
    "url",
    [
        "sqlite://",
        "sqlite:///",
        "sqlite:///:memory:",
        "archivo.db",
        "",
    ],
)
def test_url_de_base_no_soportada_falla_con_mensaje_claro(url: str) -> None:
    with pytest.raises(UrlBaseDatosInvalida) as exc_info:
        crear_base_datos(url)
    assert "sqlite" in str(exc_info.value).lower()


def test_url_postgresql_devuelve_backend_postgresql() -> None:
    db = crear_base_datos("postgresql://localhost/docagent")
    assert isinstance(db, BaseDatos)
    assert db.es_postgresql is True


@pytest.mark.parametrize(
    "url",
    [
        "postgresql:///docagent",
        "postgresql://localhost/",
        "mysql://localhost/docagent",
    ],
)
def test_url_postgresql_invalida_falla_con_mensaje_claro(url: str) -> None:
    with pytest.raises(UrlBaseDatosInvalida) as exc_info:
        crear_base_datos(url)
    assert "postgresql" in str(exc_info.value).lower() or "url" in str(exc_info.value).lower()


def test_migraciones_crean_tablas_y_triggers_son_idempotentes_y_activan_wal(
    tmp_path: Path,
) -> None:
    ruta = tmp_path / "var" / "docagent.db"
    db = crear_base_datos(url_sqlite(ruta))

    assert db.aplicar_migraciones() == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert db.aplicar_migraciones() == []

    assert ruta.exists()
    assert {
        "migraciones",
        "eventos_auditoria",
        "anclas_auditoria",
        "eventos_auditoria_sin_update",
        "eventos_auditoria_sin_delete",
        "legajos",
        "documentos",
        "pasos",
        "clasificaciones_documento",
        "uso_proveedor",
        "campos_extraidos",
        "cache_extraccion",
        "cache_ocr",
        "cache_clasificacion",
        "hallazgos",
        "excepciones",
        "waivers",
        "resoluciones_humanas",
        "snapshots_aprobados",
        "snapshots_aprobados_sin_update",
        "snapshots_aprobados_sin_delete",
        "contratos_generados",
        "contratos_generados_sin_update",
        "contratos_generados_sin_delete",
    } <= _objetos(db)

    with db.conexion() as con:
        modo = str(con.execute("PRAGMA journal_mode").fetchone()[0]).lower()
        versiones = [
            int(fila["version"])
            for fila in con.execute("SELECT version FROM migraciones ORDER BY version")
        ]
    assert modo == "wal"
    assert versiones == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert db.ping() is True


def test_migracion_0002_impone_unicidad_de_documento_por_legajo_y_sha256(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    sha = "a" * 64

    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos "
            "(id, estado, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en) "
            "VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, '2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO documentos "
            "(legajo_id, nombre_original, tamano, sha256, tipo_archivo, paginas, creado_en) "
            "VALUES ('legajo-1', 'a.pdf', 10, ?, 'pdf', 1, ?)",
            (sha, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO documentos "
                "(legajo_id, nombre_original, tamano, sha256, tipo_archivo, paginas, creado_en) "
                "VALUES ('legajo-1', 'b.pdf', 10, ?, 'pdf', 1, ?)",
                (sha, momento),
            )


def test_migracion_0003_impone_paso_unico_por_legajo_y_checks_de_dominio(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"

    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos "
            "(id, estado, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en) "
            "VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, '2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, intento, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'recepcion', 'completado', "
            "'recepcion@1', ?, 1, ?, ?)",
            ("a" * 64, momento, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, intento, "
                "creado_en, actualizado_en) VALUES ('legajo-1', 'recepcion', 'pendiente', "
                "'recepcion@1', ?, 0, ?, ?)",
                ("a" * 64, momento, momento),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, intento, "
                "creado_en, actualizado_en) VALUES ('legajo-1', 'inventado', 'pendiente', "
                "'x@1', ?, 0, ?, ?)",
                ("a" * 64, momento, momento),
            )
        con.execute(
            "INSERT INTO documentos "
            "(legajo_id, nombre_original, tamano, sha256, tipo_archivo, paginas, creado_en) "
            "VALUES ('legajo-1', 'a.pdf', 10, ?, 'pdf', 1, ?)",
            ("b" * 64, momento),
        )
        documento_id = int(
            con.execute("SELECT id FROM documentos WHERE legajo_id = 'legajo-1'").fetchone()[0]
        )
        con.execute(
            "INSERT INTO clasificaciones_documento "
            "(documento_id, legajo_id, tipo, calidad, confianza, proveedor, modelo, "
            "version_prompt, creado_en, actualizado_en) VALUES (?, 'legajo-1', 'dni', 'legible', "
            "'alta', 'falso', 'falso', 'clasificacion@1', ?, ?)",
            (documento_id, momento, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO clasificaciones_documento "
                "(documento_id, legajo_id, tipo, calidad, confianza, proveedor, modelo, "
                "version_prompt, creado_en, actualizado_en) VALUES (?, 'legajo-1', 'otro', "
                "'borroso', 'baja', 'falso', 'falso', 'clasificacion@1', ?, ?)",
                (documento_id, momento, momento),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO uso_proveedor "
                "(legajo_id, paso, proveedor, modelo, version_prompt, tokens_entrada, "
                "tokens_salida, costo_estimado_usd, latencia_ms, creado_en) "
                "VALUES ('legajo-1', 'clasificacion', 'falso', 'falso', 'clasificacion@1', "
                "-1, 0, '0', 0, ?)",
                (momento,),
            )


def test_migracion_0004_impone_unicidad_de_campo_por_documento_y_claves_de_cache(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    sha = "a" * 64

    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos "
            "(id, estado, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en) "
            "VALUES ('legajo-1', 'ingresado', 'operador-demo', ?, '2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO documentos "
            "(legajo_id, nombre_original, tamano, sha256, tipo_archivo, paginas, creado_en) "
            "VALUES ('legajo-1', 'a.pdf', 10, ?, 'pdf', 1, ?)",
            (sha, momento),
        )
        documento_id = int(
            con.execute("SELECT id FROM documentos WHERE legajo_id = 'legajo-1'").fetchone()[0]
        )
        con.execute(
            "INSERT INTO campos_extraidos "
            "(legajo_id, documento_id, campo, valor, confianza, origen, causa_baja, "
            "candidatos_json, evidencia_json, creado_en, actualizado_en) "
            "VALUES ('legajo-1', ?, 'numero_dni', '34508525', 'alta', 'proveedor', NULL, "
            "NULL, NULL, ?, ?)",
            (documento_id, momento, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO campos_extraidos "
                "(legajo_id, documento_id, campo, valor, confianza, origen, causa_baja, "
                "candidatos_json, evidencia_json, creado_en, actualizado_en) "
                "VALUES ('legajo-1', ?, 'numero_dni', '12345678', 'alta', 'proveedor', NULL, "
                "NULL, NULL, ?, ?)",
                (documento_id, momento, momento),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO campos_extraidos "
                "(legajo_id, documento_id, campo, valor, confianza, origen, causa_baja, "
                "candidatos_json, evidencia_json, creado_en, actualizado_en) "
                "VALUES ('legajo-1', ?, 'apellidos', 'X', 'imposible', 'proveedor', NULL, "
                "NULL, NULL, ?, ?)",
                (documento_id, momento, momento),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO campos_extraidos "
                "(legajo_id, documento_id, campo, valor, confianza, origen, causa_baja, "
                "candidatos_json, evidencia_json, creado_en, actualizado_en) "
                "VALUES ('legajo-1', ?, 'nombres', 'X', 'baja', 'proveedor', 'otra_causa', "
                "NULL, NULL, ?, ?)",
                (documento_id, momento, momento),
            )
        con.execute(
            "INSERT INTO cache_extraccion "
            "(sha256, tipo, proveedor, modelo, version_prompt, propuesta_json, uso_json, "
            "creado_en) "
            "VALUES (?, 'dni', 'falso', 'falso', 'extraccion@1', '{}', '{}', ?)",
            (sha, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO cache_extraccion "
                "(sha256, tipo, proveedor, modelo, version_prompt, propuesta_json, uso_json, "
                "creado_en) VALUES (?, 'dni', 'falso', 'falso', 'extraccion@1', '{}', '{}', ?)",
                (sha, momento),
            )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO cache_extraccion "
                "(sha256, tipo, proveedor, modelo, version_prompt, propuesta_json, uso_json, "
                "creado_en) VALUES (?, 'pasaporte', 'falso', 'falso', 'extraccion@1', '{}', "
                "'{}', ?)",
                (sha, momento),
            )
        con.execute(
            "INSERT INTO cache_ocr (sha256, motor, version, paginas_json, creado_en) "
            "VALUES (?, 'falso', 'falso@1', '{}', ?)",
            (sha, momento),
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO cache_ocr (sha256, motor, version, paginas_json, creado_en) "
                "VALUES (?, 'falso', 'falso@1', '{}', ?)",
                (sha, momento),
            )


def test_ping_false_sin_migraciones_y_no_crea_el_archivo(tmp_path: Path) -> None:
    ruta = tmp_path / "vacia.db"
    db = crear_base_datos(url_sqlite(ruta))
    assert db.ping() is False
    assert not ruta.exists()


def test_ping_false_con_archivo_corrupto_y_migrar_falla(tmp_path: Path) -> None:
    ruta = tmp_path / "corrupta.db"
    ruta.write_bytes(b"esto no es una base sqlite " * 50)
    db = crear_base_datos(url_sqlite(ruta))

    assert db.ping() is False
    with pytest.raises(sqlite3.DatabaseError):
        db.aplicar_migraciones()


def test_migrar_falla_si_el_directorio_de_la_base_no_es_utilizable(tmp_path: Path) -> None:
    archivo = tmp_path / "archivo"
    archivo.write_text("no soy un directorio", encoding="utf-8")
    db = crear_base_datos(url_sqlite(archivo / "docagent.db"))

    assert db.ping() is False
    with pytest.raises(OSError):
        db.aplicar_migraciones()


def test_detecta_migracion_aplicada_alterada(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    db.aplicar_migraciones()

    with db.transaccion() as con:
        con.execute("UPDATE migraciones SET sha256 = ? WHERE version = 1", ("0" * 64,))

    with pytest.raises(ErrorMigracion):
        db.aplicar_migraciones()


def test_detecta_version_aplicada_desconocida(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    db.aplicar_migraciones()

    with db.transaccion() as con:
        con.execute(
            "INSERT INTO migraciones (version, nombre, sha256, aplicada_en) "
            "VALUES (999, 'futura', ?, '2026-01-01T00:00:00.000000Z')",
            ("a" * 64,),
        )

    with pytest.raises(ErrorMigracion):
        db.aplicar_migraciones()


def _crear_tabla_de_prueba(db: BaseDatos) -> None:
    with db.conexion() as con:
        con.execute("CREATE TABLE prueba (x INTEGER NOT NULL)")


def _valores(db: BaseDatos) -> list[int]:
    with db.conexion() as con:
        return [int(fila["x"]) for fila in con.execute("SELECT x FROM prueba ORDER BY x")]


def test_transaccion_confirma_si_no_hay_error(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)

    with db.transaccion() as con:
        con.execute("INSERT INTO prueba (x) VALUES (7)")

    assert _valores(db) == [7]


def test_transaccion_revierte_todo_si_falla(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)

    with pytest.raises(RuntimeError, match="fallo simulado"), db.transaccion() as con:
        con.execute("INSERT INTO prueba (x) VALUES (1)")
        con.execute("INSERT INTO prueba (x) VALUES (2)")
        raise RuntimeError("fallo simulado")

    assert _valores(db) == []


def test_transaccion_anidada_confirma_junto_con_la_externa(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)

    with db.transaccion() as con:
        con.execute("INSERT INTO prueba (x) VALUES (1)")
        with db.transaccion() as interna:
            interna.execute("INSERT INTO prueba (x) VALUES (2)")

    assert _valores(db) == [1, 2]


def test_transaccion_anidada_se_revierte_si_falla_la_externa(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)

    with (
        pytest.raises(RuntimeError, match="fallo externo"),
        db.transaccion() as con,
    ):
        con.execute("INSERT INTO prueba (x) VALUES (1)")
        with db.transaccion() as interna:
            interna.execute("INSERT INTO prueba (x) VALUES (2)")
        raise RuntimeError("fallo externo")

    assert _valores(db) == []


def test_lectura_ve_datos_confirmados_y_revierte_escrituras_al_salir(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)
    with db.transaccion() as con:
        con.execute("INSERT INTO prueba (x) VALUES (1)")

    with db.lectura() as con:
        assert int(con.execute("SELECT COUNT(*) FROM prueba").fetchone()[0]) == 1
        con.execute("INSERT INTO prueba (x) VALUES (99)")

    assert _valores(db) == [1]


def test_fallo_de_transaccion_anidada_no_revierte_la_externa_si_se_maneja(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "docagent.db"))
    _crear_tabla_de_prueba(db)

    with db.transaccion() as con:
        con.execute("INSERT INTO prueba (x) VALUES (1)")
        with (
            pytest.raises(RuntimeError, match="fallo interno"),
            db.transaccion() as interna,
        ):
            interna.execute("INSERT INTO prueba (x) VALUES (2)")
            raise RuntimeError("fallo interno")
        con.execute("INSERT INTO prueba (x) VALUES (3)")

    assert _valores(db) == [1, 3]


def test_migracion_0006_resoluciones_humanas_valida_accion_motivo_y_fk(tmp_path: Path) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'requiere_revision', "
            "'operador-demo', ?, '2026-07-18', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO resoluciones_humanas (legajo_id, accion, motivo, operador, "
            "creado_en) VALUES ('legajo-1', 'rechazo', 'Motivo válido', 'operador-demo', ?)",
            (momento,),
        )
        for accion, motivo, legajo in (
            ("aprobar", "Motivo", "legajo-1"),
            ("rechazo", "   ", "legajo-1"),
            ("rechazo", "Motivo", "legajo-inexistente"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(
                    "INSERT INTO resoluciones_humanas (legajo_id, accion, motivo, operador, "
                    "creado_en) VALUES (?, ?, ?, 'operador-demo', ?)",
                    (legajo, accion, motivo, momento),
                )
    with db.lectura() as con:
        filas = con.execute(
            "SELECT accion, motivo, operador FROM resoluciones_humanas"
        ).fetchall()
    assert [(str(f[0]), str(f[1]), str(f[2])) for f in filas] == [
        ("rechazo", "Motivo válido", "operador-demo")
    ]


def test_migracion_0010_agrega_operador_a_documentos_y_hace_backfill(
    tmp_path: Path,
) -> None:
    from docagent.db.migraciones import aplicar_migraciones, descubrir_migraciones

    (tmp_path / "var").mkdir()
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    todas = descubrir_migraciones()
    hasta_0009 = [migracion for migracion in todas if migracion.version <= 9]
    with db.conexion() as con:
        aplicar_migraciones(con, migraciones=hasta_0009)
    momento = "2026-03-10T09:30:00.000000Z"
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'ingresado', 'operador-historico', "
            "?, '2026-03-10', ?, ?)",
            (momento, momento, momento),
        )
        con.execute(
            "INSERT INTO documentos (legajo_id, nombre_original, tamano, sha256, "
            "tipo_archivo, paginas, creado_en) VALUES ('legajo-1', 'a.pdf', 10, ?, 'pdf', 1, ?)",
            ("a" * 64, momento),
        )
    assert db.aplicar_migraciones() == [10]
    with db.lectura() as con:
        fila = con.execute(
            "SELECT operador FROM documentos WHERE legajo_id = 'legajo-1'"
        ).fetchone()
    assert fila is not None and str(fila["operador"]) == "operador-historico"


def test_migracion_0008_contratos_generados_unicos_inmutables_y_con_checks(
    tmp_path: Path,
) -> None:
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    momento = "2026-03-10T09:30:00.000000Z"
    sha_a = "a" * 64
    sha_b = "b" * 64
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos (id, estado, operador, fecha_recepcion, fecha_referencia, "
            "creado_en, actualizado_en) VALUES ('legajo-1', 'aprobado', 'operador-demo', ?, "
            "'2026-07-18', ?, ?)",
            (momento, momento, momento),
        )
        # La tabla pasos de 0003 ya admite el Paso 'generacion' sin editar 0003.
        con.execute(
            "INSERT INTO pasos (legajo_id, paso, estado, version_paso, hash_entradas, "
            "intento, iniciado_en, terminado_en, creado_en, actualizado_en) "
            "VALUES ('legajo-1', 'generacion', 'completado', 'generacion@1', ?, 1, ?, ?, ?, ?)",
            (sha_a, momento, momento, momento, momento),
        )
        con.execute(
            "INSERT INTO contratos_generados (legajo_id, version, plantilla, snapshot_version, "
            "snapshot_hash, docx_sha256, pdf_sha256, generado_por, generado_en, creado_en) "
            "VALUES ('legajo-1', 1, 'contrato_locacion@1', 1, ?, ?, ?, 'operador-demo', ?, ?)",
            (sha_a, sha_b, sha_a, momento, momento),
        )
        invalidos: list[tuple[str, tuple[object, ...]]] = [
            (
                "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
                "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
                "generado_en, creado_en) VALUES ('legajo-1', 1, 'contrato_locacion@1', 1, ?, "
                "?, ?, 'operador-demo', ?, ?)",
                (sha_a, sha_b, sha_a, momento, momento),
            ),
            (
                "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
                "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
                "generado_en, creado_en) VALUES ('legajo-1', 0, 'contrato_locacion@1', 1, ?, "
                "?, ?, 'operador-demo', ?, ?)",
                (sha_a, sha_b, sha_a, momento, momento),
            ),
            (
                "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
                "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
                "generado_en, creado_en) VALUES ('legajo-1', 2, 'contrato_locacion@1', 1, 'corto', "
                "?, ?, 'operador-demo', ?, ?)",
                (sha_b, sha_a, momento, momento),
            ),
            (
                "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
                "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
                "generado_en, creado_en) VALUES ('legajo-1', 2, 'contrato_locacion@1', 1, ?, "
                "?, ?, '   ', ?, ?)",
                (sha_a, sha_b, sha_a, momento, momento),
            ),
            (
                "INSERT INTO contratos_generados (legajo_id, version, plantilla, "
                "snapshot_version, snapshot_hash, docx_sha256, pdf_sha256, generado_por, "
                "generado_en, creado_en) VALUES ('legajo-inexistente', 1, 'contrato_locacion@1', "
                "1, ?, ?, ?, 'operador-demo', ?, ?)",
                (sha_a, sha_b, sha_a, momento, momento),
            ),
        ]
        for sql, parametros in invalidos:
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql, parametros)
        with pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"):
            con.execute(
                "UPDATE contratos_generados SET docx_sha256 = ? WHERE legajo_id = 'legajo-1'",
                (sha_b,),
            )
        with pytest.raises(sqlite3.IntegrityError, match=r"inmutable|prohibido"):
            con.execute("DELETE FROM contratos_generados WHERE legajo_id = 'legajo-1'")
    with db.lectura() as con:
        filas = con.execute(
            "SELECT version, plantilla, snapshot_version, snapshot_hash, docx_sha256, "
            "pdf_sha256, generado_por FROM contratos_generados WHERE legajo_id = 'legajo-1'"
        ).fetchall()
        pasos = con.execute(
            "SELECT paso, estado FROM pasos WHERE legajo_id = 'legajo-1' AND paso = 'generacion'"
        ).fetchall()
    assert [tuple(fila) for fila in filas] == [
        (1, "contrato_locacion@1", 1, sha_a, sha_b, sha_a, "operador-demo")
    ]
    assert [tuple(fila) for fila in pasos] == [("generacion", "completado")]
