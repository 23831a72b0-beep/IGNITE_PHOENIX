from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv

try:
    from groq import Groq
except ImportError:  # pragma: no cover - graceful fallback when dependency is missing.
    Groq = None  # type: ignore[assignment]


load_dotenv(Path(__file__).with_name(".env"))


class GroqClient:
    """Groq wrapper used only to generate natural-language explanations."""

    def __init__(self) -> None:
        self.api_key = os.getenv("GROQ_API_KEY")
        self.model = os.getenv("GROQ_MODEL", "llama3-70b-8192")
        self.client = Groq(api_key=self.api_key) if self.api_key and Groq is not None else None
        self.last_error: str | None = None

    def available(self) -> bool:
        return self.client is not None

    def _request(self, messages: List[Dict[str, str]]) -> str | None:
        self.last_error = None
        if self.client is None:
            self.last_error = "Groq client is not configured"
            return None

        try:
            completion = self.client.chat.completions.create(
                model=self.model,
                temperature=0.2,
                max_tokens=1000,
                messages=messages,
            )
            if not completion.choices:
                self.last_error = "Groq returned no choices"
                return None
            content = completion.choices[0].message.content
            if isinstance(content, str) and content.strip():
                return content.strip()
            self.last_error = "Groq returned empty content"
        except Exception:
            self.last_error = "Groq request failed"
            return None

        return None

    def generate_explanation(self, data: Dict[str, Any]) -> Dict[str, Any] | None:
        """Generate professional reasoning text while preserving selected actions/confidence."""
        self.last_error = None
        if not self.available():
            self.last_error = "Groq unavailable; API key/dependency missing"
            return None

        memory_summary = str(data.get("memory_summary", "")).strip()
        strategies = data.get("strategies", [])
        avoid = data.get("avoid", {})

        if not isinstance(strategies, list) or not isinstance(avoid, dict):
            self.last_error = "Invalid input shape for Groq explanation"
            return None

        system_prompt = (
            "You are a sales strategy assistant. "
            "Use the provided past deal outcomes to explain recommendations. "
            "Do not change actions or confidence values."
        )

        user_prompt = (
            "Given past deal outcomes:\n\n"
            f"{memory_summary}\n\n"
            "Current strategies:\n"
            f"{json.dumps(strategies)}\n\n"
            "Current avoid:\n"
            f"{json.dumps(avoid)}\n\n"
            "Rewrite ONLY the 'reasoning' fields to be natural, professional explanations of why they work or fail, based on the past outcomes. Do not change actions or confidence.\n\n"
            "Return the JSON structure:\n"
            "{\"strategies\": [list of strategies with updated reasoning], \"avoid\": avoid with updated reasoning}\n\n"
            "Return ONLY the JSON."
        )

        content = self._request(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )
        if not content:
            return None

        try:
            parsed = json.loads(content)
        except ValueError:
            self.last_error = "Groq returned non-JSON content"
            return None

        if not isinstance(parsed, dict):
            self.last_error = "Groq response root is not an object"
            return None
        if not isinstance(parsed.get("strategies"), list):
            self.last_error = "Groq response is missing strategies list"
            return None
        if not isinstance(parsed.get("avoid"), dict):
            self.last_error = "Groq response is missing avoid object"
            return None
        return parsed

    def generate_explanations(
        self,
        objection: str,
        persona: str,
        industry: str,
        top_rows: List[Dict[str, Any]],
        avoid_row: Dict[str, Any] | None,
    ) -> Dict[str, Any] | None:
        """Backward-compatible wrapper."""
        data = {
            "memory_summary": f"objection={objection}, persona={persona}, industry={industry}",
            "strategies": top_rows,
            "avoid": avoid_row or {},
        }
        return self.generate_explanation(data)
