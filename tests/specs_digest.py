"""The pinned Home specs digest, read from the one fixture that holds it.

Tests import HOME_SPECS_SHA256 from here instead of writing the hex. A change to the
Home capabilities moves the digest on purpose: run `python scripts/update_specs_digest.py`.
"""
import json
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "home_specs_digest.json"

HOME_SPECS_SHA256 = json.loads(FIXTURE.read_text(encoding="utf-8"))["home_specs_sha256"]
