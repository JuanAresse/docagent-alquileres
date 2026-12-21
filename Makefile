# DocAgent — atajos de desarrollo.
# En Windows sin `make`, usar los comandos equivalentes documentados en README.md.

PYTHON ?= python
VENV ?= .venv
DATASET_SALIDA ?= data/sintetico/v1
DATASET_VERSION ?= sintetico-v1

ifeq ($(OS),Windows_NT)
BIN := $(VENV)/Scripts
else
BIN := $(VENV)/bin
endif

.PHONY: help install test lint migrate dataset up down

help:
	@echo "Targets: install test lint migrate dataset up down"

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

up:
	docker compose up --build -d

down:
	docker compose down
