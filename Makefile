.PHONY: help setup dev dev-backend dev-frontend test test-backend test-frontend lint format build run docker-build docker-up docker-down clean

help:           ## Show targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup:          ## Install backend + frontend dev dependencies
	./scripts/setup.sh

dev:            ## Run backend (8080) and Vite (5173) with live reload
	./scripts/dev.sh

dev-backend:    ## Backend only, auto-reload
	./scripts/dev-backend.sh

dev-frontend:   ## Frontend only (Vite)
	./scripts/dev-frontend.sh

test:           ## All tests
	./scripts/test.sh

test-backend:
	cd backend && .venv/bin/python -m pytest

test-frontend:
	cd frontend && npm test

lint:           ## Ruff + tsc + eslint
	./scripts/lint.sh

format:         ## Auto-format Python and TypeScript
	./scripts/format.sh

build:          ## Production frontend build served by the backend
	./scripts/build.sh

run: build      ## Build and run the production server locally
	cd backend && .venv/bin/python -m app.cli serve

docker-build:   ## Build the Docker image
	docker build -t diskscope:latest .

docker-up:      ## Start with docker compose
	docker compose up -d --build

docker-down:
	docker compose down

clean:
	rm -rf frontend/dist backend/app/static backend/.pytest_cache backend/.ruff_cache
