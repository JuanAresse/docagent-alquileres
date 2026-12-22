"""Configuración versionada del harness de durabilidad (ticket 21 P6)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from docagent.reloj import asegurar_utc

MOMENTO_FIJO = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
RELOJ_FIJO_ISO = "2026-12-22T12:00:00Z"
SEMILLA_HARNESS = 20261222
OPERADOR_HARNESS = "eval-operador"


@dataclass(frozen=True)
class ConfigHarness:
    """Parámetros explícitos con los que se ejecuta cada escenario."""

    n_escenarios: int = 3
    n_sigkill: int = 3
    repeticiones_benchmark: int = 3
    pases_warmup_benchmark: int = 1
    semilla: int = SEMILLA_HARNESS
    arriendo_segundos: float = 30.0
    heartbeat_segundos: float = 10.0
    espera_segundos: float = 60.0
    espera_intervalo_segundos: float = 0.005
    max_intentos_paso: int = 3
    backoff_base_segundos: float = 4.0
    backoff_tope_segundos: float = 60.0
    presupuesto_usd_legajo: str = "0.25"
    presupuesto_usd_corrida: str = "3.00"
    costo_sintetico_usd: str = "0.01"
    sigkill_arriendo_segundos: float = 2.0
    sigkill_heartbeat_segundos: float = 0.5
    sigkill_espera_maxima_segundos: float = 25.0
    benchmark_sondeo_segundos: float = 0.01
    benchmark_espera_intervalo_segundos: float = 0.01
    dataset_dir: str = "data/sintetico/v1"

    def __post_init__(self) -> None:
        for nombre in ("n_escenarios", "n_sigkill", "repeticiones_benchmark"):
            valor = getattr(self, nombre)
            if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
                raise ValueError(
                    f"{nombre} debe ser un entero mayor que cero (recibido {valor!r})."
                )
        warmup = self.pases_warmup_benchmark
        if isinstance(warmup, bool) or not isinstance(warmup, int) or warmup < 0:
            raise ValueError(
                "pases_warmup_benchmark debe ser un entero mayor o igual a cero "
                f"(recibido {warmup!r})."
            )

    def como_dict(self) -> dict[str, Any]:
        datos = asdict(self)
        datos["reloj_fijo"] = RELOJ_FIJO_ISO
        datos["uniform_azar"] = "punto_medio(a, b) = (a + b) / 2 (determinista)"
        datos["simulador_tasas"] = {
            "clasificacion": 0.0,
            "campo_omitido": 0.0,
            "valor_erroneo": 0.0,
            "ocr": 0.0,
        }
        return datos


def momento_fijo() -> datetime:
    return asegurar_utc(MOMENTO_FIJO)


__all__ = [
    "MOMENTO_FIJO",
    "OPERADOR_HARNESS",
    "RELOJ_FIJO_ISO",
    "SEMILLA_HARNESS",
    "ConfigHarness",
    "momento_fijo",
]
