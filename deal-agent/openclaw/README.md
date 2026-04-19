## OpenClaw Integration Layer

This folder turns the Flask deal backend into an OpenClaw-orchestrated multi-turn agent.

### What this adds

- OpenClaw agent workspace prompt and skill definition
- Hindsight OpenClaw plugin integration (auto-recall + auto-retain)
- WebSocket gateway connectivity probe
- A dedicated tool endpoint in Flask: `POST /tools/analyze_deal`

### Prerequisites

- Node.js 22.16+
- Python backend running at `http://127.0.0.1:5000`
- Existing Hindsight Cloud credentials

### 1. Configure environment

Copy `.env.example` and set values.

### 2. Install and bootstrap OpenClaw

Run:

```powershell
./scripts/bootstrap_openclaw.ps1
```

If you prefer manual commands:

```powershell
npm install -g openclaw@latest
openclaw plugins install @vectorize-io/hindsight-openclaw
```

Then set plugin config:

```powershell
openclaw config set plugins.entries.hindsight-openclaw.enabled true
openclaw config set plugins.entries.hindsight-openclaw.config.hindsightApiUrl $env:HINDSIGHT_API_URL
openclaw config set plugins.entries.hindsight-openclaw.config.hindsightApiToken --ref-source env --ref-id HINDSIGHT_API_KEY
openclaw config set plugins.entries.hindsight-openclaw.config.dynamicBankId false
openclaw config set plugins.entries.hindsight-openclaw.config.bankId $env:HINDSIGHT_BANK_ID
openclaw config set plugins.entries.hindsight-openclaw.config.autoRecall true
openclaw config set plugins.entries.hindsight-openclaw.config.autoRetain true
```

### 3. Start backend and gateway

Backend:

```powershell
cd ../backend
python app.py
```

Gateway:

```powershell
openclaw gateway --port 18789 --verbose
```

### 4. Verify WebSocket

```powershell
npm run ws:check
```

### 5. Tool contract for orchestration

OpenClaw should call this tool endpoint each turn:

- Endpoint: `POST http://127.0.0.1:5000/tools/analyze_deal`
- Input: objection, persona, industry, deal_stage
- Output: strategies, confidence, avoid

Optional field accepted for memory injection by orchestrator:

- `memory_context`: list of normalized memory objects

If `memory_context` is provided, the tool avoids direct cloud memory retrieval and uses injected memory context first.

### Multi-turn behavior

- Context persistence: handled by OpenClaw session model
- Memory updates: handled by Hindsight plugin auto-retain after each turn
- Memory recall: handled by Hindsight plugin auto-recall before each turn

### Test checklist

1. Send repeated interactions through OpenClaw agent.
2. Confirm `memory_context` appears in tool payloads (if your gateway/middleware injects it).
3. Confirm strategy recommendations become more context-aware over turns.
4. Confirm fallback behavior remains deterministic when LLM/tooling fails.
