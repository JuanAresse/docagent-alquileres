# DocAgent — atajos de desarrollo.
# En Windows sin `make`, usar los comandos equivalentes documentados en README.md.

PYTHON ?= python
VENV ?= .venv
DATASET_SALIDA ?= data/sintetico/v1
DATASET_VERSION ?= sintetico-v1
EVAL_SALIDA_JSON ?= docs/eval/determinista.json
EVAL_REAL_SALIDA_JSON ?= docs/eval/real-opencode.json
EVAL_REPORTE ?= docs/evaluacion-docagent.md
DOCAGENT_PRESUPUESTO_USD_CORRIDA ?= 2.00
DOCAGENT_PRESUPUESTO_USD_LEGAJO ?= 0.25
DOCAGENT_MODELO_CLASIFICACION ?= deepseek-v4.1-flash
DOCAGENT_MODELO_EXTRACCION ?= deepseek-v4.1-flash
OPENCODE_SESSION_ID ?= eval-real-20261222
DOCAGENT_URL ?= http://localhost:8000

ifeq ($(OS),Windows_NT)
BIN := $(VENV)/Scripts
else
BIN := $(VENV)/bin
endif

.PHONY: help install test test-integracion test-real lint migrate dataset eval eval-real up down seed smoke demo harness-p6 harness-p6-reporte smoke-real-p6

help:
	@echo "Targets: install test test-integracion test-real lint migrate dataset eval eval-real up down seed smoke demo harness-p6 harness-p6-reporte smoke-real-p6"

install:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install -e ".[dev]"

# Camino por defecto: determinista y sin red (excluye integracion y real).
test:
	$(BIN)/python -m pytest

# Tests de integración reales: requieren imagen Docker con Tesseract/LibreOffice.
test-integracion:
	$(BIN)/python -m pytest -m integracion

# Smoke real pago: requiere OPENCODE_API_KEY y DOCAGENT_RUN_REAL=1 explícito.
test-real:
	DOCAGENT_RUN_REAL=1 $(BIN)/python -m pytest -m real

lint:
	$(BIN)/ruff check .
	$(BIN)/mypy

migrate:
	$(BIN)/python -m docagent migrate

dataset:
	$(BIN)/python -m docagent dataset generar --salida $(DATASET_SALIDA) --version $(DATASET_VERSION)

eval:
	$(BIN)/python -m docagent eval --proveedor falso --split eval --dataset $(DATASET_SALIDA) --salida-json $(EVAL_SALIDA_JSON) --reporte $(EVAL_REPORTE)

# Corrida real con OpenCode Go sobre el split eval congelado. Requiere
# OPENCODE_API_KEY en el entorno o en ../.env.local / .env.local; presupuesto
# acotado por corrida y por legajo; modelo configurable por variables. En este
# host Windows sin poppler/soffice correr dentro de la imagen Docker (ver README).
eval-real:
	DOCAGENT_PRESUPUESTO_USD_CORRIDA=$(DOCAGENT_PRESUPUESTO_USD_CORRIDA) DOCAGENT_PRESUPUESTO_USD_LEGAJO=$(DOCAGENT_PRESUPUESTO_USD_LEGAJO) OPENCODE_SESSION_ID=$(OPENCODE_SESSION_ID) DOCAGENT_MODELO_CLASIFICACION=$(DOCAGENT_MODELO_CLASIFICACION) DOCAGENT_MODELO_EXTRACCION=$(DOCAGENT_MODELO_EXTRACCION) $(BIN)/python -m docagent eval --proveedor opencode-go --split eval --dataset $(DATASET_SALIDA) --salida-json $(EVAL_REAL_SALIDA_JSON) --reporte $(EVAL_REPORTE) $(if $(DOCAGENT_EVAL_COMMIT),--commit $(DOCAGENT_EVAL_COMMIT),)

up:
	docker compose up --build -d

down:
	docker compose down

# Seed idempotente dentro del contenedor (crea fixtures JSON en el volumen y
# los Legajos semilla en la base del stack). Equivale a:
#   docker compose exec app docagent seed
seed:
	docker compose run --rm app docagent seed

# Smoke E2E contra el stack en ejecución (requiere `make up` y `make seed`).
smoke:
	$(BIN)/python scripts/smoke_e2e.py --url $(DOCAGENT_URL)

demo: up seed
	@echo "Demo lista en $(DOCAGENT_URL) (UI: $(DOCAGENT_URL)/, salud: $(DOCAGENT_URL)/api/health)."

# Harness P6 (ticket 21): escenarios deterministas, no regresión, benchmark y
# SIGKILL real (Linux/POSIX) contra PostgreSQL de pruebas. Requiere
# DOCAGENT_TEST_POSTGRES_URL (o --pg-url vía HARNESS_P6_ARGS).
HARNESS_P6_JSON ?= docs/eval/durabilidad-p6.json
HARNESS_P6_REPORTE ?= docs/evaluacion-durabilidad-p6.md
HARNESS_P6_ARGS ?=
harness-p6:
	$(BIN)/python scripts/harness_durabilidad.py --pg-url "$(DOCAGENT_TEST_POSTGRES_URL)" --salida-json $(HARNESS_P6_JSON) --reporte $(HARNESS_P6_REPORTE) $(HARNESS_P6_ARGS)

# Regenera el reporte Markdown exclusivamente desde el JSON crudo versionado.
harness-p6-reporte:
	$(BIN)/python scripts/harness_durabilidad.py --solo reporte --salida-json $(HARNESS_P6_JSON) --reporte $(HARNESS_P6_REPORTE)

# Smoke real opcional: sin OPENCODE_API_KEY termina «pendiente de clave OpenCode Go»
# (exit 0, sin red). No corre en CI ni por defecto.
smoke-real-p6:
	$(BIN)/python scripts/smoke_real_p6.py
