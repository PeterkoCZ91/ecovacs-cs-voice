#!/usr/bin/env python3
"""Background Czech status announcer for DEEBOT X9 Pro Omni.

Polls robotState/stationState/battery/error via the api-ngiot cloud API and,
on meaningful transitions, speaks a Czech announcement through the live
EcoRTC WebRTC call (reusing ecortc_speak.py as a subprocess) — entirely our
own wording, since Ecovacs never ships Czech system announcements at all.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import queue
import random
import signal
import string
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import ecortc_lang

API_NGIOT = "https://api-ngiot.dc-eu.ww.ecouser.net"
MQTT_HOST = "mq-eu.ecouser.net"
MQTT_PORT = 443
HTTP_TIMEOUT_SECONDS = 12
SPEAK_TIMEOUT_SECONDS = 60
MAX_SPEECH_QUEUE = 10
TOKEN_WARN_HOURS = 24.0

BENIGN_ERRORS = {311, 314}  # mop/Ag+ module flags seen on the healthy robot too, not real faults
CRITICAL_ERRORS = {102, 103, 105, 112, 115, 119, 204, 209, 210, 302, 307, 308, 316, 318, 321, 323}
# Official Czech error strings extracted from APK WarningVM.j(), DeviceErr.smali, assets/lang/app/cs.json,
# and DEEBOT X9 Pro Omni H5 bundle (keplersph5 app.js embedded i18n: 127..138, 210, 316, 320..323).
ERROR_TEXT: dict[int, str] = {}
ROBOT_STATE_TEXT: dict[str, str] = {}
ROBOT_IDLE_FROM_TEXT: dict[str, str] = {}
STATION_STATE_TEXT: dict[str, str] = {}
FUNNY_ROBOT_STATE_TEXT: dict[str, list[str]] = {}
FUNNY_ROBOT_IDLE_FROM_TEXT: dict[str, list[str]] = {}
FUNNY_STATION_STATE_TEXT: dict[str, list[str]] = {}
FUNNY_CHARGING_STARTED_TEXT: list[str] = []
FUNNY_ERROR_TEXT: dict[int, list[str]] = {}
CHARGING_STARTED_TEXT = ""
UNKNOWN_ERROR_TEXT = ""
LOW_BATTERY_TEXT = ""
VOICE = ""


def apply_language(code: str) -> None:
    """Fill the phrase tables in place from lang/<code>.json."""
    global CHARGING_STARTED_TEXT, UNKNOWN_ERROR_TEXT, LOW_BATTERY_TEXT, VOICE
    data = ecortc_lang.load(code)
    texts, funny = data["announcer"], data["announcer"]["funny"]
    for table, source in (
        (ERROR_TEXT, {int(k): v for k, v in texts["errors"].items()}),
        (ROBOT_STATE_TEXT, texts["robot_state"]),
        (ROBOT_IDLE_FROM_TEXT, texts["robot_idle_from"]),
        (STATION_STATE_TEXT, texts["station_state"]),
        (FUNNY_ROBOT_STATE_TEXT, funny["robot_state"]),
        (FUNNY_ROBOT_IDLE_FROM_TEXT, funny["robot_idle_from"]),
        (FUNNY_STATION_STATE_TEXT, funny["station_state"]),
        (FUNNY_ERROR_TEXT, {int(k): v for k, v in funny["errors"].items()}),
    ):
        table.clear()
        table.update(source)
    FUNNY_CHARGING_STARTED_TEXT[:] = funny["charging_started"]
    CHARGING_STARTED_TEXT = texts["charging_started"]
    UNKNOWN_ERROR_TEXT = texts["unknown_error"]
    LOW_BATTERY_TEXT = texts["low_battery"]
    VOICE = data["voice"]


apply_language(ecortc_lang.DEFAULT_LANG)

# More natural wording when returning to idle from non-cleaning states

# Witty Czech variants enabled with --style funny (falls back to serious dicts above)


class PhrasePicker:
    """Chooses Czech announcements in 'serious' or 'funny' style without repeating back-to-back."""

    def __init__(self, style: str = "serious") -> None:
        self.style = style
        self._last: dict[str, str] = {}

    def _pick(self, key: str, options: list[str]) -> str:
        if len(options) == 1:
            return options[0]
        prev = self._last.get(key)
        pool = [o for o in options if o != prev] or options
        choice = random.choice(pool)
        self._last[key] = choice
        return choice

    def robot_state(self, prev_state: str, new_state: str) -> str | None:
        if new_state == "idle":
            if self.style == "funny" and prev_state in FUNNY_ROBOT_IDLE_FROM_TEXT:
                return self._pick(f"robot_idle:{prev_state}", FUNNY_ROBOT_IDLE_FROM_TEXT[prev_state])
            return ROBOT_IDLE_FROM_TEXT.get(prev_state)
        if self.style == "funny" and new_state in FUNNY_ROBOT_STATE_TEXT:
            return self._pick(f"robot:{new_state}", FUNNY_ROBOT_STATE_TEXT[new_state])
        return ROBOT_STATE_TEXT.get(new_state)

    def station_state(self, new_state: str) -> str | None:
        if self.style == "funny" and new_state in FUNNY_STATION_STATE_TEXT:
            return self._pick(f"station:{new_state}", FUNNY_STATION_STATE_TEXT[new_state])
        return STATION_STATE_TEXT.get(new_state)

    def charging_started(self) -> str:
        if self.style == "funny":
            return self._pick("charging", FUNNY_CHARGING_STARTED_TEXT)
        return CHARGING_STARTED_TEXT

    def error(self, code: int) -> str:
        if self.style == "funny" and code in FUNNY_ERROR_TEXT:
            return self._pick(f"err:{code}", FUNNY_ERROR_TEXT[code])
        return ERROR_TEXT.get(code, UNKNOWN_ERROR_TEXT.format(code=code))


class NgiotError(Exception):
    """Structured error from api-ngiot HTTP headers, empty body, or payload code."""

    def __init__(
        self,
        kind: str,
        reason: str,
        errno: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason
        self.errno = errno
        self.http_status = http_status

    def key(self) -> str:
        return f"{self.kind}:{self.http_status}:{self.errno}:{self.reason}"

    def format_short(self) -> str:
        parts = []
        if self.http_status is not None:
            parts.append(f"HTTP {self.http_status}")
        if self.errno:
            parts.append(f"X-Ngiot-Errno={self.errno}")
        parts.append(self.reason)
        return ", ".join(parts)


def rand_id(n: int = 16) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def parse_quiet_hours(spec: str) -> tuple[int, int] | None:
    """Parse 'HH:MM-HH:MM' into (start_min, end_min) since midnight."""
    s = spec.strip()
    if not s:
        return None
    start_s, end_s = s.split("-", 1)
    sh, sm = (int(x) for x in start_s.strip().split(":", 1))
    eh, em = (int(x) for x in end_s.strip().split(":", 1))
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        raise ValueError(f"invalid quiet-hours range: {spec!r}")
    return sh * 60 + sm, eh * 60 + em


def is_in_quiet_hours(window: tuple[int, int] | None, now: dt.datetime | None = None) -> bool:
    if window is None:
        return False
    start_m, end_m = window
    cur = dt.datetime.now() if now is None else now
    cur_m = cur.hour * 60 + cur.minute
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= cur_m < end_m
    return cur_m >= start_m or cur_m < end_m


def decode_jwt_claims(token: str) -> dict[str, Any] | None:
    """Return decoded JWT payload claims without logging or exposing token."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return claims if isinstance(claims, dict) else None
    except Exception:
        return None


def decode_jwt_exp(token: str) -> float | None:
    """Return JWT exp claim as Unix timestamp without logging or exposing token."""
    claims = decode_jwt_claims(token)
    exp = claims.get("exp") if claims else None
    return float(exp) if isinstance(exp, (int, float)) else None


class TokenManager:
    """Reads token file, reloads automatically on mtime change, and tracks TTL."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._mtime_ns: int | None = None
        self._token: str = ""
        self._exp: float | None = None
        self._warned_low = False
        self._warned_expired = False

    def load_if_changed(self) -> tuple[str, bool]:
        st = os.stat(self.path)
        if self._mtime_ns == st.st_mtime_ns and self._token:
            return self._token, False
        with open(self.path, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
        if not token:
            raise ValueError(f"token file is empty: {self.path}")
        reloaded = self._token != ""
        self._token = token
        self._mtime_ns = st.st_mtime_ns
        self._exp = decode_jwt_exp(token)
        self._warned_low = False
        self._warned_expired = False
        return self._token, reloaded

    def ttl_hours(self, now: float | None = None) -> float | None:
        if self._exp is None:
            return None
        now_ts = time.time() if now is None else now
        return (self._exp - now_ts) / 3600.0

    def ttl_label(self) -> str:
        ttl = self.ttl_hours()
        if ttl is None:
            return "unknown"
        return f"{ttl:.1f}h"

    def check_warnings(self) -> bool:
        """Emit one-shot expiry warnings. Return True if token is known expired."""
        ttl = self.ttl_hours()
        if ttl is None:
            return False
        if ttl <= 0:
            if not self._warned_expired:
                print(
                    f"[announcer] ERROR: token expired {-ttl:.1f}h ago — renew {self.path}",
                    flush=True,
                )
                self._warned_expired = True
            return True
        if ttl <= TOKEN_WARN_HOURS and not self._warned_low:
            print(
                f"[announcer] WARNING: token expires in {ttl:.1f}h — renew {self.path} soon",
                flush=True,
            )
            self._warned_low = True
        return False


def ngiot_call_checked(
    token: str,
    eid: str,
    et: str,
    er: str,
    apn: str,
    data: dict[str, Any],
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Call api-ngiot endpoint and surface X-Ngiot-* header errors & body.code != 0."""
    si = rand_id(16)
    url = (
        f"{API_NGIOT}/api/iot/endpoint/control"
        f"?si={si}&ct=q&eid={eid}&et={et}&er={er}&apn={apn}&fmt=j"
    )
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
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            resp_headers = resp.headers
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        errno = exc.headers.get("X-Ngiot-Errno") if exc.headers else None
        err_msg = exc.headers.get("X-Ngiot-Error") if exc.headers else None
        kind = "auth" if exc.code in (401, 403) else "http"
        reason = err_msg or str(exc.reason or "HTTP error")
        raise NgiotError(kind=kind, reason=f"{apn}: {reason}", errno=errno, http_status=exc.code) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise NgiotError(kind="network", reason=f"{apn}: {exc!r}") from exc

    ng_ret = resp_headers.get("X-Ngiot-Ret") if resp_headers else None
    ng_errno = resp_headers.get("X-Ngiot-Errno") if resp_headers else None
    ng_error = resp_headers.get("X-Ngiot-Error") if resp_headers else None

    if ng_ret == "error" or ng_errno or ng_error:
        kind = "offline" if ng_errno == "4200" else "http"
        reason = ng_error or "api-ngiot error"
        raise NgiotError(kind=kind, reason=f"{apn}: {reason}", errno=ng_errno, http_status=status)

    if not raw or not raw.strip():
        raise NgiotError(kind="empty", reason=f"{apn}: empty response body", http_status=status)

    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        snippet = raw[:120].decode("utf-8", "replace").replace("\n", " ")
        raise NgiotError(kind="json", reason=f"{apn}: invalid JSON ({exc.msg}): {snippet!r}", http_status=status) from exc

    resp_body = parsed.get("body") if isinstance(parsed, dict) else None
    if not isinstance(resp_body, dict):
        raise NgiotError(kind="api", reason=f"{apn}: missing body object", http_status=status)

    code = resp_body.get("code")
    if code not in (None, 0):
        msg = resp_body.get("msg") or "non-zero body.code"
        raise NgiotError(kind="api", reason=f"{apn}: {msg}", errno=str(code), http_status=status)

    return resp_body.get("data") or {}


class SpeechWorker:
    """Non-blocking FIFO queue that serializes ecortc_speak.py calls.

    Keeps the polling loop responsive while guaranteeing only one WebRTC/MQTT
    call runs at a time, deduplicating consecutive identical phrases, and
    terminating any active subprocess cleanly on shutdown.
    """

    def __init__(
        self,
        script_dir: str,
        eid: str,
        er: str,
        et: str,
        pin: str,
        no_video: bool = False,
        max_queue: int = MAX_SPEECH_QUEUE,
        timeout: float = SPEAK_TIMEOUT_SECONDS,
        is_call_busy: Any = None,
    ) -> None:
        self.script_dir = script_dir
        self.eid = eid
        self.er = er
        self.et = et
        self.pin = pin
        self.no_video = no_video
        self.timeout = timeout
        self.is_call_busy = is_call_busy
        self._queue: queue.Queue[str | None] = queue.Queue(maxsize=max_queue)
        self._lock = threading.Lock()
        self._active_text: str | None = None
        self._last_queued_text: str | None = None
        self._active_proc: subprocess.Popen[str] | None = None
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="speech-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, text: str) -> bool:
        with self._lock:
            if self._stopping:
                return False
            if text == self._last_queued_text or text == self._active_text:
                print(f"[announcer] skipping duplicate queued speech: {text!r}", flush=True)
                return False
            if self._queue.full():
                try:
                    dropped = self._queue.get_nowait()
                    print(f"[announcer] speech queue full, dropped oldest: {dropped!r}", flush=True)
                except queue.Empty:
                    pass
            self._queue.put_nowait(text)
            self._last_queued_text = text
            return True

    def stop(self, wait_timeout: float = 5.0) -> None:
        with self._lock:
            self._stopping = True
            proc = self._active_proc
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=wait_timeout)

    def _run_one(self, text: str) -> None:
        if self.is_call_busy is not None:
            try:
                if self.is_call_busy():
                    print(f"[announcer] call active (getAudioCallState=1), yielding speech: {text!r}", flush=True)
                    return
            except Exception:
                pass
        venv_py = os.path.join(self.script_dir, "venv", "bin", "python")
        if not os.path.isfile(venv_py):
            venv_py = os.path.join(self.script_dir, ".venv", "bin", "python")
        if not os.path.isfile(venv_py):
            venv_py = sys.executable
        speak_py = os.path.join(self.script_dir, "ecortc_speak.py")
        cmd = [
            venv_py,
            speak_py,
            "--eid",
            self.eid,
            "--er",
            self.er,
            "--et",
            self.et,
            "--text",
            text,
            "--voice",
            VOICE,
            "--audio-call-state",
        ]
        if self.no_video:
            cmd.append("--no-video")
        if self.pin:
            cmd += ["--pin", self.pin]
        print(f"[announcer] speaking: {text!r}", flush=True)
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
        except Exception as exc:
            print(f"[announcer] speak launch failed: {exc!r}", flush=True)
            return

        with self._lock:
            self._active_proc = proc
            stopping = self._stopping
        if stopping and proc.poll() is None:
            proc.terminate()

        try:
            stdout, stderr = proc.communicate(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            print(f"[announcer] speak timeout after {self.timeout:.0f}s: {text!r}", flush=True)
            return
        finally:
            with self._lock:
                self._active_proc = None

        with self._lock:
            if self._stopping:
                return
        if proc.returncode != 0:
            err_tail = (stderr or stdout or "").strip().splitlines()[-3:]
            detail = " | ".join(err_tail) if err_tail else "(no output)"
            print(f"[announcer] speak failed rc={proc.returncode}: {detail}", flush=True)

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            with self._lock:
                if self._stopping:
                    return
                self._active_text = item
                if self._last_queued_text == item:
                    self._last_queued_text = None
            try:
                self._run_one(item)
            finally:
                with self._lock:
                    self._active_text = None


def parse_mqtt_event(cmd: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """Extract normalized state updates from an Ecovacs MQTT attribute push."""
    data = (payload.get("body") or {}).get("data")
    if not isinstance(data, dict):
        return None
    update: dict[str, Any] = {}
    if cmd == "onWorkState":
        rs = (data.get("robotState") or {}).get("state")
        ss = (data.get("stationState") or {}).get("state")
        if rs is not None:
            update["robot_state"] = rs
        if ss is not None:
            update["station_state"] = ss
    elif cmd == "onRobotState":
        if data.get("state") is not None:
            update["robot_state"] = data["state"]
    elif cmd == "onStationState":
        if data.get("state") is not None:
            update["station_state"] = data["state"]
    elif cmd == "onBattery":
        if data.get("value") is not None:
            update["battery"] = data["value"]
    elif cmd == "onError":
        raw_codes = data.get("code")
        if raw_codes is not None:
            update["errors"] = set(raw_codes) if isinstance(raw_codes, list) else {raw_codes}
    elif cmd == "onChargeState":
        if data.get("isCharging") is not None:
            update["is_charging"] = data["isCharging"]
    return update or None


class StateTracker:
    """Tracks robot state and triggers Czech announcements on meaningful transitions."""

    def __init__(self, picker: PhrasePicker, announce_fn: Any, low_battery: int = 15) -> None:
        self.picker = picker
        self.announce_fn = announce_fn
        self.low_battery = low_battery
        self.robot_state: str | None = None
        self.station_state: str | None = None
        self.is_charging: int | None = None
        self.errors: set[int] = set()
        self.battery: int | None = None
        self.low_battery_announced = False

    def apply(self, update: dict[str, Any], source: str = "poll") -> None:
        if "robot_state" in update:
            new_rs = update["robot_state"]
            if self.robot_state is not None and new_rs != self.robot_state:
                text = self.picker.robot_state(self.robot_state, new_rs)
                if text:
                    print(f"[announcer] [{source}] robotState {self.robot_state} -> {new_rs}", flush=True)
                    self.announce_fn(text)
            self.robot_state = new_rs

        if "station_state" in update:
            new_ss = update["station_state"]
            if self.station_state is not None and new_ss != self.station_state:
                text = self.picker.station_state(new_ss)
                if text:
                    print(f"[announcer] [{source}] stationState {self.station_state} -> {new_ss}", flush=True)
                    self.announce_fn(text)
            self.station_state = new_ss

        if "is_charging" in update:
            new_chg = update["is_charging"]
            if self.is_charging is not None and new_chg == 1 and self.is_charging == 0:
                print(f"[announcer] [{source}] isCharging {self.is_charging} -> {new_chg}", flush=True)
                self.announce_fn(self.picker.charging_started())
            self.is_charging = new_chg

        if "errors" in update:
            new_errs = set(update["errors"])
            added = new_errs - self.errors - BENIGN_ERRORS
            for code in sorted(added):
                text = self.picker.error(code)
                print(f"[announcer] [{source}] NEW ERROR {code}", flush=True)
                self.announce_fn(text, critical=(code in CRITICAL_ERRORS))
            self.errors = new_errs

        if "battery" in update and update["battery"] is not None:
            bat = update["battery"]
            if bat <= self.low_battery and not self.low_battery_announced:
                print(f"[announcer] [{source}] low battery {bat}% <= {self.low_battery}%", flush=True)
                self.announce_fn(LOW_BATTERY_TEXT.format(percent=bat))
                self.low_battery_announced = True
            elif bat > self.low_battery:
                self.low_battery_announced = False
            self.battery = bat


class MqttPushClient:
    """Subscribes to exact Ecovacs MQTT attribute topic for low-latency state pushes."""

    def __init__(
        self,
        eid: str,
        et: str,
        er: str,
        event_queue: queue.Queue[tuple[str, dict[str, Any]]],
        wake_event: threading.Event,
    ) -> None:
        self.eid = eid
        self.et = et
        self.er = er
        self.topic = f"iot/atr/+/{eid}/{et}/{er}/j"
        self.event_queue = event_queue
        self.wake_event = wake_event
        self.connected = False
        self.subscribed = False
        self._client: Any = None
        self._disconnected_logged = False

    def start(self, token: str) -> bool:
        claims = decode_jwt_claims(token)
        if not claims or not claims.get("u") or not claims.get("r"):
            print("[announcer] MQTT skipped: JWT missing u/r claims", flush=True)
            return False
        import ssl
        import paho.mqtt.client as mqtt

        uid, res = claims["u"], claims["r"]
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{uid}@ecouser/{res}")
        client.username_pw_set(uid, token)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        client.tls_set_context(ctx)
        client.reconnect_delay_set(min_delay=2, max_delay=60)

        def _on_connect(c: Any, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
            ok = getattr(rc, "value", rc) == 0 if hasattr(rc, "value") else rc == 0
            self.connected = bool(ok)
            self.subscribed = False
            if self.connected:
                self._disconnected_logged = False
                print(f"[announcer] MQTT connected (subscribing {self.topic})", flush=True)
                c.subscribe(self.topic)
            else:
                print(f"[announcer] MQTT connect failed rc={rc}", flush=True)
            self.wake_event.set()

        def _on_subscribe(_c: Any, _u: Any, _mid: Any, _reasons: Any, _p: Any = None) -> None:
            self.subscribed = True
            print("[announcer] MQTT subscribed — live push active", flush=True)
            self.wake_event.set()

        def _on_disconnect(_c: Any, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
            self.connected = False
            self.subscribed = False
            if not self._disconnected_logged:
                print(f"[announcer] MQTT disconnected rc={rc} — HTTP fallback active", flush=True)
                self._disconnected_logged = True
            self.wake_event.set()

        def _on_message(_c: Any, _u: Any, msg: Any) -> None:
            parts = msg.topic.split("/")
            cmd = parts[2] if len(parts) > 2 else ""
            if cmd not in ("onWorkState", "onRobotState", "onStationState", "onBattery", "onError", "onChargeState"):
                return
            try:
                payload = json.loads(msg.payload.decode("utf-8", "replace"))
            except Exception:
                return
            update = parse_mqtt_event(cmd, payload)
            if update:
                self.event_queue.put_nowait((cmd, update))
                self.wake_event.set()

        client.on_connect = _on_connect
        client.on_subscribe = _on_subscribe
        client.on_disconnect = _on_disconnect
        client.on_message = _on_message
        self._client = client
        client.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
        client.loop_start()
        return True

    def stop(self) -> None:
        if self._client is not None:
            try:
                self._client.loop_stop()
                self._client.disconnect()
            except Exception:
                pass
            self._client = None
        self.connected = False
        self.subscribed = False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--eid", required=True)
    ap.add_argument("--er", required=True)
    ap.add_argument("--et", default="ilt3k8")
    ap.add_argument("--pin", default=os.environ.get("ECOROBOT_PIN", ""))
    ap.add_argument(
        "--token-file",
        default=os.environ.get("ECOROBOT_TOKEN_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt")),
    )
    ap.add_argument(
        "--transport",
        choices=("mqtt", "http"),
        default="mqtt",
        help="mqtt (default): live MQTT push with HTTP fallback; http: polling only",
    )
    ap.add_argument("--poll-seconds", type=float, default=5.0)
    ap.add_argument(
        "--fallback-poll-seconds",
        type=float,
        default=300.0,
        help="safety HTTP snapshot interval while MQTT push is connected",
    )
    ap.add_argument("--offline-poll-seconds", type=float, default=30.0)
    ap.add_argument("--error-log-interval", type=float, default=600.0)
    ap.add_argument("--low-battery", type=int, default=15)
    ap.add_argument("--no-video", action="store_true", help="pass --no-video to ecortc_speak.py")
    ap.add_argument(
        "--lang", default=ecortc_lang.DEFAULT_LANG, choices=ecortc_lang.available(), help="language file from lang/"
    )
    ap.add_argument(
        "--style",
        choices=("serious", "funny"),
        default="serious",
        help="announcement wording style (funny adds rotating witty Czech phrases)",
    )
    ap.add_argument(
        "--quiet-hours",
        default="",
        help="suppress non-critical speech during HH:MM-HH:MM (e.g. 22:00-07:00)",
    )
    args = ap.parse_args()
    apply_language(args.lang)

    try:
        quiet_window = parse_quiet_hours(args.quiet_hours)
    except Exception as exc:
        print(f"[announcer] ERROR: invalid --quiet-hours {args.quiet_hours!r}: {exc}", flush=True)
        return 1

    script_dir = os.path.dirname(os.path.abspath(__file__))
    token_mgr = TokenManager(args.token_file)
    stop_event = threading.Event()
    wake_event = threading.Event()
    stop_signal: list[int] = []

    def _handle_stop(signum: int, _frame: Any) -> None:
        stop_signal.append(signum)
        stop_event.set()
        wake_event.set()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    try:
        initial_token, _ = token_mgr.load_if_changed()
    except Exception as exc:
        print(f"[announcer] ERROR: cannot read token file {args.token_file}: {exc!r}", flush=True)
        return 1

    print(
        f"[announcer] starting eid={args.eid} er={args.er} transport={args.transport} "
        f"poll={args.poll_seconds}s fallback_poll={args.fallback_poll_seconds}s "
        f"offline_poll={args.offline_poll_seconds}s token_ttl={token_mgr.ttl_label()} "
        f"style={args.style} no_video={args.no_video} quiet_hours={args.quiet_hours or 'off'}",
        flush=True,
    )
    token_mgr.check_warnings()

    def _is_call_busy() -> bool:
        tok, _ = token_mgr.load_if_changed()
        cs = ngiot_call_checked(tok, args.eid, args.et, args.er, "getAudioCallState", {}, timeout=5.0)
        return cs.get("state") == 1

    picker = PhrasePicker(style=args.style)
    speaker = SpeechWorker(
        script_dir=script_dir,
        eid=args.eid,
        er=args.er,
        et=args.et,
        pin=args.pin,
        no_video=args.no_video,
        is_call_busy=_is_call_busy,
    )
    speaker.start()

    def _announce(text: str, critical: bool = False) -> None:
        if not critical and is_in_quiet_hours(quiet_window):
            print(f"[announcer] quiet-hours suppressed: {text!r}", flush=True)
            return
        speaker.enqueue(text)

    tracker = StateTracker(picker=picker, announce_fn=_announce, low_battery=args.low_battery)
    mqtt_events: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
    mqtt_client: MqttPushClient | None = None
    if args.transport == "mqtt":
        mqtt_client = MqttPushClient(args.eid, args.et, args.er, mqtt_events, wake_event)
        try:
            mqtt_client.start(initial_token)
        except Exception as exc:
            print(f"[announcer] MQTT start failed: {exc!r} — using HTTP fallback", flush=True)

    has_connected = False
    failed_polls = 0
    last_err_key: str | None = None
    last_err_log_ts = 0.0
    suppressed_errs = 0
    next_poll_ts = 0.0

    try:
        while not stop_event.is_set():
            # 1. Drain any incoming MQTT push updates immediately
            while True:
                try:
                    cmd, update = mqtt_events.get_nowait()
                except queue.Empty:
                    break
                tracker.apply(update, source=f"mqtt:{cmd}")

            # 2. Check token hot-reload (reconnect MQTT if token changed)
            try:
                token, reloaded = token_mgr.load_if_changed()
                if reloaded:
                    print(
                        f"[announcer] token reloaded from {args.token_file}, token_ttl={token_mgr.ttl_label()}",
                        flush=True,
                    )
                    if mqtt_client is not None:
                        mqtt_client.stop()
                        mqtt_client.start(token)
                        next_poll_ts = 0.0
                token_mgr.check_warnings()
            except Exception as exc:
                print(f"[announcer] token read error: {exc!r}", flush=True)
                wake_event.clear()
                wake_event.wait(args.poll_seconds)
                continue

            # 3. Run HTTP snapshot on startup, MQTT fallback, or periodic keepalive
            now_mono = time.monotonic()
            if now_mono >= next_poll_ts:
                poll_interval = (
                    args.fallback_poll_seconds
                    if (mqtt_client is not None and mqtt_client.subscribed)
                    else args.poll_seconds
                )
                try:
                    ws = ngiot_call_checked(token, args.eid, args.et, args.er, "getWorkState", {})
                    bat = ngiot_call_checked(token, args.eid, args.et, args.er, "getBattery", {})
                    err = ngiot_call_checked(token, args.eid, args.et, args.er, "getError", {})
                    chg = ngiot_call_checked(token, args.eid, args.et, args.er, "getChargeState", {})
                    raw_err_codes = err.get("code") or []
                    snapshot = {
                        "robot_state": (ws.get("robotState") or {}).get("state"),
                        "station_state": (ws.get("stationState") or {}).get("state"),
                        "battery": bat.get("value"),
                        "is_charging": chg.get("isCharging"),
                        "errors": set(raw_err_codes) if isinstance(raw_err_codes, list) else {raw_err_codes},
                    }
                    tracker.apply(snapshot, source="poll")
                    if not has_connected or failed_polls > 0:
                        recovery = f" (recovered after {failed_polls} failed polls)" if failed_polls > 0 else ""
                        mode = "mqtt+poll" if (mqtt_client is not None and mqtt_client.subscribed) else args.transport
                        print(
                            f"[announcer] connected ({mode}): robotState={tracker.robot_state} "
                            f"stationState={tracker.station_state} charging={tracker.is_charging} "
                            f"battery={tracker.battery}% errors={sorted(tracker.errors)} "
                            f"token_ttl={token_mgr.ttl_label()}{recovery}",
                            flush=True,
                        )
                        has_connected = True
                        failed_polls = 0
                        last_err_key = None
                        suppressed_errs = 0
                except NgiotError as exc:
                    failed_polls += 1
                    err_key = exc.key()
                    if (err_key != last_err_key) or ((now_mono - last_err_log_ts) >= args.error_log_interval):
                        suffix = f" (repeated {suppressed_errs}x since last log)" if suppressed_errs else ""
                        if exc.kind == "offline":
                            print(
                                f"[announcer] robot offline: {exc.format_short()} — "
                                f"retrying every {args.offline_poll_seconds}s{suffix}",
                                flush=True,
                            )
                        else:
                            print(f"[announcer] poll failed [{exc.kind}]: {exc.format_short()}{suffix}", flush=True)
                        last_err_key = err_key
                        last_err_log_ts = now_mono
                        suppressed_errs = 0
                    else:
                        suppressed_errs += 1
                    if exc.kind in ("offline", "auth"):
                        poll_interval = max(args.poll_seconds, args.offline_poll_seconds)
                except Exception as exc:
                    failed_polls += 1
                    err_key = f"exc:{type(exc).__name__}:{exc}"
                    if (err_key != last_err_key) or ((now_mono - last_err_log_ts) >= args.error_log_interval):
                        suffix = f" (repeated {suppressed_errs}x since last log)" if suppressed_errs else ""
                        print(f"[announcer] poll failed: {exc!r}{suffix}", flush=True)
                        last_err_key = err_key
                        last_err_log_ts = now_mono
                        suppressed_errs = 0
                    else:
                        suppressed_errs += 1
                next_poll_ts = time.monotonic() + poll_interval

            wait_s = max(0.05, next_poll_ts - time.monotonic())
            wake_event.clear()
            if not stop_event.is_set() and mqtt_events.empty():
                wake_event.wait(min(wait_s, 10.0))
    finally:
        if mqtt_client is not None:
            mqtt_client.stop()
        speaker.stop()

    sig_name = f"signal {stop_signal[-1]}" if stop_signal else "exit"
    print(f"[announcer] stopped cleanly ({sig_name})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
