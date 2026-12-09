# Atalhos. Docker: `make up`, `make ask Q="..."`. Local: `make test`, `make lint`.
COMPOSE ?= docker compose
CLI_COMPOSE = HOST_UID=$$(id -u) HOST_GID=$$(id -g) $(COMPOSE) -f docker-compose.yml -f docker-compose.claude-cli.yml
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python)
Q ?= Quantos pedidos foram cancelados?

.PHONY: help up down reset build ask ask-cli eval eval-cli eval-mock test test-unit cov lint format

help:  ## lista os alvos
	@grep -E "^[a-z-]+:.*## " $(MAKEFILE_LIST) | sed "s/:.*## /\t/"

up:  ## sobe o PostgreSQL (schema + seed + papel readonly) e espera ficar saudável
	$(COMPOSE) up -d --wait db

down:  ## derruba os containers (mantém o volume do banco)
	$(COMPOSE) down

reset:  ## derruba tudo e apaga o volume do banco (recria do zero no próximo up)
	$(COMPOSE) down -v

build:  ## constrói a imagem do agente
	$(COMPOSE) build app

ask: up  ## pergunta via Docker com ANTHROPIC_API_KEY (make ask Q="...")
	$(COMPOSE) run --rm app ask "$(Q)" --show-sql

ask-cli: up  ## pergunta via Docker usando o claude CLI do host (assinatura Claude)
	$(CLI_COMPOSE) run --rm app ask "$(Q)" --show-sql

eval: up  ## avaliação via Docker com ANTHROPIC_API_KEY
	$(COMPOSE) run --rm app eval

eval-cli: up  ## avaliação via Docker usando o claude CLI do host
	$(CLI_COMPOSE) run --rm app eval

eval-mock: up  ## valida o pipeline de avaliação com LLM simulado (sem custo)
	$(COMPOSE) run --rm app eval --mock

test:  ## todos os testes (os de integração exigem `make up` e um .env)
	$(PY) -m pytest

test-unit:  ## só os testes que não precisam de banco nem de API
	$(PY) -m pytest -m "not db"

cov:  ## cobertura do validador
	$(PY) -m pytest tests/test_validator.py --cov=sqlagent.validator --cov-report=term-missing

lint:  ## ruff (lint + formatação) e mypy
	$(PY) -m ruff check src tests scripts
	$(PY) -m ruff format --check src tests scripts
	$(PY) -m mypy src

format:  ## formata o código
	$(PY) -m ruff format src tests scripts
	$(PY) -m ruff check --fix src tests scripts
