.PHONY: install api web test lint build demo
install:
	cd api && python -m venv .venv && .venv/bin/pip install -e ".[dev]"
	cd web && npm install
api:            ## API on :8100 in demo mode
	cd api && FACTORY_MODE=demo .venv/bin/uvicorn factory_api.main:app --reload --port 8100
web:            ## web app on :3000 (copy web/.env.example to .env.local first)
	cd web && npm run dev
test:
	cd api && .venv/bin/pytest -q
	cd web && npm run typecheck && npm test
lint:
	cd api && .venv/bin/ruff check src tests
build:
	cd web && npm run build
