#!/usr/bin/env python3
"""Opt-in persistent EcoRTC WebRTC speaker daemon for DEEBOT X9 Pro Omni.

Disabled by default: exits immediately unless ``--enable-persistent-session`` is
explicitly passed. See ``docs/PERSISTENT-SESSION.md`` for protocol details,
green camera LED implications, MQTT single-client constraints, and test plan.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import deque
from dataclasses import dataclass
from enum import Enum
from fractions import Fraction
import hashlib
import json
import os
import shutil
import signal
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterable

import ecortc_lang
from ecortc_common import (
    API_APP,
    DEFAULT_TOKEN_FILE,
    MQTT_HOST,
    MQTT_PORT,
    app_headers as _app_headers,
    decode_jwt_claims as _raw_decode_jwt_claims,
    http_json as _http_json,
    ngiot_call as _ngiot_call,
    rand_id as _rand_id,
    wait_ice_gathering as _wait_ice_gathering,
)

try:
    from aiortc.mediastreams import AudioStreamTrack as _BaseAudioStreamTrack
except ImportError:  # pragma: no cover - allows unit tests without aiortc
    class _BaseAudioStreamTrack:  # type: ignore[no-redef]
        kind = "audio"

        def __init__(self) -> None:
            pass


DEFAULT_SOCKET_PATH = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir(),
    "ecortc-session.sock",
)
MAX_UNIX_SOCKET_PATH_BYTES = 107
MAX_IPC_LINE_BYTES = 16384
SAMPLE_RATE = 48000
SAMPLES_PER_20MS = 960


class SessionState(str, Enum):
    """Lifecycle states of the persistent EcoRTC session state machine."""

    DISABLED = "disabled"
    IDLE = "idle"
    CONNECTING = "connecting"
    ACTIVE = "active"
    YIELDED = "yielded"
    BACKOFF = "backoff"
    STOPPING = "stopping"


@dataclass(frozen=True)
class SessionPolicy:
    """Configuration policy controlling persistent WebRTC lifecycle and safety."""

    enabled: bool = False
    max_session_seconds: float = 1800.0
    yield_cooldown_seconds: float = 45.0
    idle_close_seconds: float = 300.0
    dock_only: bool = True
    backoff_initial: float = 5.0
    backoff_max: float = 300.0
    max_queue: int = 16

    def __post_init__(self) -> None:
        if self.max_session_seconds < 0:
            raise ValueError("max_session_seconds must be >= 0")
        if self.yield_cooldown_seconds < 0:
            raise ValueError("yield_cooldown_seconds must be >= 0")
        if self.idle_close_seconds < 0:
            raise ValueError("idle_close_seconds must be >= 0")
        if self.backoff_initial <= 0:
            raise ValueError("backoff_initial must be > 0")
        if self.backoff_max < self.backoff_initial:
            raise ValueError("backoff_max must be >= backoff_initial")
        if self.max_queue < 1:
            raise ValueError("max_queue must be >= 1")


@dataclass(frozen=True)
class SpeechRequest:
    """Single TTS or WAV playback request accepted over IPC or Python API."""

    text: str = ""
    wav: str = ""
    voice: str = ""
    lang: str = ""

    def __post_init__(self) -> None:
        if not self.text.strip() and not self.wav.strip():
            raise ValueError("SpeechRequest requires non-empty 'text' or 'wav'")
        if "\x00" in self.wav or "\x00" in self.text or "\x00" in self.voice or "\x00" in self.lang:
            raise ValueError("SpeechRequest fields must not contain NUL bytes")


def make_silence_frame(
    timestamp: int,
    sample_rate: int = SAMPLE_RATE,
    samples_per_frame: int = SAMPLES_PER_20MS,
) -> Any:
    """Create one 20 ms 48 kHz stereo s16 silence frame (lazy-importing av/numpy)."""
    import av
    import numpy as np

    frame = av.AudioFrame.from_ndarray(
        np.zeros((1, samples_per_frame * 2), dtype=np.int16),
        format="s16",
        layout="stereo",
    )
    frame.sample_rate = sample_rate
    # Must set time_base before pts or PyAV raises on None.numerator
    frame.time_base = Fraction(1, sample_rate)
    frame.pts = timestamp
    return frame


class SilenceQueueAudioTrack(_BaseAudioStreamTrack):
    """AudioStreamTrack that plays queued frame sources and falls back to 20 ms silence."""

    kind = "audio"

    def __init__(
        self,
        *,
        silence_factory: Callable[[int], Any] | None = None,
        sleep_fn: Callable[[float], Any] | None = None,
        samples_per_frame: int = SAMPLES_PER_20MS,
    ) -> None:
        super().__init__()
        self._silence_factory = silence_factory or (
            lambda ts: make_silence_frame(ts, samples_per_frame=samples_per_frame)
        )
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._samples_per_frame = samples_per_frame
        self._timestamp = 0
        self._sources: deque[Any] = deque()
        self._current: Any = None
        self.sent_speech_frames = 0
        self.sent_silence_frames = 0

    @property
    def queued_count(self) -> int:
        return len(self._sources)

    @property
    def is_playing(self) -> bool:
        return self._current is not None or bool(self._sources)

    def enqueue_source(self, source: Any) -> None:
        """Queue an async track (with .recv()) or sync iterator/iterable of frames."""
        if callable(source) and not hasattr(source, "recv") and not hasattr(source, "__next__"):
            source = source()
        if not hasattr(source, "recv") and not hasattr(source, "__next__"):
            source = iter(source)
        self._sources.append(source)

    def enqueue_frames(self, frames: Iterable[Any]) -> None:
        """Queue an iterable of pre-built audio frames."""
        self.enqueue_source(iter(frames))

    def abort_current(self) -> None:
        """Stop the currently playing source without clearing queued sources."""
        self._current = None

    def clear_queue(self) -> int:
        """Abort current playback and drop all queued sources."""
        dropped = len(self._sources) + (1 if self._current is not None else 0)
        self._current = None
        self._sources.clear()
        return dropped

    async def _pull_from_source(self, source: Any) -> Any:
        if hasattr(source, "recv"):
            return await source.recv()
        return next(source)

    async def recv(self) -> Any:
        """Return next queued speech frame or a 20 ms silence frame."""
        while True:
            if self._current is None and self._sources:
                self._current = self._sources.popleft()
            if self._current is None:
                break
            try:
                frame = await self._pull_from_source(self._current)
                self.sent_speech_frames += 1
                self._timestamp += self._samples_per_frame
                return frame
            except StopIteration:
                self._current = None
            except Exception:
                self._current = None

        await self._sleep_fn(0.02)
        frame = self._silence_factory(self._timestamp)
        self._timestamp += self._samples_per_frame
        self.sent_silence_frames += 1
        return frame


class SessionController:
    """Pure state machine managing persistent WebRTC lifecycle, yielding, and backoff."""

    def __init__(
        self,
        policy: SessionPolicy | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.policy = policy or SessionPolicy()
        self._clock = clock
        self.state = SessionState.IDLE if self.policy.enabled else SessionState.DISABLED
        self._queue: deque[SpeechRequest] = deque()
        self.reconnect_attempts = 0
        self.session_started_at: float | None = None
        self.last_activity_at: float | None = None
        self.backoff_until: float | None = None
        self.yield_until: float | None = None
        self.token_reload_pending = False

    def _now(self, now: float | None) -> float:
        return self._clock() if now is None else now

    @property
    def pending_count(self) -> int:
        return len(self._queue)

    def pop_next_speech(self) -> SpeechRequest | None:
        if not self._queue:
            return None
        return self._queue.popleft()

    def clear_queue(self) -> int:
        n = len(self._queue)
        self._queue.clear()
        return n

    def request_speak(
        self,
        request: SpeechRequest | str = "",
        *,
        wav: str = "",
        voice: str = "",
        lang: str = "",
        now: float | None = None,
    ) -> bool:
        """Queue a speech request if persistent mode is enabled and not stopping."""
        if self.state in (SessionState.DISABLED, SessionState.STOPPING):
            return False
        if isinstance(request, SpeechRequest):
            req = request
        else:
            req = SpeechRequest(text=request, wav=wav, voice=voice, lang=lang)
        if len(self._queue) >= self.policy.max_queue:
            self._queue.popleft()
        self._queue.append(req)
        if self.state == SessionState.ACTIVE:
            self.last_activity_at = self._now(now)
        return True

    def should_yield(
        self,
        audio_call_state: int | None = None,
        external_call: bool = False,
    ) -> bool:
        """Return True when an external/app call owns or requests robot audio."""
        if self.state == SessionState.DISABLED:
            return False
        return bool(external_call) or audio_call_state == 1

    def on_yield(self, now: float | None = None) -> bool:
        """Enter YIELDED state and start/extend cooldown timer."""
        if self.state in (SessionState.DISABLED, SessionState.STOPPING):
            return False
        ts = self._now(now)
        self.state = SessionState.YIELDED
        self.session_started_at = None
        self.yield_until = ts + self.policy.yield_cooldown_seconds
        return True

    def on_call_connected(self, now: float | None = None) -> bool:
        """Mark the WebRTC session as ACTIVE and reset reconnect backoff."""
        if self.state in (SessionState.DISABLED, SessionState.STOPPING, SessionState.YIELDED):
            return False
        ts = self._now(now)
        self.state = SessionState.ACTIVE
        self.reconnect_attempts = 0
        self.backoff_until = None
        self.session_started_at = ts
        self.last_activity_at = ts
        self.token_reload_pending = False
        return True

    def next_reconnect_delay(self) -> float:
        """Return capped exponential reconnect delay in seconds."""
        exponent = max(0, self.reconnect_attempts - 1)
        delay = self.policy.backoff_initial * (2**exponent)
        return float(min(self.policy.backoff_max, delay))

    def on_call_dropped(self, now: float | None = None) -> float | None:
        """Transition to BACKOFF after an unexpected session drop."""
        if self.state in (SessionState.DISABLED, SessionState.STOPPING, SessionState.YIELDED):
            return None
        ts = self._now(now)
        self.reconnect_attempts += 1
        delay = self.next_reconnect_delay()
        self.session_started_at = None
        self.backoff_until = ts + delay
        self.state = SessionState.BACKOFF
        return delay

    def on_token_reloaded(self, now: float | None = None) -> str:
        """React to JWT reload: rollover active sessions or clear backoff."""
        if self.state == SessionState.DISABLED:
            return "disabled"
        if self.state == SessionState.STOPPING:
            return "stopping"
        ts = self._now(now)
        self.token_reload_pending = True
        if self.state in (SessionState.ACTIVE, SessionState.CONNECTING):
            self.session_started_at = None
            self.state = SessionState.CONNECTING
            return "rollover"
        if self.state == SessionState.BACKOFF:
            self.reconnect_attempts = 0
            self.backoff_until = ts
            return "retry"
        return "noted"

    def mark_activity(self, now: float | None = None) -> None:
        if self.state == SessionState.ACTIVE:
            self.last_activity_at = self._now(now)

    def stop(self) -> None:
        if self.state != SessionState.DISABLED:
            self.state = SessionState.STOPPING
            self.session_started_at = None

    def tick(
        self,
        now: float | None = None,
        *,
        audio_call_state: int | None = None,
        external_call: bool = False,
        is_docked: bool | None = None,
        playing: bool = False,
    ) -> list[str]:
        """Advance timers and state transitions; returns ordered action directives."""
        if self.state in (SessionState.DISABLED, SessionState.STOPPING):
            return []
        ts = self._now(now)
        actions: list[str] = []

        if self.should_yield(audio_call_state, external_call):
            was_open = self.state in (SessionState.CONNECTING, SessionState.ACTIVE)
            self.on_yield(now=ts)
            if was_open:
                actions.append("close_yield")
            return actions

        if self.state == SessionState.YIELDED:
            if self.yield_until is not None and ts < self.yield_until:
                return actions
            self.yield_until = None
            if self._queue or (
                self.policy.idle_close_seconds <= 0
                and (not self.policy.dock_only or is_docked is True)
            ):
                self.state = SessionState.CONNECTING
                actions.append("connect")
            else:
                self.state = SessionState.IDLE
            return actions

        if self.state == SessionState.BACKOFF:
            if self.backoff_until is not None and ts < self.backoff_until:
                return actions
            self.backoff_until = None
            if self._queue or (
                self.policy.idle_close_seconds <= 0
                and (not self.policy.dock_only or is_docked is True)
            ):
                self.state = SessionState.CONNECTING
                actions.append("connect")
            else:
                self.state = SessionState.IDLE
            return actions

        if self.state == SessionState.ACTIVE:
            if playing or self._queue:
                self.last_activity_at = ts
            if (
                self.policy.max_session_seconds > 0
                and self.session_started_at is not None
                and (ts - self.session_started_at) >= self.policy.max_session_seconds
            ):
                self.session_started_at = None
                self.state = SessionState.CONNECTING
                actions.append("rollover")
                return actions
            if self.policy.dock_only and is_docked is False and not self._queue and not playing:
                self.session_started_at = None
                self.state = SessionState.IDLE
                actions.append("close_undocked")
                return actions
            if (
                self.policy.idle_close_seconds > 0
                and not self._queue
                and not playing
                and self.last_activity_at is not None
                and (ts - self.last_activity_at) >= self.policy.idle_close_seconds
            ):
                self.session_started_at = None
                self.state = SessionState.IDLE
                actions.append("close_idle")
                return actions
            return actions

        if self.state == SessionState.IDLE:
            if self._queue or (
                self.policy.idle_close_seconds <= 0
                and (not self.policy.dock_only or is_docked is True)
            ):
                self.state = SessionState.CONNECTING
                actions.append("connect")
            return actions

        if self.state == SessionState.CONNECTING:
            if self.token_reload_pending:
                self.token_reload_pending = False
                actions.append("rollover")
            return actions

        return actions


def validate_socket_path(path: str) -> str:
    """Validate Unix-domain socket path for length, null bytes, and safety."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("socket path must be a non-empty string")
    if "\x00" in path:
        raise ValueError("socket path must not contain NUL bytes")
    if not os.path.isabs(path):
        raise ValueError("socket path must be absolute")
    normalized = os.path.normpath(path)
    if len(normalized.encode("utf-8")) > MAX_UNIX_SOCKET_PATH_BYTES:
        raise ValueError(f"socket path exceeds {MAX_UNIX_SOCKET_PATH_BYTES} UTF-8 bytes")
    if os.path.islink(normalized):
        raise ValueError("socket path must not be a symlink")
    if os.path.isdir(normalized):
        raise ValueError("socket path must not be a directory")
    return normalized


def parse_ipc_request(raw: str | bytes) -> SpeechRequest:
    """Parse and validate one JSON-line speech request."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_IPC_LINE_BYTES:
            raise ValueError(f"IPC line exceeds {MAX_IPC_LINE_BYTES} bytes")
        text_line = raw.decode("utf-8")
    else:
        if len(raw.encode("utf-8")) > MAX_IPC_LINE_BYTES:
            raise ValueError(f"IPC line exceeds {MAX_IPC_LINE_BYTES} bytes")
        text_line = raw
    stripped = text_line.strip()
    if not stripped:
        raise ValueError("empty IPC request")
    payload = json.loads(stripped)
    if not isinstance(payload, dict):
        raise ValueError("IPC request JSON must be an object")

    allowed = {"text", "wav", "voice", "lang"}
    unknown = set(payload.keys()) - allowed
    if unknown:
        raise ValueError(f"unexpected IPC request fields: {sorted(unknown)}")

    fields: dict[str, str] = {}
    for key in allowed:
        val = payload.get(key, "")
        if val is None:
            val = ""
        if not isinstance(val, str):
            raise ValueError(f"IPC field {key!r} must be a string")
        fields[key] = val

    return SpeechRequest(**fields)


class UnixIpcServer:
    """Async Unix-domain socket JSON-line server locked down to mode 0600."""

    def __init__(
        self,
        socket_path: str,
        on_request: Callable[[SpeechRequest], bool],
    ) -> None:
        self.socket_path = validate_socket_path(socket_path)
        self.on_request = on_request
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        parent = os.path.dirname(self.socket_path)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        if os.path.lexists(self.socket_path):
            st = os.lstat(self.socket_path)
            if not (stat.S_ISSOCK(st.st_mode) or stat.S_ISLNK(st.st_mode)):
                raise RuntimeError(f"refusing to remove non-socket file: {self.socket_path}")
            os.unlink(self.socket_path)

        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            sock.bind(self.socket_path)
            os.chmod(self.socket_path, 0o600)
        except Exception:
            sock.close()
            raise
        finally:
            os.umask(old_umask)
        sock.listen(16)
        sock.setblocking(False)
        self._server = await asyncio.start_unix_server(
            self._handle_client, sock=sock, limit=MAX_IPC_LINE_BYTES
        )

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
            req = parse_ipc_request(raw)
            accepted = bool(self.on_request(req))
            resp = {"ok": accepted, "queued": accepted}
            if not accepted:
                resp["error"] = "session disabled or stopping"
        except Exception as exc:
            resp = {"ok": False, "error": str(exc)}
        try:
            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if os.path.exists(self.socket_path):
            try:
                if stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                    os.unlink(self.socket_path)
            except OSError:
                pass


def enqueue_request(
    socket_path: str,
    *,
    text: str = "",
    wav: str = "",
    voice: str = "",
    lang: str = "",
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Send a JSON-line speech request to a running daemon over its Unix socket."""
    path = validate_socket_path(socket_path)
    req = SpeechRequest(text=text, wav=wav, voice=voice, lang=lang)
    payload: dict[str, str] = {}
    if req.text:
        payload["text"] = req.text
    if req.wav:
        payload["wav"] = req.wav
    if req.voice:
        payload["voice"] = req.voice
    if req.lang:
        payload["lang"] = req.lang

    line = (json.dumps(payload) + "\n").encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(path)
        sock.sendall(line)
        sock.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
    raw_resp = b"".join(chunks).decode("utf-8", "replace").strip()
    if not raw_resp:
        raise RuntimeError("empty response from session daemon")
    parsed = json.loads(raw_resp)
    if not isinstance(parsed, dict):
        raise RuntimeError("unexpected IPC response type")
    return parsed


def _decode_jwt_claims(token: str) -> dict[str, Any]:
    claims = _raw_decode_jwt_claims(token)
    if not isinstance(claims, dict):
        raise ValueError("JWT claims payload is not an object")
    return claims


class LiveEcoRTCSession:
    """Opt-in live EcoRTC persistent session runner (NOT executed in unit tests).

    Implements the documented EcoRTC sequence while respecting SessionController
    yielding, rollover, idle-close, token hot-reload, and single-MQTT rules.
    """

    def __init__(
        self,
        *,
        policy: SessionPolicy,
        controller: SessionController,
        eid: str,
        er: str,
        et: str = "ilt3k8",
        token_file: str = DEFAULT_TOKEN_FILE,
        pin: str = "",
        no_video: bool = True,
        socket_path: str = DEFAULT_SOCKET_PATH,
        voice: str = "",
        tts_cache_dir: str | None = None,
    ) -> None:
        self.policy = policy
        self.controller = controller
        self.eid = eid
        self.er = er
        self.et = et
        self.token_file = token_file
        self.pin = pin
        self.no_video = no_video
        self.socket_path = validate_socket_path(socket_path)
        self.voice = voice or ecortc_lang.load(ecortc_lang.DEFAULT_LANG)["voice"]
        self.tts_cache_dir = tts_cache_dir or os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "tts_cache",
        )
        self._token = ""
        self._token_mtime_ns: int | None = None
        self._userid = ""
        self._resource = ""
        self._pc: Any = None
        self._mqtt: Any = None
        self._session_id: str | None = None
        self._audio_track: SilenceQueueAudioTrack | None = None
        self._external_call_event = False
        self._self_call_active = False
        self._closing_pc = False
        self._is_docked: bool | None = None
        self._answer_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._cand_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._mqtt_connected = asyncio.Event()
        self._cand_task: asyncio.Task[None] | None = None
        self._send_cands_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def _drain_signaling_queues(self) -> None:
        for q in (self._answer_queue, self._cand_queue):
            while not q.empty():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    break

    def _is_external_call_event(self, cmd: str, data: Any) -> bool:
        if not isinstance(data, dict) or data.get("state") != 1:
            return False
        if cmd == "onVideoStatus":
            return True
        if cmd == "onAudioCallState":
            ev_cid = data.get("clientId")
            if self._self_call_active:
                if ev_cid is None or ev_cid == self._session_id:
                    return False
            return True
        return False

    def _handle_pc_state_change(self, pc: Any, state: str) -> None:
        if self._closing_pc or pc is not self._pc:
            return
        if state in ("failed", "closed", "disconnected"):
            if self.controller.state in (SessionState.ACTIVE, SessionState.CONNECTING):
                self.controller.on_call_dropped()

    def _resolve_voice(self, req: SpeechRequest) -> str:
        if req.voice:
            return req.voice
        if req.lang:
            return ecortc_lang.load(req.lang)["voice"]
        return self.voice

    def _require_enabled(self) -> None:
        if not self.policy.enabled:
            raise RuntimeError(
                "Persistent WebRTC session is disabled by default; "
                "set policy.enabled=True (or pass --enable-persistent-session) "
                "after reviewing docs/PERSISTENT-SESSION.md."
            )

    def _load_token_if_changed(self) -> bool:
        st = os.stat(self.token_file)
        if self._token_mtime_ns == st.st_mtime_ns and self._token:
            return False
        with open(self.token_file, "r", encoding="utf-8") as fh:
            token = fh.read().strip()
        if not token:
            raise ValueError(f"token file is empty: {self.token_file}")
        claims = _decode_jwt_claims(token)
        if not claims.get("u") or not claims.get("r"):
            raise ValueError("JWT missing required u/r claims")
        changed = bool(self._token)
        self._token = token
        self._token_mtime_ns = st.st_mtime_ns
        self._userid = str(claims["u"])
        self._resource = str(claims["r"])
        return changed

    def _auth_obj(self) -> dict[str, str]:
        return {
            "with": "users",
            "userid": self._userid,
            "realm": "ecouser.net",
            "token": self._token,
            "resource": self._resource,
        }

    def _start_mqtt(self, loop: asyncio.AbstractEventLoop) -> None:
        import paho.mqtt.client as mqtt

        self._stop_mqtt()
        self._mqtt_connected.clear()
        client_id = f"{self._userid}@ecouser/{self._resource}"
        mqttc = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        mqttc.username_pw_set(self._userid, self._token)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        mqttc.tls_set_context(ctx)

        def _on_connect(client: Any, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
            ok = getattr(rc, "value", rc) == 0 if hasattr(rc, "value") else rc == 0
            if ok:
                client.subscribe(f"iot/atr/+/{self.eid}/{self.et}/{self.er}/j")
                loop.call_soon_threadsafe(self._mqtt_connected.set)

        def _on_message(_c: Any, _u: Any, msg: Any) -> None:
            parts = msg.topic.split("/")
            cmd = parts[2] if len(parts) > 2 else ""
            try:
                payload = json.loads(msg.payload.decode("utf-8", "replace"))
            except Exception:
                return
            data = (payload.get("body") or {}).get("data") or payload.get("data") or payload
            if cmd.startswith("onIceAnswer"):
                loop.call_soon_threadsafe(self._answer_queue.put_nowait, data)
            elif cmd.startswith("onIceCandidate"):
                loop.call_soon_threadsafe(self._cand_queue.put_nowait, data)
            elif cmd in ("onAudioCallState", "onVideoStatus"):
                if self._is_external_call_event(cmd, data):
                    self._external_call_event = True
            elif cmd == "onChargeState" and isinstance(data, dict) and data.get("isCharging") is not None:
                self._is_docked = bool(data["isCharging"] == 1)

        mqttc.on_connect = _on_connect
        mqttc.on_message = _on_message
        mqttc.connect_async(MQTT_HOST, MQTT_PORT, keepalive=30)
        mqttc.loop_start()
        self._mqtt = mqttc

    def _stop_mqtt(self) -> None:
        if self._mqtt is not None:
            try:
                self._mqtt.loop_stop()
                self._mqtt.disconnect()
            except Exception:
                pass
            self._mqtt = None

    def _prepare_wav(self, req: SpeechRequest) -> str:
        if req.wav:
            if not req.wav.lower().endswith(".wav") or not os.path.isfile(req.wav):
                raise FileNotFoundError(f"invalid or missing wav file: {req.wav}")
            return req.wav
        voice = self._resolve_voice(req)
        os.makedirs(self.tts_cache_dir, exist_ok=True)
        key = hashlib.sha256(f"{voice}\0{req.text}".encode("utf-8")).hexdigest()[:24]
        cached_wav = os.path.join(self.tts_cache_dir, f"{key}.wav")
        if os.path.isfile(cached_wav) and os.path.getsize(cached_wav) > 1000:
            return cached_wav
        mp3_tmp = tempfile.NamedTemporaryFile(suffix=".mp3", dir=self.tts_cache_dir, delete=False).name
        wav_tmp = tempfile.NamedTemporaryFile(suffix=".wav", dir=self.tts_cache_dir, delete=False).name
        try:
            edge_bin = shutil.which("edge-tts", path=os.path.dirname(sys.executable)) or "edge-tts"
            subprocess.check_call([edge_bin, "--voice", voice, "--text", req.text, "--write-media", mp3_tmp])
            subprocess.check_call(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_tmp, "-ar", "48000", "-ac", "2", "-f", "wav", wav_tmp]
            )
            os.replace(wav_tmp, cached_wav)
            return cached_wav
        finally:
            for p in (mp3_tmp, wav_tmp):
                if os.path.exists(p):
                    try:
                        os.unlink(p)
                    except OSError:
                        pass

    async def open_session(self) -> None:
        """Establish one EcoRTC WebRTC call (guarded by policy.enabled=True)."""
        self._require_enabled()
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
        from aiortc.sdp import candidate_from_sdp

        await self.close_session()
        self._drain_signaling_queues()
        self._load_token_if_changed()
        loop = asyncio.get_running_loop()
        self._start_mqtt(loop)
        await asyncio.wait_for(self._mqtt_connected.wait(), timeout=10.0)

        cs = await asyncio.to_thread(
            _ngiot_call, self._token, self.eid, self.et, self.er, "getAudioCallState", {}
        )
        if ((cs.get("body") or {}).get("data") or {}).get("state") == 1:
            self._stop_mqtt()
            self.controller.on_yield()
            return

        pin_hash = hashlib.md5(f"eco_{self.pin}".encode("utf-8")).hexdigest() if self.pin else ""
        start_resp = await asyncio.to_thread(
            _http_json,
            f"{API_APP}/api/appsvr/video/ice/start?videoTrackId={_rand_id(10).upper()}",
            _app_headers(self._token),
            {
                "caller": {"eid": self._userid, "res": self._resource, "etid": "user"},
                "callee": {"eid": self.eid, "etid": self.et, "res": self.er},
                "requestSuffix": "call",
                "reportSuffix": f"{self._userid}-{self._resource}",
                "appReq": {"pwd": pin_hash},
                "sendTs": int(time.time() * 1000),
                "auth": self._auth_obj(),
                "channel": "google_play",
            },
        )
        if start_resp.get("code") != 0:
            raise RuntimeError(f"ice/start failed: code={start_resp.get('code')} ret={start_resp.get('ret')}")

        data = start_resp["data"]
        self._session_id = data["session"]
        ice_servers = [
            RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
            for s in ((data.get("iceConfig") or {}).get("iceServers") or [])
        ]
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))
        self._pc = pc
        self._audio_track = SilenceQueueAudioTrack()
        pc.addTransceiver(self._audio_track, direction="sendrecv")
        if not self.no_video:
            pc.addTransceiver("video", direction="recvonly")

        connected_ev = asyncio.Event()

        @pc.on("connectionstatechange")
        async def _on_state() -> None:
            if pc.connectionState == "connected":
                connected_ev.set()
            else:
                self._handle_pc_state_change(pc, pc.connectionState)

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        await _wait_ice_gathering(pc, timeout=4.0)
        offer_sdp = pc.localDescription.sdp
        await asyncio.to_thread(
            _ngiot_call, self._token, self.eid, self.et, self.er, "iceOffer",
            {"session": self._session_id, "sdp": offer_sdp},
        )

        async def _send_cands() -> None:
            for line in offer_sdp.splitlines():
                if line.startswith("a=candidate:"):
                    try:
                        await asyncio.to_thread(
                            _ngiot_call, self._token, self.eid, self.et, self.er, "iceCandidate",
                            {
                                "session": self._session_id,
                                "data": {
                                    "sdpMLineIndex": 0,
                                    "sdpMid": "0",
                                    "type": "candidate",
                                    "candidate": line[2:],
                                },
                            },
                        )
                    except Exception:
                        pass

        self._send_cands_task = asyncio.create_task(_send_cands())
        answer_data = await asyncio.wait_for(self._answer_queue.get(), timeout=12.0)
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_data["sdp"], type="answer"))

        async def _cand_pump() -> None:
            while True:
                try:
                    cdata = await asyncio.wait_for(self._cand_queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    continue
                inner = cdata.get("data") if isinstance(cdata.get("data"), dict) else cdata
                cand_line = inner.get("candidate") if isinstance(inner, dict) else None
                if not cand_line:
                    continue
                try:
                    raw = cand_line[len("candidate:"):] if cand_line.startswith("candidate:") else cand_line
                    c = candidate_from_sdp(raw)
                    c.sdpMid = inner.get("sdpMid", "0")
                    c.sdpMLineIndex = inner.get("sdpMLineIndex", 0)
                    await pc.addIceCandidate(c)
                except Exception:
                    pass

        self._cand_task = asyncio.create_task(_cand_pump())
        await asyncio.wait_for(connected_ev.wait(), timeout=12.0)
        await asyncio.to_thread(
            _http_json,
            f"{API_APP}/api/appsvr/video/ice/evt",
            _app_headers(self._token),
            {
                "session": self._session_id,
                "data": {"evt": "connected", "channelType": "unknown", "ts": int(time.time() * 1000)},
                "auth": self._auth_obj(),
                "channel": "google_play",
            },
        )
        self.controller.on_call_connected()

    async def close_session(self) -> None:
        """Cleanly release audio call state, PeerConnection, ICE session, and MQTT."""
        self._closing_pc = True
        self._self_call_active = False
        try:
            if self._cand_task is not None:
                self._cand_task.cancel()
                self._cand_task = None
            if self._send_cands_task is not None:
                self._send_cands_task.cancel()
                self._send_cands_task = None
            if self._audio_track is not None:
                self._audio_track.clear_queue()
            if self._session_id and self._token:
                try:
                    await asyncio.to_thread(
                        _ngiot_call, self._token, self.eid, self.et, self.er, "setAudioCallState",
                        {"state": 0, "clientId": self._session_id},
                    )
                except Exception:
                    pass
            if self._pc is not None:
                pc = self._pc
                self._pc = None
                try:
                    await pc.close()
                except Exception:
                    pass
            if self._session_id and self._token:
                try:
                    await asyncio.to_thread(
                        _http_json,
                        f"{API_APP}/api/appsvr/video/ice/stop",
                        _app_headers(self._token),
                        {
                            "session": self._session_id,
                            "requestSuffix": "call",
                            "data": {
                                "stopType": "userExit",
                                "stopReason": "ecortc_session_daemon stop",
                                "stopTs": int(time.time() * 1000),
                            },
                            "auth": self._auth_obj(),
                            "channel": "google_play",
                        },
                    )
                except Exception:
                    pass
            self._session_id = None
            self._drain_signaling_queues()
            self._stop_mqtt()
        finally:
            self._closing_pc = False

    async def run(self) -> int:
        """Run IPC listener and session lifecycle loop until stopped."""
        self._require_enabled()
        ipc = UnixIpcServer(self.socket_path, self.controller.request_speak)
        await ipc.start()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._stop_event.set)
            except NotImplementedError:
                pass

        last_call_state_poll = 0.0
        try:
            while not self._stop_event.is_set():
                try:
                    if self._load_token_if_changed():
                        action = self.controller.on_token_reloaded()
                        if action == "rollover":
                            await self.close_session()
                except Exception as exc:
                    print(f"[session-daemon] token load error: {exc!r}", flush=True)

                audio_call_state: int | None = None
                now_m = time.monotonic()
                if (
                    self.controller.state == SessionState.ACTIVE
                    and self._session_id
                    and not self._self_call_active
                    and (now_m - last_call_state_poll) >= 30.0
                ):
                    last_call_state_poll = now_m
                    try:
                        cs = await asyncio.to_thread(
                            _ngiot_call, self._token, self.eid, self.et, self.er, "getAudioCallState", {}
                        )
                        cs_data = (cs.get("body") or {}).get("data") or {}
                        if cs_data.get("state") == 1 and cs_data.get("clientId") != self._session_id:
                            audio_call_state = 1
                    except Exception:
                        pass

                playing = bool(self._audio_track and self._audio_track.is_playing)
                actions = self.controller.tick(
                    audio_call_state=audio_call_state,
                    external_call=self._external_call_event,
                    is_docked=self._is_docked,
                    playing=playing,
                )
                self._external_call_event = False

                if self.controller.state == SessionState.BACKOFF and (self._pc is not None or self._session_id is not None):
                    await self.close_session()

                if any(a.startswith("close_") for a in actions):
                    await self.close_session()
                elif "rollover" in actions or "connect" in actions:
                    try:
                        await self.open_session()
                    except Exception as exc:
                        print(f"[session-daemon] connect failed: {exc!r}", flush=True)
                        if self.controller.state != SessionState.BACKOFF:
                            self.controller.on_call_dropped()
                        await self.close_session()

                if self.controller.state == SessionState.ACTIVE and self._audio_track is not None:
                    req = self.controller.pop_next_speech()
                    if req is not None:
                        try:
                            from aiortc.contrib.media import MediaPlayer

                            wav_path = await asyncio.to_thread(self._prepare_wav, req)
                            if self._session_id:
                                self._self_call_active = True
                                await asyncio.to_thread(
                                    _ngiot_call, self._token, self.eid, self.et, self.er, "setAudioCallState",
                                    {"state": 1, "clientId": self._session_id},
                                )
                            player = MediaPlayer(wav_path)
                            if player.audio is not None:
                                self._audio_track.enqueue_source(player.audio)
                        except Exception as exc:
                            print(f"[session-daemon] speech request failed: {exc!r}", flush=True)

                await asyncio.sleep(0.25)
            return 0
        finally:
            self.controller.stop()
            await self.close_session()
            await ipc.close()


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Opt-in persistent EcoRTC speaker session daemon (disabled by default).",
    )
    ap.add_argument(
        "--enable-persistent-session",
        "--persistent-session",
        action="store_true",
        default=False,
        dest="enable_persistent_session",
        help="Explicitly opt in to holding a persistent EcoRTC session (disabled by default).",
    )
    ap.add_argument("--eid", default="", help="Robot device DID")
    ap.add_argument("--er", default="", help="Robot endpoint resource")
    ap.add_argument("--et", default="ilt3k8", help="Robot device class (default: ilt3k8)")
    ap.add_argument("--pin", default=os.environ.get("ECOROBOT_PIN", ""))
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--socket-path", default=DEFAULT_SOCKET_PATH)
    ap.add_argument("--voice", default="")
    ap.add_argument(
        "--no-video",
        action="store_true",
        default=True,
        dest="no_video",
        help="Omit video transceiver (default: enabled).",
    )
    ap.add_argument(
        "--with-video",
        action="store_false",
        dest="no_video",
        help="Include video transceiver (for live camera testing).",
    )
    ap.add_argument("--max-session-seconds", type=float, default=1800.0)
    ap.add_argument("--yield-cooldown-seconds", type=float, default=45.0)
    ap.add_argument("--idle-close-seconds", type=float, default=300.0)
    ap.add_argument("--allow-undocked", action="store_true", help="Allow holding idle session when undocked")
    ap.add_argument("--backoff-initial", type=float, default=5.0)
    ap.add_argument("--backoff-max", type=float, default=300.0)
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_arg_parser()
    args = ap.parse_args(argv)
    if not args.enable_persistent_session:
        print(
            "[session-daemon] Persistent WebRTC session mode is DISABLED by default.\n"
            "Holding an open /api/appsvr/video/ice/start session keeps the robot's green\n"
            "camera indicator LED lit and conflicts with a concurrent MQTT client on the\n"
            "same JWT. Review docs/PERSISTENT-SESSION.md and pass\n"
            "--enable-persistent-session to opt in explicitly.",
            file=sys.stderr,
        )
        return 2
    if not args.eid or not args.er:
        ap.error("--eid and --er are required when --enable-persistent-session is set")

    policy = SessionPolicy(
        enabled=True,
        max_session_seconds=args.max_session_seconds,
        yield_cooldown_seconds=args.yield_cooldown_seconds,
        idle_close_seconds=args.idle_close_seconds,
        dock_only=not args.allow_undocked,
        backoff_initial=args.backoff_initial,
        backoff_max=args.backoff_max,
    )
    controller = SessionController(policy)
    runner = LiveEcoRTCSession(
        policy=policy,
        controller=controller,
        eid=args.eid,
        er=args.er,
        et=args.et,
        token_file=args.token_file,
        pin=args.pin,
        no_video=args.no_video,
        socket_path=args.socket_path,
        voice=args.voice,
    )
    return asyncio.run(runner.run())


if __name__ == "__main__":
    raise SystemExit(main())
