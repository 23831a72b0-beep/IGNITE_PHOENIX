#!/usr/bin/env python3
"""Post multiple memory records to the local Flask backend."""

from __future__ import annotations

import json
import sys

import requests

BASE_URL = "http://127.0.0.1:5000"

MEMORIES = [
    {
        "objection": "price too high",
        "persona": "CFO",
        "industry": "FinTech",
        "strategy_type": "ROI",
        "response_used": "ROI explanation",
        "outcome": "won",
        "reason": "CFO convinced by ROI",
    },
    {
        "objection": "price too high",
        "persona": "CFO",
        "industry": "FinTech",
        "strategy_type": "Discount",
        "response_used": "gave discount",
        "outcome": "lost",
        "reason": "discount failed",
    },
    {
        "objection": "integration issues",
        "persona": "CTO",
        "industry": "SaaS",
        "strategy_type": "Technical Proof",
        "response_used": "shared architecture",
        "outcome": "won",
        "reason": "technical clarity helped",
    },
]


def main() -> int:
    url = f"{BASE_URL}/memory/add"

    for i, memory in enumerate(MEMORIES, start=1):
        try:
            response = requests.post(url, json=memory, timeout=20)
            print(f"[{i}] status={response.status_code} body={response.text.strip()}")
        except requests.RequestException as exc:
            print(f"[{i}] request failed: {exc}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
