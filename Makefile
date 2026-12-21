# DocAgent — atajos de desarrollo.
# En Windows sin `make`, usar los comandos equivalentes documentados en README.md.

PYTHON ?= python
VENV ?= .venv

ifeq ($(OS),Windows_NT)
BIN := $(VENV)/Scripts
else
BIN := $(VENV)/bin
endif

.PHONY: help install test lint migrate up down

help:
	@echo "Targets: install test lint migrate up down"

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

up:
	docker compose up --build -d

down:
	docker compose down
