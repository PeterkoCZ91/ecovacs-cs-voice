#!/usr/bin/env python3
"""Czech voice assistant for DEEBOT X9 Pro Omni over the live EcoRTC WebRTC call:
listens through the robot's own microphone, transcribes with faster-whisper (cs),
matches a simple command, executes it via the api-ngiot cloud API, and speaks a
Czech confirmation back through the robot's speaker — all bypassing Ecovacs'
Czech-less YIKO voice stack entirely."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import ssl
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from typing import Any

import paho.mqtt.client as mqtt
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer, MediaRecorder
from aiortc.mediastreams import AudioStreamTrack
from aiortc.sdp import candidate_from_sdp

import ecortc_lang
from ecortc_common import (
    API_APP,
    DEFAULT_TOKEN_FILE,
    MQTT_HOST,
    app_headers,
    decode_jwt_claims,
    http_json,
    ngiot_call,
    rand_id,
    wait_ice_gathering,
)

LANG: dict[str, Any] = {}
ROOMS: dict[str, int] = {}


def apply_language(code: str) -> None:
    """Load keywords and replies; ECOROBOT_ROOMS_JSON='{"koupelna": 0}' overrides room IDs."""
    LANG.clear()
    LANG.update(ecortc_lang.load(code))
    override = os.environ.get("ECOROBOT_ROOMS_JSON")
    raw_rooms = json.loads(override) if override else LANG["assistant"]["rooms"]
    ROOMS.clear()
    ROOMS.update({k.lower(): v for k, v in raw_rooms.items()})


apply_language(ecortc_lang.DEFAULT_LANG)


def get_wav_duration(path: str) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path], text=True,
    ).strip()
    return float(out)


def tts_to_wav(text: str, voice: str, tmp_files: list[str]) -> str:
    mp3_tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False).name
    wav_tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    tmp_files.extend([mp3_tmp, wav_tmp])
    edge_bin = shutil.which("edge-tts", path=os.path.dirname(sys.executable)) or "edge-tts"
    subprocess.check_call([edge_bin, "--voice", voice, "--text", text, "--write-media", mp3_tmp])
    subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_tmp, "-ar", "48000", "-ac", "2", "-f", "wav", wav_tmp])
    return wav_tmp


def _word_ratio(word: str, kw: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, word, kw).ratio()


def _fuzzy_match_word(word: str, keywords: list[str], cutoff: float) -> tuple[float, str | None]:
    """Match a single word against keywords, guarding short words against spurious hits."""
    wl = word.lower()
    best_score = 0.0
    best_kw: str | None = None
    for kw in keywords:
        kl = kw.lower()
        if wl == kl:
            return 1.0, kw
        # Short function words like "to"/"do"/"mu"/"the" easily collide with 3-5 char commands
        if len(wl) < 3 or len(kl) < 3:
            continue
        effective_cutoff = max(cutoff, 0.78) if min(len(wl), len(kl)) <= 3 else cutoff
        score = _word_ratio(wl, kl)
        if score >= effective_cutoff and score > best_score:
            best_score = score
            best_kw = kw
    return best_score, best_kw


def _fuzzy_any(words: list[str], keywords: list[str], cutoff: float = 0.6) -> bool:
    for w in words:
        _, matched = _fuzzy_match_word(w, keywords, cutoff)
        if matched is not None:
            return True
    return False


def _fuzzy_best(words: list[str], keywords: list[str]) -> float:
    """Highest guarded fuzzy ratio between any word and any keyword (0 if empty)."""
    best = 0.0
    for w in words:
        score, _ = _fuzzy_match_word(w, keywords, 0.0)
        if score > best:
            best = score
    return best


def build_hotwords(lang_cfg: dict[str, Any] | None = None, rooms: dict[str, int] | None = None) -> str:
    """Build a deduplicated hotword string from the active language's keywords and rooms."""
    cfg = lang_cfg if lang_cfg is not None else LANG
    rm = rooms if rooms is not None else ROOMS
    seen: set[str] = set()
    tokens: list[str] = []
    kw_groups = cfg["assistant"]["keywords"].values()
    for group in (list(rm.keys()), *kw_groups):
        for item in group:
            low = item.lower()
            if low not in seen:
                seen.add(low)
                tokens.append(item)
    return " ".join(tokens)


class StreamingVadDetector:
    """Stateful streaming end-of-speech detector driven by 32 ms (512-sample) 16 kHz frames."""

    def __init__(
        self,
        vad_prob_fn: Any,
        *,
        threshold: float = 0.5,
        end_silence_seconds: float = 1.0,
        no_speech_timeout: float = 6.0,
        max_seconds: float = 12.0,
        sample_rate: int = 16000,
        window_samples: int = 512,
        min_seconds: float = 0.0,
    ) -> None:
        self._vad_prob_fn = vad_prob_fn
        self.threshold = threshold
        self.end_silence_seconds = end_silence_seconds
        self.no_speech_timeout = no_speech_timeout
        self.max_seconds = max_seconds
        self.min_seconds = min_seconds
        self.sample_rate = sample_rate
        self.window_samples = window_samples
        self.frame_duration = window_samples / sample_rate
        self.elapsed = 0.0
        self.silence_after_speech = 0.0
        self.speech_detected = False
        self.speech_frames = 0
        self.stop_reason: str | None = None

    def push_window(self, window: Any) -> str | None:
        """Process one 512-sample float32 frame; return stop reason when recording should end."""
        if self.stop_reason is not None:
            return self.stop_reason
        prob = float(self._vad_prob_fn(window))
        self.elapsed += self.frame_duration
        if prob >= self.threshold:
            self.speech_detected = True
            self.speech_frames += 1
            self.silence_after_speech = 0.0
        elif self.speech_detected:
            self.silence_after_speech += self.frame_duration
            if self.silence_after_speech >= self.end_silence_seconds and self.elapsed >= self.min_seconds:
                self.stop_reason = "end_of_speech"
                return self.stop_reason
        elif self.elapsed >= self.no_speech_timeout:
            self.stop_reason = "no_speech_timeout"
            return self.stop_reason
        if self.elapsed >= self.max_seconds:
            self.stop_reason = "max_duration"
            return self.stop_reason
        return None


DEFAULT_CS_MODEL = "fayx/faster-whisper-small-cs"
DEFAULT_CS_REVISION = "dbe5f563183aab7cea1e88045f7d1489fea1c9dd"


def _make_silero_step_fn() -> Any:
    """Wrap faster-whisper's bundled Silero ONNX model for 512-sample streaming calls.

    Handles both Silero v6 (`input: [seq_len, 576]` with 64-sample context, `h/c: [1, 1, 128]`,
    no `sr` input) and legacy v4/v5 layouts dynamically from ONNX metadata.
    """
    import numpy as np
    from faster_whisper.vad import get_vad_model

    vad_model = get_vad_model()
    if hasattr(vad_model, "session"):
        inputs = {i.name: i.shape for i in vad_model.session.get_inputs()}
        if "h" in inputs and "c" in inputs:
            h_shape = tuple(d if isinstance(d, int) else 1 for d in inputs["h"])
            c_shape = tuple(d if isinstance(d, int) else 1 for d in inputs["c"])
            in_width = inputs["input"][-1] if isinstance(inputs["input"][-1], int) else 512
            context_len = max(0, in_width - 512)
            state_h = np.zeros(h_shape, dtype=np.float32)
            state_c = np.zeros(c_shape, dtype=np.float32)
            context = np.zeros((1, context_len), dtype=np.float32)
            needs_sr = "sr" in inputs

            def _step_hc(window: Any) -> float:
                nonlocal state_h, state_c, context
                x = np.asarray(window, dtype=np.float32).reshape(1, 512)
                if context_len > 0:
                    inp = np.concatenate((context, x), axis=1)
                    context = x[:, -context_len:]
                else:
                    inp = x
                feed: dict[str, Any] = {"input": inp, "h": state_h, "c": state_c}
                if needs_sr:
                    feed["sr"] = np.array(16000, dtype=np.int64)
                out, state_h, state_c = vad_model.session.run(None, feed)
                return float(np.asarray(out).reshape(-1)[0])

            return _step_hc

    def _step_batch(window: Any) -> float:
        arr = np.asarray(window, dtype=np.float32).reshape(-1)
        probs = vad_model(arr)
        return float(probs[-1]) if len(probs) else 0.0

    return _step_batch


def default_whisper_model(lang_code: str) -> str:
    """Pick the licensed, benchmarked model per language."""
    if lang_code == "cs":
        return DEFAULT_CS_MODEL
    return "medium"


def default_whisper_revision(lang_code: str) -> str | None:
    """Pin community model revisions so updates cannot silently swap weights."""
    if lang_code == "cs":
        return DEFAULT_CS_REVISION
    return None


def match_command(text: str) -> tuple[str, dict[str, Any], str] | None:
    """Return (apn, payload, confirmation_text) for a recognized phrase, or None.
    Uses guarded fuzzy word matching since the robot's mic audio through Opus is noisy
    and short function words (e.g. "to", "do", "the") must not trigger commands."""
    t = text.lower()
    words = re.findall(r"\w+", t)
    cfg = LANG["assistant"]
    kw, reply = cfg["keywords"], cfg["replies"]
    clean_kw = kw["clean"]

    # Prefer exact phrase matches (e.g. multi-word or hyphenated room names like "living room"),
    # then pick the highest-scoring fuzzy single-word room match across all words.
    rooms_lower = {k.lower(): v for k, v in ROOMS.items()}
    best_room: str | None = None
    best_room_score = 0.0
    for rn in sorted(rooms_lower.keys(), key=len, reverse=True):
        if not rn.isalnum() and re.search(rf"(?<!\w){re.escape(rn)}(?!\w)", t):
            best_room = rn
            best_room_score = 1.0
            break
    if best_room is None:
        for w in words:
            if len(w) < 4 and w not in rooms_lower:
                continue
            score, matched = _fuzzy_match_word(w, list(rooms_lower.keys()), cutoff=0.65)
            if matched is not None and score > best_room_score:
                best_room_score = score
                best_room = matched
    if best_room and _fuzzy_any(words, clean_kw, cutoff=0.65):
        room_id = rooms_lower[best_room]
        return ("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": f"1,{room_id}"}},
                reply["clean_room"].format(room=best_room))
    if _fuzzy_any(words, kw["dock"], cutoff=0.78):
        return ("charge", {"act": "go"}, reply["dock"])
    if _fuzzy_any(words, kw["stop"], cutoff=0.78):
        return ("clean_V2", {"act": "stop"}, reply["stop"])

    # Light on/off must be checked before zamkni/odemkni below: "zapni"/"zapnout" and
    # "zhasni"/"zhasnout" fuzzy-collide with "zamkni"/"zamknout" (ratio up to 0.8), so this
    # has to win first. Gated on the "světlo" word so it never steals "ozvi se" etc.
    light_kw = kw["light"]
    light_on_kw = kw["light_on"]
    light_off_kw = kw["light_off"]
    if _fuzzy_any(words, light_kw, cutoff=0.65):
        on_score = _fuzzy_best(words, light_on_kw)
        off_score = _fuzzy_best(words, light_off_kw)
        if on_score >= 0.6 and on_score >= off_score:
            return ("setFillLight", {"level": 1, "videoMode": 1, "workMode": 1}, reply["light_on"])
        if off_score >= 0.6:
            # Keep workMode=1 so Night Vision Supplementary Light stays enabled and the Auto button remains visible in Live View.
            return ("setFillLight", {"level": 1, "videoMode": 0, "workMode": 1}, reply["light_off"])

    lock_words = [w for w in words if not cfg["lock_prefix"] or w.startswith(cfg["lock_prefix"])]
    unlock_words = [w for w in words if not cfg["unlock_prefix"] or w.startswith(cfg["unlock_prefix"])]
    if _fuzzy_any(lock_words, kw["lock"], cutoff=0.72):
        return ("setChildLock", {"on": 1}, reply["lock"])
    if _fuzzy_any(unlock_words, kw["unlock"], cutoff=0.72):
        return ("setChildLock", {"on": 0}, reply["unlock"])

    if _fuzzy_any(words, kw["empty_bin"], cutoff=0.72):
        return ("stationAction", {"act": 1, "type": 1}, reply["empty_bin"])

    has_mop = _fuzzy_any(words, kw["mop"], cutoff=0.65)
    if has_mop and _fuzzy_any(words, kw["dry"], cutoff=0.65):
        return ("stationAction", {"act": 1, "type": 2}, reply["dry"])
    if has_mop and _fuzzy_any(words, kw["wash"], cutoff=0.65):
        return ("stationAction", {"act": 1, "type": 4}, reply["wash"])

    if _fuzzy_any(words, kw["base"], cutoff=0.65) and _fuzzy_any(words, clean_kw, cutoff=0.65):
        return ("stationAction", {"act": 1, "type": 3}, reply["base"])

    beep_excl = cfg["beep_exclude_prefix"]
    beep_words = [w for w in words if not beep_excl or not w.startswith(beep_excl)]
    if _fuzzy_any(beep_words, kw["beep"], cutoff=0.78):
        return ("playSound", {"sid": 30, "count": 1}, reply["beep"])

    if _fuzzy_any(words, kw["faster"], cutoff=0.76):
        return ("setSpeed", {"speed": 2}, reply["faster"])
    if _fuzzy_any(words, kw["slower"], cutoff=0.72):
        return ("setSpeed", {"speed": 0}, reply["slower"])

    # stricter than the rest: this one sends the robot through the whole home
    # the verb alone is not enough: one garbled word must not set the robot off
    if _fuzzy_any(words, clean_kw, cutoff=0.78) and set(words) & set(kw["whole_home"]):
        return ("clean_V2", {"act": "start", "content": {"type": "auto"}}, reply["clean_all"])
    return None


async def run(args: argparse.Namespace) -> int:
    token = open(args.token_file, "r", encoding="utf-8").read().strip()
    claims = decode_jwt_claims(token)
    userid, resource = claims["u"], claims["r"]
    auth_obj = {"with": "users", "userid": userid, "realm": "ecouser.net", "token": token, "resource": resource}

    from faster_whisper import WhisperModel
    rev_label = f"@{args.whisper_revision[:12]}" if args.whisper_revision else ""
    print(f"[whisper] loading model {args.whisper_model}{rev_label} ...")
    model_kwargs: dict[str, Any] = {
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": os.cpu_count() or 4,
    }
    if args.whisper_revision:
        model_kwargs["revision"] = args.whisper_revision
    model = WhisperModel(args.whisper_model, **model_kwargs)

    tmp_files: list[str] = []
    listen_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    tmp_files.append(listen_wav)

    loop = asyncio.get_running_loop()
    mqtt_connected = asyncio.Event()
    answer_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    cand_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def on_connect(client: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
        print(f"[mqtt] connected rc={rc}")
        client.subscribe(f"iot/atr/+/{args.eid}/{args.et}/{args.er}/j")
        loop.call_soon_threadsafe(mqtt_connected.set)

    def on_message(_c: mqtt.Client, _u: Any, msg: mqtt.MQTTMessage) -> None:
        parts = msg.topic.split("/")
        cmd = parts[2] if len(parts) > 2 else ""
        try:
            payload = json.loads(msg.payload.decode("utf-8", "replace"))
        except Exception:
            return
        data = (payload.get("body") or {}).get("data") or payload.get("data") or payload
        if cmd == "onError":
            print(f"[robot ERROR] {data}")
        elif cmd.startswith("onIceAnswer"):
            loop.call_soon_threadsafe(answer_queue.put_nowait, data)
        elif cmd.startswith("onIceCandidate"):
            loop.call_soon_threadsafe(cand_queue.put_nowait, data)

    mqttc = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{userid}@ecouser/{resource}")
    mqttc.username_pw_set(userid, token)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    mqttc.tls_set_context(ctx)
    mqttc.on_connect = on_connect
    mqttc.on_message = on_message
    mqttc.connect_async(MQTT_HOST, 443, keepalive=30)
    mqttc.loop_start()

    session_id: str | None = None
    pc: RTCPeerConnection | None = None
    cand_task = None
    send_cands_task = None
    recorder: MediaRecorder | None = None
    t0 = time.monotonic()

    try:
        await asyncio.wait_for(mqtt_connected.wait(), timeout=10.0)
        pin_hash = hashlib.md5(f"eco_{args.pin}".encode("utf-8")).hexdigest() if args.pin else ""
        start_resp = await asyncio.to_thread(
            http_json, f"{API_APP}/api/appsvr/video/ice/start?videoTrackId={rand_id(10).upper()}", app_headers(token),
            {
                "caller": {"eid": userid, "res": resource, "etid": "user"},
                "callee": {"eid": args.eid, "etid": args.et, "res": args.er},
                "requestSuffix": "call", "reportSuffix": f"{userid}-{resource}",
                "appReq": {"pwd": pin_hash}, "sendTs": int(time.time() * 1000),
                "auth": auth_obj, "channel": "google_play",
            },
        )
        print(f"[ice/start] code={start_resp.get('code')} ret={start_resp.get('ret')}")
        if start_resp.get("code") != 0:
            return 2

        data = start_resp["data"]
        session_id = data["session"]
        ice_servers = [
            RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
            for s in ((data.get("iceConfig") or {}).get("iceServers") or [])
        ]
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))

        class DeferredAudioTrack(AudioStreamTrack):
            kind = "audio"

            def __init__(self) -> None:
                super().__init__()
                self.inner: Any = None

            async def recv(self) -> Any:
                if self.inner is not None:
                    try:
                        return await self.inner.recv()
                    except Exception:
                        self.inner = None
                import av
                import numpy as np
                await asyncio.sleep(0.02)
                if not hasattr(self, "_timestamp"):
                    self._timestamp = 0
                frame = av.AudioFrame.from_ndarray(np.zeros((1, 960 * 2), dtype=np.int16), format="s16", layout="stereo")
                frame.sample_rate = 48000
                frame.time_base = Fraction(1, 48000)
                frame.pts = self._timestamp
                self._timestamp += 960
                return frame

        out_track = DeferredAudioTrack()
        audio_transceiver = pc.addTransceiver(out_track, direction="sendrecv")

        cue = await asyncio.to_thread(tts_to_wav, LANG["assistant"]["replies"]["listening"], args.voice, tmp_files)
        cue_seconds = get_wav_duration(cue)
        cue_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
        tmp_files.append(cue_wav)
        subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", cue, "-af", "apad=pad_dur=2", cue_wav])

        recorder = MediaRecorder(listen_wav)
        incoming_audio_track: list[Any] = []

        @pc.on("track")
        def _on_track(track: Any) -> None:
            print(f"[webrtc] incoming track kind={track.kind}")
            if track.kind == "audio":
                incoming_audio_track.append(track)
                if args.no_streaming_vad:
                    recorder.addTrack(track)

        connected_ev = asyncio.Event()

        @pc.on("connectionstatechange")
        async def _on_state() -> None:
            print(f"[webrtc] state={pc.connectionState} (+{time.monotonic()-t0:.2f}s)")
            if pc.connectionState == "connected":
                connected_ev.set()

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        await wait_ice_gathering(pc, timeout=4.0)
        offer_sdp = pc.localDescription.sdp
        await asyncio.to_thread(ngiot_call, token, args.eid, args.et, args.er, "iceOffer", {"session": session_id, "sdp": offer_sdp})

        async def _send_cands() -> None:
            for line in offer_sdp.splitlines():
                if line.startswith("a=candidate:"):
                    try:
                        await asyncio.to_thread(
                            ngiot_call, token, args.eid, args.et, args.er, "iceCandidate",
                            {"session": session_id, "data": {"sdpMLineIndex": 0, "sdpMid": "0", "type": "candidate", "candidate": line[2:]}},
                        )
                    except Exception:
                        pass

        send_cands_task = asyncio.create_task(_send_cands())
        answer_data = await asyncio.wait_for(answer_queue.get(), timeout=12.0)
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_data["sdp"], type="answer"))

        async def _cand_pump() -> None:
            while True:
                try:
                    cdata = await asyncio.wait_for(cand_queue.get(), timeout=0.5)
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

        cand_task = asyncio.create_task(_cand_pump())
        await asyncio.wait_for(connected_ev.wait(), timeout=12.0)

        r = await asyncio.to_thread(ngiot_call, token, args.eid, args.et, args.er, "setAudioCallState", {"state": 1, "clientId": session_id})
        print(f"[setAudioCallState=1] -> {r.get('body')}")

        # Tell the person when to speak. The track goes back to silence before the file ends:
        # an ended track would stop the sender and the reply could not be played.
        audio_transceiver.sender.replaceTrack(MediaPlayer(cue_wav).audio)
        await asyncio.sleep(cue_seconds)
        audio_transceiver.sender.replaceTrack(out_track)

        # Drain any stale audio buffered in RemoteStreamTrack._queue while connecting / playing the cue.
        for tr in incoming_audio_track:
            q = getattr(tr, "_queue", None)
            if q is not None:
                drained = 0
                while not q.empty():
                    try:
                        q.get_nowait()
                        drained += 1
                    except Exception:
                        break
                if drained:
                    print(f"[listen] drained {drained} stale buffered audio frames")

        t_listen_start = time.monotonic()
        import numpy as np
        audio_np: Any = None
        vad_used = False
        vad_speech_detected = True
        if not args.no_streaming_vad:
            if not incoming_audio_track:
                print("[listen] WARN: no incoming audio track received from robot")
                audio_np = np.zeros(0, dtype=np.float32)
                vad_used = True
                vad_speech_detected = False
            else:
                import av
                import wave
                from aiortc.mediastreams import MediaStreamError
                vad_used = True
                resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
                no_speech_limit = min(args.no_speech_timeout, args.listen_seconds)
                vad = StreamingVadDetector(
                    _make_silero_step_fn(),
                    end_silence_seconds=args.end_silence_seconds,
                    no_speech_timeout=no_speech_limit,
                    max_seconds=args.listen_seconds,
                    min_seconds=args.min_listen_seconds,
                )
                tr = incoming_audio_track[0]
                pcm_chunks: list[np.ndarray] = []
                pending = np.zeros(0, dtype=np.float32)
                print(
                    f"[listen] streaming VAD (max {args.listen_seconds:.1f}s, "
                    f"end silence {args.end_silence_seconds:.1f}s) — speak now ..."
                )
                while vad.stop_reason is None:
                    elapsed_wall = time.monotonic() - t_listen_start
                    remaining = args.listen_seconds - elapsed_wall
                    if not vad.speech_detected:
                        remaining = min(remaining, no_speech_limit - elapsed_wall)
                    if remaining <= 0:
                        vad.stop_reason = "no_speech_timeout" if not vad.speech_detected else "wall_timeout"
                        break
                    try:
                        frame = await asyncio.wait_for(tr.recv(), timeout=remaining)
                    except asyncio.TimeoutError:
                        vad.stop_reason = "no_speech_timeout" if not vad.speech_detected else "wall_timeout"
                        break
                    except MediaStreamError:
                        vad.stop_reason = "track_ended"
                        break
                    for rf in resampler.resample(frame):
                        chunk = rf.to_ndarray().reshape(-1).astype(np.float32) / 32768.0
                        pcm_chunks.append(chunk)
                        pending = np.concatenate((pending, chunk))
                        while len(pending) >= vad.window_samples:
                            window, pending = pending[:vad.window_samples], pending[vad.window_samples:]
                            if vad.push_window(window) is not None:
                                break
                        if vad.stop_reason is not None:
                            break
                vad_speech_detected = vad.speech_detected
                audio_np = np.concatenate(pcm_chunks) if pcm_chunks else np.zeros(0, dtype=np.float32)
                print(
                    f"[listen] stopped ({vad.stop_reason}) after {time.monotonic() - t_listen_start:.2f}s "
                    f"({len(audio_np) / 16000:.2f}s audio, speech={vad.speech_detected})"
                )
                if args.save_recording:
                    with wave.open(args.save_recording, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(16000)
                        wf.writeframes((np.clip(audio_np, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes())
        else:
            print(f"[listen] recording robot microphone for {args.listen_seconds:.1f}s — speak your command near the robot now ...")
            await recorder.start()
            await asyncio.sleep(args.listen_seconds)
            await recorder.stop()
            print(f"[listen] saved {listen_wav}")
            if args.save_recording:
                shutil.copyfile(listen_wav, args.save_recording)
            import wave
            mono16_path = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
            tmp_files.append(mono16_path)
            subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", listen_wav, "-ar", "16000", "-ac", "1", "-f", "wav", mono16_path])
            with wave.open(mono16_path, "rb") as wf:
                audio_np = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0

        print(f"[whisper] transcribing ({LANG['whisper_language']}, beam={args.beam_size}) ...")
        t_stt = time.monotonic()
        hotwords = build_hotwords(LANG, ROOMS)
        if len(audio_np) == 0 or (vad_used and not vad_speech_detected):
            heard = ""
        else:
            # the microphone is mostly silent; without the voice filter Whisper invents text
            segments, _info = model.transcribe(
                audio_np,
                language=LANG["whisper_language"],
                beam_size=args.beam_size,
                temperature=0.0,
                without_timestamps=True,
                vad_filter=True,
                condition_on_previous_text=False,
                hotwords=hotwords,
            )
            heard = " ".join(seg.text.strip() for seg in segments).strip()
        print(f"[whisper] heard: {heard!r} ({time.monotonic() - t_stt:.2f}s)")

        match = match_command(heard) if heard else None
        if match:
            apn, payload, confirm_text = match
            print(f"[command] -> apn={apn} payload={payload}")
            try:
                r = await asyncio.to_thread(ngiot_call, token, args.eid, args.et, args.er, apn, payload)
                print(f"[command] result: {r.get('body')}")
            except Exception as exc:
                print(f"[command] FAILED: {exc!r}")
                confirm_text = LANG["assistant"]["replies"]["command_failed"]
        else:
            confirm_text = LANG["assistant"]["replies"]["not_understood"].format(heard=heard) if heard else LANG["assistant"]["replies"]["heard_nothing"]
            if heard and _fuzzy_any(re.findall(r"\w+", heard.lower()), LANG["assistant"]["keywords"]["clean"], cutoff=0.78):
                confirm_text = LANG["assistant"]["replies"]["clean_which"]

        print(f"[speak] {confirm_text!r}")
        wav_path = await asyncio.to_thread(tts_to_wav, confirm_text, args.voice, tmp_files)
        duration = get_wav_duration(wav_path)
        player = MediaPlayer(wav_path)
        audio_transceiver.sender.replaceTrack(player.audio)
        await asyncio.sleep(duration + 4.0)
        return 0
    finally:
        try:
            if session_id:
                ngiot_call(token, args.eid, args.et, args.er, "setAudioCallState", {"state": 0, "clientId": session_id})
        except Exception:
            pass
        if cand_task:
            cand_task.cancel()
        if send_cands_task:
            send_cands_task.cancel()
        if recorder is not None:
            try:
                await recorder.stop()
            except Exception:
                pass
        if pc is not None:
            await pc.close()
        if session_id:
            try:
                resp = http_json(
                    f"{API_APP}/api/appsvr/video/ice/stop", app_headers(token),
                    {"session": session_id, "requestSuffix": "call",
                     "data": {"stopType": "userExit", "stopReason": "voice_assistant done", "stopTs": int(time.time() * 1000)},
                     "auth": auth_obj, "channel": "google_play"},
                )
                print(f"[ice/stop] code={resp.get('code')} ret={resp.get('ret')}")
            except Exception:
                pass
        mqttc.loop_stop()
        mqttc.disconnect()
        for tf in tmp_files:
            try:
                os.unlink(tf)
            except OSError:
                pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--eid", required=True)
    ap.add_argument("--er", required=True)
    ap.add_argument("--et", default="ilt3k8")
    ap.add_argument("--pin", default=os.environ.get("ECOROBOT_PIN", ""))
    ap.add_argument("--voice", default=None, help="default: voice from the language file")
    ap.add_argument("--save-recording", default="", help="keep the recorded microphone audio in this WAV file")
    ap.add_argument("--lang", default=ecortc_lang.DEFAULT_LANG, choices=ecortc_lang.available())
    ap.add_argument("--listen-seconds", type=float, default=12.0)
    ap.add_argument("--end-silence-seconds", type=float, default=1.0, help="stop listening after this much silence post-speech")
    ap.add_argument("--no-speech-timeout", type=float, default=8.0, help="stop listening if no speech starts within this time")
    ap.add_argument("--min-listen-seconds", type=float, default=8.0,
                    help="never stop earlier: the microphone stream lags and starts with the robot's own announcement")
    ap.add_argument("--no-streaming-vad", action="store_true", help="disable streaming VAD early stop and record fixed window")
    ap.add_argument("--beam-size", type=int, default=1)
    ap.add_argument("--whisper-model", default=None, help="default: Apache-2.0 Czech model for cs, medium otherwise")
    ap.add_argument("--whisper-revision", default=None, help="pin Hugging Face model revision (auto-pinned for default cs model)")
    args = ap.parse_args()
    apply_language(args.lang)
    if args.whisper_model is None:
        args.whisper_model = default_whisper_model(args.lang)
        if args.whisper_revision is None:
            args.whisper_revision = default_whisper_revision(args.lang)
    args.voice = args.voice or LANG["voice"]
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
