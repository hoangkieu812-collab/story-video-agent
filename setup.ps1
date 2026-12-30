$ErrorActionPreference = "Stop"

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3 was not found in PATH. Install Python 3.10+ before running setup.ps1."
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating .venv..."
    python -m venv .venv
} else {
    Write-Host "Reusing existing .venv..."
}

Write-Host "Installing dependencies from requirements.txt..."
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt

Write-Host "Installing Playwright Chromium browser..."
& ".\.venv\Scripts\python.exe" -m playwright install chromium

$localCfg = ".agents\skills\story-video-pipeline\config.local.json"
$exampleCfg = ".agents\skills\story-video-pipeline\config.local.example.json"
Write-Host "Checking config.local.json..."
if (-not (Test-Path $localCfg)) {
    Copy-Item $exampleCfg $localCfg
    Write-Warning "Created $localCfg from template. Fill in mgmuse_api_key, topai_api_keys, openai_api_key, cms_username, and cms_password (and optional export_base_dir) before running."
}

if (-not (Get-Command gsheets -ErrorAction SilentlyContinue)) {
    Write-Warning "gsheets CLI not found in PATH. Enable and sign in to the Google Sheets plugin in Antigravity so the agent can read/update the Content AI sheet."
}

Write-Host "Done! Open this folder in Antigravity or Codex to run."
