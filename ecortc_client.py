#!/usr/bin/env python3
"""Minimal standalone EcoRTC ('evs') WebRTC viewer/probe for Ecovacs DEEBOT X9 Pro Omni.

Reads the Bearer JWT from --token-file (never prints tokens, PINs, or TURN credentials).
Always sends /api/appsvr/video/ice/stop on exit.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import random
import ssl
import string
import time
import urllib.request
import uuid
from typing import Any

import paho.mqtt.client as mqtt
from aiortc import (
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
    RTCConfiguration,
)
from aiortc.sdp import candidate_from_sdp


DEFAULT_TOKEN_FILE = os.environ.get("ECOROBOT_TOKEN_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"))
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


def ngiot_call(
    token: str, eid: str, et: str, er: str, apn: str, data: dict[str, Any], ct: str = "q"
) -> dict[str, Any]:
    si = rand_id(16)
    url = (
        f"{API_NGIOT}/api/iot/endpoint/control"
        f"?si={si}&ct={ct}&eid={eid}&et={et}&er={er}&apn={apn}&fmt=j"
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


async def run(args: argparse.Namespace) -> int:
    token = open(args.token_file, "r", encoding="utf-8").read().strip()
    claims = decode_jwt_claims(token)
    userid = claims["u"]
    resource = args.mqtt_res or claims["r"]
    auth_obj = {
        "with": "users",
        "userid": userid,
        "realm": "ecouser.net",
        "token": token,
        "resource": resource,
    }

    loop = asyncio.get_running_loop()
    mqtt_connected = asyncio.Event()
    answer_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    cand_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def on_connect(client: mqtt.Client, _userdata: Any, _flags: Any, rc: Any, _props: Any = None) -> None:
        print(f"[mqtt] connected rc={rc}")
        device_path = f"{args.eid}/{args.et}/{args.er}"
        topics = [
            f"iot/atr/+/{device_path}/j",
            f"iot/p2p/+/+/+/+/{device_path}/q/+/j",
            f"iot/p2p/+/{device_path}/+/+/+/p/+/j",
            f"iot/p2p/+/+/+/+/{userid}/user/{resource}/q/+/j",
            f"iot/atr/onIceAnswer/{device_path}/j",
            f"iot/atr/onIceCandidate/{device_path}/j",
            f"iot/p2p/onIceAnswer/{device_path}/{userid}/user/{resource}/q/+/j",
            f"iot/p2p/onIceCandidate/{device_path}/{userid}/user/{resource}/q/+/j",
            f"iot/p2p/onIceAnswer/{device_path}/{userid}/user/{resource}/p/+/j",
            f"iot/p2p/onIceCandidate/{device_path}/{userid}/user/{resource}/p/+/j",
        ]
        for t in topics:
            res = client.subscribe(t)
            print(f"[mqtt] sub {t} -> {res}")
        loop.call_soon_threadsafe(mqtt_connected.set)

    def on_subscribe(_client: mqtt.Client, _userdata: Any, mid: int, reason_codes: Any, _props: Any = None) -> None:
        print(f"[mqtt] SUBACK mid={mid} rc={reason_codes}")

    def on_message(_client: mqtt.Client, _userdata: Any, msg: mqtt.MQTTMessage) -> None:
        topic = msg.topic
        parts = topic.split("/")
        cmd = parts[2] if len(parts) > 2 else ""
        if cmd in ("onError", "onVideoStatus", "onVideoStats") or "answer" in cmd.lower():
            print(f"[mqtt] {cmd} len={len(msg.payload)}")
        try:
            payload = json.loads(msg.payload.decode("utf-8", "replace"))
        except Exception:
            return
        data = (payload.get("body") or {}).get("data") or payload.get("data") or payload
        if cmd == "onError":
            print(f"[robot ERROR] {data}")
        if cmd in ("onIceAnswer", "iceAnswer") or "answer" in cmd.lower():
            loop.call_soon_threadsafe(answer_queue.put_nowait, data)
        elif cmd in ("onIceCandidate", "iceCandidate") or "candidate" in cmd.lower():
            loop.call_soon_threadsafe(cand_queue.put_nowait, data)

    def on_connect_fail(_client: mqtt.Client, _userdata: Any) -> None:
        print("[mqtt] connect_fail")

    def on_disconnect(_client: mqtt.Client, _userdata: Any, _flags: Any, rc: Any, _props: Any = None) -> None:
        print(f"[mqtt] disconnected rc={rc}")

    client_id = f"{userid}@ecouser/{resource}"
    mqttc = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
        protocol=mqtt.MQTTv311,
    )
    mqttc.username_pw_set(userid, token)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    mqttc.tls_set_context(ctx)
    mqttc.on_connect = on_connect
    mqttc.on_subscribe = on_subscribe
    mqttc.on_connect_fail = on_connect_fail
    mqttc.on_disconnect = on_disconnect
    mqttc.on_message = on_message

    print(f"[mqtt] connecting to {args.mqtt_host}:{args.mqtt_port} ...")
    mqttc.connect_async(args.mqtt_host, args.mqtt_port, keepalive=30)
    mqttc.loop_start()

    session_id: str | None = None
    pc: RTCPeerConnection | None = None
    t_start = time.monotonic()

    try:
        await asyncio.wait_for(mqtt_connected.wait(), timeout=10.0)

        pwd_hash = hashlib.md5(f"eco_{args.pin}".encode("utf-8")).hexdigest() if args.pin else ""
        track_id = rand_id(10).upper()
        start_resp = http_json(
            f"{API_APP}/api/appsvr/video/ice/start?videoTrackId={track_id}",
            app_headers(token),
            {
                "caller": {"eid": userid, "res": resource, "etid": "user"},
                "callee": {"eid": args.eid, "etid": args.et, "res": args.er},
                "requestSuffix": "call",
                "reportSuffix": f"{userid}-{resource}",
                "appReq": {"pwd": pwd_hash},
                "sendTs": int(time.time() * 1000),
                "auth": auth_obj,
                "channel": "google_play",
            },
        )
        print(f"[ice/start] code={start_resp.get('code')} ret={start_resp.get('ret')} msg={start_resp.get('message')}")
        if start_resp.get("code") != 0:
            return 2

        data = start_resp["data"]
        session_id = data["session"]
        ice_cfg = data.get("iceConfig") or {}
        ice_servers: list[RTCIceServer] = []
        for s in ice_cfg.get("iceServers") or []:
            ice_servers.append(
                RTCIceServer(
                    urls=s["urls"],
                    username=s.get("username"),
                    credential=s.get("credential"),
                )
            )
        print(f"[ice/start] session={session_id} servers={len(ice_servers)}")

        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))
        pc.addTransceiver("audio", direction="recvonly")
        pc.addTransceiver("video", direction="recvonly")

        first_frame_at: float | None = None
        frame_count = 0
        resolution: tuple[int, int] | None = None
        video_done = asyncio.Event()

        @pc.on("connectionstatechange")
        async def _on_conn_state() -> None:
            print(f"[webrtc] connectionState={pc.connectionState} (+{time.monotonic()-t_start:.2f}s)")
            if pc.connectionState == "connected" and session_id:
                try:
                    await asyncio.to_thread(
                        http_json,
                        f"{API_APP}/api/appsvr/video/ice/evt",
                        app_headers(token),
                        {
                            "session": session_id,
                            "data": {"evt": "connected", "channelType": "unknown", "ts": int(time.time() * 1000)},
                            "auth": auth_obj,
                            "channel": "google_play",
                        },
                    )
                except Exception as exc:
                    print(f"[evt] warn: {exc}")

        async def _consume_video(track: Any) -> None:
            nonlocal first_frame_at, frame_count, resolution
            last_frame = None
            move_task = None
            deadline = time.monotonic() + args.duration
            while time.monotonic() < deadline:
                try:
                    frame = await asyncio.wait_for(track.recv(), timeout=5.0)
                except asyncio.TimeoutError:
                    print("[video] recv timeout")
                    continue
                except Exception as exc:
                    print(f"[video] ended: {exc}")
                    break
                frame_count += 1
                last_frame = frame
                if first_frame_at is None:
                    first_frame_at = time.monotonic()
                    resolution = (frame.width, frame.height)
                    print(
                        f"[video] FIRST FRAME {frame.width}x{frame.height} "
                        f"fmt={frame.format.name} (+{first_frame_at - t_start:.2f}s)"
                    )
                    if args.snapshot:
                        frame.to_image().save(args.snapshot)
                        print(f"[video] saved snapshot (before) to {args.snapshot}")
                    if session_id:
                        try:
                            await asyncio.to_thread(
                                http_json,
                                f"{API_APP}/api/appsvr/video/ice/evt",
                                app_headers(token),
                                {
                                    "session": session_id,
                                    "data": {"evt": "onFirstData", "channelType": "unknown", "ts": int(time.time() * 1000)},
                                    "auth": auth_obj,
                                    "channel": "google_play",
                                },
                            )
                        except Exception:
                            pass
                    if args.move_forward > 0:
                        async def _drive() -> None:
                            print(f"[move] sending forward pulses during active video for {args.move_forward:.1f}s ...")
                            end_t = time.monotonic() + args.move_forward
                            while time.monotonic() < end_t:
                                r = await asyncio.to_thread(ngiot_call, token, args.eid, args.et, args.er, "move", {"act": "forward"})
                                print(f"[move] forward -> code={(r.get('body') or {}).get('code')} msg={(r.get('body') or {}).get('msg')}")
                                await asyncio.sleep(0.25)
                            r_stop = await asyncio.to_thread(ngiot_call, token, args.eid, args.et, args.er, "move", {"act": "stop"})
                            print(f"[move] stop -> code={(r_stop.get('body') or {}).get('code')} msg={(r_stop.get('body') or {}).get('msg')}")
                        move_task = asyncio.create_task(_drive())
            if move_task is not None and not move_task.done():
                await move_task
            if args.snapshot_after and last_frame is not None:
                last_frame.to_image().save(args.snapshot_after)
                print(f"[video] saved snapshot (after) to {args.snapshot_after}")
            video_done.set()

        @pc.on("track")
        def _on_track(track: Any) -> None:
            print(f"[webrtc] track kind={track.kind} id={track.id}")
            if track.kind == "video":
                asyncio.create_task(_consume_video(track))

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        await wait_ice_gathering(pc, timeout=4.0)

        offer_sdp = pc.localDescription.sdp
        res_offer = await asyncio.to_thread(
            ngiot_call, token, args.eid, args.et, args.er, "iceOffer",
            {"session": session_id, "sdp": offer_sdp},
        )
        print(f"[iceOffer] code={(res_offer.get('body') or {}).get('code')} msg={(res_offer.get('body') or {}).get('msg')}")

        # Send gathered candidates in background while immediately waiting for onIceAnswer
        async def _send_cands() -> None:
            for line in offer_sdp.splitlines():
                if line.startswith("a=candidate:"):
                    cand_str = line[2:]
                    try:
                        await asyncio.to_thread(
                            ngiot_call, token, args.eid, args.et, args.er, "iceCandidate",
                            {
                                "session": session_id,
                                "data": {
                                    "sdpMLineIndex": 0,
                                    "sdpMid": "0",
                                    "type": "candidate",
                                    "candidate": cand_str,
                                },
                            },
                        )
                    except Exception:
                        pass

        send_cands_task = asyncio.create_task(_send_cands())

        # Wait for robot's SDP answer over MQTT
        print("[webrtc] waiting for onIceAnswer over MQTT ...")
        answer_data = await asyncio.wait_for(answer_queue.get(), timeout=12.0)
        answer_sdp = answer_data.get("sdp")
        if not answer_sdp:
            print(f"[webrtc] unexpected onIceAnswer payload keys: {list(answer_data.keys())}")
            return 3
        print(f"[webrtc] got onIceAnswer len={len(answer_sdp)} (+{time.monotonic()-t_start:.2f}s)")
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_sdp, type="answer"))

        async def _cand_pump() -> None:
            while not video_done.is_set():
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
                except Exception as exc:
                    print(f"[ice] addIceCandidate warn: {exc}")

        pump_task = asyncio.create_task(_cand_pump())
        try:
            await asyncio.wait_for(video_done.wait(), timeout=args.duration + 15.0)
        except asyncio.TimeoutError:
            print("[video] overall timeout waiting for frames")
        finally:
            pump_task.cancel()

        if frame_count and first_frame_at is not None:
            elapsed = max(0.001, time.monotonic() - first_frame_at)
            print(f"[RESULT] SUCCESS: {frame_count} frames, {resolution}, ~{frame_count/elapsed:.1f} fps")
            return 0
        print("[RESULT] NO VIDEO FRAMES RECEIVED")
        return 4
    finally:
        if pc is not None:
            await pc.close()
        if session_id:
            try:
                stop_resp = http_json(
                    f"{API_APP}/api/appsvr/video/ice/stop",
                    app_headers(token),
                    {
                        "session": session_id,
                        "requestSuffix": "call",
                        "data": {
                            "stopType": "userExit",
                            "stopReason": "ecortc_client exit",
                            "stopTs": int(time.time() * 1000),
                        },
                        "auth": auth_obj,
                        "channel": "google_play",
                    },
                )
                print(f"[ice/stop] code={stop_resp.get('code')} ret={stop_resp.get('ret')}")
            except Exception as exc:
                print(f"[ice/stop] warn: {exc}")
        mqttc.loop_stop()
        mqttc.disconnect()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--eid", required=True)
    ap.add_argument("--er", required=True)
    ap.add_argument("--et", default="ilt3k8")
    ap.add_argument("--pin", default="")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--mqtt-host", default=MQTT_HOST)
    ap.add_argument("--mqtt-port", type=int, default=443)
    ap.add_argument("--mqtt-res", default="")
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--snapshot-after", default="")
    ap.add_argument("--move-forward", type=float, default=0.0)
    args = ap.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
