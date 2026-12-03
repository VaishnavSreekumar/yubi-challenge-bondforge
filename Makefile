.PHONY: run test verify bench report clean

IMAGE_NAME := bondforge:latest

run:
	@start=$$(date +%s); \
	echo "[bondforge] Building Docker image $(IMAGE_NAME)..."; \
	docker build -t $(IMAGE_NAME) . && \
	mkdir -p artifacts && \
	echo "[bondforge] Running pipeline on data/samples -> artifacts/..." && \
	docker run --rm \
		--user "$$(id -u):$$(id -g)" \
		-e HOME=/tmp \
		-v "$(CURDIR)/data:/app/data:ro" \
		-v "$(CURDIR)/artifacts:/app/artifacts" \
		$(IMAGE_NAME) run --input data/samples --out artifacts/; \
	end=$$(date +%s); \
	echo "[bondforge] Total elapsed time: $$((end - start))s"

test:
	HYPOTHESIS_PROFILE=ci uv run pytest

verify:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy --strict src tests
	HYPOTHESIS_PROFILE=ci uv run pytest -m "not stress" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90

bench:
	uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md

report:
	uv run bondforge report

clean:
	rm -rf artifacts .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage coverage.xml htmlcov
