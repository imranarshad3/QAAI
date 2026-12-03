"""Tolerant JSON extraction from model output.

Models wrap JSON in prose or fences even when asked not to. Recovering it here
is cheaper than a repair round-trip, but the result is still schema-validated
upstream before anything acts on it.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL | re.IGNORECASE)


def extract_json(text: str) -> tuple[Any, bool]:
    """Return (parsed, recovered). `recovered` is True if we had to salvage it."""
    if not text or not text.strip():
        raise ValueError("Model returned an empty response.")

    raw = text.strip()
    try:
        return json.loads(raw), False
    except json.JSONDecodeError:
        pass

    for candidate in _FENCE.findall(raw):
        try:
            return json.loads(candidate), True
        except json.JSONDecodeError:
            continue

    # Fall back to the first balanced {...} or [...] block.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = raw.find(opener)
        if start == -1:
            continue
        depth = 0
        in_str = False
        escape = False
        for i in range(start, len(raw)):
            ch = raw[i]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(raw[start : i + 1]), True
                    except json.JSONDecodeError:
                        break
    raise ValueError("Model response did not contain parseable JSON.")
