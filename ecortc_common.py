"""Shared constants, JWT decoding, HTTP helpers, and EcoRTC signaling utilities."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import random
import string
import time
import urllib.request
import uuid
from typing import Any

API_APP = "https://api-app.dc-eu.ww.ecouser.net"
API_NGIOT = "https://api-ngiot.dc-eu.ww.ecouser.net"
MQTT_HOST = "mq-eu.ecouser.net"
MQTT_PORT = 443

DEFAULT_TOKEN_FILE = os.environ.get(
    "ECOROBOT_TOKEN_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"),
)


def decode_jwt_claims(token: str) -> dict[str, Any]:
    """Decode the payload JSON of a JWT without logging or exposing the token."""
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(part))


def rand_id(n: int = 16) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def http_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 12,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def app_headers(token: str) -> dict[str, str]:
    return {
        "authorization": f"Bearer {token}",
        "token": token,
        "appid": "ecovacs",
        "plat": "android",
        "country": "CZ",
        "lang": "CS",
        "v": "3.18.0",
        "ts": str(int(time.time() * 1000)),
        "x-eco-v": "3.18.0",
        "x-eco-request-id": str(uuid.uuid4()),
        "content-type": "application/json; charset=utf-8",
        "accept": "application/json",
        "user-agent": "okhttp/4.9.1",
    }


def ngiot_call(
    token: str,
    eid: str,
    et: str,
    er: str,
    apn: str,
    data: dict[str, Any] | list[Any],
    *,
    ct: str = "q",
    timeout: float = 12,
) -> dict[str, Any]:
    si = rand_id(16)
    url = f"{API_NGIOT}/api/iot/endpoint/control?si={si}&ct={ct}&eid={eid}&et={et}&er={er}&apn={apn}&fmt=j"
    body = {
        "body": {"data": data},
        "header": {
            "channel": "Android",
            "m": "request",
            "pri": 2,
            "reqid": rand_id(6),
            "ts": str(int(time.time() * 1000)),
            "tzc": "Europe/Prague",
            "tzm": 60,
            "ver": "0.0.22",
        },
    }
    headers = {
        "authorization": f"Bearer {token}",
        "x-eco-request-id": si,
        "x-eco-v": "3.18.0",
        "content-type": "application/octet-stream",
        "user-agent": "okhttp/4.9.1",
    }
    return http_json(url, headers, body, timeout=timeout)


async def wait_ice_gathering(pc: Any, timeout: float = 4.0) -> None:
    if pc.iceGatheringState == "complete":
        return
    done = asyncio.Event()

    @pc.on("icegatheringstatechange")
    def _on_state() -> None:
        if pc.iceGatheringState == "complete":
            done.set()

    try:
        await asyncio.wait_for(done.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        pass
