English | [Česky](README.cs.md)

# ecovacs-cs-voice

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Tests: unittest](https://img.shields.io/badge/tests-unittest-brightgreen)

Local voice announcements, speaker TTS injection, and a bidirectional voice assistant for **Ecovacs DEEBOT X9 Pro Omni** (`ilt3k8`) over **EcoRTC** (WebRTC + MQTT) — includes Czech (`cs`), English (`en`), and Polish (`pl`) language packs.

## Quick Start

```bash
git clone https://github.com/PeterkoCZ91/ecovacs-cs-voice.git
cd ecovacs-cs-voice
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Get your token (token.txt) and robot IDs (--eid, --er, --et):
.venv/bin/pip install -r requirements-login.txt   # optional, Python 3.14+
.venv/bin/python ecortc_login.py --country CZ

# Speak one phrase (keep --no-video so the camera stays off):
.venv/bin/python ecortc_speak.py --eid <ROBOT_EID> --er <ROBOT_ER> \
  --text "Ahoj, vysavač je připraven." --audio-call-state --no-video

# Run the background status announcer (--lang cs|en|pl):
.venv/bin/python -u ecortc_status_announcer.py --eid <ROBOT_EID> --er <ROBOT_ER> \
  --no-video --style funny --quiet-hours 22:00-07:00
```

See [Setup](#setup) below for `token.txt`, known login issues, and `systemd` installation.

## Features

Ecovacs does not ship Czech (`cs-CZ`) voice packs in the official mobile app or TTS cloud catalog. This toolkit bypasses that limitation locally without modifying robot firmware:

1. **`ecortc_speak.py`** — speaks arbitrary text through the robot's speaker using `edge-tts` + `ffmpeg` + `aiortc` over EcoRTC WebRTC. Includes local WAV caching (`tts_cache/`) and `--no-video` (audio-only SDP).
2. **`ecortc_status_announcer.py`** — lightweight daemon (`--transport mqtt` default: live MQTT push from `mq-eu.ecouser.net:443` with 300 s safety HTTP snapshot and automatic HTTP fallback; `--transport http` for pure stdlib polling) that monitors work state, battery, errors, and charging state and speaks announcements on meaningful transitions through a non-blocking FIFO queue (`SpeechWorker`).
   - **62 error codes** (`101–602`, including X9 codes `127–138`, `210`, `320–323`), benign `{311, 314}` ignored by default.
   - **11 `robotState` values**, **8 context-aware `idle` transitions**, **13 `stationState` values**, and **`isCharging` (`0 → 1`)**.
   - **Yield guard:** checks `getAudioCallState` before speaking so it never steals an active mobile-app live call.
   - Automatic file JWT hot-reload on `mtime` change + expiry warnings (never logs token values).
   - Deduplicated offline logging + backoff (`--offline-poll-seconds`, `--error-log-interval`).
   - Optional quiet hours (`--quiet-hours 22:00-07:00`) and `--style funny` rotating phrases.
3. **`ecortc_voice_assistant.py`** — bidirectional voice assistant (captures robot microphone via EcoRTC with streaming Silero VAD end-of-speech stop, drains stale buffered audio frames, transcribes locally with `faster-whisper`, executes `api-ngiot` commands, speaks confirmation back).
4. **`ecortc_session_daemon.py`** — opt-in prototype daemon (disabled by default; requires `--enable-persistent-session`) holding one persistent WebRTC session with silence frames and a `0600` Unix-socket queue. See [`docs/PERSISTENT-SESSION.md`](docs/PERSISTENT-SESSION.md).
5. **`ecortc_diag.py`** — strictly read-only diagnostic inspector (`getModuleDetail` `r_his`/`r_check`/`r_debug`/`c_debug`, automatic decoding of `alert_lds_error` subcodes, optional `--records-lang` spoken history, `--check-matter`, `--dump-map`, and `--save-dict`).
6. **`ecortc_map_svg.py`** — pure stdlib SVG floorplan renderer turning `ecortc_diag.py --dump-map map.json` into a clean dark-mode SVG (rooms, walls, carpets, furniture).
7. **`ecortc_client.py`** — minimal standalone EcoRTC WebRTC video/audio probe.
8. **`ecortc_teleop.py`** — MJPEG live video + WASD/touch teleoperation web UI with deadman watchdog (optional deps: `aiohttp`, `pillow`).
9. **`ecortc_token_watch.py`** — safe JWT expiry checker (`0` OK, `2` expiring `< 48h`, `3` expired, optional `--webhook-url`, never prints tokens) with `systemd/` daily timer example.
10. **`ecortc_common.py`** — shared constants, JWT decoding, HTTP/ngiot helpers, and ICE gathering utility.

![Synthetic example SVG floorplan](examples/map_example.svg)

## Documentation & Home Assistant

- [`docs/API.md`](docs/API.md) — map of cloud commands and endpoints for `ilt3k8`, each marked as verified on the robot, seen in the app, or untested.
- [`docs/PERSISTENT-SESSION.md`](docs/PERSISTENT-SESSION.md) — design, risks (battery, camera LED, app yielding, MQTT single-client), and test plan for the opt-in persistent WebRTC session daemon.
- [`docs/REVERSE-ENGINEERING.md`](docs/REVERSE-ENGINEERING.md) — read-only Maintenance Mode diagnostics, EcoRTC audio-only notes, RPC payload schemas, Matter pairing, and **X11 readiness checklist**.
- [`docs/ERROR-CODES.md`](docs/ERROR-CODES.md) — all **62 robot/station error codes** + `deebot_minitof_check_errcode` / `r_his` subcodes.
- [`docs/LANGUAGES.md`](docs/LANGUAGES.md) — use your own language: copy `lang/cs.json`, translate, run with `--lang`.
- [`docs/PHRASES.md`](docs/PHRASES.md) — every Czech phrase the announcer can speak, serious and `--style funny` variants, from `lang/cs.json`.
- [`docs/HOME-ASSISTANT.md`](docs/HOME-ASSISTANT.md) — Home Assistant integration guide + ready-to-use YAML in [`homeassistant/`](homeassistant/) (`scripts.yaml`, `automations.yaml`, `dashboard.yaml`).
- [`docs/MATTER-AND-CN-UNITS.md`](docs/MATTER-AND-CN-UNITS.md) — local Matter pairing vs. `api-ngiot` matrix and notes for China-region (`CN`) units.

> **Note:** On EcoRTC call establishment, the robot's own firmware still plays its built-in call-connected prompt before injected WebRTC audio plays. The announcer keeps the call short and queues announcements cleanly so they never collide.

---

## What you need

An Ecovacs robot with live video (built for the X9 Pro Omni; speech also verified on the [X11 OmniCyclone](docs/X11.md), others untested), your own Ecovacs account, and a computer that can run Python. The robot's firmware is not modified, and you get a robot that announces its status in your language.

## Requirements

- Python 3.10+
- `ffmpeg` and `ffprobe` on `PATH`
- An Ecovacs Bearer JWT stored in a local file (default `./token.txt`, or `ECOROBOT_TOKEN_FILE`; **never commit it!**)
- Robot identifiers: `--eid` (device DID), `--er` (endpoint resource), `--et` (device class, default `ilt3k8`), optional `--pin` (if the robot requires a video PIN)

## Setup

Run everything from the folder with the downloaded repository.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Get your token and robot IDs
```bash
.venv/bin/pip install -r requirements-login.txt   # optional, needs Python 3.14+
.venv/bin/python ecortc_login.py --country CZ     # your account's country
```
It asks for your Ecovacs e-mail and password (and an e-mailed code if the server wants one), saves the token to `token.txt` and prints `--eid`, `--er` and `--et` for each robot. The password is not stored. The token expires after about a week; renew it with `ecortc_login.py --country CZ --refresh`. `token.txt` and `account.json` are secrets.

**Known issue:** for some accounts Ecovacs now rejects the library's device verification (`sendEmailVerifyCode` returns `0003`) and no code is sent ([`DeebotUniverse/client.py` #2053](https://github.com/DeebotUniverse/client.py/issues/2053)). The fix is in the still unmerged [PR #2114](https://github.com/DeebotUniverse/client.py/pull/2114); `ecortc_login.py` uses its sign-in flow automatically when the installed library provides it. Tested with a Czech account at commit `35173e7`. It is third-party code that handles your password, so read it before installing.

Without this script you can supply a token yourself in `token.txt` (`chmod 600 token.txt`).

## Usage

### Speak a Czech phrase once
```bash
.venv/bin/python ecortc_speak.py \
  --eid <ROBOT_EID> --er <ROBOT_ER> \
  --text "Ahoj, tady mluví český hlas přes vysavač." \
  --voice cs-CZ-VlastaNeural --audio-call-state
```
Add `--no-video` to omit the `m=video` transceiver from the WebRTC SDP offer.

### Run the background status announcer
```bash
.venv/bin/python -u ecortc_status_announcer.py \
  --eid <ROBOT_EID> --er <ROBOT_ER> \
  --poll-seconds 5 \
  --no-video \
  --style funny \
  --quiet-hours 22:00-07:00
```
Use `--style funny` for rotating witty Czech phrases (e.g. *"Zase práce, tak já teda jdu."*, *"Wellness v doku. Pere se mop."*, *"Zaparkováno, piju elektřinu."*) with automatic fallback to serious wording for remaining error codes, or `--style serious` (default).

Keep `--no-video`: without it every announcement opens a video call and the robot's camera switches on. All three voice scripts take `--lang <code>` (see [`docs/LANGUAGES.md`](docs/LANGUAGES.md)).

### Run as a `systemd --user` service
Copy `systemd/ecovacs-announcer.service.example` to `~/.config/systemd/user/ecovacs-announcer.service`, fill in your paths and device IDs, then:
```bash
systemctl --user daemon-reload
systemctl --user enable --now ecovacs-announcer.service
systemctl --user status ecovacs-announcer.service --no-pager
journalctl --user -u ecovacs-announcer.service -n 30 --no-pager
```
To keep the service running after logout: `loginctl enable-linger $USER`.

### Voice assistant prototype

> **Experimental:** the assistant records reliably, but short commands are often misheard. Do not rely on it for anything important.
Requires `faster-whisper` (`pip install faster-whisper`). Run it, wait for the call to connect, then say a command. Recognised commands act on the real robot (it can start cleaning or drive to the dock):
```bash
.venv/bin/python ecortc_voice_assistant.py --eid <ROBOT_EID> --er <ROBOT_ER> --listen-seconds 15
```
The robot says *Poslouchám* when it starts listening and stops early once silence follows speech (streaming Silero VAD; pass `--no-streaming-vad` for a fixed window). Speech recognition runs locally: for Czech (`--lang cs`), the default model is **`fayx/faster-whisper-small-cs`** (Apache-2.0, pinned revision `dbe5f563183aab7cea1e88045f7d1489fea1c9dd`, CTranslate2 conversion of `mikr/whisper-small-cs-cv11` based on `openai/whisper-small` / Common Voice 11.0 Czech, ~485 MB quantized to `int8` at load time, ~4.1–4.9 s on CPU). Other languages default to `medium` (`Systran/faster-whisper-medium`, MIT, ~1.5 GB). Override anytime with `--whisper-model medium` or `--whisper-revision <sha>`. It always listens for at least 8 s (`--min-listen-seconds`), because the microphone stream lags and starts with the robot's own announcement.

Cleaning the whole home needs the verb **and** a word such as *home* or *byt*; the verb alone is refused, so a single misheard word cannot set the robot off.

To convert `mikr/whisper-small-cs-cv11` to CTranslate2 `int8` yourself (do not commit model weights):
```bash
ct2-transformers-converter --model mikr/whisper-small-cs-cv11 \
  --revision b3a785117c8ab736a8d1f48afc6d09a028229f07 \
  --output_dir ./whisper-small-cs-ct2-int8 \
  --copy_files tokenizer.json preprocessor_config.json --quantization int8
```

Customize room IDs via `ECOROBOT_ROOMS_JSON='{"koupelna": 0, "kuchyne": 1}'`.

---

## Key EcoRTC / `api-ngiot` Protocol Gotchas

- **`setAudioCallState` requires `clientId`:** pass `{"state": 1, "clientId": session_id}` with the active ICE session ID. Without `clientId`, the robot silently ignores the call-state toggle and never routes WebRTC audio to its speaker.
- **`api-ngiot` offline errors return HTTP 200 with an empty body:** check response headers `X-Ngiot-Ret`, `X-Ngiot-Errno` (`4200` = `endpoint offline`), and `X-Ngiot-Error` instead of blindly calling `json.loads()`.
- **`aiortc==1.18.0` `replaceTrack()` is synchronous:** do not `await` it. Also set `frame.time_base = Fraction(1, 48000)` *before* `frame.pts` on `av.AudioFrame`.
- **MQTT signaling (`mq-eu.ecouser.net:443`):** uses a private CA (`ECOVACS CA`) and rejects `#` wildcards; subscribe to exact `iot/atr/+/{did}/{class}/{res}/j` using the JWT's signed `r` claim as resource.
- **Volume tip:** `setVolume` (`{"volume": 3}` out of `10`) keeps speech comfortably audible without being overly loud.

**Own another model?** Test reports are welcome: `ecortc_diag.py --share` prints an anonymized report, see [CONTRIBUTING.md](CONTRIBUTING.md#test-another-model-and-share-the-data).

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Privacy & Disclaimer

This repository contains no tokens, device IDs, IP addresses, or firmware dumps. Unofficial reverse-engineered research project — use at your own risk on hardware you own. Licensed under MIT.

## Related Upstream Notes

- `DeebotUniverse/client.py` PR #1749 (`clean_V2` / `freeClean` on `ilt3k8`)
- `DeebotUniverse/client.py` Issue #2132 (EcoRTC bidirectional audio/video documentation)
- `DeebotUniverse/client.py` Issue #2134 (read-only diagnostic commands)
