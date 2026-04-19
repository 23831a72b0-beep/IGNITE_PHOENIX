"""Vercel serverless entry point — wraps the Flask app."""

import sys
import os

# Make the backend package importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "deal-agent", "backend"))

from app import app  # noqa: E402
