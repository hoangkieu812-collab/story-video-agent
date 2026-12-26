$ErrorActionPreference = "Stop"

Write-Host "Creating .venv..."
python -m venv .venv

Write-Host "Installing dependencies from requirements.txt..."
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt

$localCfg = ".agents\skills\story-video-pipeline\config.local.json"
$exampleCfg = ".agents\skills\story-video-pipeline\config.local.example.json"
Write-Host "Checking config.local.json..."
if (-not (Test-Path $localCfg)) {
    Copy-Item $exampleCfg $localCfg
    Write-Warning "Created $localCfg from template. Fill in topai_api_key, openai_api_key, cms_username, and cms_password before running."
}

Write-Host "Done! Open this folder in Antigravity or Codex to run."
