"""Persistencia de Hallazgos, Excepciones por intento y waivers (migración 0005)."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import url_sqlite
from docagent.db import crear_base_datos
from docagent.dominio import (
    ErrorConflicto,
    ErrorNoEncontrado,
    ErrorValidacionDominio,
    EstadoExcepcion,
    OrigenHallazgo,
    ResultadoHallazgo,
)
from docagent.verificacion.modelos import (
    Excepcion,
    Hallazgo,
    Referencia,
    Waiver,
    canonicalizar_referencias,
    clave_referencias,
)
from docagent.verificacion.repositorio import (
    crear_waiver,
    obtener_excepciones,
    obtener_excepciones_abiertas,
    obtener_hallazgos,
    obtener_hallazgos_ultimo_intento,
    obtener_waivers,
    obtener_waivers_activos,
    registrar_pasada,
)

MOMENTO_1 = "2026-07-18T10:00:00.000000Z"
MOMENTO_2 = "2026-07-18T10:05:00.000000Z"
MOMENTO_3 = "2026-07-18T10:10:00.000000Z"
MOMENTO_4 = "2026-07-18T10:15:00.000000Z"


def _db(tmp_path: Path):
    db = crear_base_datos(url_sqlite(tmp_path / "var" / "docagent.db"))
    db.aplicar_migraciones()
    return db


def _crear_legajo(db, legajo_id: str = "legajo-1") -> str:
    with db.transaccion() as con:
        con.execute(
            "INSERT INTO legajos "
            "(id, estado, operador, fecha_recepcion, fecha_referencia, creado_en, actualizado_en) "
            "VALUES (?, 'requiere_revision', 'operador-demo', ?, '2026-07-18', ?, ?)",
            (legajo_id, MOMENTO_1, MOMENTO_1, MOMENTO_1),
        )
    return legajo_id


def _hallazgo(
    regla_id: str,
    resultado: ResultadoHallazgo,
    referencias: list[Referencia] | None = None,
    *,
    waiver_aplicado: bool = False,
    explicacion: str = "Explicación sintética de prueba.",
    valores: dict[str, object] | None = None,
) -> Hallazgo:
    return Hallazgo(
        regla_id=regla_id,
        version_reglas="reglas@1",
        resultado=resultado,
        explicacion=explicacion,
        referencias=canonicalizar_referencias(referencias or []),
        valores_comparados=valores if valores is not None else {"detalle": regla_id},
        waiver_aplicado=waiver_aplicado,
        origen=(
            OrigenHallazgo.CLASIFICACION
            if regla_id.startswith("C")
            else OrigenHallazgo.VERIFICACION
        ),
    )


def test_registrar_pasada_persiste_todos_los_hallazgos_y_abre_excepciones_no_conformes(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    refs_r06 = [
        Referencia(documento_id=2, campo="ingreso_neto"),
        Referencia(documento_id=3, campo="monto_alquiler"),
    ]
    hallazgos = [
        _hallazgo("R01_paquete_completo", ResultadoHallazgo.CONFORME),
        _hallazgo(
            "R06_ingreso_minimo",
            ResultadoHallazgo.DISCREPANCIA,
            refs_r06,
            explicacion="Ingreso insuficiente.",
            valores={"ingreso_neto": "100", "monto_alquiler": "50"},
        ),
        _hallazgo(
            "R02_cuil_valido",
            ResultadoHallazgo.NO_VERIFICABLE,
            [Referencia(documento_id=2, campo="trabajador_cuil")],
        ),
        _hallazgo(
            "C02_calidad_no_legible",
            ResultadoHallazgo.DISCREPANCIA,
            [Referencia(documento_id=1)],
        ),
        _hallazgo(
            "R04_nombre_coherente",
            ResultadoHallazgo.CONFORME,
            [Referencia(documento_id=2, campo="trabajador_nombre")],
            waiver_aplicado=True,
        ),
    ]

    pasada = registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=1,
        version_reglas="reglas@1",
        hallazgos=hallazgos,
        momento_txt=MOMENTO_1,
    )

    assert [h.id for h in pasada.hallazgos] == list(range(1, 6))
    assert all(h.legajo_id == legajo_id and h.intento == 1 for h in pasada.hallazgos)
    assert [h.resultado for h in pasada.hallazgos] == [
        ResultadoHallazgo.CONFORME,
        ResultadoHallazgo.DISCREPANCIA,
        ResultadoHallazgo.NO_VERIFICABLE,
        ResultadoHallazgo.DISCREPANCIA,
        ResultadoHallazgo.CONFORME,
    ]
    assert pasada.hallazgos[4].waiver_aplicado is True
    assert pasada.hallazgos[1].referencias == canonicalizar_referencias(refs_r06)
    assert pasada.hallazgos[1].valores_comparados == {
        "ingreso_neto": "100",
        "monto_alquiler": "50",
    }
    assert [e.regla_id for e in pasada.excepciones] == [
        "R06_ingreso_minimo",
        "R02_cuil_valido",
        "C02_calidad_no_legible",
    ]
    assert all(e.estado is EstadoExcepcion.ABIERTA for e in pasada.excepciones)
    assert all(e.intento == 1 for e in pasada.excepciones)
    assert pasada.excepciones_superadas == 0
    assert [e.hallazgo_id for e in pasada.excepciones] == [2, 3, 4]
    assert pasada.excepciones[0].explicacion == "Ingreso insuficiente."
    assert pasada.excepciones[0].valores_comparados == {
        "ingreso_neto": "100",
        "monto_alquiler": "50",
    }
    assert pasada.excepciones[0].referencias == canonicalizar_referencias(refs_r06)

    ultimo = obtener_hallazgos_ultimo_intento(db, legajo_id)
    assert [h.id for h in ultimo] == [1, 2, 3, 4, 5]
    abiertas = obtener_excepciones_abiertas(db, legajo_id)
    assert [e.regla_id for e in abiertas] == [
        "R06_ingreso_minimo",
        "R02_cuil_valido",
        "C02_calidad_no_legible",
    ]
    assert obtener_excepciones(db, legajo_id) == abiertas


def test_nueva_pasada_supera_abiertas_previas_conserva_historial_y_abre_las_nuevas(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=1,
        version_reglas="reglas@1",
        hallazgos=[
            _hallazgo("R06_ingreso_minimo", ResultadoHallazgo.DISCREPANCIA),
            _hallazgo("R02_cuil_valido", ResultadoHallazgo.NO_VERIFICABLE),
            _hallazgo("C02_calidad_no_legible", ResultadoHallazgo.DISCREPANCIA),
        ],
        momento_txt=MOMENTO_1,
    )

    segunda = registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=2,
        version_reglas="reglas@1",
        hallazgos=[
            _hallazgo("R06_ingreso_minimo", ResultadoHallazgo.CONFORME, waiver_aplicado=True),
            _hallazgo("R02_cuil_valido", ResultadoHallazgo.NO_VERIFICABLE),
            _hallazgo("C02_calidad_no_legible", ResultadoHallazgo.CONFORME),
        ],
        momento_txt=MOMENTO_2,
    )

    assert segunda.excepciones_superadas == 3
    assert [e.regla_id for e in segunda.excepciones] == ["R02_cuil_valido"]
    assert segunda.excepciones[0].intento == 2

    abiertas = obtener_excepciones_abiertas(db, legajo_id)
    assert [e.regla_id for e in abiertas] == ["R02_cuil_valido"]
    assert abiertas[0].intento == 2
    assert abiertas[0].estado is EstadoExcepcion.ABIERTA

    historial = obtener_excepciones(db, legajo_id)
    assert len(historial) == 4
    assert [e.intento for e in historial] == [1, 1, 1, 2]
    assert [e.estado for e in historial] == [
        EstadoExcepcion.SUPERADA,
        EstadoExcepcion.SUPERADA,
        EstadoExcepcion.SUPERADA,
        EstadoExcepcion.ABIERTA,
    ]
    assert historial[0].explicacion == "Explicación sintética de prueba."
    assert historial[0].valores_comparados == {"detalle": "R06_ingreso_minimo"}
    assert historial[0].actualizado_en.isoformat().startswith("2026-07-18T10:05:00")

    assert len(obtener_hallazgos(db, legajo_id)) == 6
    assert len(obtener_hallazgos(db, legajo_id, intento=1)) == 3
    assert len(obtener_hallazgos(db, legajo_id, intento=2)) == 3
    ultimo = obtener_hallazgos_ultimo_intento(db, legajo_id)
    assert [h.regla_id for h in ultimo] == [
        "R06_ingreso_minimo",
        "R02_cuil_valido",
        "C02_calidad_no_legible",
    ]
    assert all(h.intento == 2 for h in ultimo)
    assert ultimo[0].waiver_aplicado is True


def test_excepcion_resuelta_se_conserva_como_historial_y_no_se_supera(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=1,
        version_reglas="reglas@1",
        hallazgos=[
            _hallazgo("R06_ingreso_minimo", ResultadoHallazgo.DISCREPANCIA),
            _hallazgo("R02_cuil_valido", ResultadoHallazgo.NO_VERIFICABLE),
        ],
        momento_txt=MOMENTO_1,
    )
    # El ticket 06 resolverá la Excepción y marcará su estado como resuelta.
    abiertas = obtener_excepciones_abiertas(db, legajo_id)
    with db.transaccion() as con:
        con.execute(
            "UPDATE excepciones SET estado = 'resuelta', actualizado_en = ? WHERE id = ?",
            (MOMENTO_2, abiertas[0].id),
        )

    tercera = registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=2,
        version_reglas="reglas@1",
        hallazgos=[
            _hallazgo("R06_ingreso_minimo", ResultadoHallazgo.CONFORME),
            _hallazgo("R02_cuil_valido", ResultadoHallazgo.CONFORME),
        ],
        momento_txt=MOMENTO_3,
    )
    assert tercera.excepciones == []
    assert tercera.excepciones_superadas == 1
    assert obtener_excepciones_abiertas(db, legajo_id) == []
    historial = obtener_excepciones(db, legajo_id)
    assert [e.estado for e in historial] == [
        EstadoExcepcion.RESUELTA,
        EstadoExcepcion.SUPERADA,
    ]
    assert historial[0].id == abiertas[0].id

    cuarta = registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=3,
        version_reglas="reglas@1",
        hallazgos=[_hallazgo("R02_cuil_valido", ResultadoHallazgo.NO_VERIFICABLE)],
        momento_txt=MOMENTO_4,
    )
    assert cuarta.excepciones_superadas == 0
    assert [e.regla_id for e in cuarta.excepciones] == ["R02_cuil_valido"]
    assert [e.estado for e in obtener_excepciones(db, legajo_id)] == [
        EstadoExcepcion.RESUELTA,
        EstadoExcepcion.SUPERADA,
        EstadoExcepcion.ABIERTA,
    ]


def test_intento_duplicado_o_incoherente_no_modifica_nada(tmp_path: Path) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    registrar_pasada(
        db,
        legajo_id=legajo_id,
        intento=1,
        version_reglas="reglas@1",
        hallazgos=[_hallazgo("R06_ingreso_minimo", ResultadoHallazgo.DISCREPANCIA)],
        momento_txt=MOMENTO_1,
    )

    with pytest.raises(ErrorConflicto) as exc_duplicado:
        registrar_pasada(
            db,
            legajo_id=legajo_id,
            intento=1,
            version_reglas="reglas@1",
            hallazgos=[_hallazgo("R02_cuil_valido", ResultadoHallazgo.DISCREPANCIA)],
            momento_txt=MOMENTO_2,
        )
    assert exc_duplicado.value.codigo == "intento_verificacion_duplicado"
    assert len(obtener_hallazgos(db, legajo_id)) == 1
    assert [e.estado for e in obtener_excepciones(db, legajo_id)] == [
        EstadoExcepcion.ABIERTA
    ]
    assert len(obtener_excepciones_abiertas(db, legajo_id)) == 1

    with pytest.raises(ErrorValidacionDominio) as exc_version:
        registrar_pasada(
            db,
            legajo_id=legajo_id,
            intento=2,
            version_reglas="reglas@2",
            hallazgos=[_hallazgo("R02_cuil_valido", ResultadoHallazgo.CONFORME)],
            momento_txt=MOMENTO_2,
        )
    assert exc_version.value.codigo == "version_reglas_incoherente"
    assert [e.estado for e in obtener_excepciones(db, legajo_id)] == [
        EstadoExcepcion.ABIERTA
    ]

    with pytest.raises(ErrorValidacionDominio) as exc_intento:
        registrar_pasada(
            db,
            legajo_id=legajo_id,
            intento=0,
            version_reglas="reglas@1",
            hallazgos=[_hallazgo("R02_cuil_valido", ResultadoHallazgo.CONFORME)],
            momento_txt=MOMENTO_2,
        )
    assert exc_intento.value.codigo == "intento_invalido"
    assert len(obtener_hallazgos(db, legajo_id)) == 1


def test_crear_waiver_canonicaliza_referencias_y_se_lee_como_activo(tmp_path: Path) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    refs = [
        Referencia(documento_id=3, campo="monto_alquiler"),
        Referencia(documento_id=2, campo="ingreso_neto"),
        Referencia(documento_id=2, campo="ingreso_neto"),
    ]

    waiver = crear_waiver(
        db,
        legajo_id=legajo_id,
        regla_id="R06_ingreso_minimo",
        referencias=refs,
        motivo="  Ingreso respaldado por garante  ",
        operador="operador-demo",
        momento_txt=MOMENTO_1,
    )

    canon = canonicalizar_referencias(
        [
            Referencia(documento_id=2, campo="ingreso_neto"),
            Referencia(documento_id=3, campo="monto_alquiler"),
        ]
    )
    assert isinstance(waiver, Waiver)
    assert waiver.id == 1
    assert waiver.legajo_id == legajo_id
    assert waiver.regla_id == "R06_ingreso_minimo"
    assert waiver.referencias == canon
    assert waiver.clave_referencias == clave_referencias(canon)
    assert waiver.motivo == "Ingreso respaldado por garante"
    assert waiver.operador == "operador-demo"

    activos = obtener_waivers_activos(db, legajo_id)
    assert len(activos) == 1
    assert activos[0].regla_id == "R06_ingreso_minimo"
    assert activos[0].referencias == canon
    assert obtener_waivers(db, legajo_id) == [waiver]


def test_crear_waiver_rechaza_reglas_sin_waiver_duplicados_y_datos_invalidos(
    tmp_path: Path,
) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    refs = [Referencia(documento_id=3, campo="moneda")]

    for regla in ("R01_paquete_completo", "R10_confianza_minima", "R11_campo_requerido_faltante"):
        with pytest.raises(ErrorValidacionDominio) as exc:
            crear_waiver(
                db,
                legajo_id=legajo_id,
                regla_id=regla,
                referencias=refs,
                motivo="No debería permitirse",
                operador="operador-demo",
                momento_txt=MOMENTO_1,
            )
        assert exc.value.codigo == "regla_sin_waiver"

    with pytest.raises(ErrorValidacionDominio) as exc_desconocida:
        crear_waiver(
            db,
            legajo_id=legajo_id,
            regla_id="R99_inexistente",
            referencias=refs,
            motivo="Motivo",
            operador="operador-demo",
            momento_txt=MOMENTO_1,
        )
    assert exc_desconocida.value.codigo == "regla_desconocida"

    for kwargs, codigo in (
        ({"referencias": [], "motivo": "Motivo"}, "referencias_obligatorias"),
        ({"referencias": refs, "motivo": "   "}, "motivo_obligatorio"),
        (
            {"referencias": refs, "motivo": "Motivo", "operador": "  "},
            "operador_obligatorio",
        ),
    ):
        parametros: dict[str, object] = {
            "legajo_id": legajo_id,
            "regla_id": "R06_ingreso_minimo",
            "operador": "operador-demo",
            "momento_txt": MOMENTO_1,
            **kwargs,
        }
        with pytest.raises(ErrorValidacionDominio) as exc_invalido:
            crear_waiver(db, **parametros)  # type: ignore[arg-type]
        assert exc_invalido.value.codigo == codigo

    with pytest.raises(ErrorNoEncontrado) as exc_legajo:
        crear_waiver(
            db,
            legajo_id="no-existe",
            regla_id="R06_ingreso_minimo",
            referencias=refs,
            motivo="Motivo",
            operador="operador-demo",
            momento_txt=MOMENTO_1,
        )
    assert exc_legajo.value.codigo == "legajo_no_encontrado"

    primero = crear_waiver(
        db,
        legajo_id=legajo_id,
        regla_id="R06_ingreso_minimo",
        referencias=refs,
        motivo="Motivo",
        operador="operador-demo",
        momento_txt=MOMENTO_1,
    )
    with pytest.raises(ErrorConflicto) as exc_duplicado:
        crear_waiver(
            db,
            legajo_id=legajo_id,
            regla_id="R06_ingreso_minimo",
            referencias=list(reversed(refs)) + refs,
            motivo="Otro motivo",
            operador="operador-demo",
            momento_txt=MOMENTO_2,
        )
    assert exc_duplicado.value.codigo == "waiver_duplicado"
    assert obtener_waivers(db, legajo_id) == [primero]

    # La misma regla y referencias en otro Legajo es un waiver distinto.
    otro_legajo = _crear_legajo(db, "legajo-2")
    segundo = crear_waiver(
        db,
        legajo_id=otro_legajo,
        regla_id="R06_ingreso_minimo",
        referencias=refs,
        motivo="Motivo",
        operador="operador-demo",
        momento_txt=MOMENTO_2,
    )
    assert segundo.id != primero.id
    assert obtener_waivers(db, otro_legajo) == [segundo]


def test_funciones_de_lectura_sin_datos_devuelven_listas_vacias(tmp_path: Path) -> None:
    db = _db(tmp_path)
    legajo_id = _crear_legajo(db)
    assert obtener_hallazgos(db, legajo_id) == []
    assert obtener_hallazgos_ultimo_intento(db, legajo_id) == []
    assert obtener_excepciones(db, legajo_id) == []
    assert obtener_excepciones_abiertas(db, legajo_id) == []
    assert obtener_waivers(db, legajo_id) == []
    assert obtener_waivers_activos(db, legajo_id) == []
    assert not isinstance(obtener_excepciones(db, legajo_id), Excepcion)
