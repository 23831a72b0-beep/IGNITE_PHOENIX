#!/usr/bin/env python3
"""Load deal records from JSON and store them as Hindsight memories.

Usage:
    python backend/load_hindsight_memory.py data/deals.json --api-url https://your-hindsight-api/memories

Environment variables:
    HINDSIGHT_API_URL   Optional fallback for --api-url
    HINDSIGHT_API_KEY   Optional API key (sent as Bearer token)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REQUIRED_FIELDS = (
    "objection",
    "persona",
    "industry",
    "strategy_type",
    "response_used",
    "outcome",
    "reason",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Load deal records from a JSON file into Hindsight memory."
    )
    parser.add_argument("json_file", help="Path to JSON file with deal records")
    parser.add_argument(
        "--api-url",
        default=os.getenv("HINDSIGHT_API_URL"),
        help="Hindsight memory API endpoint (or set HINDSIGHT_API_URL)",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("HINDSIGHT_API_KEY"),
        help="Hindsight API key (or set HINDSIGHT_API_KEY)",
    )
    return parser.parse_args()


def load_records(path: Path) -> List[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        records = data
    elif isinstance(data, dict) and isinstance(data.get("records"), list):
        records = data["records"]
    else:
        raise ValueError(
            "JSON must be either a list of records or an object with a 'records' list."
        )

    normalized: List[Dict[str, Any]] = []
    for i, item in enumerate(records, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Record #{i} is not a JSON object.")
        normalized.append(item)
    return normalized


def build_memory(record: Dict[str, Any]) -> Dict[str, Any]:
    return {field: record.get(field) for field in REQUIRED_FIELDS}


def post_memory(api_url: str, api_key: str | None, memory: Dict[str, Any]) -> None:
    payload = {"memory": memory}
    body = json.dumps(payload).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = Request(api_url, data=body, headers=headers, method="POST")
    with urlopen(req, timeout=20) as response:
        if response.status < 200 or response.status >= 300:
            raise RuntimeError(f"API returned non-success status: {response.status}")


def main() -> int:
    args = parse_args()

    if not args.api_url:
        print("Error: --api-url is required (or set HINDSIGHT_API_URL).", file=sys.stderr)
        return 1

    json_path = Path(args.json_file)
    if not json_path.exists():
        print(f"Error: file not found: {json_path}", file=sys.stderr)
        return 1

    try:
        records = load_records(json_path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"Error loading records: {exc}", file=sys.stderr)
        return 1

    total = len(records)
    success = 0

    for i, record in enumerate(records, start=1):
        memory = build_memory(record)
        try:
            post_memory(args.api_url, args.api_key, memory)
            success += 1
            print(f"[{i}/{total}] Stored memory")
        except (HTTPError, URLError, OSError, RuntimeError) as exc:
            print(f"[{i}/{total}] Failed: {exc}", file=sys.stderr)

    print(f"Done. Stored {success}/{total} memories.")
    return 0 if success == total else 2


if __name__ == "__main__":
    raise SystemExit(main())
