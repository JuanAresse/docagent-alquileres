"""Compose P6 opcional: colector OTel perfilado y config versionada (ticket 20)."""

from __future__ import annotations

from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parents[1]


def test_compose_p6_incluye_colector_otel_opcional_con_imagen_fijada() -> None:
    compose = (RAIZ_REPO / "docker-compose.p6.yml").read_text(encoding="utf-8")
    assert "otel-collector:" in compose
    assert "otel/opentelemetry-collector-contrib:0.115.1" in compose
    assert 'profiles: ["observabilidad"]' in compose
    assert (
        "./deploy/otel-collector-config.yaml:/etc/otelcol-contrib/config.yaml:ro"
        in compose
    )
    assert "DOCAGENT_OTEL_HABILITADO: ${DOCAGENT_OTEL_HABILITADO:-false}" in compose
    assert (
        "DOCAGENT_OTEL_ENDPOINT: ${DOCAGENT_OTEL_ENDPOINT:-http://otel-collector:4318/v1/traces}"
        in compose
    )
    assert (
        "DOCAGENT_OTEL_SERVICE_NAME_API: ${DOCAGENT_OTEL_SERVICE_NAME_API:-docagent-api}"
        in compose
    )
    assert (
        "DOCAGENT_OTEL_SERVICE_NAME_WORKER: ${DOCAGENT_OTEL_SERVICE_NAME_WORKER:-docagent-worker}"
        in compose
    )
    assert "docagent-api" in compose and "docagent-worker" in compose


def test_config_colector_otel_recibe_otlp_y_exporta_local() -> None:
    config = (RAIZ_REPO / "deploy" / "otel-collector-config.yaml").read_text(
        encoding="utf-8"
    )
    assert "receivers:" in config and "otlp:" in config
    assert "4317" in config and "4318" in config
    assert "processors:" in config and "batch:" in config
    assert "exporters:" in config and "debug:" in config
    assert "traces:" in config and "receivers: [otlp]" in config
    assert "exporters: [debug]" in config
