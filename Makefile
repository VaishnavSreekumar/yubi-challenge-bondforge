.PHONY: run test verify bench report clean

IMAGE_NAME := bondforge:latest

run:
	@start=$$(date +%s); \
	git_sha=$$(git rev-parse HEAD 2>/dev/null || echo unknown); \
	echo "[bondforge] Building Docker image $(IMAGE_NAME) (sha=$${git_sha})..."; \
	docker build --build-arg GIT_SHA="$${git_sha}" -t $(IMAGE_NAME) . && \
	mkdir -p artifacts && \
	echo "[bondforge] Running pipeline on data/samples -> artifacts/..." && \
	docker run --rm \
		--user "$$(id -u):$$(id -g)" \
		-e HOME=/tmp \
		-e BONDFORGE_GIT_SHA="$${git_sha}" \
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
	mkdir -p artifacts
	HYPOTHESIS_PROFILE=ci uv run pytest -m "not oracle and not stress" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml

bench:
	uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md

report:
	uv run bondforge report

clean:
	rm -rf artifacts .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage coverage.xml htmlcov
