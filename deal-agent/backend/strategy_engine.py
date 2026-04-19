from __future__ import annotations

from datetime import datetime, timezone
import re
from collections import defaultdict
from typing import Any, Dict, List, Tuple

WON_OUTCOMES = {"won", "win", "closed_won", "success"}
LOST_OUTCOMES = {"lost", "loss", "closed_lost", "failed", "failure"}
GENERIC_STRATEGIES = [
    "value_reframe",
    "risk_reversal",
]


def normalize_text(value: Any) -> str:
    return str(value or "").strip().lower()


def tokenize(text: str) -> List[str]:
    return [token for token in re.findall(r"[a-z0-9]+", normalize_text(text)) if len(token) > 2]


def _parse_timestamp(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _recency_weight(timestamp: Any) -> float:
    dt = _parse_timestamp(timestamp)
    if dt is None:
        return 1.0

    now = datetime.now(timezone.utc)
    days_old = max(0.0, (now - dt).total_seconds() / 86400.0)
    if days_old <= 30:
        return 1.5
    if days_old <= 90:
        return 1.25
    if days_old <= 180:
        return 1.1
    if days_old <= 365:
        return 1.0
    return 0.85


def similarity_score(memory: Dict[str, Any], objection: str, persona: str, industry: str, deal_stage: str) -> int:
    score = 0

    memory_persona = normalize_text(memory.get("persona") or memory.get("persona_tag"))
    memory_industry = normalize_text(memory.get("industry"))
    memory_objection = normalize_text(memory.get("objection"))
    memory_stage = normalize_text(memory.get("deal_stage") or (memory.get("deal_context") or {}).get("deal_stage"))

    if memory_persona and memory_persona == normalize_text(persona):
        score += 5
    if memory_industry and memory_industry == normalize_text(industry):
        score += 2
    if memory_stage and memory_stage == normalize_text(deal_stage):
        score += 3

    query_keywords = set(tokenize(objection))
    memory_keywords = set(tokenize(memory_objection))
    score += len(query_keywords.intersection(memory_keywords))

    return score


def rank_similar_memories(
    memories: List[Dict[str, Any]],
    objection: str,
    persona: str,
    industry: str,
    deal_stage: str,
    top_k: int = 20,
) -> List[Dict[str, Any]]:
    scored: List[Tuple[float, Dict[str, Any]]] = []
    for memory in memories:
        if normalize_text(memory.get("status")) == "archived":
            continue

        score = similarity_score(memory, objection, persona, industry, deal_stage)
        if score <= 0:
            continue

        confidence_weight = float(memory.get("confidence_score", 0.5) or 0.5)
        recency = _recency_weight(memory.get("timestamp"))
        retrieval_score = float(score) * max(0.2, confidence_weight) * recency

        enriched = dict(memory)
        enriched["_similarity_score"] = score
        enriched["_retrieval_score"] = round(retrieval_score, 4)
        enriched["_recency_weight"] = round(recency, 4)
        scored.append((retrieval_score, enriched))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [memory for _, memory in scored[:top_k]]


def _outcome_bucket(outcome: Any) -> str:
    normalized = normalize_text(outcome)
    if normalized in WON_OUTCOMES:
        return "win"
    if normalized in LOST_OUTCOMES:
        return "loss"
    return "other"


def aggregate_strategy_stats(memories: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    stats: Dict[str, Dict[str, float]] = defaultdict(
        lambda: {
            "wins": 0.0,
            "losses": 0.0,
            "stalled": 0.0,
            "occurrences": 0.0,
            "score": 0.0,
            "confidence": 0.0,
            "avg_similarity": 0.0,
            "avg_recency": 0.0,
            "avg_memory_confidence": 0.0,
            "retrieval_score_sum": 0.0,
            "similarity_sum": 0.0,
            "recency_sum": 0.0,
            "memory_confidence_sum": 0.0,
        }
    )

    for memory in memories:
        strategy_type = str(memory.get("strategy_type") or "").strip()
        if not strategy_type:
            continue

        bucket = _outcome_bucket(memory.get("outcome"))
        if bucket == "other" and normalize_text(memory.get("outcome")) != "stalled":
            continue

        stats[strategy_type]["occurrences"] += 1
        if bucket == "win":
            stats[strategy_type]["wins"] += 1
        elif bucket == "loss":
            stats[strategy_type]["losses"] += 1
        else:
            stats[strategy_type]["stalled"] += 1

        stats[strategy_type]["retrieval_score_sum"] += float(memory.get("_retrieval_score", 0.0))
        stats[strategy_type]["similarity_sum"] += float(memory.get("_similarity_score", 0.0))
        stats[strategy_type]["recency_sum"] += float(memory.get("_recency_weight", 1.0))
        stats[strategy_type]["memory_confidence_sum"] += float(memory.get("confidence_score", 0.5))

    for strategy_type, values in stats.items():
        occurrences = values["occurrences"]
        wins = values["wins"]
        losses = values["losses"]

        if occurrences <= 0:
            continue

        # Core score required by contract: wins / total occurrences.
        values["score"] = round(wins / occurrences, 4)

        avg_similarity = values["similarity_sum"] / occurrences
        avg_recency = values["recency_sum"] / occurrences
        avg_memory_confidence = values["memory_confidence_sum"] / occurrences

        evidence_factor = min(1.0, 0.45 + (occurrences / 12.0))
        weighted_score = values["score"] * avg_memory_confidence * min(1.2, avg_recency)
        values["confidence"] = round(max(0.1, min(1.0, weighted_score * evidence_factor)), 2)
        values["avg_similarity"] = round(avg_similarity, 2)
        values["avg_recency"] = round(avg_recency, 2)
        values["avg_memory_confidence"] = round(avg_memory_confidence, 2)
        values["retrieval_score_sum"] = round(values["retrieval_score_sum"], 4)

        # Keep signed net outcome visible for explainability/debugging.
        values["net"] = wins - losses

    return dict(stats)


def choose_top_strategies(strategy_stats: Dict[str, Dict[str, float]], limit: int = 2) -> List[Tuple[str, Dict[str, float]]]:
    ranked = sorted(
        strategy_stats.items(),
        key=lambda item: (item[1].get("score", 0.0), item[1].get("occurrences", 0.0), item[1].get("wins", 0.0)),
        reverse=True,
    )
    return ranked[:limit]


def choose_avoid_strategy(strategy_stats: Dict[str, Dict[str, float]]) -> Tuple[str, Dict[str, float]] | None:
    if not strategy_stats:
        return None

    loss_candidates = [
        item for item in strategy_stats.items() if item[1].get("losses", 0.0) > 0
    ]
    if not loss_candidates:
        return None

    ranked = sorted(
        loss_candidates,
        key=lambda item: (item[1].get("score", 0.0), -item[1].get("losses", 0.0), item[1].get("occurrences", 0.0)),
    )
    return ranked[0]


def generic_response() -> Dict[str, Any]:
    return {
        "strategies": [
            {
                "rank": 1,
                "action": GENERIC_STRATEGIES[0],
                "reasoning": "No similar memory found yet. Start by reframing value against the objection and collect outcome feedback.",
                "confidence": 0.3,
                "source_memories": [],
                "risk": "Medium",
            },
            {
                "rank": 2,
                "action": GENERIC_STRATEGIES[1],
                "reasoning": "Offer a low-risk next step such as a pilot or success criteria to reduce buyer uncertainty.",
                "confidence": 0.25,
                "source_memories": [],
                "risk": "Medium",
            },
        ],
        "avoid": {
            "action": "unstructured_pitch",
            "reasoning": "Avoid ad-hoc responses without a measurable strategy type because they are hard to learn from.",
        },
        "persona_insight": "Not enough persona-specific memory yet. Collect outcomes to learn patterns.",
        "overall_confidence": 0.35,
    }
