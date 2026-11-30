IMAGE ?= shortener
TAG   ?= dev

.PHONY: install test lint run build

install:
	pip install -r app/requirements-dev.txt

test:
	cd app && pytest -q

lint:
	cd app && ruff check . && ruff format --check .

run:
	cd app && PYTHONPATH=src uvicorn shortener.main:app --reload --port 8000

build:
	docker build -t $(IMAGE):$(TAG) app
