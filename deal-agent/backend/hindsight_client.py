from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))


REQUIRED_MEMORY_KEYS = {
    "objection",
    "persona",
    "industry",
    "strategy_type",
    "response_used",
    "outcome",
    "reason",
}

class HindsightClient:
    """Minimal Hindsight Cloud client for store/search/list operations."""

    def __init__(self) -> None:
        self.api_key = os.getenv("HINDSIGHT_API_KEY")
        self.base_url = (os.getenv("HINDSIGHT_API_URL") or "").rstrip("/")
        self.bank_id = os.getenv("HINDSIGHT_BANK_ID", "DEAL-AGENT")
        self.last_store_error: str | None = None
        self.last_retrieve_error: str | None = None
        self.last_list_error: str | None = None

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
            headers["x-api-key"] = self.api_key
        return headers

    def _configured(self) -> bool:
        if not self.api_key or not self.base_url:
            return False
        return True

    def is_configured(self) -> bool:
        return self._configured()

    def _bank_base(self) -> str:
        return f"{self.base_url}/v1/default/banks/{self.bank_id}"

    def _ensure_bank(self) -> bool:
        if not self._configured():
            return False

        url = self._bank_base()
        payload = {
            "name": self.bank_id,
            "retain_mission": "Store and recall deal strategy outcomes for sales guidance.",
            "reflect_mission": "Learn winning and losing strategy patterns from past deals.",
        }

        try:
            self._request_json("PUT", url, payload)
            return True
        except requests.RequestException as exc:
            self.last_store_error = f"Bank setup failed: {exc}"
            return False
        except ValueError as exc:
            self.last_store_error = f"Bank setup failed: invalid response ({exc})"
            return False

    def _extract_memory_from_item(self, item: Dict[str, Any]) -> Dict[str, Any] | None:
        if not isinstance(item, dict):
            return None

        if REQUIRED_MEMORY_KEYS.issubset(item.keys()):
            return {key: item.get(key) for key in REQUIRED_MEMORY_KEYS}

        memory_obj = item.get("memory")
        if isinstance(memory_obj, dict) and REQUIRED_MEMORY_KEYS.issubset(memory_obj.keys()):
            return {key: memory_obj.get(key) for key in REQUIRED_MEMORY_KEYS}

        text = item.get("text") or item.get("content")
        if isinstance(text, str):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict) and REQUIRED_MEMORY_KEYS.issubset(parsed.keys()):
                    return {key: parsed.get(key) for key in REQUIRED_MEMORY_KEYS}
            except ValueError:
                inferred = self._infer_from_narrative(item, text)
                if inferred is not None:
                    return inferred

        metadata = item.get("metadata")
        if isinstance(metadata, dict) and REQUIRED_MEMORY_KEYS.issubset(metadata.keys()):
            return {key: metadata.get(key) for key in REQUIRED_MEMORY_KEYS}

        return None

    def _infer_from_narrative(self, item: Dict[str, Any], text: str) -> Dict[str, Any] | None:
        lower_text = text.lower()

        outcome = ""
        if "deal won" in lower_text:
            outcome = "won"
        elif "deal lost" in lower_text:
            outcome = "lost"

        objection = ""
        objection_match = re.search(r"objection(?:\s+of|\s+was)?\s+'([^']+)'", text, flags=re.IGNORECASE)
        if objection_match:
            objection = objection_match.group(1).strip()

        strategy_phrase = ""
        strategy_match = re.search(r"using\s+(.+?)\s+strategy", text, flags=re.IGNORECASE)
        if strategy_match:
            strategy_phrase = strategy_match.group(1).strip()

        strategy_type = strategy_phrase
        response_used = strategy_phrase

        tags = item.get("tags") if isinstance(item.get("tags"), list) else []
        persona = ""
        industry = ""
        for tag in tags:
            if not isinstance(tag, str):
                continue
            if tag.lower().startswith("persona:"):
                persona = tag.split(":", 1)[1].strip()
            if tag.lower().startswith("industry:"):
                industry = tag.split(":", 1)[1].strip()

        reason = ""
        parts = [part.strip() for part in text.split("|") if part.strip()]
        if len(parts) > 1:
            reason = parts[-1]
            if reason.lower().startswith("when:"):
                reason = ""

        if not all([outcome, objection, persona, industry, strategy_type]):
            return None

        return {
            "objection": objection,
            "persona": persona,
            "industry": industry,
            "strategy_type": strategy_type,
            "response_used": response_used,
            "outcome": outcome,
            "reason": reason or "Derived from Hindsight memory text",
        }

    def _extract_memories(self, payload: Any) -> List[Dict[str, Any]]:
        if isinstance(payload, list):
            extracted: List[Dict[str, Any]] = []
            for item in payload:
                if not isinstance(item, dict):
                    continue
                memory = self._extract_memory_from_item(item)
                if memory is not None:
                    extracted.append(memory)
            return extracted

        if isinstance(payload, dict):
            for key in ("memories", "results", "data", "items"):
                value = payload.get(key)
                if isinstance(value, list):
                    memories: List[Dict[str, Any]] = []
                    for item in value:
                        if not isinstance(item, dict):
                            continue
                        memory = self._extract_memory_from_item(item)
                        if memory is not None:
                            memories.append(memory)
                    return memories
        return []

    def _request_json(self, method: str, url: str, payload: Dict[str, Any] | None = None) -> Any:
        response = requests.request(
            method=method,
            url=url,
            json=payload,
            headers=self._headers(),
            timeout=20,
        )
        response.raise_for_status()
        if not response.text:
            return {}
        return response.json()

    def store_memory(self, memory: Dict[str, Any]) -> bool:
        print("[Hindsight] storing memory")
        self.last_store_error = None

        if not self._configured():
            self.last_store_error = "Missing HINDSIGHT_API_KEY or HINDSIGHT_API_URL"
            print(f"[Hindsight] store failed: {self.last_store_error}")
            return False

        if not self._ensure_bank():
            print(f"[Hindsight] store failed: {self.last_store_error}")
            return False

        payload = {
            "items": [
                {
                    "content": json.dumps(memory),
                    "context": "deal_strategy",
                    "metadata": {key: str(value) for key, value in memory.items()},
                    "tags": [
                        f"persona:{memory.get('persona', '')}",
                        f"industry:{memory.get('industry', '')}",
                    ],
                }
            ],
            "async": False,
        }

        url = f"{self._bank_base()}/memories"
        try:
            self._request_json("POST", url, payload)
            print(f"[Hindsight] memory stored via {url}")
            return True
        except requests.RequestException as exc:
            self.last_store_error = f"{url} -> {exc}"
        except ValueError as exc:
            self.last_store_error = f"{url} -> Invalid JSON response: {exc}"

        print(f"[Hindsight] store failed: {self.last_store_error}")
        return False

    def retain_memory(self, memory: Dict[str, Any]) -> bool:
        """Explicit retain() naming for post-call memory updates."""
        return self.store_memory(memory)

    def retrieve_similar_memories(self, query: Dict[str, Any], top_k: int = 50) -> List[Dict[str, Any]]:
        print("[Hindsight] retrieving similar memories")
        self.last_retrieve_error = None

        if not self._configured():
            self.last_retrieve_error = "Missing HINDSIGHT_API_KEY or HINDSIGHT_API_URL"
            print(f"[Hindsight] retrieve failed: {self.last_retrieve_error}")
            return []

        payload = {
            "query": (
                f"objection: {query.get('objection', '')}; "
                f"persona: {query.get('persona', '')}; "
                f"industry: {query.get('industry', '')}"
            ),
            "budget": "mid",
            "max_tokens": 2048,
        }

        url = f"{self._bank_base()}/memories/recall"
        try:
            data = self._request_json("POST", url, payload)
            memories = self._extract_memories(data)
            print(f"[Hindsight] fetched {len(memories)} memories via {url}")
            return memories[:top_k]
        except requests.RequestException as exc:
            self.last_retrieve_error = f"{url} -> {exc}"
        except ValueError as exc:
            self.last_retrieve_error = f"{url} -> Invalid JSON response: {exc}"

        print(f"[Hindsight] retrieve failed: {self.last_retrieve_error}")
        return []

    def recall_memories(self, query: Dict[str, Any], top_k: int = 50) -> List[Dict[str, Any]]:
        """Explicit recall() naming for pre-call retrieval."""
        return self.retrieve_similar_memories(query, top_k=top_k)

    def reflect_patterns(
        self,
        memories: List[Dict[str, Any]],
        persona: str = "",
        industry: str = "",
        deal_stage: str = "",
        max_items: int = 3,
    ) -> Dict[str, Any]:
        """Generate compact observations and mental models from recalled memories."""
        scoped = memories
        if persona:
            scoped = [m for m in scoped if str(m.get("persona", "")).strip().lower() == persona.strip().lower()]
        if industry:
            scoped = [m for m in scoped if str(m.get("industry", "")).strip().lower() == industry.strip().lower()]

        scoped = scoped[:50]
        raw_facts: List[str] = []
        for memory in scoped[:max_items]:
            raw_facts.append(
                (
                    f"{memory.get('persona', 'Unknown')} | {memory.get('industry', 'Unknown')} | "
                    f"{memory.get('strategy_type', 'Unknown')} | outcome={memory.get('outcome', 'unknown')}"
                )
            )

        strategy_stats: Dict[str, Dict[str, int]] = {}
        for memory in scoped:
            strategy = str(memory.get("strategy_type", "")).strip()
            if not strategy:
                continue
            row = strategy_stats.setdefault(strategy, {"wins": 0, "losses": 0, "stalled": 0})
            outcome = str(memory.get("outcome", "")).strip().lower()
            if outcome == "won":
                row["wins"] += 1
            elif outcome == "lost":
                row["losses"] += 1
            elif outcome == "stalled":
                row["stalled"] += 1

        observations: List[str] = []
        for strategy, stats in sorted(strategy_stats.items(), key=lambda item: item[1]["wins"], reverse=True)[:max_items]:
            total = stats["wins"] + stats["losses"] + stats["stalled"]
            if total == 0:
                continue
            observations.append(
                f"{strategy} succeeded {stats['wins']} out of {total} times in similar history"
            )

        mental_models: List[str] = []
        if observations:
            top = observations[0]
            persona_label = persona or "this buyer persona"
            industry_label = industry or "this industry"
            stage_label = deal_stage or "this deal stage"
            mental_models.append(
                f"For {persona_label} in {industry_label} at {stage_label}, prioritize historically successful value framing before discounts"
            )
            mental_models.append(f"Pattern anchor: {top}")

        return {
            "raw_facts": raw_facts,
            "observations": observations,
            "mental_models": mental_models,
        }

    def list_memories(self, limit: int = 200) -> List[Dict[str, Any]]:
        print("[Hindsight] listing memories")
        self.last_list_error = None

        if not self._configured():
            self.last_list_error = "Missing HINDSIGHT_API_KEY or HINDSIGHT_API_URL"
            print(f"[Hindsight] list failed: {self.last_list_error}")
            return []

        url = f"{self._bank_base()}/memories/list"
        params = {"limit": limit, "offset": 0}
        try:
            response = requests.get(url, headers=self._headers(), params=params, timeout=20)
            response.raise_for_status()
            data: Any = {}
            if response.text:
                data = response.json()
            memories = self._extract_memories(data)
            print(f"[Hindsight] fetched {len(memories)} memories via {url}")
            return memories
        except requests.RequestException as exc:
            self.last_list_error = f"{url} -> {exc}"
        except ValueError as exc:
            self.last_list_error = f"{url} -> Invalid JSON response: {exc}"

        print(f"[Hindsight] list failed: {self.last_list_error}")
        return []


_DEFAULT_CLIENT = HindsightClient()


def store_memory(data: Dict[str, Any]) -> bool:
    return _DEFAULT_CLIENT.store_memory(data)


def retrieve_similar_memories(query: Dict[str, Any], top_k: int = 50) -> List[Dict[str, Any]]:
    return _DEFAULT_CLIENT.retrieve_similar_memories(query, top_k=top_k)


def list_memories(limit: int = 200) -> List[Dict[str, Any]]:
    return _DEFAULT_CLIENT.list_memories(limit=limit)
