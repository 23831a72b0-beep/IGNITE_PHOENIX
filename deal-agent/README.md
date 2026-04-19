## Deal Agent Backend

Minimal Flask backend for a self-learning deal strategy agent.

### Setup

```bash
cd deal-agent/backend
pip install -r requirements.txt
python app.py
```

## OpenClaw Orchestration Layer

An OpenClaw integration scaffold is included in [openclaw/README.md](openclaw/README.md).

It provides:

- OpenClaw workspace prompt for `DealStrategyAgent`
- Hindsight OpenClaw plugin setup with auto-recall and auto-retain
- WebSocket gateway probe script
- Flask tool endpoint: `POST /tools/analyze_deal`

Important runtime note: OpenClaw requires Node 22.16+.

### Optional Environment Variables

- `HINDSIGHT_STORE_URL` (or `HINDSIGHT_API_URL`): POST endpoint to store a memory
- `HINDSIGHT_SEARCH_URL`: POST endpoint to retrieve similar memories
- `HINDSIGHT_LIST_URL`: GET endpoint to list memories
- `HINDSIGHT_API_KEY`: bearer token for Hindsight Cloud
- `GROQ_API_KEY`: enables explanation polishing via Groq
- `GROQ_MODEL`: defaults to `llama-3.1-8b-instant`

### API

#### POST `/memory/add`

Request body:

```json
{
	"objection": "price too high",
	"persona": "CFO",
	"industry": "FinTech",
	"strategy_type": "value_reframe",
	"response_used": "Showed 3-year ROI model",
	"outcome": "won",
	"reason": "Buyer accepted long-term value argument"
}
```

#### POST `/analyze`

Request body:

```json
{
	"objection": "price too high",
	"persona": "CFO",
	"industry": "FinTech",
	"deal_stage": "negotiation"
}
```

Response body:

```json
{
	"strategies": [
		{
			"action": "value_reframe",
			"reasoning": "...",
			"confidence": 0.6
		}
	],
	"avoid": {
		"action": "discount_first",
		"reasoning": "..."
	}
}
```

#### GET `/memory`

Returns stored memories from Hindsight Cloud when configured, otherwise local in-memory cache.
