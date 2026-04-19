#!/usr/bin/env python3
"""Minimal end-to-end tester for the Deal Agent Flask backend.

Run:
    python test_api.py

Requires:
    pip install requests
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict

import requests

BASE_URL = "http://127.0.0.1:5000"

ANALYZE_PAYLOAD = {
    "objection": "Your price is too high",
    "persona": "CFO",
    "industry": "FinTech",
    "deal_stage": "mid",
}

MEMORY_ROI = {
    "objection": "price too high",
    "persona": "CFO",
    "industry": "FinTech",
    "strategy_type": "ROI",
    "response_used": "ROI explanation",
    "outcome": "won",
    "reason": "CFO convinced by ROI",
}

MEMORY_DISCOUNT_LOSS = {
    "objection": "price too high",
    "persona": "CFO",
    "industry": "FinTech",
    "strategy_type": "Discount",
    "response_used": "gave discount",
    "outcome": "lost",
    "reason": "discount failed",
}


def pretty(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2)


def call_analyze() -> Dict[str, Any]:
    response = requests.post(f"{BASE_URL}/analyze", json=ANALYZE_PAYLOAD, timeout=20)
    response.raise_for_status()
    return response.json()


def add_memory(memory: Dict[str, Any]) -> Dict[str, Any]:
    response = requests.post(f"{BASE_URL}/memory/add", json=memory, timeout=20)
    response.raise_for_status()
    return response.json()


def get_memory() -> Dict[str, Any]:
    response = requests.get(f"{BASE_URL}/memory", timeout=20)
    response.raise_for_status()
    return response.json()


def main() -> int:
    print("=== TEST CASE 1: NO MEMORY ===")
    result_1 = call_analyze()
    print(pretty(result_1))

    print("\nExpected:")
    print("- generic strategies")
    print("- low confidence")
    print("- no strong memory reasoning")

    print("\n=== TEST CASE 2: ADD WINNING ROI MEMORY ===")
    add_result_1 = add_memory(MEMORY_ROI)
    print("/memory/add response:")
    print(pretty(add_result_1))

    result_2 = call_analyze()
    print("/analyze after ROI memory:")
    print(pretty(result_2))

    print("\nExpected:")
    print("- ROI strategy suggested")
    print("- higher confidence")
    print("- reasoning references past deal")

    print("\n=== TEST CASE 3: ADD CONFLICTING DISCOUNT LOSS ===")
    add_result_2 = add_memory(MEMORY_DISCOUNT_LOSS)
    print("/memory/add response:")
    print(pretty(add_result_2))

    result_3 = call_analyze()
    print("/analyze after conflict:")
    print(pretty(result_3))

    print("\nExpected:")
    print("- ROI prioritized")
    print("- Discount avoided")
    print("- explanation mentions failure")

    print("\n=== MEMORY SNAPSHOT ===")
    memory_state = get_memory()
    print(pretty(memory_state))

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except requests.RequestException as exc:
        print(f"Request failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
