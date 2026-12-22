"""Backoff exponencial con Full Jitter y piso Retry-After (funciones puras)."""

from __future__ import annotations

import random
from datetime import UTC, datetime

import pytest

from docagent.durable.reintentos import (
    PoliticaReintentos,
    calcular_delay_reintento,
    calcular_disponible_en,
)


def test_full_jitter_usa_cota_exponencial_y_tope() -> None:
    maximo = lambda a, b: b  # noqa: E731 - azar inyectado determinista
    assert calcular_delay_reintento(1, base_segundos=1, tope_segundos=60, uniform=maximo) == 1
    assert calcular_delay_reintento(2, base_segundos=1, tope_segundos=60, uniform=maximo) == 2
    assert calcular_delay_reintento(3, base_segundos=1, tope_segundos=60, uniform=maximo) == 4
    assert calcular_delay_reintento(4, base_segundos=1, tope_segundos=5, uniform=maximo) == 5


def test_full_jitter_con_azar_cero_y_punto_medio() -> None:
    minimo = lambda a, b: a  # noqa: E731
    medio = lambda a, b: (a + b) / 2  # noqa: E731
    assert calcular_delay_reintento(3, base_segundos=2, tope_segundos=60, uniform=minimo) == 0
    assert (
        calcular_delay_reintento(3, base_segundos=2, tope_segundos=60, uniform=medio) == 4
    )
    assert (
        calcular_delay_reintento(5, base_segundos=2, tope_segundos=10, uniform=medio) == 5
    )


def test_retry_after_actua_como_piso_dentro_del_tope() -> None:
    minimo = lambda a, b: a  # noqa: E731
    maximo = lambda a, b: b  # noqa: E731
    assert (
        calcular_delay_reintento(
            1,
            base_segundos=1,
            tope_segundos=10,
            uniform=minimo,
            retry_after_segundos=3,
        )
        == 3
    )
    assert (
        calcular_delay_reintento(
            1,
            base_segundos=1,
            tope_segundos=10,
            uniform=maximo,
            retry_after_segundos=0.5,
        )
        == 1
    )
    assert (
        calcular_delay_reintento(
            3,
            base_segundos=1,
            tope_segundos=10,
            uniform=maximo,
            retry_after_segundos=2,
        )
        == 4
    )
    assert (
        calcular_delay_reintento(
            1,
            base_segundos=1,
            tope_segundos=10,
            uniform=minimo,
            retry_after_segundos=99,
        )
        == 10
    )
    assert (
        calcular_delay_reintento(
            1,
            base_segundos=1,
            tope_segundos=10,
            uniform=minimo,
            retry_after_segundos=-5,
        )
        == 0
    )


def test_azar_sembrado_es_determinista_y_respeta_la_cota() -> None:
    rng_a = random.Random(20261222)
    rng_b = random.Random(20261222)
    delays_a = [
        calcular_delay_reintento(
            intento,
            base_segundos=0.5,
            tope_segundos=4,
            uniform=rng_a.uniform,
        )
        for intento in range(1, 6)
    ]
    delays_b = [
        calcular_delay_reintento(
            intento,
            base_segundos=0.5,
            tope_segundos=4,
            uniform=rng_b.uniform,
        )
        for intento in range(1, 6)
    ]
    assert delays_a == delays_b
    assert all(0 <= delay <= 4 for delay in delays_a)
    assert len(set(delays_a)) > 1


def test_disponible_en_suma_el_delay_al_reloj_inyectado() -> None:
    ahora = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    delay, disponible = calcular_disponible_en(
        ahora,
        1,
        base_segundos=10,
        tope_segundos=60,
        uniform=lambda a, b: b / 2,
        retry_after_segundos=None,
    )
    assert delay == 5
    assert disponible == datetime(2026, 12, 22, 12, 0, 5, tzinfo=UTC)

    _, disponible_piso = calcular_disponible_en(
        ahora,
        1,
        base_segundos=1,
        tope_segundos=60,
        uniform=lambda a, b: a,
        retry_after_segundos=7,
    )
    assert disponible_piso == datetime(2026, 12, 22, 12, 0, 7, tzinfo=UTC)


def test_validaciones_de_entrada() -> None:
    with pytest.raises(ValueError):
        calcular_delay_reintento(0, base_segundos=1, tope_segundos=60)
    with pytest.raises(ValueError):
        calcular_delay_reintento(1, base_segundos=0, tope_segundos=60)
    with pytest.raises(ValueError):
        calcular_delay_reintento(1, base_segundos=1, tope_segundos=-1)
    with pytest.raises(ValueError):
        PoliticaReintentos(max_intentos=0)
    with pytest.raises(ValueError):
        PoliticaReintentos(base_segundos=0)
    with pytest.raises(ValueError):
        PoliticaReintentos(tope_segundos=0)


def test_politica_reintentos_expone_delay_y_disponible() -> None:
    politica = PoliticaReintentos(
        max_intentos=3,
        base_segundos=2,
        tope_segundos=5,
        uniform=lambda a, b: b,
    )
    assert politica.delay(1) == 2
    assert politica.delay(2) == 4
    assert politica.delay(3) == 5
    assert politica.delay(1, retry_after_segundos=9) == 5
    ahora = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    assert politica.disponible_en(ahora, 2) == (
        4,
        datetime(2026, 12, 22, 12, 0, 4, tzinfo=UTC),
    )
