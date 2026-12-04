.PHONY: run test verify bench report evidence clean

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

evidence:
	mkdir -p artifacts evidence
	HYPOTHESIS_PROFILE=ci uv run pytest -m "not oracle and not stress" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml
	uv run pytest tests/oracle -m oracle -v
	uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md
	uv run bondforge report
	cp artifacts/junit.xml artifacts/parity.json artifacts/coverage.xml artifacts/benchmarks.json artifacts/evaluation_report.json evidence/
	uv run python -c "import json, platform, pathlib, subprocess, xml.etree.ElementTree as ET, datetime as dt, numpy as np; sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(); root = ET.parse('evidence/junit.xml').getroot(); suite = root if root.tag == 'testsuite' else root.find('testsuite'); m = {'git_sha': sha, 'timestamp_utc': dt.datetime.now(dt.timezone.utc).isoformat(), 'os': platform.platform(), 'cpu': platform.processor() or platform.machine(), 'python': platform.python_version(), 'numpy': np.__version__, 'commands': ['HYPOTHESIS_PROFILE=ci uv run pytest -m \"not oracle and not stress\" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml', 'uv run pytest tests/oracle -m oracle -v', 'uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md', 'uv run bondforge report'], 'junit_counts': {'tests': int(suite.attrib.get('tests', 0)), 'failures': int(suite.attrib.get('failures', 0)), 'errors': int(suite.attrib.get('errors', 0)), 'skipped': int(suite.attrib.get('skipped', 0))} if suite is not None else {}}; pathlib.Path('evidence/MANIFEST.json').write_text(json.dumps(m, indent=2, sort_keys=True) + '\n', encoding='utf-8')"

clean:
	rm -rf artifacts .pytest_cache .mypy_cache .ruff_cache .hypothesis .coverage coverage.xml htmlcov
