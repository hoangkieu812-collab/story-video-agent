$ErrorActionPreference = "Stop"

Write-Host "Creating .venv..."
python -m venv .venv

Write-Host "Installing dependencies from requirements.txt..."
& ".\.venv\Scripts\python.exe" -m pip install --upgrade pip
& ".\.venv\Scripts\python.exe" -m pip install -r requirements.txt

Write-Host "Checking config.local.json..."
if (-not (Test-Path ".agents\skills\story-video-pipeline\config.local.json")) {
    Write-Warning "Missing .agents\skills\story-video-pipeline\config.local.json (create it with {`"topai_api_key`": `"...`"} or set TOPAI_API_KEY)."
}

Write-Host "Done! Open this folder in Antigravity or Codex to run."
