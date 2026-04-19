# Skill: Deal Strategy Analysis

## Purpose
Use the `analyze_deal` tool to generate strategy recommendations from structured deal context.

## When To Use
Use this skill when the user asks how to respond to a sales objection or requests next-step strategy.

## Required Inputs
- objection
- persona
- industry
- deal_stage

## Tool Contract
Tool name: `analyze_deal`

Input JSON:
```json
{
  "objection": "string",
  "persona": "string",
  "industry": "string",
  "deal_stage": "string"
}
```

Output JSON:
```json
{
  "strategies": [
    { "action": "string", "reasoning": "string", "confidence": 0.0 }
  ],
  "avoid": { "action": "string", "reasoning": "string" }
}
```

## Notes
- Do not manually query memory APIs in conversation flow.
- Rely on OpenClaw + Hindsight plugin auto-recall for memory context.
- If tool fails, explain fallback reasoning and request missing structured input.
