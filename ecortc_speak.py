#!/usr/bin/env python3
"""Speak arbitrary audio (e.g. Czech Azure TTS via edge-tts) through a DEEBOT X9 Pro Omni speaker via EcoRTC WebRTC."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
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
from typing import Any

import paho.mqtt.client as mqtt
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from aiortc.contrib.media import MediaPlayer
from aiortc.sdp import candidate_from_sdp

import ecortc_lang

DEFAULT_TOKEN_FILE = os.environ.get("ECOROBOT_TOKEN_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"))
TTS_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tts_cache")
API_APP = "https://api-app.dc-eu.ww.ecouser.net"
API_NGIOT = "https://api-ngiot.dc-eu.ww.ecouser.net"
MQTT_HOST = "mq-eu.ecouser.net"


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
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
        text=True,
    ).strip()
    return float(out)


async def run(args: argparse.Namespace) -> int:
    token = open(args.token_file, "r", encoding="utf-8").read().strip()
    claims = decode_jwt_claims(token)
    userid, resource = claims["u"], claims["r"]
    auth_obj = {
        "with": "users",
        "userid": userid,
        "realm": "ecouser.net",
        "token": token,
        "resource": resource,
    }

    wav_path = args.wav
    tmp_files: list[str] = []
    if args.text:
        os.makedirs(TTS_CACHE_DIR, exist_ok=True)
        cache_key = hashlib.sha256(f"{args.voice}\0{args.text}".encode("utf-8")).hexdigest()[:24]
        cached_wav = os.path.join(TTS_CACHE_DIR, f"{cache_key}.wav")
        if os.path.isfile(cached_wav) and os.path.getsize(cached_wav) > 1000:
            wav_path = cached_wav
            print(f"[audio] cache HIT: {cached_wav}")
        else:
            mp3_tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False).name
            wav_tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
            tmp_files.extend([mp3_tmp, wav_tmp])
            edge_bin = shutil.which("edge-tts", path=os.path.dirname(sys.executable)) or "edge-tts"
            subprocess.check_call([edge_bin, "--voice", args.voice, "--text", args.text, "--write-media", mp3_tmp])
            subprocess.check_call(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", mp3_tmp, "-ar", "48000", "-ac", "2", "-f", "wav", wav_tmp]
            )
            os.replace(wav_tmp, cached_wav)
            tmp_files.remove(wav_tmp)
            wav_path = cached_wav
            print(f"[audio] cached: {cached_wav}")

    duration = get_wav_duration(wav_path)
    print(f"[audio] ready: {wav_path} ({duration:.2f}s)")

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
    player: MediaPlayer | None = None
    cand_task = None
    send_cands_task = None
    t0 = time.monotonic()

    try:
        await asyncio.wait_for(mqtt_connected.wait(), timeout=10.0)
        pin_hash = hashlib.md5(f"eco_{args.pin}".encode("utf-8")).hexdigest() if args.pin else ""
        start_resp = await asyncio.to_thread(
            http_json,
            f"{API_APP}/api/appsvr/video/ice/start?videoTrackId={rand_id(10).upper()}",
            app_headers(token),
            {
                "caller": {"eid": userid, "res": resource, "etid": "user"},
                "callee": {"eid": args.eid, "etid": args.et, "res": args.er},
                "requestSuffix": "call",
                "reportSuffix": f"{userid}-{resource}",
                "appReq": {"pwd": pin_hash},
                "sendTs": int(time.time() * 1000),
                "auth": auth_obj,
                "channel": "google_play",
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

        # IMPORTANT: Do NOT open MediaPlayer yet until ICE is connected so audio doesn't play before connection!
        # First add a sendrecv audio transceiver, wait for answer, then replaceTrack or start MediaPlayer right on connect.
        from aiortc.mediastreams import AudioStreamTrack

        class DeferredAudioTrack(AudioStreamTrack):
            kind = "audio"

            def __init__(self) -> None:
                super().__init__()
                self.inner: Any = None
                self.finished = asyncio.Event()
                self.sent_frames = 0
                self._silence = None

            async def recv(self) -> Any:
                if self.inner is not None:
                    try:
                        frame = await self.inner.recv()
                        self.sent_frames += 1
                        return frame
                    except Exception as exc:
                        print(f"[audio] inner.recv() failed: {exc!r}")
                        self.finished.set()
                        self.inner = None
                # Yield 20ms silence frames (48kHz stereo s16) until playback starts/finishes
                import av
                import numpy as np
                from fractions import Fraction
                await asyncio.sleep(0.02)
                if not hasattr(self, "_timestamp"):
                    self._timestamp = 0
                frame = av.AudioFrame.from_ndarray(np.zeros((1, 960 * 2), dtype=np.int16), format="s16", layout="stereo")
                frame.sample_rate = 48000
                frame.time_base = Fraction(1, 48000)  # set BEFORE pts, or PyAV errors on None.numerator
                frame.pts = self._timestamp
                self._timestamp += 960
                return frame

        out_track = DeferredAudioTrack()
        audio_transceiver = pc.addTransceiver(out_track, direction="sendrecv")
        if not args.no_video:
            pc.addTransceiver("video", direction="recvonly")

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
        await asyncio.to_thread(
            ngiot_call, token, args.eid, args.et, args.er, "iceOffer",
            {"session": session_id, "sdp": offer_sdp},
        )

        async def _send_cands() -> None:
            for line in offer_sdp.splitlines():
                if line.startswith("a=candidate:"):
                    try:
                        await asyncio.to_thread(
                            ngiot_call, token, args.eid, args.et, args.er, "iceCandidate",
                            {
                                "session": session_id,
                                "data": {"sdpMLineIndex": 0, "sdpMid": "0", "type": "candidate", "candidate": line[2:]},
                            },
                        )
                    except Exception:
                        pass

        send_cands_task = asyncio.create_task(_send_cands())
        answer_data = await asyncio.wait_for(answer_queue.get(), timeout=12.0)
        answer_sdp = answer_data["sdp"]
        print("=== ROBOT ANSWER m=audio ===")
        in_audio = False
        for line in answer_sdp.splitlines():
            if line.startswith("m=audio"):
                in_audio = True
            elif line.startswith("m="):
                in_audio = False
            if in_audio and line.startswith(("m=", "a=send", "a=recv", "a=inactive", "a=rtpmap")):
                print(" ", line)

        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_sdp, type="answer"))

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

        if args.audio_call_state:
            # clientId must be the live ICE session id (confirmed from EcoWebRTCAudio.setAudioCallState
            # in the decompiled app: without a matching clientId the robot silently ignores the call-state
            # toggle and never routes incoming WebRTC audio to its speaker)
            r = await asyncio.to_thread(
                ngiot_call, token, args.eid, args.et, args.er, "setAudioCallState",
                {"state": 1, "clientId": session_id},
            )
            print(f"[setAudioCallState=1,clientId={session_id}] -> {r.get('body')}")

        print(f"[audio] playing {duration:.2f}s of Czech TTS into robot speaker ...")
        player = MediaPlayer(wav_path)
        real_track = player.audio
        sent_counter = {"n": 0}
        _orig_recv = real_track.recv

        async def _counted_recv() -> Any:
            frame = await _orig_recv()
            sent_counter["n"] += 1
            return frame

        real_track.recv = _counted_recv
        audio_transceiver.sender.replaceTrack(real_track)
        await asyncio.sleep(duration + 4.0)
        print(f"[audio] DONE! sent_frames={sent_counter['n']}")
        return 0
    finally:
        if args.audio_call_state:
            try:
                ngiot_call(token, args.eid, args.et, args.er, "setAudioCallState", {"state": 0, "clientId": session_id})
            except Exception:
                pass
        if cand_task:
            cand_task.cancel()
        if send_cands_task:
            send_cands_task.cancel()
        if pc is not None:
            await pc.close()
        if session_id:
            try:
                resp = http_json(
                    f"{API_APP}/api/appsvr/video/ice/stop",
                    app_headers(token),
                    {
                        "session": session_id,
                        "requestSuffix": "call",
                        "data": {"stopType": "userExit", "stopReason": "ecortc_speak done", "stopTs": int(time.time() * 1000)},
                        "auth": auth_obj,
                        "channel": "google_play",
                    },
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
    ap.add_argument("--wav", default="")
    ap.add_argument("--text", default="")
    ap.add_argument("--voice", default=None, help="default: voice from the language file")
    ap.add_argument("--lang", default=ecortc_lang.DEFAULT_LANG, choices=ecortc_lang.available())
    ap.add_argument("--audio-call-state", action="store_true")
    ap.add_argument("--no-video", action="store_true", help="omit video transceiver (audio-only WebRTC SDP test)")
    args = ap.parse_args()
    args.voice = args.voice or ecortc_lang.load(args.lang)["voice"]
    # The call sometimes fails to connect. Both waits that can time out come before playback,
    # so trying again cannot make the robot say the phrase twice.
    for attempt in (1, 2):
        try:
            return asyncio.run(run(args))
        except asyncio.TimeoutError:
            print(f"[call] connection timed out (attempt {attempt}/2)", file=sys.stderr, flush=True)
            if attempt == 1:
                time.sleep(3)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
