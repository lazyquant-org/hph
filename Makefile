# ==============================================================================
# hypo-harness (hph): autonomous quantitative research harness on top of dth
# ==============================================================================

# optional settings, see .env.example
-include .env
.EXPORT_ALL_VARIABLES:

UV ?= uv
HPH ?= $(UV) run hph
COMPOSE ?= docker compose
COMPOSE_TRAEFIK = $(COMPOSE) -f docker-compose.yml -f compose.traefik.yaml

.PHONY: help folders install dth up down up-traefik down-traefik test audit db-import db-migrate db-export install-pg web parse-doc clean

help:
	@echo "hypo-harness (hph)"
	@echo "  make install       uv sync, the 'hph' command, skills in every detected agent harness, database import of the 22 studies, dth for your studies"
	@echo "  make dth           put the package dth into the environment of the studies (again after an upgrade of dth, or after a plain uv sync)"
	@echo "  make up            dashboard in Docker on http://localhost:$${HPH_PORT:-9877} (SQLite), for this computer only; HPH_HOST=0.0.0.0 opens it to the network, no login"
	@echo "  make down          stop it"
	@echo "  make up-traefik    dashboard behind Traefik: http://$${HPH_TRAEFIK_HOST:-hph.equitysi.local}"
	@echo "  make down-traefik  stop it"
	@echo "  make test          pytest suite"
	@echo "  make audit         research integrity audit (hph audit)"
	@echo "  make db-import     load researches/*/results/hypothesis_record.json into the database and embed them"
	@echo "  make db-migrate    re-embed after changing HPH_EMBEDDING_MODEL (FORCE=1 redoes all)"
	@echo "  make db-export     write hypothesis_record.json files from the database"
	@echo "  make install-pg    start PostgreSQL + pgvector (docker compose profile postgres)"
	@echo "  make web           run the dashboard on the host (needs: cd web && npm ci)"
	@echo "  make parse-doc     PDF to Markdown (FILE=<path> [PAGES=1-5])"
	@echo "  make clean         remove caches and the build output"

install:
	@command -v $(UV) >/dev/null 2>&1 || { echo "uv not found, installing uv..."; curl -LsSf https://astral.sh/uv/install.sh | sh; }
	$(UV) sync --inexact
	$(UV) tool install --editable --force .
	$(UV) run hph install
	$(UV) run hph db-import
	@$(MAKE) --no-print-directory dth
	@echo ">>> hph is ready: hph doctor | hph search \"<english query>\" | make up"

# a study runs in .venv, so `import dth` has to work there. uv.lock does not hold dth: `uv run` leaves it alone, a plain `uv sync` removes it
dth:
	$(UV) run python -m hypo_harness.dth_package

# the lake of an earlier version is mounted only when it is there; the container then chooses as dth does (the Makefile of dth has the same line)
export DTH_OLD_LAKE := $(wildcard $(HOME)/.cache/equitysi-dh)

# what the container mounts must be there and belong to this user: Docker would make it as root. A folder that DTH_HOME names is not made: it has a lake, or is a mistake
folders:
	@for d in "$(HOME)/.cache/equitysi-hph" "$${DATABASE_DIR:-$(HOME)/.lazyquant/db}" "$(HOME)/.lazyquant/dth"; do [ -d "$$d" ] || (umask 077; mkdir -p "$$d"); done

up: folders
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

up-traefik: folders
	$(COMPOSE_TRAEFIK) up -d --build

down-traefik:
	$(COMPOSE_TRAEFIK) down

test:
	$(UV) run pytest -q

audit:
	$(HPH) audit

db-import:
	$(HPH) db-import

db-migrate:
	$(HPH) db-migrate $(if $(FORCE),--force,)

db-export:
	$(HPH) db-export

install-pg:
	$(COMPOSE) --profile postgres up -d postgres
	@echo ">>> PostgreSQL + pgvector is up. Use it with: DATABASE_BACKEND=postgres hph db-import"

web:
	$(HPH) web

parse-doc:
	@if [ -z "$(FILE)" ]; then echo "Usage: make parse-doc FILE=<path> [PAGES=1-5]"; exit 1; fi
	$(UV) run python scripts/anymd_parser.py "$(FILE)" $(PAGES)

clean:
	rm -rf .pytest_cache web/.next runs
	find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
