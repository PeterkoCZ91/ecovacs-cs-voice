#!/usr/bin/env python3
"""Browser-based live WebRTC teleop server (MJPEG + keyboard/touch joystick) for DEEBOT X9 Pro Omni.

Original ecortc_client.py is left untouched.
Endpoints:
  GET  /             - Dark-mode teleop UI (WASD / Arrow keys / Q,E,R / Space + touch buttons)
  GET  /stream.mjpg  - Standard MJPEG stream (compatible with Home Assistant mjpeg camera, go2rtc, VLC)
  GET  /api/state    - Live telemetry JSON (onPos, onWorkState, onError, battery, fps, webrtc state)
  POST /api/move     - {"act": "forward|backward|spinLeft|spinRight|turnLeft|turnRight|turnAround|stop", "a": 30}

Safety:
  - Reads JWT from --token-file (never prints tokens, PINs, or TURN credentials).
  - Deadman watchdog automatically sends move {"act":"stop","a":0} if no pulse arrives for 0.9s.
  - Always sends stop + /api/appsvr/video/ice/stop on shutdown.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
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
from aiohttp import web
from aiortc import (
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
)
from aiortc.sdp import candidate_from_sdp


DEFAULT_TOKEN_FILE = os.environ.get("ECOROBOT_TOKEN_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "token.txt"))
API_APP = "https://api-app.dc-eu.ww.ecouser.net"
API_NGIOT = "https://api-ngiot.dc-eu.ww.ecouser.net"
MQTT_HOST = "mq-eu.ecouser.net"
VALID_ACTS = {
    "forward",
    "backward",
    "spinLeft",
    "spinRight",
    "turnLeft",
    "turnRight",
    "turnAround",
    "stop",
}

INDEX_HTML = """<!doctype html>
<html lang="cs">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DEEBOT Teleop</title>
<style>
  :root { color-scheme: dark; }
  body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0f1115; color:#eef2f7; }
  .wrap { max-width:1100px; margin:0 auto; padding:12px; display:flex; flex-direction:column; gap:12px; }
  .bar { display:flex; flex-wrap:wrap; gap:10px; align-items:center; background:#181c24; padding:10px 14px; border-radius:10px; font-size:14px; }
  .badge { padding:3px 8px; border-radius:6px; background:#262c38; }
  .ok { background:#184a2c; color:#8ef0b1; }
  .err { background:#591d22; color:#ff9ea6; }
  .vid { width:100%; background:#000; border-radius:10px; overflow:hidden; aspect-ratio:16/9; display:flex; align-items:center; justify-content:center; }
  .vid img { width:100%; height:100%; object-fit:contain; }
  .ctrl { display:flex; flex-wrap:wrap; gap:16px; align-items:center; justify-content:space-between; background:#181c24; padding:14px; border-radius:10px; }
  .pad { display:grid; grid-template-columns:repeat(3,64px); grid-template-rows:repeat(2,56px); gap:8px; }
  button { background:#273041; color:#eef2f7; border:1px solid #39465e; border-radius:10px; font-size:15px; font-weight:600; cursor:pointer; touch-action:none; user-select:none; }
  button:active, button.active { background:#2d7ef7; border-color:#5fa2ff; }
  .stop { background:#6e2329; border-color:#9a363e; }
  .extra { display:flex; flex-direction:column; gap:8px; }
  .row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
  select { background:#273041; color:#eef2f7; border:1px solid #39465e; border-radius:8px; padding:6px 10px; }
  .hint { color:#9aa4b2; font-size:12px; }
</style>
</head>
<body>
<div class="wrap">
  <div class="bar">
    <strong>DEEBOT Teleop</strong>
    <span id="st-rtc" class="badge">WebRTC: ...</span>
    <span id="st-fps" class="badge">FPS: 0</span>
    <span id="st-pos" class="badge">Pozice: -</span>
    <span id="st-work" class="badge">Stav: -</span>
    <span id="st-bat" class="badge">Baterie: -</span>
    <span id="st-err" class="badge">Chyby: -</span>
  </div>
  <div class="vid"><img src="/stream.mjpg" alt="Live camera"></div>
  <div class="ctrl">
    <div class="pad">
      <button data-act="turnLeft">↺ Q</button>
      <button data-act="forward">▲ W</button>
      <button data-act="turnRight">↻ E</button>
      <button data-act="spinLeft">⟲ A</button>
      <button data-act="backward">▼ S</button>
      <button data-act="spinRight">⟳ D</button>
    </div>
    <div class="extra">
      <div class="row">
        <button data-act="turnAround" style="padding:10px 14px">180° (R)</button>
        <button class="stop" onclick="sendStop()" style="padding:10px 18px">STOP (Space)</button>
        <label>Úhel:
          <select id="angle">
            <option value="15">15°</option>
            <option value="30" selected>30°</option>
            <option value="45">45°</option>
            <option value="90">90°</option>
          </select>
        </label>
      </div>
      <div class="hint">Drž klávesu nebo tlačítko (pulz každých 0,30 s). Uvolnění nebo ztráta spojení automaticky pošle STOP.</div>
    </div>
  </div>
</div>
<script>
const KEYMAP = {
  w:'forward', arrowup:'forward',
  s:'backward', arrowdown:'backward',
  a:'spinLeft', arrowleft:'spinLeft',
  d:'spinRight', arrowright:'spinRight',
  q:'turnLeft', e:'turnRight', r:'turnAround'
};
let activeAct = null, timer = null;
function angleVal() { return parseInt(document.getElementById('angle').value, 10) || 30; }
async function postMove(act) {
  const a = (act === 'forward' || act === 'backward' || act === 'stop') ? 0 : angleVal();
  try {
    await fetch('/api/move', { method:'POST', headers:{'content-type':'application/json'}, body:JSON.stringify({act, a}) });
  } catch (e) {}
}
function startHold(act) {
  if (activeAct === act) return;
  stopHold(false);
  activeAct = act;
  document.querySelectorAll('button[data-act]').forEach(b => b.classList.toggle('active', b.dataset.act === act));
  postMove(act);
  if (act !== 'turnAround') timer = setInterval(() => postMove(act), 300);
}
function stopHold(send = true) {
  if (timer) { clearInterval(timer); timer = null; }
  activeAct = null;
  document.querySelectorAll('button[data-act]').forEach(b => b.classList.remove('active'));
  if (send) postMove('stop');
}
function sendStop() { stopHold(true); }

window.addEventListener('keydown', e => {
  if (e.repeat) return;
  const k = e.key.toLowerCase();
  if (k === ' ') { e.preventDefault(); sendStop(); return; }
  if (KEYMAP[k]) { e.preventDefault(); startHold(KEYMAP[k]); }
});
window.addEventListener('keyup', e => {
  const k = e.key.toLowerCase();
  if (KEYMAP[k] && activeAct === KEYMAP[k]) stopHold(true);
});
window.addEventListener('blur', () => stopHold(true));

document.querySelectorAll('button[data-act]').forEach(btn => {
  const act = btn.dataset.act;
  btn.addEventListener('pointerdown', e => { e.preventDefault(); startHold(act); });
  btn.addEventListener('pointerup', () => stopHold(true));
  btn.addEventListener('pointercancel', () => stopHold(true));
  btn.addEventListener('pointerleave', () => { if (activeAct === act) stopHold(true); });
});

async function pollState() {
  try {
    const r = await fetch('/api/state');
    const s = await r.json();
    const rtc = document.getElementById('st-rtc');
    rtc.textContent = 'WebRTC: ' + s.webrtc;
    rtc.className = 'badge ' + (s.webrtc === 'connected' ? 'ok' : '');
    document.getElementById('st-fps').textContent = 'FPS: ' + s.fps.toFixed(1);
    document.getElementById('st-pos').textContent = s.pos ? `x=${s.pos.x} y=${s.pos.y} a=${s.pos.a}°` : 'Pozice: -';
    document.getElementById('st-work').textContent = 'Stav: ' + (s.work_state || '-');
    document.getElementById('st-bat').textContent = 'Baterie: ' + (s.battery != null ? s.battery + '%' : '-');
    const er = document.getElementById('st-err');
    const codes = s.errors || [];
    er.textContent = codes.length ? 'Chyby: ' + codes.join(',') : 'Chyby: 0';
    er.className = 'badge ' + (codes.length ? 'err' : 'ok');
  } catch (e) {}
}
setInterval(pollState, 1000);
pollState();
</script>
</body>
</html>
"""


def decode_jwt_claims(token: str) -> dict[str, Any]:
    part = token.split(".")[1]
    part += "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(part))


def rand_id(n: int = 16) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def http_json(url: str, headers: dict[str, str], payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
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


class TeleopState:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.token = open(args.token_file, "r", encoding="utf-8").read().strip()
        claims = decode_jwt_claims(self.token)
        self.userid = claims["u"]
        self.resource = claims["r"]
        self.auth_obj = {
            "with": "users",
            "userid": self.userid,
            "realm": "ecouser.net",
            "token": self.token,
            "resource": self.resource,
        }
        self.webrtc = "starting"
        self.fps = 0.0
        self.pos: dict[str, Any] | None = None
        self.work_state: str | None = None
        self.errors: list[int] = []
        self.battery: int | None = None
        self.latest_jpeg: bytes | None = None
        self.frame_event = asyncio.Event()
        self.last_move_at = 0.0
        self.moving = False
        self.session_id: str | None = None
        self.pc: RTCPeerConnection | None = None
        self.mqttc: mqtt.Client | None = None

    def send_move(self, act: str, a: int = 0) -> dict[str, Any]:
        payload: dict[str, Any] = {"act": act}
        if act not in ("turnAround",):
            payload["a"] = int(a)
        return ngiot_call(self.token, self.args.eid, self.args.et, self.args.er, "move", payload)


async def run_server(args: argparse.Namespace) -> int:
    st = TeleopState(args)
    loop = asyncio.get_running_loop()
    mqtt_connected = asyncio.Event()
    answer_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    cand_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    shutdown_event = asyncio.Event()

    def on_connect(client: mqtt.Client, _u: Any, _f: Any, rc: Any, _p: Any = None) -> None:
        print(f"[mqtt] connected rc={rc}")
        client.subscribe(f"iot/atr/+/{args.eid}/{args.et}/{args.er}/j")
        loop.call_soon_threadsafe(mqtt_connected.set)

    def on_message(_client: mqtt.Client, _u: Any, msg: mqtt.MQTTMessage) -> None:
        parts = msg.topic.split("/")
        cmd = parts[2] if len(parts) > 2 else ""
        try:
            payload = json.loads(msg.payload.decode("utf-8", "replace"))
        except Exception:
            return
        data = (payload.get("body") or {}).get("data") or payload.get("data") or payload
        if cmd == "onPos" and isinstance(data, dict) and isinstance(data.get("deebotPos"), dict):
            st.pos = data["deebotPos"]
        elif cmd == "onWorkState" and isinstance(data, dict):
            rs = data.get("robotState") or {}
            st.work_state = rs.get("state")
        elif cmd == "onError" and isinstance(data, dict):
            st.errors = list(data.get("code") or [])
        elif cmd == "onBattery" and isinstance(data, dict) and "value" in data:
            st.battery = data["value"]
        elif cmd.startswith("onIceAnswer"):
            loop.call_soon_threadsafe(answer_queue.put_nowait, data)
        elif cmd.startswith("onIceCandidate"):
            loop.call_soon_threadsafe(cand_queue.put_nowait, data)

    mqttc = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=f"{st.userid}@ecouser/{st.resource}",
        protocol=mqtt.MQTTv311,
    )
    st.mqttc = mqttc
    mqttc.username_pw_set(st.userid, st.token)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    mqttc.tls_set_context(ctx)
    mqttc.on_connect = on_connect
    mqttc.on_message = on_message
    mqttc.connect_async(args.mqtt_host, args.mqtt_port, keepalive=30)
    mqttc.loop_start()

    # HTTP server routes
    async def handle_index(_req: web.Request) -> web.Response:
        return web.Response(text=INDEX_HTML, content_type="text/html")

    async def handle_state(_req: web.Request) -> web.Response:
        return web.json_response(
            {
                "webrtc": st.webrtc,
                "fps": st.fps,
                "pos": st.pos,
                "work_state": st.work_state,
                "errors": st.errors,
                "battery": st.battery,
            }
        )

    async def handle_move(req: web.Request) -> web.Response:
        body = await req.json()
        act = str(body.get("act", "stop"))
        a = int(body.get("a", 0) or 0)
        if act not in VALID_ACTS:
            return web.json_response({"code": -1, "msg": "invalid act"}, status=400)
        if act == "stop":
            st.moving = False
        else:
            st.moving = True
            st.last_move_at = time.monotonic()
        res = await asyncio.to_thread(st.send_move, act, a)
        return web.json_response(res.get("body") or res)

    async def handle_mjpeg(req: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-cache, private",
                "Pragma": "no-cache",
            },
        )
        await resp.prepare(req)
        try:
            while not shutdown_event.is_set():
                await asyncio.wait_for(st.frame_event.wait(), timeout=5.0)
                st.frame_event.clear()
                jpg = st.latest_jpeg
                if not jpg:
                    continue
                await resp.write(
                    b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpg)).encode()
                    + b"\r\n\r\n"
                    + jpg
                    + b"\r\n"
                )
        except (asyncio.CancelledError, ConnectionResetError, asyncio.TimeoutError, BrokenPipeError):
            pass
        return resp

    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/stream.mjpg", handle_mjpeg)
    app.router.add_get("/api/state", handle_state)
    app.router.add_post("/api/move", handle_move)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, args.bind, args.port)
    await site.start()
    print(f"[web] Teleop UI:    http://{args.bind}:{args.port}/")
    print(f"[web] MJPEG stream: http://{args.bind}:{args.port}/stream.mjpg")

    async def _watchdog() -> None:
        while not shutdown_event.is_set():
            await asyncio.sleep(0.25)
            if st.moving and (time.monotonic() - st.last_move_at) > 0.9:
                st.moving = False
                try:
                    await asyncio.to_thread(st.send_move, "stop", 0)
                    print("[safety] deadman watchdog -> STOP")
                except Exception:
                    pass

    watchdog_task = asyncio.create_task(_watchdog())
    cand_task = None
    send_cands_task = None

    try:
        await asyncio.wait_for(mqtt_connected.wait(), timeout=10.0)
        pin_hash = hashlib.md5(f"eco_{args.pin}".encode("utf-8")).hexdigest() if args.pin else ""
        start_resp = await asyncio.to_thread(
            http_json,
            f"{API_APP}/api/appsvr/video/ice/start?videoTrackId={rand_id(10).upper()}",
            app_headers(st.token),
            {
                "caller": {"eid": st.userid, "res": st.resource, "etid": "user"},
                "callee": {"eid": args.eid, "etid": args.et, "res": args.er},
                "requestSuffix": "call",
                "reportSuffix": f"{st.userid}-{st.resource}",
                "appReq": {"pwd": pin_hash},
                "sendTs": int(time.time() * 1000),
                "auth": st.auth_obj,
                "channel": "google_play",
            },
        )
        print(f"[ice/start] code={start_resp.get('code')} ret={start_resp.get('ret')}")
        if start_resp.get("code") != 0:
            return 2

        data = start_resp["data"]
        st.session_id = data["session"]
        ice_servers = [
            RTCIceServer(urls=s["urls"], username=s.get("username"), credential=s.get("credential"))
            for s in ((data.get("iceConfig") or {}).get("iceServers") or [])
        ]
        pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))
        st.pc = pc
        pc.addTransceiver("audio", direction="recvonly")
        pc.addTransceiver("video", direction="recvonly")

        @pc.on("connectionstatechange")
        async def _on_state() -> None:
            st.webrtc = pc.connectionState
            print(f"[webrtc] state={pc.connectionState}")

        def _encode_jpeg(frame: Any) -> bytes:
            img = frame.to_image()
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=args.jpeg_quality)
            return buf.getvalue()

        async def _consume(track: Any) -> None:
            t0 = time.monotonic()
            frames = 0
            while not shutdown_event.is_set():
                try:
                    frame = await asyncio.wait_for(track.recv(), timeout=5.0)
                except asyncio.TimeoutError:
                    continue
                except Exception:
                    break
                frames += 1
                now = time.monotonic()
                if now - t0 >= 1.0:
                    st.fps = frames / (now - t0)
                    t0 = now
                    frames = 0
                st.latest_jpeg = await asyncio.to_thread(_encode_jpeg, frame)
                st.frame_event.set()

        @pc.on("track")
        def _on_track(track: Any) -> None:
            if track.kind == "video":
                asyncio.create_task(_consume(track))

        offer = await pc.createOffer()
        await pc.setLocalDescription(offer)
        await wait_ice_gathering(pc, timeout=4.0)
        offer_sdp = pc.localDescription.sdp
        await asyncio.to_thread(
            ngiot_call, st.token, args.eid, args.et, args.er, "iceOffer",
            {"session": st.session_id, "sdp": offer_sdp},
        )

        async def _send_cands() -> None:
            for line in offer_sdp.splitlines():
                if line.startswith("a=candidate:"):
                    try:
                        await asyncio.to_thread(
                            ngiot_call, st.token, args.eid, args.et, args.er, "iceCandidate",
                            {
                                "session": st.session_id,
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

        send_cands_task = asyncio.create_task(_send_cands())
        answer_data = await asyncio.wait_for(answer_queue.get(), timeout=12.0)
        await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_data["sdp"], type="answer"))

        async def _cand_pump() -> None:
            while not shutdown_event.is_set():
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
        if args.run_seconds > 0:
            await asyncio.sleep(args.run_seconds)
        else:
            await shutdown_event.wait()
        return 0
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    finally:
        shutdown_event.set()
        watchdog_task.cancel()
        if cand_task:
            cand_task.cancel()
        if send_cands_task:
            send_cands_task.cancel()
        try:
            await asyncio.to_thread(st.send_move, "stop", 0)
        except Exception:
            pass
        if st.pc is not None:
            await st.pc.close()
        if st.session_id:
            try:
                resp = http_json(
                    f"{API_APP}/api/appsvr/video/ice/stop",
                    app_headers(st.token),
                    {
                        "session": st.session_id,
                        "requestSuffix": "call",
                        "data": {
                            "stopType": "userExit",
                            "stopReason": "ecortc_teleop exit",
                            "stopTs": int(time.time() * 1000),
                        },
                        "auth": st.auth_obj,
                        "channel": "google_play",
                    },
                )
                print(f"[ice/stop] code={resp.get('code')} ret={resp.get('ret')}")
            except Exception:
                pass
        mqttc.loop_stop()
        mqttc.disconnect()
        await runner.cleanup()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--eid", required=True)
    ap.add_argument("--er", required=True)
    ap.add_argument("--et", default="ilt3k8")
    ap.add_argument("--pin", default=os.environ.get("ECOROBOT_PIN", ""))
    ap.add_argument("--mqtt-host", default=MQTT_HOST)
    ap.add_argument("--mqtt-port", type=int, default=443)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--jpeg-quality", type=int, default=72)
    ap.add_argument("--run-seconds", type=float, default=0.0, help="Auto-exit after N seconds (0=forever)")
    return asyncio.run(run_server(ap.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
