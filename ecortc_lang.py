"""Load phrases, voice and command keywords from lang/<code>.json."""

from __future__ import annotations

import json
import os
from typing import Any

LANG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lang")
DEFAULT_LANG = os.environ.get("ECOROBOT_LANG", "cs")


def available() -> list[str]:
    return sorted(f[:-5] for f in os.listdir(LANG_DIR) if f.endswith(".json"))


def load(code: str = DEFAULT_LANG) -> dict[str, Any]:
    if code not in available():
        raise ValueError(f"unknown language {code!r}, available: {', '.join(available())}")
    with open(os.path.join(LANG_DIR, f"{code}.json"), encoding="utf-8") as fh:
        return json.load(fh)
