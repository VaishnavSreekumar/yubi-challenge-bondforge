$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $repoRoot
try {
    $gitSha = "unknown"
    try {
        $shaOut = (git rev-parse HEAD 2>$null)
        if ($LASTEXITCODE -eq 0 -and $shaOut) {
            $gitSha = $shaOut.Trim()
        }
    } catch {
        $gitSha = "unknown"
    }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    Write-Host "[bondforge] Building Docker image bondforge:latest (sha=$gitSha)..."
    docker build --build-arg "GIT_SHA=$gitSha" -t bondforge:latest .
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot "artifacts") | Out-Null
    Write-Host "[bondforge] Running pipeline on data/samples -> artifacts/..."
    docker run --rm `
        -e "BONDFORGE_GIT_SHA=$gitSha" `
        -v "${repoRoot}/data:/app/data:ro" `
        -v "${repoRoot}/artifacts:/app/artifacts" `
        bondforge:latest run --input data/samples --out artifacts/
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $sw.Stop()
    Write-Host ("[bondforge] Total elapsed time: {0:N2}s" -f $sw.Elapsed.TotalSeconds)
}
finally {
    Pop-Location
}
