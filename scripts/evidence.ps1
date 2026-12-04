$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot "artifacts") | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot "evidence") | Out-Null

    $env:HYPOTHESIS_PROFILE = "ci"
    $cmd1 = 'HYPOTHESIS_PROFILE=ci uv run pytest -m "not oracle and not stress" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml'
    Write-Host "[evidence] Running default suite..."
    uv run pytest -m "not oracle and not stress" --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $cmd2 = 'uv run pytest tests/oracle -m oracle -v'
    Write-Host "[evidence] Running oracle suite..."
    uv run pytest tests/oracle -m oracle -v
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $cmd3 = 'uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md'
    Write-Host "[evidence] Running full benchmark..."
    uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $cmd4 = 'uv run bondforge report'
    Write-Host "[evidence] Generating report..."
    uv run bondforge report
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    foreach ($f in @("junit.xml", "parity.json", "coverage.xml", "benchmarks.json", "evaluation_report.json")) {
        Copy-Item -Force (Join-Path $repoRoot "artifacts\$f") (Join-Path $repoRoot "evidence\$f")
    }

    $manifestScript = @'
import datetime as dt
import json
import pathlib
import platform
import subprocess
import xml.etree.ElementTree as ET
import numpy as np

sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
root = ET.parse("evidence/junit.xml").getroot()
suite = root if root.tag == "testsuite" else root.find("testsuite")
parity = json.loads(pathlib.Path("evidence/parity.json").read_text(encoding="utf-8"))

manifest = {
    "git_sha": sha,
    "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
    "os": platform.platform(),
    "cpu": platform.processor() or platform.machine(),
    "python": platform.python_version(),
    "numpy": np.__version__,
    "commands": [
        "HYPOTHESIS_PROFILE=ci uv run pytest -m 'not oracle and not stress' --cov=bondforge --cov-report=xml:artifacts/coverage.xml --cov-fail-under=90 --junitxml=artifacts/junit.xml",
        "uv run pytest tests/oracle -m oracle -v",
        "uv run bondforge bench --out artifacts/benchmarks.json --md benchmarks/RESULTS.md",
        "uv run bondforge report",
    ],
    "pass_fail_counts": {
        "default_suite": {
            "tests": int(suite.attrib.get("tests", 0)) if suite is not None else 0,
            "failures": int(suite.attrib.get("failures", 0)) if suite is not None else 0,
            "errors": int(suite.attrib.get("errors", 0)) if suite is not None else 0,
            "skipped": int(suite.attrib.get("skipped", 0)) if suite is not None else 0,
        },
        "oracle_disagreements": len(parity.get("disagreements", [])),
    },
}
pathlib.Path("evidence/MANIFEST.json").write_text(
    json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
)
'@
    $manifestScript | uv run python -
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "[evidence] Wrote evidence/ snapshot and MANIFEST.json"
}
finally {
    Pop-Location
}
