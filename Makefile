PY := $(CURDIR)/.venv/bin/python

PY_MODEL := $(CURDIR)/.venv-model/bin/python

.PHONY: watch setup run test lint clean camera-check setup-model export-model run-pt \
	setup-dashboard dashboard test-dashboard

setup:
	python3.12 -m venv .venv
	$(PY) -m pip install --no-cache-dir -r backend/requirements-dev.txt

# The default port (8010) is set in config/default.yaml; override with: make run PORT=9000
run:
	cd backend && $(if $(PORT),IDAI_PORT=$(PORT)) $(PY) -m app

test:
	cd backend && $(PY) -m pytest -q

lint:
	cd backend && $(PY) -m ruff check . ../scripts && $(PY) -m ruff format --check . ../scripts

clean:
	$(PY) scripts/cleanup.py

camera-check:
	$(PY) scripts/camera_check.py

setup-dashboard:
	cd dashboard && npm ci --ignore-scripts --no-audit --no-fund

# Builds the web dashboard; `make run` then serves it at http://127.0.0.1:8010
dashboard:
	cd dashboard && npm run build

test-dashboard:
	cd dashboard && npm test

# PyTorch and Ultralytics live in their own environment (about 1.2 GB)
setup-model:
	python3.12 -m venv .venv-model
	$(PY_MODEL) -m pip install --no-cache-dir -r backend/requirements-model.txt

export-model:
	YOLO_CONFIG_DIR=$(CURDIR)/data/ultralytics YOLO_OFFLINE=true $(PY_MODEL) scripts/export_model.py

run-pt:
	cd backend && YOLO_CONFIG_DIR=$(CURDIR)/data/ultralytics YOLO_OFFLINE=true \
	YOLO_AUTOINSTALL=false IDAI_VISION_BACKEND=pt $(if $(PORT),IDAI_PORT=$(PORT)) $(PY_MODEL) -m app

watch:
	$(if $(PORT),IDAI_PORT=$(PORT)) $(PY) scripts/watch.py
