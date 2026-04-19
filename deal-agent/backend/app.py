#!/usr/bin/env python3
"""Minimal backend for a self-learning deal strategy agent."""

from __future__ import annotations

import hashlib
import random
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_cors import CORS

from groq_client import GroqClient
from hindsight_client import HindsightClient
from strategy_engine import (
    aggregate_strategy_stats,
    choose_avoid_strategy,
    choose_top_strategies,
    generic_response,
    rank_similar_memories,
)

app = Flask(__name__)
CORS(app)

load_dotenv(Path(__file__).with_name(".env"))

hindsight = HindsightClient()
groq = GroqClient()

# Local cache keeps the demo functional even if cloud endpoints are not configured.
LOCAL_MEMORY_CACHE: List[Dict[str, Any]] = []
MEMORY_CONFIDENCE_OVERRIDES: Dict[str, float] = {}
RECOMMENDATION_LOG: Dict[str, Dict[str, Any]] = {}
CRM_DEALS: Dict[str, Dict[str, Any]] = {}
CRM_CONTACTS: Dict[str, Dict[str, Any]] = {}
METRICS: Dict[str, Any] = {
    "total_queries": 0,
    "recommendations_shown": 0,
    "recommendations_accepted": 0,
    "feedback_reports": 0,
    "memory_hits": 0,
    "top1_total": 0,
    "top1_success": 0,
    "feedback_since_reflect": 0,
    "reflection_runs": 0,
    "last_reflection": None,
    "global_reflections": {"raw_facts": [], "observations": [], "mental_models": []},
    "memory_bank_mode": "shared_global_bank",
    "strategy_outcomes": {},
    "persona_outcomes": {},
}

REQUIRED_ANALYZE_FIELDS = [
    "objection",
    "buyer_persona",
    "industry",
    "deal_stage",
    "deal_size",
    "relationship_strength",
]
REQUIRED_MEMORY_FIELDS = [
    "objection",
    "persona",
    "industry",
    "strategy_type",
    "response_used",
    "outcome",
    "reason",
]
ALLOWED_OUTCOMES = {"won", "lost", "stalled"}

SYNTHETIC_CLIENTS = [
    "ABC Corp",
    "Acme Retail",
    "Northwind Health",
    "Pioneer FinTech",
    "Nimbus Logistics",
    "Summit Data",
]
SYNTHETIC_COMPETITORS = ["Salesforce", "HubSpot", "Zoho", "Freshworks", "None"]
SYNTHETIC_OBJECTIONS = [
    "Too expensive vs current vendor",
    "Implementation risk is high",
    "Missing required integrations",
    "Need stronger ROI proof",
    "Security review might delay deal",
]
SYNTHETIC_STRATEGIES = ["roi_reframe", "risk_reversal", "pilot_offer", "integration_proof", "security_pack"]
PERSONA_STYLE_MAP = {
    "cfo": "Business and ROI-first tone with quantified payback.",
    "cto": "Technical and risk-reduction tone with implementation details.",
    "procurement": "Compliance and commercial terms tone with clear process steps.",
    "vp engineering": "Execution and integration tone focused on team velocity.",
    "ceo": "Strategic and outcome-focused tone tied to growth goals.",
}


def _safe_slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", value.strip().lower())
    text = text.strip("-")
    return text or "unknown"


def _extract_interaction_signals(objection: str, context_notes: str) -> Dict[str, Any]:
    text = f"{objection} {context_notes}".lower()

    competitor = "Unknown"
    for candidate in SYNTHETIC_COMPETITORS:
        if candidate.lower() != "none" and candidate.lower() in text:
            competitor = candidate
            break

    objection_type = "general"
    if "price" in text or "expensive" in text or "discount" in text:
        objection_type = "pricing"
    elif "risk" in text or "security" in text:
        objection_type = "risk"
    elif "integration" in text or "implementation" in text:
        objection_type = "implementation"
    elif "roi" in text or "value" in text:
        objection_type = "value"

    sentiment = "neutral"
    negative_tokens = ["too expensive", "not", "delay", "blocker", "risk", "concern"]
    positive_tokens = ["works", "good", "interested", "strong", "aligned"]
    if any(token in text for token in negative_tokens):
        sentiment = "negative"
    elif any(token in text for token in positive_tokens):
        sentiment = "positive"

    return {
        "objection_type": objection_type,
        "competitor": competitor,
        "pricing_concern": objection_type == "pricing",
        "sentiment": sentiment,
    }


def _persona_reply_style(persona: str) -> str:
    return PERSONA_STYLE_MAP.get(persona.strip().lower(), "Clear and concise consultative tone.")


def _failure_pattern_explanation(similar_memories: List[Dict[str, Any]], industry: str) -> str:
    if not similar_memories:
        return "No failure pattern yet because historical memory is limited."

    losses = [m for m in similar_memories if str(m.get("outcome", "")).lower() == "lost"]
    if not losses:
        return "No dominant failure pattern in similar deals."

    by_strategy: Dict[str, int] = {}
    for memory in losses:
        strategy = str(memory.get("strategy_type", "unknown")).strip() or "unknown"
        by_strategy[strategy] = by_strategy.get(strategy, 0) + 1

    strategy = max(by_strategy.items(), key=lambda item: item[1])[0]
    return f"Most failures in similar {industry} deals occurred when using {strategy} without stronger proof steps."


def _auto_note_pack(objection: str, context_notes: str, signals: Dict[str, Any]) -> Dict[str, Any]:
    summary = (
        f"Client raised {signals.get('objection_type', 'general')} concern"
        f" against {signals.get('competitor', 'Unknown')} with {signals.get('sentiment', 'neutral')} tone."
    )
    tags = [
        str(signals.get("objection_type", "general")),
        str(signals.get("competitor", "unknown")).lower(),
        "pricing" if bool(signals.get("pricing_concern", False)) else "non_pricing",
        str(signals.get("sentiment", "neutral")),
    ]
    insight = f"Focus on {_persona_reply_style('CFO' if 'price' in objection.lower() else 'CTO')}"
    if context_notes:
        insight = f"{insight}. Context captured: {context_notes[:100]}"
    return {
        "auto_summary": summary,
        "memory_tags": list(dict.fromkeys(tags)),
        "auto_insight": insight,
    }


def _ensure_crm_entities(memory: Dict[str, Any]) -> None:
    deal_id = str(memory.get("deal_id", "")).strip()
    if not deal_id:
        return

    if deal_id not in CRM_DEALS:
        CRM_DEALS[deal_id] = {
            "deal_id": deal_id,
            "client_name": memory.get("client_name") or deal_id,
            "industry": memory.get("industry", "Unknown"),
            "status": "open",
            "last_stage": memory.get("deal_stage", "Unknown"),
            "last_objection": memory.get("objection", ""),
            "interaction_count": 0,
        }

    deal = CRM_DEALS[deal_id]
    deal["last_stage"] = memory.get("deal_stage", deal.get("last_stage"))
    deal["last_objection"] = memory.get("objection", deal.get("last_objection"))
    deal["interaction_count"] = int(deal.get("interaction_count", 0)) + 1

    outcome = str(memory.get("outcome", "")).lower()
    if outcome in {"won", "lost"}:
        deal["status"] = outcome

    contact_key = f"{deal_id}:{memory.get('persona', 'Unknown')}"
    if contact_key not in CRM_CONTACTS:
        CRM_CONTACTS[contact_key] = {
            "contact_id": contact_key,
            "deal_id": deal_id,
            "name": f"{memory.get('persona', 'Unknown')} Contact",
            "role": memory.get("persona", "Unknown"),
            "sentiment": memory.get("sentiment", "neutral"),
        }
    else:
        CRM_CONTACTS[contact_key]["sentiment"] = memory.get("sentiment", CRM_CONTACTS[contact_key].get("sentiment"))


def _validate_required(data: Dict[str, Any], required_fields: List[str]) -> List[str]:
    missing = []
    for field in required_fields:
        value = str(data.get(field, "")).strip()
        if not value:
            missing.append(field)
    return missing


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _simple_embedding(payload: Dict[str, Any]) -> List[float]:
    text = "|".join(
        [
            str(payload.get("objection", "")),
            str(payload.get("persona", "")),
            str(payload.get("industry", "")),
            str(payload.get("deal_stage", "")),
            str(payload.get("deal_size", "")),
        ]
    )
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    vector: List[float] = []
    for i in range(0, 16, 2):
        raw = int.from_bytes(digest[i : i + 2], byteorder="big")
        vector.append(round((raw / 65535.0) * 2 - 1, 4))
    return vector


def _normalize_persona(value: Any) -> str:
    persona = str(value or "").strip()
    if not persona:
        return "Unknown"
    return persona


def _normalize_analyze_payload(payload: Dict[str, Any], strict: bool) -> tuple[Dict[str, Any], List[str]]:
    persona_value = payload.get("buyer_persona") or payload.get("persona")

    normalized = {
        "objection": str(payload.get("objection", "")).strip(),
        "buyer_persona": _normalize_persona(persona_value),
        "industry": str(payload.get("industry", "")).strip(),
        "deal_stage": str(payload.get("deal_stage", "")).strip(),
        "deal_size": str(payload.get("deal_size", "")).strip(),
        "relationship_strength": str(payload.get("relationship_strength", "")).strip(),
        "context_notes": str(payload.get("context_notes", "")).strip(),
        "query_type": str(payload.get("query_type", "deal_specific")).strip().lower(),
        "persona": _normalize_persona(persona_value),
    }

    required = REQUIRED_ANALYZE_FIELDS if strict else ["objection", "buyer_persona", "industry", "deal_stage"]
    missing = _validate_required(normalized, required)

    if not normalized["deal_size"]:
        normalized["deal_size"] = "Unknown"
    if not normalized["relationship_strength"]:
        normalized["relationship_strength"] = "3"
    if normalized["query_type"] not in {"deal_specific", "pattern"}:
        normalized["query_type"] = "deal_specific"

    return normalized, missing


def _normalize_memory(data: Dict[str, Any]) -> Dict[str, Any]:
    memory_id = str(data.get("memory_id", "")).strip() or f"deal_{uuid.uuid4().hex[:8]}"
    persona = _normalize_persona(data.get("persona") or data.get("buyer_persona") or data.get("persona_tag"))
    outcome = str(data.get("outcome", "")).strip().lower()
    strategy_type = str(data.get("strategy_type") or data.get("strategy_used") or "").strip()
    confidence_score = float(data.get("confidence_score", 0.5) or 0.5)
    confidence_score = round(_clamp(confidence_score, 0.05, 1.0), 2)
    status = str(data.get("status", "active")).strip().lower() or "active"

    deal_context = data.get("deal_context") if isinstance(data.get("deal_context"), dict) else {}
    deal_stage = str(data.get("deal_stage") or deal_context.get("deal_stage") or "").strip() or "Unknown"
    deal_size = str(data.get("deal_size") or deal_context.get("deal_size") or "").strip() or "Unknown"
    relationship_strength = str(
        data.get("relationship_strength") or deal_context.get("relationship_strength") or "3"
    ).strip()
    context_notes = str(data.get("context_notes") or deal_context.get("context_notes") or "").strip()
    deal_id = str(data.get("deal_id", "")).strip()
    client_name = str(data.get("client_name", "")).strip()

    signals = _extract_interaction_signals(
        str(data.get("objection", "")).strip(),
        context_notes,
    )
    auto_pack = _auto_note_pack(str(data.get("objection", "")).strip(), context_notes, signals)

    objection_type = str(data.get("objection_type") or signals["objection_type"]).strip()
    competitor = str(data.get("competitor") or signals["competitor"]).strip()
    sentiment = str(data.get("sentiment") or signals["sentiment"]).strip()
    pricing_concern = bool(data.get("pricing_concern", signals["pricing_concern"]))

    if memory_id in MEMORY_CONFIDENCE_OVERRIDES:
        confidence_score = round(_clamp(float(MEMORY_CONFIDENCE_OVERRIDES[memory_id]), 0.05, 1.0), 2)

    return {
        "memory_id": memory_id,
        "objection": str(data.get("objection", "")).strip(),
        "persona": persona,
        "buyer_persona": persona,
        "industry": str(data.get("industry", "")).strip(),
        "deal_id": deal_id,
        "client_name": client_name,
        "objection_type": objection_type,
        "competitor": competitor,
        "pricing_concern": pricing_concern,
        "sentiment": sentiment,
        "deal_stage": deal_stage,
        "deal_size": deal_size,
        "relationship_strength": relationship_strength,
        "context_notes": context_notes,
        "auto_summary": str(data.get("auto_summary") or auto_pack["auto_summary"]),
        "auto_insight": str(data.get("auto_insight") or auto_pack["auto_insight"]),
        "memory_tags": data.get("memory_tags") if isinstance(data.get("memory_tags"), list) else auto_pack["memory_tags"],
        "deal_context": {
            "deal_stage": deal_stage,
            "objection": str(data.get("objection", "")).strip(),
            "buyer_persona": persona,
            "industry": str(data.get("industry", "")).strip(),
            "deal_size": deal_size,
            "relationship_strength": relationship_strength,
            "context_notes": context_notes,
        },
        "strategy_type": strategy_type,
        "strategy_used": strategy_type,
        "response_used": str(data.get("response_used") or data.get("strategy_used") or "").strip(),
        "outcome": outcome,
        "reason": str(data.get("reason") or data.get("outcome_notes") or "").strip(),
        "outcome_notes": str(data.get("outcome_notes") or data.get("reason") or "").strip(),
        "confidence_delta": float(data.get("confidence_delta", 0.0) or 0.0),
        "confidence_score": confidence_score,
        "persona_tag": persona,
        "timestamp": str(data.get("timestamp") or _now_iso()),
        "embedding": data.get("embedding") if isinstance(data.get("embedding"), list) else _simple_embedding(data),
        "status": "archived" if status == "archived" else "active",
        "source_recommendation_id": str(data.get("source_recommendation_id", "")).strip(),
    }


def _create_memory_record(payload: Dict[str, Any]) -> Dict[str, Any]:
    normalized = _normalize_memory(payload)
    if not normalized["memory_id"]:
        normalized["memory_id"] = f"deal_{uuid.uuid4().hex[:8]}"
    if not normalized["embedding"]:
        normalized["embedding"] = _simple_embedding(normalized)
    return normalized


def _deterministic_reasoning(strategy_type: str, stats: Dict[str, float]) -> str:
    wins = int(stats.get("wins", 0))
    losses = int(stats.get("losses", 0))
    score = stats.get("score", 0.0)
    return (
        f"{strategy_type} has {wins} wins and {losses} losses in similar deals; "
        f"success score is {score:.2f}."
    )


def _strategy_risk_label(stats: Dict[str, float]) -> str:
    confidence = float(stats.get("confidence", 0.0))
    if confidence >= 0.75:
        return "Low - strong historical support"
    if confidence >= 0.5:
        return "Medium - useful but needs careful delivery"
    return "High - mixed historical outcomes"


def _confidence_breakdown(stats: Dict[str, float]) -> Dict[str, float]:
    return {
        "historical_win_rate": round(float(stats.get("score", 0.0)), 2),
        "memory_depth": round(min(1.0, float(stats.get("occurrences", 0.0)) / 10.0), 2),
        "similarity_signal": round(min(1.0, float(stats.get("avg_similarity", 0.0)) / 12.0), 2),
        "recency_weight": round(float(stats.get("avg_recency", 1.0)), 2),
    }


def _source_memory_ids(similar_memories: List[Dict[str, Any]], strategy_type: str, limit: int = 3) -> List[str]:
    matches = [
        memory
        for memory in similar_memories
        if str(memory.get("strategy_type", "")).strip().lower() == strategy_type.strip().lower()
    ]
    matches.sort(key=lambda item: float(item.get("_retrieval_score", 0.0)), reverse=True)
    source_ids: List[str] = []
    for memory in matches[:limit]:
        memory_id = str(memory.get("memory_id", "")).strip()
        if memory_id:
            source_ids.append(memory_id)
    return source_ids


def _persona_insight(similar_memories: List[Dict[str, Any]], persona: str, industry: str) -> str:
    persona_memories = [m for m in similar_memories if str(m.get("persona", "")).lower() == persona.lower()]
    if not persona_memories:
        return f"No direct history for {persona} in {industry}. Adapting from nearby contexts."

    wins = sum(1 for m in persona_memories if str(m.get("outcome", "")).lower() == "won")
    total = len(persona_memories)
    if total == 0:
        return f"Not enough history yet for {persona}."

    top_strategy = ""
    strategy_counts: Dict[str, int] = {}
    for memory in persona_memories:
        strategy = str(memory.get("strategy_type", "")).strip()
        if strategy:
            strategy_counts[strategy] = strategy_counts.get(strategy, 0) + 1
    if strategy_counts:
        top_strategy = max(strategy_counts.items(), key=lambda item: item[1])[0]

    if top_strategy:
        return f"{persona}s in {industry} most often respond to {top_strategy} in similar negotiations."
    return f"{persona} patterns are forming; keep logging outcomes for stronger insights."


def _risk_indicator(similar_memories: List[Dict[str, Any]], relationship_strength: str, deal_stage: str) -> str:
    losses = sum(1 for memory in similar_memories if str(memory.get("outcome", "")).lower() == "lost")
    total = len(similar_memories)
    if total == 0:
        return "No risk signal yet due to limited memory."

    try:
        rel = int(float(relationship_strength))
    except ValueError:
        rel = 3

    if losses >= 3 and rel <= 2:
        return f"High risk: {losses} of {total} similar {deal_stage} deals with weak relationships were lost."
    if losses > total / 2:
        return f"Moderate risk: {losses} of {total} similar deals were lost."
    return "Low risk: most similar deals were won or recovered."


def _build_decision_summary(
    strategies: list,
    strategy_stats: dict,
    similar_memories: list,
    baseline: float = 0.2,
) -> dict:
    """Build the decision_summary block from strategy data."""
    if not strategies:
        return {
            "best_strategy": "N/A",
            "confidence": 0.0,
            "expected_win_rate": 0.0,
            "baseline_win_rate": baseline,
            "lift": 0.0,
            "reason": ["Not enough deal memory to recommend a strategy."],
        }
    top = strategies[0]
    best_name = str(top.get("action", ""))
    conf = round(float(top.get("confidence", 0.0)), 2)
    stats = strategy_stats.get(best_name, {})
    win_rate = round(float(stats.get("score", conf)), 2)
    lift = round(win_rate - baseline, 2)

    reasons: list[str] = []
    wins = int(stats.get("wins", 0))
    losses = int(stats.get("losses", 0))
    occ = int(stats.get("occurrences", 0))
    if wins > 0:
        reasons.append(f"{best_name} won {wins} of {occ} similar deals ({round(win_rate * 100)}% win rate).")
    if losses > 0 and len(strategies) > 1:
        avoid_name = strategies[-1].get("action", "")
        avoid_stats = strategy_stats.get(avoid_name, {})
        avoid_losses = int(avoid_stats.get("losses", 0))
        if avoid_losses > 0:
            reasons.append(f"{avoid_name} failed in {avoid_losses} similar deals — avoid it.")
    if lift > 0:
        reasons.append(f"+{round(lift * 100)}% above the {round(baseline * 100)}% baseline win rate.")
    if not reasons:
        reasons.append(f"Best available strategy based on {len(similar_memories)} similar deals.")

    return {
        "best_strategy": best_name,
        "confidence": conf,
        "expected_win_rate": win_rate,
        "baseline_win_rate": baseline,
        "lift": lift,
        "reason": reasons[:3],
    }


def _build_evidence(similar_memories: list, strategy_stats: dict) -> dict:
    """Build the evidence block from retrieved memories and stats."""
    sample_size = len(similar_memories)
    if sample_size < 5:
        confidence_level = "low"
    elif sample_size <= 15:
        confidence_level = "moderate"
    else:
        confidence_level = "high"

    strategy_stat_list = []
    for name, stats in strategy_stats.items():
        w = int(stats.get("wins", 0))
        l = int(stats.get("losses", 0))
        wr = round(float(stats.get("score", 0.0)), 2)
        strategy_stat_list.append(
            {"name": name, "wins": w, "losses": l, "win_rate": wr}
        )
    strategy_stat_list.sort(key=lambda x: x["win_rate"], reverse=True)

    return {
        "sample_size": sample_size,
        "strategy_stats": strategy_stat_list,
        "confidence_level": confidence_level,
    }


def _build_risk_analysis(
    strategies: list,
    avoid: dict,
    deal_size: str,
    strategy_stats: dict,
) -> dict:
    """Build the risk_analysis block with simple gain/loss estimates."""
    numeric = _parse_deal_size(deal_size)

    best_name = strategies[0]["action"] if strategies else "N/A"
    best_stats = strategy_stats.get(best_name, {})
    best_wr = float(best_stats.get("score", 0.3))
    expected_gain = _format_money(round(numeric * best_wr))

    avoid_name = str(avoid.get("action", "none"))
    avoid_stats = strategy_stats.get(avoid_name, {})
    avoid_wr = float(avoid_stats.get("score", 0.2))
    expected_loss = _format_money(round(numeric * (1 - avoid_wr)))

    risk_note = ""
    if best_wr >= 0.6:
        risk_note = "Strong historical backing — execution is the main variable."
    elif best_wr >= 0.4:
        risk_note = "Moderate support — ensure delivery matches the pitch."
    else:
        risk_note = "Limited data — treat as exploratory and collect feedback."

    impact = ""
    if avoid_name != "none":
        impact = f"Using {avoid_name} instead could cost the full deal value."
    else:
        impact = "No dominant failure strategy identified."

    return {
        "if_best_strategy": {
            "expected_gain": expected_gain,
            "risk_note": risk_note,
        },
        "if_wrong_strategy": {
            "expected_loss": expected_loss,
            "impact": impact,
        },
    }


def _build_strategy_tree(
    strategies: list,
    avoid: dict,
    persona: str,
    objection: str,
) -> list:
    """Build an adaptive 3-step strategy tree."""
    best = strategies[0]["action"] if strategies else "value_reframe"
    backup = strategies[1]["action"] if len(strategies) > 1 else "risk_reversal"
    avoid_name = str(avoid.get("action", "none"))

    obj_short = objection[:60] if len(objection) > 60 else objection

    tree = [
        {
            "step": "Start",
            "action": f"Lead with {best} — address \"{obj_short}\" directly using {persona}-appropriate proof.",
        },
        {
            "condition": "If pushback",
            "action": f"Switch to {backup}. Offer a concrete next step (pilot, case study, or working session).",
        },
        {
            "condition": "If still resistant",
            "action": f"Propose a low-commitment validation step. Do NOT fall back to {avoid_name}."
            if avoid_name != "none"
            else "Propose a low-commitment validation step. Ask what proof they need to move forward.",
        },
    ]
    return tree


def _parse_deal_size(deal_size: str) -> float:
    """Parse deal size string to a rough numeric value."""
    import re as _re
    text = deal_size.strip().upper()
    cleaned = _re.sub(r"[^0-9.KMCRL]", "", text)
    nums = _re.findall(r"[\d.]+", cleaned)
    if not nums:
        return 100000.0  # sensible default
    num = float(nums[0])
    if "M" in text:
        return num * 1_000_000
    if "K" in text:
        return num * 1_000
    if "CR" in text:
        return num * 10_000_000
    if "L" in text:
        return num * 100_000
    return num


def _format_money(amount: float) -> str:
    """Format a numeric amount as $-string."""
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.1f}M"
    if amount >= 1_000:
        return f"${int(amount / 1_000)}K"
    return f"${int(amount)}"



def _dedupe_memories(memories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    deduped: Dict[str, Dict[str, Any]] = {}
    for memory in memories:
        memory_id = str(memory.get("memory_id", "")).strip()
        if not memory_id:
            memory_id = f"anon_{hash(str(memory))}"
        deduped[memory_id] = memory
    return list(deduped.values())


def _apply_confidence_delta(memory_id: str, delta: float) -> None:
    for memory in LOCAL_MEMORY_CACHE:
        if str(memory.get("memory_id", "")) != memory_id:
            continue
        previous = float(memory.get("confidence_score", 0.5) or 0.5)
        updated = _clamp(previous + delta, 0.05, 1.0)
        memory["confidence_delta"] = round(float(memory.get("confidence_delta", 0.0) or 0.0) + delta, 3)
        memory["confidence_score"] = round(updated, 2)
        if updated < 0.3:
            memory["status"] = "archived"
        MEMORY_CONFIDENCE_OVERRIDES[memory_id] = round(updated, 2)
        return

    previous = float(MEMORY_CONFIDENCE_OVERRIDES.get(memory_id, 0.5))
    updated = _clamp(previous + delta, 0.05, 1.0)
    MEMORY_CONFIDENCE_OVERRIDES[memory_id] = round(updated, 2)


def _update_outcome_counters(persona: str, strategy: str, outcome: str) -> None:
    persona_key = persona or "Unknown"
    strategy_key = strategy or "Unknown"

    persona_row = METRICS["persona_outcomes"].setdefault(persona_key, {"won": 0, "lost": 0, "stalled": 0})
    strategy_row = METRICS["strategy_outcomes"].setdefault(strategy_key, {"won": 0, "lost": 0, "stalled": 0})

    if outcome not in {"won", "lost", "stalled"}:
        return

    persona_row[outcome] += 1
    strategy_row[outcome] += 1


def _run_periodic_reflection() -> None:
    """Run lightweight global reflection every few feedback updates."""
    if METRICS["feedback_since_reflect"] < 3:
        return

    try:
        combined = _dedupe_memories(hindsight.list_memories(limit=200) + LOCAL_MEMORY_CACHE)
        reflection = hindsight.reflect_patterns(combined)
        METRICS["global_reflections"] = reflection
        METRICS["last_reflection"] = _now_iso()
        METRICS["reflection_runs"] += 1
        METRICS["feedback_since_reflect"] = 0
    except Exception:
        # Reflection should never break feedback flow.
        app.logger.exception("Periodic reflect() failed; continuing without reflection update")


def _coerce_memory_context(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []

    normalized: List[Dict[str, Any]] = []
    for raw in value:
        if not isinstance(raw, dict):
            continue
        normalized.append(_create_memory_record(raw))
    return normalized


@app.get("/")
def root() -> Any:
    return jsonify(
        {
            "service": "Self-learning Deal Strategy Agent",
            "status": "ok",
            "memory_bank": {
                "mode": "shared_global_bank",
                "bank_id": hindsight.bank_id,
            },
            "flow": {
                "pre_call": "recall() + reflect() -> strategy",
                "post_call": "retain() + confidence_update",
            },
            "endpoints": {
                "POST /memory/add": "Store one deal memory",
                "POST /interaction/capture": "Capture a raw interaction and extract structured signals",
                "GET /memory": "List memories",
                "POST /analyze": "Get top strategies and avoid action",
                "POST /feedback/report": "Report outcome for a recommendation",
                "GET /metrics": "Get learning and performance metrics",
                "POST /demo/seed": "Generate synthetic interactions for demo",
                "GET /demo/story": "Get guided call-1/call-5/call-20 demo storyline",
                "POST /search/recall": "Search similar past deals with filters",
                "GET /deals/<deal_id>/timeline": "Timeline of interactions for a deal",
                "POST /followup/generate": "Generate follow-up email draft",
                "GET/POST /crm/deals": "List or create deals",
                "GET /crm/contacts": "List contacts",
                "POST /assist/live": "Real-time assist mode using current interaction",
            },
        }
    )


@app.get("/crm/deals")
def crm_list_deals() -> Any:
    deals = sorted(CRM_DEALS.values(), key=lambda item: str(item.get("deal_id", "")))
    return jsonify({"deals": deals})


@app.post("/crm/deals")
def crm_create_deal() -> Any:
    payload = request.get_json(silent=True) or {}
    client_name = str(payload.get("client_name", "")).strip()
    industry = str(payload.get("industry", "")).strip() or "Unknown"
    if not client_name:
        return jsonify({"error": "client_name is required"}), 400

    deal_id = str(payload.get("deal_id", "")).strip() or f"{_safe_slug(client_name)}-{uuid.uuid4().hex[:4]}"
    if deal_id in CRM_DEALS:
        return jsonify({"error": "deal_id already exists"}), 409

    CRM_DEALS[deal_id] = {
        "deal_id": deal_id,
        "client_name": client_name,
        "industry": industry,
        "status": "open",
        "last_stage": str(payload.get("deal_stage", "Discovery")),
        "last_objection": "",
        "interaction_count": 0,
    }
    return jsonify({"status": "ok", "deal": CRM_DEALS[deal_id]})


@app.get("/crm/contacts")
def crm_list_contacts() -> Any:
    contacts = sorted(CRM_CONTACTS.values(), key=lambda item: str(item.get("contact_id", "")))
    return jsonify({"contacts": contacts})


@app.post("/interaction/capture")
def capture_interaction() -> Any:
    payload = request.get_json(silent=True) or {}
    objection = str(payload.get("objection", "")).strip()
    persona = _normalize_persona(payload.get("buyer_persona") or payload.get("persona"))
    industry = str(payload.get("industry", "")).strip()
    deal_stage = str(payload.get("deal_stage", "")).strip() or "Discovery"
    context_notes = str(payload.get("context_notes", "")).strip()

    if not objection or not industry:
        return jsonify({"error": "objection and industry are required"}), 400

    signals = _extract_interaction_signals(objection, context_notes)
    auto_pack = _auto_note_pack(objection, context_notes, signals)
    memory = _create_memory_record(
        {
            "deal_id": str(payload.get("deal_id", "")).strip() or f"deal_{uuid.uuid4().hex[:6]}",
            "client_name": str(payload.get("client_name", "")).strip() or "Unknown Client",
            "objection": objection,
            "persona": persona,
            "industry": industry,
            "deal_stage": deal_stage,
            "deal_size": str(payload.get("deal_size", "Unknown")),
            "relationship_strength": str(payload.get("relationship_strength", "3")),
            "context_notes": context_notes,
            "strategy_type": str(payload.get("strategy_type", "discovery_followup")),
            "response_used": str(payload.get("response_used", "Initial qualification follow-up")),
            "outcome": str(payload.get("outcome", "stalled")).lower(),
            "reason": str(payload.get("reason", "Captured from interaction log")),
            "objection_type": signals["objection_type"],
            "competitor": signals["competitor"],
            "pricing_concern": signals["pricing_concern"],
            "sentiment": signals["sentiment"],
            "auto_summary": auto_pack["auto_summary"],
            "auto_insight": auto_pack["auto_insight"],
            "memory_tags": auto_pack["memory_tags"],
        }
    )

    LOCAL_MEMORY_CACHE.append(memory)
    _update_outcome_counters(memory["persona"], memory["strategy_type"], memory["outcome"])
    _ensure_crm_entities(memory)
    _ensure_crm_entities(memory)
    hindsight.retain_memory(memory)

    return jsonify(
        {
            "status": "ok",
            "memory_id": memory["memory_id"],
            "structured_memory": {
                "objection_type": memory.get("objection_type"),
                "competitor": memory.get("competitor"),
                "pricing_concern": memory.get("pricing_concern"),
                "sentiment": memory.get("sentiment"),
                "auto_summary": memory.get("auto_summary"),
                "auto_insight": memory.get("auto_insight"),
                "memory_tags": memory.get("memory_tags", []),
            },
        }
    )


@app.post("/demo/seed")
def demo_seed() -> Any:
    payload = request.get_json(silent=True) or {}
    count = int(payload.get("count", 12) or 12)
    count = max(3, min(50, count))
    store_cloud = bool(payload.get("store_cloud", False))

    created: List[Dict[str, Any]] = []
    for _ in range(count):
        client = random.choice(SYNTHETIC_CLIENTS)
        persona = random.choice(["CFO", "CTO", "Procurement", "VP Engineering", "CEO"])
        industry = random.choice(["FinTech", "Healthcare", "SaaS", "Retail", "Logistics"])
        objection = random.choice(SYNTHETIC_OBJECTIONS)
        competitor = random.choice(SYNTHETIC_COMPETITORS)
        strategy = random.choice(SYNTHETIC_STRATEGIES)
        outcome = random.choices(["won", "lost", "stalled"], weights=[0.5, 0.3, 0.2], k=1)[0]
        deal_stage = random.choice(["Discovery", "Evaluation", "Negotiation", "Procurement", "Closing"])
        notes = f"Client compared us with {competitor}; key objection: {objection}."

        record = _create_memory_record(
            {
                "deal_id": f"{_safe_slug(client)}-{random.randint(1, 4)}",
                "client_name": client,
                "objection": objection,
                "persona": persona,
                "industry": industry,
                "deal_stage": deal_stage,
                "deal_size": random.choice(["$0-$25K", "$25K-$50K", "$50K-$100K", "$100K+"]),
                "relationship_strength": str(random.randint(1, 5)),
                "context_notes": notes,
                "strategy_type": strategy,
                "response_used": f"Applied {strategy} with quantified proof",
                "outcome": outcome,
                "reason": "Synthetic seed for demo storyline",
                "competitor": competitor,
            }
        )

        LOCAL_MEMORY_CACHE.append(record)
        _update_outcome_counters(record["persona"], record["strategy_type"], record["outcome"])
        created.append(record)

    if store_cloud:
        for memory in created:
            try:
                hindsight.retain_memory(memory)
            except Exception:
                app.logger.exception("Cloud retain failed during demo seed; continuing with local-only memories")

    return jsonify(
        {
            "status": "ok",
            "seeded": len(created),
            "stored_in_cloud": store_cloud,
            "examples": [
                {
                    "deal_id": item.get("deal_id"),
                    "client_name": item.get("client_name"),
                    "objection": item.get("objection"),
                    "outcome": item.get("outcome"),
                }
                for item in created[:3]
            ],
        }
    )


@app.get("/demo/story")
def demo_story() -> Any:
    total = len(LOCAL_MEMORY_CACHE)
    c1 = "Generic response based on best-practice playbook"
    c5 = "Memory-informed strategy using similar objections"
    c20 = "Persona-adapted and evidence-backed recommendation with high confidence"

    if total >= 5:
        c1 = "Early memory: basic similarity used for strategy selection"
    if total >= 12:
        c5 = "Mid memory: objection and persona patterns start shaping strategy"
    if total >= 20:
        c20 = "Mature memory: strong cross-deal patterns with confidence calibration"

    return jsonify(
        {
            "story": [
                {"call": 1, "stage": "generic", "description": c1},
                {"call": 5, "stage": "improving", "description": c5},
                {"call": 20, "stage": "expert", "description": c20},
            ],
            "memory_count": total,
        }
    )


@app.post("/search/recall")
def search_recall() -> Any:
    payload = request.get_json(silent=True) or {}
    objection = str(payload.get("objection", "")).strip().lower()
    industry = str(payload.get("industry", "")).strip().lower()
    persona = str(payload.get("persona", "")).strip().lower()
    competitor = str(payload.get("competitor", "")).strip().lower()
    outcome = str(payload.get("outcome", "")).strip().lower()
    status = str(payload.get("status", "")).strip().lower()
    tags = payload.get("tags", [])
    tag_list = [str(tag).strip().lower() for tag in tags if str(tag).strip()] if isinstance(tags, list) else []

    combined = _dedupe_memories(hindsight.list_memories(limit=200) + LOCAL_MEMORY_CACHE)

    matches = []
    for memory in combined:
        if objection and objection not in str(memory.get("objection", "")).lower():
            continue
        if industry and industry != str(memory.get("industry", "")).lower():
            continue
        if persona and persona != str(memory.get("persona", "")).lower():
            continue
        if competitor and competitor != str(memory.get("competitor", "")).lower():
            continue
        if outcome and outcome != str(memory.get("outcome", "")).lower():
            continue
        if status and status != str(memory.get("status", "")).lower():
            continue
        memory_tags = [str(tag).strip().lower() for tag in memory.get("memory_tags", [])] if isinstance(memory.get("memory_tags"), list) else []
        if tag_list and not all(tag in memory_tags for tag in tag_list):
            continue
        matches.append(memory)

    matches = sorted(matches, key=lambda m: str(m.get("timestamp", "")), reverse=True)[:20]
    wins = [m for m in matches if str(m.get("outcome", "")).lower() == "won"]

    return jsonify(
        {
            "matches": matches,
            "what_worked": [m.get("strategy_type") for m in wins[:5]],
            "summary": f"Found {len(matches)} similar deals; {len(wins)} were won.",
        }
    )


@app.post("/assist/live")
def assist_live() -> Any:
    payload = request.get_json(silent=True) or {}
    live_input = {
        "objection": str(payload.get("objection", "")).strip(),
        "buyer_persona": _normalize_persona(payload.get("buyer_persona") or payload.get("persona")),
        "industry": str(payload.get("industry", "")).strip(),
        "deal_stage": str(payload.get("deal_stage", "Discovery")).strip(),
        "deal_size": str(payload.get("deal_size", "Unknown")).strip() or "Unknown",
        "relationship_strength": str(payload.get("relationship_strength", "3")).strip() or "3",
        "context_notes": str(payload.get("context_notes", "")).strip(),
        "query_type": str(payload.get("query_type", "deal_specific")).strip().lower(),
    }
    response, status_code = _analyze_payload(live_input, use_cloud_memory=True, strict=False)
    if status_code != 200:
        return jsonify(response), status_code

    response["assist_mode"] = {
        "live": True,
        "next_step": "Use top strategy now, then log outcome with feedback.",
    }
    return jsonify(response), 200


@app.get("/deals/<deal_id>/timeline")
def deal_timeline(deal_id: str) -> Any:
    combined = _dedupe_memories(hindsight.list_memories(limit=200) + LOCAL_MEMORY_CACHE)
    timeline = [m for m in combined if str(m.get("deal_id", "")).strip() == deal_id.strip()]
    timeline.sort(key=lambda m: str(m.get("timestamp", "")))

    return jsonify(
        {
            "deal_id": deal_id,
            "timeline": [
                {
                    "timestamp": item.get("timestamp"),
                    "deal_stage": item.get("deal_stage"),
                    "objection": item.get("objection"),
                    "strategy_type": item.get("strategy_type"),
                    "outcome": item.get("outcome"),
                }
                for item in timeline
            ],
        }
    )


@app.post("/followup/generate")
def generate_followup() -> Any:
    payload = request.get_json(silent=True) or {}
    client_name = str(payload.get("client_name", "Prospect")).strip() or "Prospect"
    persona = _normalize_persona(payload.get("buyer_persona") or payload.get("persona"))
    objection = str(payload.get("objection", "your concern")).strip() or "your concern"
    top_strategy = str(payload.get("top_strategy", "value_reframe")).strip() or "value_reframe"
    risk = str(payload.get("risk_indicator", "")).strip()

    email = (
        f"Hi {client_name},\n\n"
        f"Thanks for the discussion today. You raised a key concern around: {objection}.\n"
        f"Based on similar successful deals, I recommend we align on a {top_strategy} path and quantify ROI in the next session.\n"
        f"Persona focus: {_persona_reply_style(persona)}\n"
        f"Risk note: {risk or 'We will proactively de-risk implementation milestones.'}\n\n"
        "Proposed next step: 30-minute working session to validate outcomes, timeline, and ownership.\n\n"
        "Best regards,\nDeal Team"
    )
    return jsonify({"email": email})


@app.post("/memory/add")
def add_memory() -> Any:
    payload = request.get_json(silent=True) or {}
    missing = _validate_required(payload, REQUIRED_MEMORY_FIELDS)
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400

    memory = _create_memory_record(payload)

    # Keep memory structure strict for demo and scoring quality.
    if memory["outcome"] not in ALLOWED_OUTCOMES:
        return jsonify({"error": "outcome must be 'won', 'lost', or 'stalled'"}), 400

    # Keep a local safety copy so read/analyze can continue if cloud retrieval is down.
    LOCAL_MEMORY_CACHE.append(memory)
    _update_outcome_counters(memory["persona"], memory["strategy_type"], memory["outcome"])

    stored_in_cloud = hindsight.store_memory(memory)
    if stored_in_cloud:
        app.logger.info("Stored memory in Hindsight Cloud")
    else:
        app.logger.warning("Cloud store failed; falling back to local cache: %s", hindsight.last_store_error)

    return jsonify({
        "status": "ok",
        "stored_in_cloud": stored_in_cloud,
        "memory_id": memory["memory_id"],
        "confidence_score": memory["confidence_score"],
    })


@app.get("/memory")
def list_memory() -> Any:
    cloud_memories = hindsight.list_memories(limit=200)
    normalized_cloud = [_create_memory_record(memory) for memory in cloud_memories]
    combined = _dedupe_memories(normalized_cloud + LOCAL_MEMORY_CACHE)

    if not hindsight.last_list_error:
        app.logger.info("Returning %s memories (cloud + local merge)", len(combined))
        return jsonify({"memories": combined})

    app.logger.warning("Cloud list failed; returning local cache: %s", hindsight.last_list_error)
    return jsonify({"memories": LOCAL_MEMORY_CACHE})


@app.post("/analyze")
def analyze() -> Any:
    payload = request.get_json(silent=True) or {}
    response, status_code = _analyze_payload(payload, use_cloud_memory=True, strict=True)
    return jsonify(response), status_code


@app.post("/tools/analyze_deal")
def analyze_deal_tool() -> Any:
    """OpenClaw-facing tool endpoint. Expects memory to be injected by the agent layer."""
    payload = request.get_json(silent=True) or {}
    response, status_code = _analyze_payload(payload, use_cloud_memory=False, strict=False)
    return jsonify(response), status_code


@app.post("/feedback/report")
def report_feedback() -> Any:
    payload = request.get_json(silent=True) or {}

    outcome = str(payload.get("outcome", "")).strip().lower()
    if outcome not in ALLOWED_OUTCOMES:
        return jsonify({"error": "outcome must be 'won', 'lost', or 'stalled'"}), 400

    recommendation_id = str(payload.get("recommendation_id", "")).strip()
    accepted = bool(payload.get("accepted", True))
    strategy_used = str(payload.get("strategy_used") or payload.get("selected_strategy") or "").strip()
    outcome_notes = str(payload.get("outcome_notes", "")).strip() or "Outcome reported by user"

    recommendation = RECOMMENDATION_LOG.get(recommendation_id)
    if recommendation is None:
        return jsonify({"error": "recommendation_id not found"}), 404

    METRICS["feedback_reports"] += 1
    if accepted:
        METRICS["recommendations_accepted"] += 1

    if not strategy_used:
        strategy_used = str(recommendation.get("top_action", "")).strip()

    source_map = recommendation.get("strategy_sources", {}) if isinstance(recommendation.get("strategy_sources"), dict) else {}
    source_ids = source_map.get(strategy_used, []) if isinstance(source_map.get(strategy_used, []), list) else []

    if strategy_used == recommendation.get("top_action"):
        METRICS["top1_total"] += 1
        if outcome == "won":
            METRICS["top1_success"] += 1

    delta = 0.0
    if outcome == "won":
        delta = 0.1
    elif outcome == "lost":
        delta = -0.15
    elif outcome == "stalled":
        delta = -0.05

    for memory_id in source_ids:
        _apply_confidence_delta(str(memory_id), delta)

    input_context = recommendation.get("input", {}) if isinstance(recommendation.get("input", {}), dict) else {}
    new_memory_payload = {
        "objection": input_context.get("objection", ""),
        "persona": input_context.get("buyer_persona") or input_context.get("persona") or "Unknown",
        "industry": input_context.get("industry", ""),
        "deal_stage": input_context.get("deal_stage", "Unknown"),
        "deal_size": input_context.get("deal_size", "Unknown"),
        "relationship_strength": input_context.get("relationship_strength", "3"),
        "context_notes": input_context.get("context_notes", ""),
        "strategy_type": strategy_used,
        "strategy_used": strategy_used,
        "response_used": strategy_used,
        "outcome": outcome,
        "reason": outcome_notes,
        "outcome_notes": outcome_notes,
        "confidence_delta": delta,
        "confidence_score": _clamp(0.5 + delta, 0.05, 1.0),
        "source_recommendation_id": recommendation_id,
    }
    new_memory = _create_memory_record(new_memory_payload)
    LOCAL_MEMORY_CACHE.append(new_memory)
    _update_outcome_counters(new_memory["persona"], strategy_used, outcome)
    _ensure_crm_entities(new_memory)
    hindsight.retain_memory(new_memory)

    METRICS["feedback_since_reflect"] += 1
    _run_periodic_reflection()

    return jsonify(
        {
            "status": "ok",
            "feedback_recorded": True,
            "strategy_used": strategy_used,
            "outcome": outcome,
            "memory_id": new_memory["memory_id"],
            "updated_source_memories": source_ids,
        }
    )


@app.get("/metrics")
def metrics() -> Any:
    total_memories = len([m for m in LOCAL_MEMORY_CACHE if str(m.get("status", "active")) != "archived"])
    archived_memories = len([m for m in LOCAL_MEMORY_CACHE if str(m.get("status", "")) == "archived"])

    recommendation_acceptance_rate = (
        METRICS["recommendations_accepted"] / METRICS["recommendations_shown"]
        if METRICS["recommendations_shown"]
        else 0.0
    )
    memory_utilization = (
        METRICS["memory_hits"] / METRICS["total_queries"] if METRICS["total_queries"] else 0.0
    )
    strategy_precision = (
        METRICS["top1_success"] / METRICS["top1_total"] if METRICS["top1_total"] else 0.0
    )
    feedback_loop_closure = (
        METRICS["feedback_reports"] / METRICS["recommendations_shown"]
        if METRICS["recommendations_shown"]
        else 0.0
    )

    won = 0
    lost = 0
    for values in METRICS["strategy_outcomes"].values():
        won += int(values.get("won", 0))
        lost += int(values.get("lost", 0))
    win_rate = won / (won + lost) if (won + lost) else 0.0
    baseline = 0.45
    win_rate_lift = win_rate - baseline

    avg_confidence = 0.0
    if total_memories > 0:
        avg_confidence = sum(float(m.get("confidence_score", 0.5)) for m in LOCAL_MEMORY_CACHE if str(m.get("status", "active")) != "archived") / total_memories

    leaderboard = []
    for strategy, values in METRICS["strategy_outcomes"].items():
        sw = int(values.get("won", 0))
        sl = int(values.get("lost", 0))
        total = sw + sl
        rate = sw / total if total else 0.0
        leaderboard.append({"strategy": strategy, "wins": sw, "losses": sl, "win_rate": round(rate, 3)})
    leaderboard.sort(key=lambda item: item["win_rate"], reverse=True)

    return jsonify(
        {
            "recommendation_acceptance_rate": round(recommendation_acceptance_rate, 3),
            "win_rate_lift": round(win_rate_lift, 3),
            "strategy_precision": round(strategy_precision, 3),
            "memory_utilization": round(memory_utilization, 3),
            "feedback_loop_closure": round(feedback_loop_closure, 3),
            "confidence_calibration": round(strategy_precision - abs(strategy_precision - avg_confidence), 3),
            "memory_bank_mode": METRICS["memory_bank_mode"],
            "reflection_runs": METRICS["reflection_runs"],
            "last_reflection": METRICS["last_reflection"],
            "global_reflections": METRICS["global_reflections"],
            "dashboard": {
                "total_memories": total_memories,
                "archived_memories": archived_memories,
                "avg_confidence": round(avg_confidence, 3),
                "win_loss_by_persona": METRICS["persona_outcomes"],
                "strategy_leaderboard": leaderboard[:5],
            },
        }
    )


def _analyze_payload(payload: Dict[str, Any], use_cloud_memory: bool, strict: bool) -> tuple[Dict[str, Any], int]:
    normalized_input, missing = _normalize_analyze_payload(payload, strict=strict)
    if missing:
        return {"error": f"Missing required fields: {', '.join(missing)}"}, 400

    METRICS["total_queries"] += 1

    objection = normalized_input["objection"]
    persona = normalized_input["buyer_persona"]
    industry = normalized_input["industry"]
    deal_stage = normalized_input["deal_stage"]
    relationship_strength = normalized_input["relationship_strength"]
    query_type = normalized_input["query_type"]

    query = {
        "objection": objection,
        "persona": persona,
        "industry": industry,
        "deal_stage": deal_stage,
    }

    # PRE-CALL: recall() -> deal-specific memory retrieval.
    if use_cloud_memory:
        recalled_memories = hindsight.recall_memories(query, top_k=80)
        if not hindsight.last_retrieve_error:
            app.logger.info("Using %s memories from Hindsight Cloud recall()", len(recalled_memories))
            candidate_memories = [_create_memory_record(memory) for memory in recalled_memories]
        else:
            app.logger.warning(
                "Cloud recall() failed; falling back to local cache: %s",
                hindsight.last_retrieve_error,
            )
            candidate_memories = [_create_memory_record(memory) for memory in LOCAL_MEMORY_CACHE]
    else:
        injected_memory = _coerce_memory_context(payload.get("memory_context", []))
        if injected_memory:
            app.logger.info("Using %s injected memories from OpenClaw context", len(injected_memory))
            candidate_memories = injected_memory
        else:
            app.logger.info("No injected memory_context; using local cache for OpenClaw tool call")
            candidate_memories = [_create_memory_record(memory) for memory in LOCAL_MEMORY_CACHE]

    similar_memories = rank_similar_memories(
        candidate_memories,
        objection=objection,
        persona=persona,
        industry=industry,
        deal_stage=deal_stage,
        top_k=20,
    )

    if similar_memories:
        METRICS["memory_hits"] += 1

    # PRE-CALL: reflect() -> observations and mental models from recalled memory.
    reflection_scope = similar_memories
    if query_type == "pattern":
        reflection_scope = _dedupe_memories(hindsight.list_memories(limit=200) + LOCAL_MEMORY_CACHE)

    try:
        reflection = hindsight.reflect_patterns(
            reflection_scope,
            persona=persona,
            industry=industry,
            deal_stage=deal_stage,
        )
    except Exception:
        # Reflection must not block strategy generation.
        app.logger.exception("reflect() failed; continuing with recall-only strategy generation")
        reflection = {"raw_facts": [], "observations": [], "mental_models": []}

    recommendation_id = f"rec_{uuid.uuid4().hex[:10]}"

    if not similar_memories:
        cold = generic_response()
        cold["overall_confidence"] = 0.2
        cold["persona_insight"] = cold.get(
            "persona_insight",
            f"I don't have past data yet for {persona}. This recommendation uses general best practice.",
        )
        cold["risk_indicator"] = "Limited memory. Treat recommendation as exploratory."
        cold["win_probability"] = 0.2
        cold["observation_layer"] = reflection
        cold["pipeline_trace"] = {
            "raw_input": normalized_input,
            "structuring": {
                "fields": ["objection", "buyer_persona", "industry", "deal_stage", "deal_size", "relationship_strength"],
                "query_type": query_type,
            },
            "storage": {"shared_bank": hindsight.bank_id, "stored_local_count": len(LOCAL_MEMORY_CACHE)},
            "retrieval": {"recalled": len(candidate_memories), "similar": len(similar_memories)},
            "reasoning": {"mode": "cold_start_fallback", "confidence": 0.2},
        }
        cold["recommendation_id"] = recommendation_id
        # Decision-grade blocks (cold start)
        cold["decision_summary"] = _build_decision_summary(cold["strategies"], {}, [], baseline=0.2)
        cold["evidence"] = _build_evidence([], {})
        cold["risk_analysis"] = _build_risk_analysis(
            cold["strategies"],
            cold.get("avoid", {"action": "none"}),
            normalized_input.get("deal_size", "Unknown"),
            {},
        )
        cold["strategy_tree"] = _build_strategy_tree(
            cold["strategies"],
            cold.get("avoid", {"action": "none"}),
            persona,
            objection,
        )
        METRICS["recommendations_shown"] += 1
        RECOMMENDATION_LOG[recommendation_id] = {
            "input": normalized_input,
            "top_action": cold["strategies"][0]["action"],
            "strategy_sources": {s["action"]: s.get("source_memories", []) for s in cold["strategies"]},
            "timestamp": _now_iso(),
        }
        return cold, 200

    strategy_stats = aggregate_strategy_stats(similar_memories)
    if not strategy_stats:
        cold = generic_response()
        cold["overall_confidence"] = 0.2
        cold["win_probability"] = 0.2
        cold["observation_layer"] = reflection
        cold["pipeline_trace"] = {
            "raw_input": normalized_input,
            "structuring": {
                "fields": ["objection", "buyer_persona", "industry", "deal_stage", "deal_size", "relationship_strength"],
                "query_type": query_type,
            },
            "storage": {"shared_bank": hindsight.bank_id, "stored_local_count": len(LOCAL_MEMORY_CACHE)},
            "retrieval": {"recalled": len(candidate_memories), "similar": len(similar_memories)},
            "reasoning": {"mode": "generic_due_to_no_strategy_stats", "confidence": 0.2},
        }
        cold["recommendation_id"] = recommendation_id
        # Decision-grade blocks (no stats)
        cold["decision_summary"] = _build_decision_summary(cold["strategies"], {}, similar_memories, baseline=0.2)
        cold["evidence"] = _build_evidence(similar_memories, {})
        cold["risk_analysis"] = _build_risk_analysis(
            cold["strategies"],
            cold.get("avoid", {"action": "none"}),
            normalized_input.get("deal_size", "Unknown"),
            {},
        )
        cold["strategy_tree"] = _build_strategy_tree(
            cold["strategies"],
            cold.get("avoid", {"action": "none"}),
            persona,
            objection,
        )
        METRICS["recommendations_shown"] += 1
        RECOMMENDATION_LOG[recommendation_id] = {
            "input": normalized_input,
            "top_action": cold["strategies"][0]["action"],
            "strategy_sources": {s["action"]: s.get("source_memories", []) for s in cold["strategies"]},
            "timestamp": _now_iso(),
        }
        return cold, 200

    top_pairs = choose_top_strategies(strategy_stats, limit=2)
    avoid_pair = choose_avoid_strategy(strategy_stats)

    strategies = []
    for idx, (strategy_type, stats) in enumerate(top_pairs, start=1):
        source_memories = _source_memory_ids(similar_memories, strategy_type, limit=3)
        strategies.append(
            {
                "rank": idx,
                "action": strategy_type,
                "reasoning": _deterministic_reasoning(strategy_type, stats),
                "confidence": float(stats.get("confidence", 0.0)),
                "source_memories": source_memories,
                "risk": _strategy_risk_label(stats),
                "confidence_breakdown": _confidence_breakdown(stats),
            }
        )

    avoid = {
        "action": "none",
        "reasoning": "No clear low-performing strategy from similar memories.",
    }
    if avoid_pair is not None:
        avoid_type, avoid_stats = avoid_pair
        avoid = {
            "action": avoid_type,
            "reasoning": (
                f"Avoid {avoid_type}: it has {int(avoid_stats.get('losses', 0))} losses "
                f"across {int(avoid_stats.get('occurrences', 0))} similar deals."
            ),
        }

    # LLM is used only to improve explanation readability.
    llm_rows = [
        {
            "action": item["action"],
            "reasoning": item["reasoning"],
            "confidence": item["confidence"],
            "stats": strategy_stats.get(item["action"], {}),
        }
        for item in strategies
    ]
    llm_avoid = {
        "action": avoid["action"],
        "reasoning": avoid["reasoning"],
        "stats": strategy_stats.get(avoid["action"], {}),
    }

    memory_summary_lines = []
    for strategy_type, stats in top_pairs:
        memory_summary_lines.append(
            (
                f"{strategy_type}: wins={int(stats.get('wins', 0))}, "
                f"losses={int(stats.get('losses', 0))}, "
                f"score={float(stats.get('score', 0.0)):.2f}"
            )
        )
    if avoid_pair is not None:
        avoid_type, avoid_stats = avoid_pair
        memory_summary_lines.append(
            (
                f"avoid_candidate={avoid_type}: wins={int(avoid_stats.get('wins', 0))}, "
                f"losses={int(avoid_stats.get('losses', 0))}, "
                f"score={float(avoid_stats.get('score', 0.0)):.2f}"
            )
        )
    observation_lines = reflection.get("observations", []) if isinstance(reflection, dict) else []
    mental_model_lines = reflection.get("mental_models", []) if isinstance(reflection, dict) else []
    if isinstance(observation_lines, list):
        for line in observation_lines[:3]:
            memory_summary_lines.append(f"observation={line}")
    if isinstance(mental_model_lines, list):
        for line in mental_model_lines[:2]:
            memory_summary_lines.append(f"mental_model={line}")
    memory_summary = "\n".join(memory_summary_lines)

    llm_result = None
    try:
        llm_result = groq.generate_explanation(
            {
                "memory_summary": memory_summary,
                "strategies": llm_rows,
                "avoid": llm_avoid,
            }
        )
    except Exception:
        # Safety net: keep deterministic reasonings if LLM/function-calling fails.
        app.logger.exception("Groq explanation failed unexpectedly; using deterministic fallback")

    if not isinstance(llm_result, dict):
        app.logger.info(
            "Using deterministic fallback reasoning for /analyze response: %s",
            groq.last_error or "unknown LLM error",
        )

    if isinstance(llm_result, dict):
        llm_strategies = llm_result.get("strategies")
        llm_avoid_result = llm_result.get("avoid")

        if isinstance(llm_strategies, list):
            merged = []
            for i, base in enumerate(strategies):
                if i < len(llm_strategies) and isinstance(llm_strategies[i], dict):
                    merged.append(
                        {
                            "rank": base["rank"],
                            "action": base["action"],
                            "reasoning": str(llm_strategies[i].get("reasoning", base["reasoning"])),
                            "confidence": base["confidence"],
                            "source_memories": base["source_memories"],
                            "risk": base["risk"],
                            "confidence_breakdown": base["confidence_breakdown"],
                        }
                    )
                else:
                    merged.append(base)
            strategies = merged

        if isinstance(llm_avoid_result, dict):
            avoid = {
                "action": avoid["action"],
                "reasoning": str(llm_avoid_result.get("reasoning", avoid["reasoning"])),
            }

    overall_confidence = 0.0
    if strategies:
        overall_confidence = sum(float(item.get("confidence", 0.0)) for item in strategies) / len(strategies)

    # ── Decision-grade output blocks ──
    decision_summary = _build_decision_summary(strategies, strategy_stats, similar_memories)
    evidence = _build_evidence(similar_memories, strategy_stats)
    risk_analysis = _build_risk_analysis(
        strategies,
        avoid,
        normalized_input.get("deal_size", "Unknown"),
        strategy_stats,
    )
    strategy_tree = _build_strategy_tree(strategies, avoid, persona, objection)

    response = {
        "strategies": strategies,
        "avoid": avoid,
        "persona_insight": _persona_insight(similar_memories, persona, industry),
        "recommended_tone": _persona_reply_style(persona),
        "overall_confidence": round(overall_confidence, 2),
        "win_probability": round(overall_confidence, 2),
        "risk_indicator": _risk_indicator(similar_memories, relationship_strength, deal_stage),
        "failure_explanation": _failure_pattern_explanation(similar_memories, industry),
        "observation_layer": reflection,
        "decision_summary": decision_summary,
        "evidence": evidence,
        "risk_analysis": risk_analysis,
        "strategy_tree": strategy_tree,
        "pipeline_trace": {
            "raw_input": normalized_input,
            "structuring": {
                "fields": ["objection", "buyer_persona", "industry", "deal_stage", "deal_size", "relationship_strength"],
                "query_type": query_type,
            },
            "storage": {"shared_bank": hindsight.bank_id, "stored_local_count": len(LOCAL_MEMORY_CACHE)},
            "retrieval": {"recalled": len(candidate_memories), "similar": len(similar_memories)},
            "reasoning": {
                "mode": "memory_plus_reflection",
                "top_action": strategies[0]["action"] if strategies else "",
                "confidence": round(overall_confidence, 2),
            },
            "output": {
                "recommendation_id": recommendation_id,
                "strategies": len(strategies),
            },
        },
        "recommendation_id": recommendation_id,
    }

    METRICS["recommendations_shown"] += 1
    RECOMMENDATION_LOG[recommendation_id] = {
        "input": normalized_input,
        "top_action": strategies[0]["action"] if strategies else "",
        "strategy_sources": {item["action"]: item.get("source_memories", []) for item in strategies},
        "timestamp": _now_iso(),
    }

    return response, 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)
#http://localhost:8000
#http://127.0.0.1:5000