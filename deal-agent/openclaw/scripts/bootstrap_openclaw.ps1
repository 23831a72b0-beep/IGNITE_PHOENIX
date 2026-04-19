$ErrorActionPreference = "Stop"

$requiredMajor = 22
$nodeVersionRaw = (node --version)
if (-not $nodeVersionRaw) {
    throw "Node.js is not installed. Install Node 22.16+ first."
}

$nodeMajor = [int]($nodeVersionRaw.TrimStart("v").Split(".")[0])
if ($nodeMajor -lt $requiredMajor) {
    throw "OpenClaw requires Node 22.16+. Current version: $nodeVersionRaw"
}

Write-Host "Installing OpenClaw CLI globally..."
npm install -g openclaw@latest

Write-Host "Installing Hindsight OpenClaw plugin..."
openclaw plugins install @vectorize-io/hindsight-openclaw

Write-Host "Applying Hindsight plugin config..."
openclaw config set plugins.entries.hindsight-openclaw.enabled true
openclaw config set plugins.entries.hindsight-openclaw.config.hindsightApiUrl $env:HINDSIGHT_API_URL
openclaw config set plugins.entries.hindsight-openclaw.config.hindsightApiToken --ref-source env --ref-id HINDSIGHT_API_KEY
openclaw config set plugins.entries.hindsight-openclaw.config.dynamicBankId false
openclaw config set plugins.entries.hindsight-openclaw.config.bankId $env:HINDSIGHT_BANK_ID
openclaw config set plugins.entries.hindsight-openclaw.config.autoRecall true
openclaw config set plugins.entries.hindsight-openclaw.config.autoRetain true

Write-Host "Starting OpenClaw gateway..."
openclaw gateway --port 18789 --verbose
