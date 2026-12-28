# Persistent EcoRTC WebRTC Session — Design & Safety Analysis

Design document and safety analysis for an **opt-in** persistent WebRTC audio session daemon (`ecortc_session_daemon.py`) for Ecovacs DEEBOT Kepler (`ilt3k8` / X9 Pro Omni).

> **Status:** Design + offline unit-tested prototype (`--enable-persistent-session`, **OFF by default**). **Not live-tested on hardware yet.** Live testing requires explicit user approval (especially regarding the green camera indicator LED) and daytime operation (`07:00–22:00`).

---

## Epistemic Legend

Every technical statement below is tagged with its verification level:

- **[VERIFIED]** — directly observed in this repository's code, APK/H5 reverse-engineering notes (`docs/REVERSE-ENGINEERING.md`), or verified cloud API probes (`docs/API.md`).
- **[DERIVED]** — logical engineering consequence or architectural constraint inferred from verified facts.
- **[UNVERIFIED]** — plausible firmware/server behavior that has **not** been measured on live hardware yet and must be tested before production use.

---

## 1. Problem Statement

Currently, every Czech voice announcement (`ecortc_status_announcer.py` → `ecortc_speak.py`) opens a brand-new EcoRTC WebRTC call and tears it down after one sentence:

1. **Setup latency (~6 s per utterance) [VERIFIED]:** Each call must connect MQTT (`mq-eu.ecouser.net:443`), call `POST /api/appsvr/video/ice/start`, create an `RTCPeerConnection` SDP offer, send `iceOffer` and `iceCandidate` over `api-ngiot`, wait for `onIceAnswer` over MQTT, complete ICE/DTLS, call `setAudioCallState({"state": 1, "clientId": session_id})`, play the WAV, then send `setAudioCallState(0)` and `/api/appsvr/video/ice/stop`.
2. **Built-in Polish call-connected prompt [VERIFIED]:** On EcoRTC call establishment, the robot's firmware plays its own built-in call-connected prompt (in Polish on EU units) before injected WebRTC audio is heard (`README.md`, `docs/REVERSE-ENGINEERING.md`). When multiple status transitions occur in sequence (e.g. `cleaning` → `goCharging` → `charging`), the robot announces the built-in prompt before *every* Czech sentence.
3. **Intermittent signaling/ICE timeouts [VERIFIED]:** `ecortc_speak.py` retries once on `asyncio.TimeoutError` (`onIceAnswer` / ICE `connected` 12 s waits) because connection establishment occasionally stalls.

---

## 2. Why a Persistent Session Is the Only Protocol-Level Fix

Verified across `EcoWebRTCClient.smali`, `EcoWebRTCAudio.smali`, `AudioCallState.smali`, and `keplersph5/js/` (`docs/REVERSE-ENGINEERING.md`, section 2):

- **No audio-only signaling endpoint exists [VERIFIED]:** Only `/api/appsvr/video/ice/{start,evt,stop}` exist in smali (no `/audio/ice`, `/voice/ice`, `/rtc`, or `/call`).
- **Hardcoded `"call"` suffix [VERIFIED]:** `requestSuffix` is `"call"`; `appReq` carries only `{"pwd": "<md5_pin>"}`.
- **`setAudioCallState` requires the active ICE session ID [VERIFIED]:** Only `{"state": 0 | 1, "clientId": "<ice_session_id>"}` is accepted; without a matching `clientId`, the robot silently drops incoming WebRTC audio.
- **No camera power or DataChannel bypass [VERIFIED]:** `setVideoCamera` only switches lens (`FISHEYE = 0`, `PANORAMIC = 1`), and `onWebrtcData` has no `RTCDataChannel` implementation in `keplersph5`.
- **`--no-video` SDP omission [VERIFIED / UNVERIFIED side effects]:** Omitting the `m=video` transceiver still negotiates `m=audio ... a=sendrecv` and delivers audio cleanly **[VERIFIED]**, though `/api/appsvr/video/ice/start` itself may still wake camera firmware and the green indicator LED **[UNVERIFIED]**.
- **No custom voice pack upload API [VERIFIED]:** `POST /api/v1/langs` returns the voice catalog only (`docs/REVERSE-ENGINEERING.md`, section 3).

**Conclusion [DERIVED]:** Because the robot firmware treats every `/api/appsvr/video/ice/start` call as a new intercom/video call, keeping **one long-lived WebRTC `RTCPeerConnection`** open and feeding 20 ms silence frames between utterances is the only protocol-level way to amortize setup latency and avoid re-triggering the built-in call-connected prompt on every sentence.

> **Key open question [UNVERIFIED]:** Whether the robot suppresses its built-in call-connected prompt on utterance #2 if `setAudioCallState` stays `1` continuously (or if `setAudioCallState` is kept `0` between utterances and toggled `1` per utterance while the ICE session stays open) must be verified in a live test. Both modes are trivial to test once a single `RTCPeerConnection` is held open.

---

## 3. Proposed Architecture

The prototype lives in `ecortc_session_daemon.py` and is **disabled by default** (`--enable-persistent-session` required).

```
┌──────────────────────────────┐        Unix socket (0600)
│ Caller (future opt-in hook   │   JSON line: {"text": "...", "voice": "..."}
│ or CLI helper enqueue_req)   ├──────────────────────────────────────────┐
└──────────────────────────────┘                                          ▼
                                                          ┌────────────────────────────┐
┌──────────────────────────────┐                          │  ecortc_session_daemon.py  │
│ Ecovacs Cloud / Robot        │                          │  - UnixIpcServer (0600)    │
│ - api-app (/video/ice/*)     │◄─── WebRTC + MQTT ──────►│  - SessionController (FSM) │
│ - api-ngiot (set/getAudio…)  │     (audio sendrecv,     │  - SilenceQueueAudioTrack  │
│ - mq-eu.ecouser.net:443      │      20ms 48kHz stereo)  │    (48kHz s16 silence/WAV) │
└──────────────────────────────┘                          └────────────────────────────┘
```

### Core Components

1. **`SessionPolicy` & `SessionState` (`DISABLED`, `IDLE`, `CONNECTING`, `ACTIVE`, `YIELDED`, `BACKOFF`, `STOPPING`) [DERIVED]:**
   - `enabled: bool = False` (strictly opt-in).
   - Configurable `max_session_seconds` (proactive rollover), `idle_close_seconds` (release after quiet period), `yield_cooldown_seconds` (wait after mobile app finishes), `dock_only` (battery protection), and `backoff_initial` / `backoff_max` (reconnect throttling).
2. **`SilenceQueueAudioTrack` [VERIFIED frame format / DERIVED queue]:**
   - Uses `aiortc`'s `AudioStreamTrack` with 20 ms 48 kHz stereo `s16` silence frames (`960` samples per channel, `frame.time_base = Fraction(1, 48000)` set *before* `frame.pts`, matching `ecortc_speak.py` and `ecortc_voice_assistant.py` **[VERIFIED]**).
   - Pulls frames from queued TTS/WAV playback sources when speaking and seamlessly falls back to silence frames between utterances so the RTP sender never terminates.
3. **`SessionController` finite state machine [DERIVED]:**
   - Pure, clock-injectable state machine decoupling lifecycle, yielding, backoff, idle close, and max-session rollover from network/audio I/O for deterministic unit testing.
4. **Local Unix-domain socket IPC (`0600`) [DERIVED]:**
   - Accepts single-line JSON requests `{"text": ..., "wav": ..., "voice": ..., "lang": ...}` over a local `AF_UNIX` socket created with `0o600` permissions (via `umask` + `chmod`), preventing multi-user local injection.
5. **Unchanged default behavior [VERIFIED]:**
   - `ecortc_speak.py`, `ecortc_status_announcer.py`, and `ecortc_voice_assistant.py` remain untouched and continue one-shot EcoRTC calls unless the user later chooses to opt in.

---

## 4. Lifecycle, Safety & Operational Risks

### 4.1 Session Lifetime, Idle Timeout & Reconnect Backoff
- **Server/firmware session limits [UNVERIFIED]:** Ecovacs does not document a maximum `/api/appsvr/video/ice/start` duration, TURN credential TTL, or idle silence watchdog on `ilt3k8` firmware.
- **Mitigation [DERIVED]:**
  - **Proactive rollover (`max_session_seconds`, default 1800 s):** Periodically close and re-establish the session before TURN credentials or firmware buffers expire.
  - **Idle close (`idle_close_seconds`, default 300 s; `0` = keep indefinitely):** Close the call after extended silence if desired, trading a 6 s cold start on the next utterance against continuous radio/LED uptime.
  - **Drop handling & exponential backoff (`backoff_initial = 5 s`, `backoff_max = 300 s`):** On `RTCPeerConnection` `failed`/`closed`/`disconnected` or signaling failure, send `/api/appsvr/video/ice/stop` best-effort and retry with capped exponential backoff (`5s → 10s → 20s → ... → 300s`), resetting to `0` attempts once `ACTIVE` is reached.

### 4.2 Mobile App Coexistence (Yielding)
- **What happens when the user opens the mobile app [UNVERIFIED]:** Opening live video or two-way audio in the official Ecovacs app sends `/api/appsvr/video/ice/start` from the phone. Whether the cloud/robot rejects the second caller, preempts the daemon's ICE session, or plays audio over the existing call is **unverified**.
- **Yield strategy [VERIFIED primitives / DERIVED policy]:**
  - Poll `getAudioCallState` every 30 s while `ACTIVE` (when not actively playing our own utterance) and watch MQTT attribute events (`onAudioCallState`, `onVideoStatus`, `onError` — ignoring our own `onAudioCallState` echo matching `clientId`).
  - If `audio_call_state == 1` (external) or `external_call` is signaled, `SessionController` transitions immediately to `YIELDED`, releases `setAudioCallState(0)` (if held), closes `RTCPeerConnection`, and calls `/api/appsvr/video/ice/stop`.
  - Cooldown (`yield_cooldown_seconds`, default 45 s): wait after the external call clears before re-acquiring, extending the cooldown while the external call remains active.
  - **Important caveat [UNVERIFIED]:** If the persistent daemon itself holds `setAudioCallState(1)` continuously between utterances, `getAudioCallState` will return `1` from the daemon's own call. Either keep `setAudioCallState=0` between utterances (only `1` while playing audio) OR rely on `onVideoStatus` / `onAudioCallState` / ICE drop signals to detect mobile-app takeover. This must be checked during the first live test.

### 4.3 Battery Impact (Docked vs. Undocked)
- **Impact [DERIVED / UNVERIFIED magnitude]:** Keeping a WebRTC DTLS/SRTP/Opus session alive keeps the robot's Wi-Fi interface, audio DSP, and possibly camera subsystem active instead of sleeping.
- **Mitigation [DERIVED]:** `SessionPolicy.dock_only = True` (default when persistent mode is enabled) restricts persistent idle holding to when the robot is docked/charging (`isCharging == 1`). When undocked (`is_docked=False`), the session closes as soon as the speech queue empties (`close_undocked`) so battery is not drained during cleaning runs. Actual mAh/hour drain while docked vs. undocked is **[UNVERIFIED]**.

### 4.4 Green Camera Indicator LED (Explicit User Approval Required)
- **Behavior [VERIFIED mechanism / UNVERIFIED exact LED state under `--no-video`]:**
  - `docs/REVERSE-ENGINEERING.md` section 2 notes that even when omitting `m=video` (`--no-video`), calling `/api/appsvr/video/ice/start` itself may still activate the camera firmware-side.
  - `docs/API.md` notes that `setFillLight` does **not** control the green camera indicator LED **[VERIFIED]**.
- **Consequence [DERIVED]:** The robot's **green camera indicator LED will likely stay lit continuously** whenever the persistent EcoRTC session is open (even with `--no-video`).
- **Policy requirement:** Household members may interpret a continuously lit camera LED as active video recording. Persistent session mode **must remain opt-in (default OFF)** and **must be explicitly approved by the user** before enabling.

### 4.5 Token Hot-Reload & MQTT `client_id` Conflict
- **MQTT single-session constraint [VERIFIED]:**
  - Ecovacs MQTT (`mq-eu.ecouser.net:443`) requires `client_id = f"{userid}@ecouser/{resource}"` matching the JWT's signed `r` claim. A second connection with a modified resource suffix is rejected with `Not authorized` (`docs/REVERSE-ENGINEERING.md`, section 1), and a second connection with the same `client_id` disconnects the first client (`TASKY` / `ecortc_status_announcer.py` behavior).
- **Architectural implication [DERIVED]:**
  - `ecortc_session_daemon.py` **cannot** hold a concurrent MQTT connection alongside a running `ecortc_status_announcer.py --transport mqtt` process using the same account JWT.
  - Safe deployment options:
    1. Run `ecortc_status_announcer.py --transport http` if testing the standalone daemon during ICE negotiation, **or**
    2. Future integration: embed `SessionController` inside `ecortc_status_announcer.py` so a single `MqttPushClient` handles both state pushes and EcoRTC `onIceAnswer`/`onIceCandidate`/`onVideoStatus`, **or**
    3. Use a separate authorized user account / shared MQTT session only if supported (unverified).
- **Token hot-reload [VERIFIED pattern / DERIVED integration]:**
  - Watch `token.txt` `mtime_ns` (same pattern as `TokenManager` in `ecortc_status_announcer.py`; **never** log or print the JWT). On reload, update auth headers/MQTT credentials and schedule a clean session rollover (`on_token_reloaded()`).

### 4.6 Default Opt-In Guard
- `SessionPolicy.enabled` defaults to `False`.
- `SessionController` stays `SessionState.DISABLED` and refuses `request_speak()` when `enabled=False`.
- `ecortc_session_daemon.py` CLI exits immediately (exit code `2`) with an explanation mentioning `--enable-persistent-session` and the green camera LED warning unless `--enable-persistent-session` is explicitly passed.
- `LiveEcoRTCSession` raises `RuntimeError` if started without `policy.enabled=True`.

---

## 5. Rollback & Live Test Plan

### Rollback Plan (Zero-Risk)
1. Persistent mode is strictly opt-in and isolated in `ecortc_session_daemon.py`.
2. To revert to standard one-shot announcements at any time: stop `ecortc_session_daemon.py` (or do not pass `--enable-persistent-session`). Existing `ecortc_speak.py` and `ecortc_status_announcer.py` behavior is completely unchanged.

### Live Test Plan (Execute ONLY After Explicit User Consent, Daytime `07:00–22:00`)

Before running any live command, confirm with the user:
- Acceptance of the green camera indicator LED staying on during the test.
- Temporary coordination with `ecovacs-announcer.service` (because of the single MQTT `client_id` constraint — do **not** run two MQTT clients on the same JWT simultaneously).

1. **Test 1 — Session establishment & LED / MQTT observation (`--no-video`):**
   - Start daemon with `--enable-persistent-session --no-video` for ~2 minutes.
   - Observe: (a) does the green camera LED light up and stay lit, (b) does `getAudioCallState` return `1` or `0` before any utterance, (c) what MQTT events (`onVideoStatus`, `onAudioCallState`) arrive?
2. **Test 2 — Two sequential Czech utterances (core hypothesis):**
   - Enqueue utterance #1, wait 5 s, enqueue utterance #2 over the Unix socket.
   - Measure: (a) setup latency of #1 vs #2, (b) does #2 play without the robot's built-in Polish call-connected prompt? Test both `setAudioCallState=1` held across utterances and `1→0→1` per utterance.
3. **Test 3 — Mobile app preemption / yield:**
   - Open live video/audio in the official Ecovacs mobile app while the daemon session is `ACTIVE`.
   - Verify whether `onVideoStatus` / `onAudioCallState` / `getAudioCallState` fires, that the daemon immediately sends `ice/stop` and transitions to `YIELDED`, and that it respects `yield_cooldown_seconds` after closing the app.
4. **Test 4 — Stability & battery measurement:**
   - Hold session for 30–60 min while docked; record battery percentage, any cloud/firmware drops, and clean `ice/stop` on `SIGTERM`.
