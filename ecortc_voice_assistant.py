#!/usr/bin/env python3
"""Czech voice assistant for DEEBOT X9 Pro Omni over the live EcoRTC WebRTC call:
listens through the robot's own microphone, transcribes with faster-whisper (cs),
matches a simple command, executes it via the api-ngiot cloud API, and speaks a
Czech confirmation back through the robot's speaker — all bypassing Ecovacs'
Czech-less YIKO voice stack entirely."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import re
import random
import ssl
import shutil
import string
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from fractions import Fraction
from typing import Any

import paho.mqtt.client as mqtt
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer, MediaRecorder
from aiortc.mediastreams import AudioStreamTrack
from aiortc.sdp import candidate_from_sdp

import ecortc_lang

DEFAULT_TOKEN_FILE = os.environ.get("ECOROBOT_TOKEN_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"))
API_APP = "https://api-app.dc-eu.ww.ecouser.net"
API_NGIOT = "https://api-ngiot.dc-eu.ww.ecouser.net"
MQTT_HOST = "mq-eu.ecouser.net"

LANG: dict[str, Any] = {}
ROOMS: dict[str, int] = {}


def apply_language(code: str) -> None:
    """Load keywords and replies; ECOROBOT_ROOMS_JSON='{"koupelna": 0}' overrides room IDs."""
    LANG.clear()
    LANG.update(ecortc_lang.load(code))
    override = os.environ.get("ECOROBOT_ROOMS_JSON")
    ROOMS.clear()
    ROOMS.update(json.loads(override) if override else LANG["assistant"]["rooms"])


apply_language(ecortc_lang.DEFAULT_LANG)


def decode_jwt_claims(token: str) -> dict[str, Any]:
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(part))


def rand_id(n: int = 16) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def http_json(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=12) as resp:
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


def ngiot_call(token: str, eid: str, et: str, er: str, apn: str, data: dict[str, Any]) -> dict[str, Any]:
    si = rand_id(16)
    url = f"{API_NGIOT}/api/iot/endpoint/control?si={si}&ct=q&eid={eid}&et={et}&er={er}&apn={apn}&fmt=j"
    body = {
        "body": {"data": data},
        "header": {
            "channel": "Android", "m": "request", "pri": 2, "reqid": rand_id(6),
            "ts": str(int(time.time() * 1000)), "tzc": "Europe/Prague", "tzm": 60, "ver": "0.0.22",
        },
    }
    headers = {
        "authorization": f"Bearer {token}", "x-eco-request-id": si, "x-eco-v": "3.18.0",
        "content-type": "application/octet-stream", "user-agent": "okhttp/4.9.1",
    }
    return http_json(url, headers, body)


async def wait_ice_gathering(pc: RTCPeerConnection, timeout: float = 4.0) -> None:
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


def _fuzzy_any(words: list[str], keywords: list[str], cutoff: float = 0.6) -> bool:
    import difflib
    for w in words:
        if difflib.get_close_matches(w, keywords, n=1, cutoff=cutoff):
            return True
    return False


def _fuzzy_best(words: list[str], keywords: list[str]) -> float:
    """Highest difflib ratio between any word and any keyword (0 if words/keywords empty)."""
    import difflib
    best = 0.0
    for w in words:
        for kw in keywords:
            score = difflib.SequenceMatcher(None, w, kw).ratio()
            if score > best:
                best = score
    return best


def match_command(text: str) -> tuple[str, dict[str, Any], str] | None:
    """Return (apn, payload, confirmation_text) for a recognized Czech phrase, or None.
    Uses fuzzy word matching since the robot's mic audio through Opus is noisy and
    small Whisper models mishear words (e.g. "ukliď" -> "ukryť")."""
    import difflib
    t = text.lower()
    words = re.findall(r"\w+", t)
    cfg = LANG["assistant"]
    kw, reply = cfg["keywords"], cfg["replies"]
    clean_kw = kw["clean"]
    room_names = list(ROOMS.keys())

    best_room = None
    for w in words:
        m = difflib.get_close_matches(w, room_names, n=1, cutoff=0.55)
        if m:
            best_room = m[0]
            break
    if best_room and _fuzzy_any(words, clean_kw, cutoff=0.55):
        room_id = ROOMS[best_room]
        return ("clean_V2", {"act": "start", "content": {"type": "freeClean", "value": f"1,{room_id}"}},
                reply["clean_room"].format(room=best_room))
    if _fuzzy_any(words, kw["dock"], cutoff=0.6):
        return ("charge", {"act": "go"}, reply["dock"])
    if _fuzzy_any(words, kw["stop"], cutoff=0.65):
        return ("clean_V2", {"act": "stop"}, reply["stop"])

    # Light on/off must be checked before zamkni/odemkni below: "zapni"/"zapnout" and
    # "zhasni"/"zhasnout" fuzzy-collide with "zamkni"/"zamknout" (ratio up to 0.8), so this
    # has to win first. Gated on the "světlo" word so it never steals "ozvi se" etc.
    light_kw = kw["light"]
    light_on_kw = kw["light_on"]
    light_off_kw = kw["light_off"]
    if _fuzzy_any(words, light_kw, cutoff=0.6):
        on_score = _fuzzy_best(words, light_on_kw)
        off_score = _fuzzy_best(words, light_off_kw)
        if on_score >= 0.55 and on_score >= off_score:
            return ("setFillLight", {"level": 1, "videoMode": 1, "workMode": 1}, reply["light_on"])
        if off_score >= 0.55:
            return ("setFillLight", {"level": 1, "videoMode": 0, "workMode": 0}, reply["light_off"])

    if _fuzzy_any([w for w in words if w.startswith(cfg["lock_prefix"])], kw["lock"], cutoff=0.65):
        return ("setChildLock", {"on": 1}, reply["lock"])
    if _fuzzy_any([w for w in words if w.startswith(cfg["unlock_prefix"])], kw["unlock"], cutoff=0.65):
        return ("setChildLock", {"on": 0}, reply["unlock"])

    if _fuzzy_any(words, kw["empty_bin"], cutoff=0.6):
        return ("stationAction", {"act": 1, "type": 1}, reply["empty_bin"])

    has_mop = _fuzzy_any(words, kw["mop"], cutoff=0.6)
    if has_mop and _fuzzy_any(words, kw["dry"], cutoff=0.6):
        return ("stationAction", {"act": 1, "type": 2}, reply["dry"])
    if has_mop and _fuzzy_any(words, kw["wash"], cutoff=0.6):
        return ("stationAction", {"act": 1, "type": 4}, reply["wash"])

    if _fuzzy_any(words, kw["base"], cutoff=0.6) and _fuzzy_any(words, clean_kw, cutoff=0.6):
        return ("stationAction", {"act": 1, "type": 3}, reply["base"])

    if _fuzzy_any([w for w in words if not w.startswith(cfg["beep_exclude_prefix"])], kw["beep"], cutoff=0.6):
        return ("playSound", {"sid": 30, "count": 1}, reply["beep"])

    if _fuzzy_any(words, kw["faster"], cutoff=0.6):
        return ("setSpeed", {"speed": 2}, reply["faster"])
    if _fuzzy_any(words, kw["slower"], cutoff=0.6):
        return ("setSpeed", {"speed": 0}, reply["slower"])

    # stricter than the rest: this one sends the robot through the whole home
    if _fuzzy_any(words, clean_kw, cutoff=0.75):
        return ("clean_V2", {"act": "start", "content": {"type": "auto"}}, reply["clean_all"])
    return None


async def run(args: argparse.Namespace) -> int:
    token = open(args.token_file, "r", encoding="utf-8").read().strip()
    claims = decode_jwt_claims(token)
    userid, resource = claims["u"], claims["r"]
    auth_obj = {"with": "users", "userid": userid, "realm": "ecouser.net", "token": token, "resource": resource}

    from faster_whisper import WhisperModel
    print(f"[whisper] loading model {args.whisper_model} ...")
    model = WhisperModel(args.whisper_model, device="cpu", compute_type="int8")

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

        cue = tts_to_wav(LANG["assistant"]["replies"]["listening"], args.voice, tmp_files)
        cue_seconds = get_wav_duration(cue)
        cue_wav = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
        tmp_files.append(cue_wav)
        subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", cue, "-af", "apad=pad_dur=2", cue_wav])

        recorder = MediaRecorder(listen_wav)

        @pc.on("track")
        def _on_track(track: Any) -> None:
            print(f"[webrtc] incoming track kind={track.kind}")
            if track.kind == "audio":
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

        print(f"[listen] recording robot microphone for {args.listen_seconds:.1f}s — speak your command near the robot now ...")
        await recorder.start()
        await asyncio.sleep(args.listen_seconds)
        await recorder.stop()
        print(f"[listen] saved {listen_wav}")
        if args.save_recording:
            shutil.copyfile(listen_wav, args.save_recording)

        print(f"[whisper] transcribing ({LANG['whisper_language']}) ...")
        import wave
        import numpy as np
        mono16_path = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
        tmp_files.append(mono16_path)
        subprocess.check_call(["ffmpeg", "-y", "-loglevel", "error", "-i", listen_wav, "-ar", "16000", "-ac", "1", "-f", "wav", mono16_path])
        with wave.open(mono16_path, "rb") as wf:
            audio_np = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        # the microphone is mostly silent; without the voice filter Whisper invents text
        segments, _info = model.transcribe(
            audio_np, language=LANG["whisper_language"], beam_size=5,
            vad_filter=True, condition_on_previous_text=False,
        )
        heard = " ".join(seg.text.strip() for seg in segments).strip()
        print(f"[whisper] heard: {heard!r}")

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

        print(f"[speak] {confirm_text!r}")
        wav_path = tts_to_wav(confirm_text, args.voice, tmp_files)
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
    ap.add_argument("--whisper-model", default="medium")
    args = ap.parse_args()
    apply_language(args.lang)
    args.voice = args.voice or LANG["voice"]
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
