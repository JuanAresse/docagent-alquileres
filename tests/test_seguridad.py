"""Saneo de errores en bordes CLI/API: sin credenciales ni mensajes crudos de drivers."""

from __future__ import annotations

from docagent.dominio import ErrorConflicto
from docagent.seguridad import describir_error_seguro, redactar_credenciales


class _ErrorDriverConUrl(Exception):
    codigo = "driver_x"


def test_describir_error_seguro_no_expone_mensaje_de_driver_ni_urls() -> None:
    marcador = "SECRETO_MARCADOR"
    exc = RuntimeError(
        f'invalid percent-encoded token: "{marcador}%ZZ" '
        f"postgresql://usuario:{marcador}@db:5432/docagent"
    )

    descripcion = describir_error_seguro(exc, secretos=(marcador,))

    assert descripcion == "RuntimeError"
    assert marcador not in descripcion
    assert "postgresql://" not in descripcion


def test_describir_error_seguro_conserva_codigo_corto_estable() -> None:
    exc = _ErrorDriverConUrl("fallo crudo con SECRETO_MARCADOR")

    assert describir_error_seguro(exc) == "_ErrorDriverConUrl [driver_x]"


def test_describir_error_de_dominio_redacta_secretos_y_userinfo() -> None:
    exc = ErrorConflicto(
        "Fallo con postgresql://usuario:clave@db/base password=abc",
        codigo="reverificacion_requiere_ledger",
    )

    descripcion = describir_error_seguro(exc, secretos=("clave",))

    assert "ErrorConflicto [reverificacion_requiere_ledger]" in descripcion
    assert "usuario" not in descripcion
    assert "clave" not in descripcion
    assert "abc" not in descripcion


def test_redactar_credenciales_reemplaza_secretos_y_userinfo() -> None:
    texto = redactar_credenciales(
        "url postgresql://usuario:clave@db:5432/base token=abc", ("clave",)
    )

    assert "usuario" not in texto
    assert "clave" not in texto
    assert "abc" not in texto
    assert "***" in texto
