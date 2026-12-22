# DocAgent — atajos de desarrollo.
# En Windows sin `make`, usar los comandos equivalentes documentados en README.md.

PYTHON ?= python
VENV ?= .venv
DATASET_SALIDA ?= data/sintetico/v1
DATASET_VERSION ?= sintetico-v1
EVAL_SALIDA_JSON ?= docs/eval/determinista.json
EVAL_REPORTE ?= docs/evaluacion-docagent.md

ifeq ($(OS),Windows_NT)
BIN := $(VENV)/Scripts
else
BIN := $(VENV)/bin
endif

.PHONY: help install test lint migrate dataset eval up down

help:
	@echo "Targets: install test lint migrate dataset eval up down"

install:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install -e ".[dev]"

test:
	$(BIN)/python -m pytest

lint:
	$(BIN)/ruff check .
	$(BIN)/mypy

migrate:
	$(BIN)/python -m docagent migrate

dataset:
	$(BIN)/python -m docagent dataset generar --salida $(DATASET_SALIDA) --version $(DATASET_VERSION)

eval:
	$(BIN)/python -m docagent eval --proveedor falso --split eval --dataset $(DATASET_SALIDA) --salida-json $(EVAL_SALIDA_JSON) --reporte $(EVAL_REPORTE)

up:
	docker compose up --build -d

down:
	docker compose down
