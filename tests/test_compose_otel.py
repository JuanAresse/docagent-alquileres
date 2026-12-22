"""Compose deploy-ready (durable por defecto + SQLite alternativo) y OTel P6."""

from __future__ import annotations

from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parents[1]


def _leer(nombre: str) -> str:
    return (RAIZ_REPO / nombre).read_text(encoding="utf-8")


def test_compose_durable_por_defecto_tiene_db_api_worker_y_volumenes() -> None:
    compose = _leer("docker-compose.yml")
    assert compose.startswith("name: docagent\n")
    for servicio in ("  db:", "  api:", "  worker:"):
        assert servicio in compose, f"falta servicio {servicio}"
    assert "image: postgres:17-alpine" in compose
    assert "pg_isready" in compose
    assert compose.count("condition: service_healthy") >= 2
    assert "postgres_pg" not in compose
    assert "docagent_pg:/var/lib/postgresql/data" in compose
    assert compose.count("docagent_var:/app/var") >= 2
    assert "POSTGRES_DB: ${DOCAGENT_DB_NAME:-docagent}" in compose
    assert "POSTGRES_USER: ${DOCAGENT_DB_USER:-docagent}" in compose
    assert "POSTGRES_PASSWORD: ${DOCAGENT_DB_PASSWORD:-docagent}" in compose
    assert "DOCAGENT_EJECUCION: durable" in compose
    # Compose pasa componentes (mismos defaults que db) y no concatena una URL
    # cruda con credenciales sin percent-encodear.
    assert "DOCAGENT_DB_URL: postgresql://" not in compose
    assert "DOCAGENT_DB_HOST: db" in compose
    assert "DOCAGENT_DB_PORT: 5432" in compose
    assert "DOCAGENT_DB_NAME: ${DOCAGENT_DB_NAME:-docagent}" in compose
    assert "DOCAGENT_DB_USER: ${DOCAGENT_DB_USER:-docagent}" in compose
    assert "DOCAGENT_DB_PASSWORD: ${DOCAGENT_DB_PASSWORD:-docagent}" in compose
    assert 'pg_isready -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"' in compose
    assert "DOCAGENT_DATA_DIR: /app/var/datos" in compose
    assert 'command: ["docagent", "worker"]' in compose
    assert 'test: ["CMD", "python", "-m", "docagent.healthcheck"]' in compose
    assert "healthcheck:\n      disable: true" in compose
    assert "restart: unless-stopped" in compose
    assert "OPENCODE_API_KEY: ${OPENCODE_API_KEY:-}" in compose
    assert (
        "DOCAGENT_FIXTURES_FALSO: "
        "${DOCAGENT_FIXTURES_FALSO:-/app/var/datos/demo/fixtures_falso.json}" in compose
    )
    assert (
        "DOCAGENT_FIXTURES_OCR: ${DOCAGENT_FIXTURES_OCR:-/app/var/datos/demo/fixtures_ocr.json}"
        in compose
    )
    for variable in (
        "DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS",
        "DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS",
        "DOCAGENT_DURABLE_SONDEO_SEGUNDOS",
        "DOCAGENT_DURABLE_ESPERA_SEGUNDOS",
        "DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS",
        "DOCAGENT_DURABLE_MAX_INTENTOS_PASO",
        "DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS",
        "DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS",
        "DOCAGENT_PRESUPUESTO_USD_CORRIDA",
        "DOCAGENT_PRESUPUESTO_USD_LEGAJO",
    ):
        assert f"{variable}: ${{{variable}:-" in compose, variable
    assert "volumes:\n  docagent_pg:\n  docagent_var:" in compose


def test_compose_incluye_colector_otel_opcional_con_imagen_fijada() -> None:
    compose = _leer("docker-compose.yml")
    assert "otel-collector:" in compose
    assert "otel/opentelemetry-collector-contrib:0.115.1" in compose
    assert 'profiles: ["observabilidad"]' in compose
    assert (
        "./deploy/otel-collector-config.yaml:/etc/otelcol-contrib/config.yaml:ro" in compose
    )
    assert "127.0.0.1:4318:4318" in compose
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
        "DOCAGENT_OTEL_SERVICE_NAME_WORKER: "
        "${DOCAGENT_OTEL_SERVICE_NAME_WORKER:-docagent-worker}" in compose
    )
    assert "docagent-api" in compose and "docagent-worker" in compose


def test_compose_sqlite_conserva_la_alternativa_en_proceso_con_otro_proyecto() -> None:
    sqlite = _leer("docker-compose.sqlite.yml")
    assert sqlite.startswith("name: docagent-sqlite\n")
    assert "  app:" in sqlite
    assert "  db:" not in sqlite and "  worker:" not in sqlite
    assert "DOCAGENT_EJECUCION: en_proceso" in sqlite
    assert "DOCAGENT_DB_URL: sqlite:////app/var/docagent.db" in sqlite
    assert "docagent_var:/app/var" in sqlite
    assert "image: postgres" not in sqlite
    assert "OPENCODE_API_KEY: ${OPENCODE_API_KEY:-}" in sqlite
    assert 'test: ["CMD", "python", "-m", "docagent.healthcheck"]' in sqlite
    assert "restart: unless-stopped" in sqlite
    assert "volumes:\n  docagent_var:" in sqlite


def test_compose_p6_anterior_eliminado_y_sin_referencias_en_docs() -> None:
    assert not (RAIZ_REPO / "docker-compose.p6.yml").exists()
    for archivo in (
        "README.md",
        "docs/guia-tecnica.md",
        "docs/despliegue.md",
        ".env.example",
        "Makefile",
        "deploy/otel-collector-config.yaml",
    ):
        assert "docker-compose.p6.yml" not in _leer(archivo), archivo


def test_env_example_documenta_variables_p6_sin_secretos() -> None:
    contenido = _leer(".env.example")
    for variable in (
        "DOCAGENT_EJECUCION=",
        "DOCAGENT_DB_URL=",
        "DOCAGENT_DB_HOST=",
        "DOCAGENT_DB_PORT=",
        "DOCAGENT_DB_NAME=",
        "DOCAGENT_DB_USER=",
        "DOCAGENT_DB_PASSWORD=",
        "DOCAGENT_DURABLE_ARRIENDO_SEGUNDOS=",
        "DOCAGENT_DURABLE_HEARTBEAT_SEGUNDOS=",
        "DOCAGENT_DURABLE_SONDEO_SEGUNDOS=",
        "DOCAGENT_DURABLE_ESPERA_SEGUNDOS=",
        "DOCAGENT_DURABLE_ESPERA_INTERVALO_SEGUNDOS=",
        "DOCAGENT_DURABLE_MAX_INTENTOS_PASO=",
        "DOCAGENT_DURABLE_BACKOFF_BASE_SEGUNDOS=",
        "DOCAGENT_DURABLE_BACKOFF_TOPE_SEGUNDOS=",
        "DOCAGENT_PRESUPUESTO_USD_CORRIDA=",
        "DOCAGENT_PRESUPUESTO_USD_LEGAJO=",
        "DOCAGENT_FIXTURES_FALSO=",
        "DOCAGENT_FIXTURES_OCR=",
        "DOCAGENT_OTEL_HABILITADO=",
        "DOCAGENT_OTEL_ENDPOINT=",
        "DOCAGENT_OTEL_SERVICE_NAME_API=",
        "DOCAGENT_OTEL_SERVICE_NAME_WORKER=",
        "DOCAGENT_OTEL_TIMEOUT_SEGUNDOS=",
    ):
        assert variable in contenido, variable
    for linea in contenido.splitlines():
        if linea.strip().startswith("OPENCODE_API_KEY="):
            assert linea.split("=", 1)[1].strip() == ""
        if linea.strip().startswith("DOCAGENT_DB_PASSWORD="):
            assert linea.split("=", 1)[1].strip() == "docagent"
    assert "docker-compose.sqlite.yml" in contenido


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
