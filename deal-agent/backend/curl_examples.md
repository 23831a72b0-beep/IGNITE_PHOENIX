# Curl Examples (Windows)

Base URL: `http://127.0.0.1:5000`

Use `curl.exe` in PowerShell to avoid alias issues.

## Test Case 1: No Memory

```powershell
curl.exe -X POST "http://127.0.0.1:5000/analyze" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"Your price is too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"deal_stage\":\"mid\"}"
```

Expected:
- generic strategies
- low confidence
- no strong memory reasoning

## Test Case 2: Add Winning Memory, Then Analyze

```powershell
curl.exe -X POST "http://127.0.0.1:5000/memory/add" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"price too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"strategy_type\":\"ROI\",\"response_used\":\"ROI explanation\",\"outcome\":\"won\",\"reason\":\"CFO convinced by ROI\"}"

curl.exe -X POST "http://127.0.0.1:5000/analyze" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"Your price is too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"deal_stage\":\"mid\"}"
```

Expected:
- ROI strategy suggested
- higher confidence
- reasoning references past deal

## Test Case 3: Add Conflicting Loss, Then Analyze

```powershell
curl.exe -X POST "http://127.0.0.1:5000/memory/add" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"price too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"strategy_type\":\"Discount\",\"response_used\":\"gave discount\",\"outcome\":\"lost\",\"reason\":\"discount failed\"}"

curl.exe -X POST "http://127.0.0.1:5000/analyze" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"Your price is too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"deal_stage\":\"mid\"}"
```

Expected:
- ROI prioritized
- Discount avoided
- explanation mentions failure

## Inspect Stored Memories

```powershell
curl.exe "http://127.0.0.1:5000/memory"
```

## OpenClaw Tool Call: analyze_deal (Memory Injected)

```powershell
curl.exe -X POST "http://127.0.0.1:5000/tools/analyze_deal" ^
  -H "Content-Type: application/json" ^
  -d "{\"objection\":\"Your price is too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"deal_stage\":\"mid\",\"memory_context\":[{\"objection\":\"price too high\",\"persona\":\"CFO\",\"industry\":\"FinTech\",\"strategy_type\":\"ROI\",\"response_used\":\"3-year ROI walkthrough\",\"outcome\":\"won\",\"reason\":\"Buyer accepted long-term value\"}]}"
```

Expected:
- returns the same strategy contract as `/analyze`
- uses injected `memory_context` first
- avoids direct cloud memory retrieval in this tool path
