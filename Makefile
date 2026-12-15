.PHONY: help activate update update-latest update-prs rebuild-prs report dashboard lint format grafana-local grafana-down deploy

help:
	@echo "Available targets:"
	@echo ""
	@echo "  make activate      - Create venv and install dev dependencies"
	@echo "  make update        - Collect all metrics at the pinned llvm-project revision"
	@echo "  make update-latest - Move llvm-project to latest main, then collect"
	@echo "  make update-prs    - Fetch PRs from GitHub, rebuild PR CSVs and dashboard"
	@echo "  make rebuild-prs   - Rebuild PR CSVs and dashboard offline from the saved snapshot"
	@echo "  make report        - Rebuild report.html from data/"
	@echo "  make lint          - Run linters"
	@echo "  make format        - Format code"
	@echo "  make dashboard     - Regenerate grafana/dashboards/*.json"
	@echo "  make grafana-local - Start Grafana reading the local data/ (admin/admin)"
	@echo "  make grafana-down  - Stop Grafana"
	@echo "  make deploy HOST=user@host - Deploy grafana/ to a server over SSH"

activate:
	python3 -m venv venv
	venv/bin/pip install -e ".[dev]"

update:
	scripts/update.sh

update-latest:
	scripts/update.sh --latest

update-prs:
	python3 -m collect.fetch_prs
	$(MAKE) rebuild-prs

rebuild-prs:
	python3 -m collect.pr_metrics
	$(MAKE) dashboard

report:
	python3 -m report.build

dashboard:
	python3 grafana/make_dashboard.py

format:
	venv/bin/black .

lint:
	@failed=""; \
	output=$$(venv/bin/black --check --color . 2>&1) || { echo "$$output"; failed="$$failed black"; }; \
	output=$$(venv/bin/yamllint -f colored -c .yamllint.yaml .github/ grafana/ scripts/https/ 2>&1) || { echo "$$output"; failed="$$failed yamllint"; }; \
	output=$$(venv/bin/shellcheck --wiki-link-count=0 --color=always scripts/*.sh grafana/*.sh 2>&1) || { echo "$$output"; failed="$$failed shellcheck"; }; \
	output=$$(venv/bin/validate-pyproject pyproject.toml 2>&1) || { echo "$$output"; failed="$$failed validate-pyproject"; }; \
	output=$$(FORCE_COLOR=1 venv/bin/ruff check . 2>&1) || { echo "$$output"; failed="$$failed ruff"; }; \
	output=$$(venv/bin/mypy --color-output . 2>&1) || { echo "$$output"; failed="$$failed mypy"; }; \
	output=$$(venv/bin/zizmor --color=always --no-online-audits --config .zizmor.yml .github/ 2>&1) || { echo "$$output"; failed="$$failed zizmor"; }; \
	if [ -n "$$failed" ]; then \
		echo "\nFAILED LINTERS:$$failed"; \
		exit 1; \
	else \
		echo "All linters passed."; \
	fi

DOCKER_COMPOSE ?= docker compose
COMPOSE = $(DOCKER_COMPOSE) -f grafana/docker-compose.yaml

grafana-local:
	GRAFANA_ADMIN_PASSWORD=$${GRAFANA_ADMIN_PASSWORD:-admin} \
	$(COMPOSE) up -d --remove-orphans

# compose interpolates the whole file even for `down`.
grafana-down:
	GRAFANA_ADMIN_PASSWORD=$${GRAFANA_ADMIN_PASSWORD:-unused} \
	$(COMPOSE) --profile https down

deploy:
	@test -n "$(HOST)" || { echo "usage: make deploy HOST=user@host"; exit 1; }
	grafana/deploy.sh $(HOST)
