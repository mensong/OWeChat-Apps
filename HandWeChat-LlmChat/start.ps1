$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$config = Join-Path $root "config.json"

if (-not (Test-Path -LiteralPath $python)) {
    Write-Error "venv not found: $python. Run the install steps in README.md first."
}

Push-Location $root
try {
    & $python -m handwechat_llm --config $config
}
finally {
    Pop-Location
}
