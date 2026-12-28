#!/usr/bin/env python3
"""Check Ecovacs Bearer JWT expiry without ever printing or logging the token.

Exit codes:
  0  Token valid and TTL >= --warn-hours (default 48h)
  2  Token valid but TTL < --warn-hours
  3  Token expired
  1  Missing/unreadable/malformed token file
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import time
import urllib.request
from typing import Any

DEFAULT_TOKEN_FILE = os.environ.get(
    "ECOROBOT_TOKEN_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"),
)


def inspect_token_file(path: str, warn_hours: float = 48.0, now: float | None = None) -> tuple[int, dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
        parts = token.split(".")
        if len(parts) != 3:
            return 1, {"status": "invalid", "error": "not a 3-part JWT"}
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)):
            return 1, {"status": "invalid", "error": "missing exp claim"}
    except Exception as exc:
        return 1, {"status": "error", "error": repr(exc)}

    now_ts = time.time() if now is None else now
    ttl_h = (float(exp) - now_ts) / 3600.0
    exp_iso = dt.datetime.fromtimestamp(float(exp), tz=dt.timezone.utc).isoformat()
    if ttl_h <= 0:
        return 3, {"status": "expired", "ttl_hours": round(ttl_h, 2), "expires_at_utc": exp_iso}
    if ttl_h < warn_hours:
        return 2, {"status": "expiring_soon", "ttl_hours": round(ttl_h, 2), "expires_at_utc": exp_iso}
    return 0, {"status": "ok", "ttl_hours": round(ttl_h, 2), "expires_at_utc": exp_iso}


def post_webhook(url: str, message: str) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps({"message": message}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()


def main() -> int:
    ap = argparse.ArgumentParser(description="Check Ecovacs JWT expiry safely")
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--warn-hours", type=float, default=48.0)
    ap.add_argument("--webhook-url", default="", help="optional POST webhook URL notified on exit code >= 2")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    rc, info = inspect_token_file(args.token_file, warn_hours=args.warn_hours)
    if args.webhook_url and rc >= 2:
        try:
            post_webhook(args.webhook_url, f"Ecovacs token {info['status']}: TTL={info.get('ttl_hours')}h (exp {info.get('expires_at_utc')})")
        except Exception as exc:
            info["webhook_error"] = repr(exc)

    if args.json:
        print(json.dumps(info, ensure_ascii=False))
    else:
        print(f"[token-watch] status={info['status']} ttl_hours={info.get('ttl_hours')} expires_at_utc={info.get('expires_at_utc')}")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
