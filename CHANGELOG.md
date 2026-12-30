# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
This project does not yet follow strict Semantic Versioning tags/releases; versions below
correspond to the `version` field in `pyproject.toml` at each point in history.

## [Unreleased]

### Added
- `ecortc_diag.py --share`: anonymized report for bug reports from other models; also reads `getStationState`.
- `docs/X11.md`: DEEBOT X11 OmniCyclone notes (speech, read commands, diagnostics fields, quick mapping, room cleaning).

## [0.3.0] - 2026-12-28

### Changed
- Phrases, voice, command keywords, and `ecortc_teleop.py` UI strings moved to `lang/<code>.json`; new `--lang` option and `ECOROBOT_LANG` variable (see `docs/LANGUAGES.md`).
- Shared `ecortc_common.py` module extracts duplicated JWT, HTTP, `ngiot_call`, and ICE gathering helpers across scripts (preserving optional `ct` parameter on `ngiot_call`).
- CI (`.github/workflows/test.yml`) now tests Python 3.10–3.14 and runs `pyflakes`.
- `README.md` opens with a concise Quick Start including `git clone`; added Czech mirror `README.cs.md` with parity test.

### Added

- `lang/en.json` and `lang/pl.json` language packs with command and false-positive tests (`tests/test_lang_commands.py`).
- `docs/PERSISTENT-SESSION.md` design document and opt-in `ecortc_session_daemon.py` prototype (default disabled; `--enable-persistent-session` required) with unit tests.
- Whole-home cleaning by voice now needs a whole-home word as well as the verb; the assistant listens at least 8 s and no longer reads a garbled transcript back.
- Streaming Silero VAD end-of-speech recording, stale audio-queue flushing, hotword hinting, `beam_size=1` / `temperature=0.0` / `without_timestamps=True`, and pinned Apache-2.0 Czech model `fayx/faster-whisper-small-cs` (`dbe5f563183aab7cea1e88045f7d1489fea1c9dd`, derived from `mikr/whisper-small-cs-cv11`) default for Czech in `ecortc_voice_assistant.py`.
- `docs/API.md`: cloud command and endpoint map with verification status, expanded with read-only `get*` probes (`getSched`, `getMapPoint`, `getQuickCommand`, `getRobotState`, `getTimeZone`, `getCachedMapInfo`, `getAICleanItemState`, `getCleanDataUpdate_V3`) and static `setFillLight` / `set*` findings from APK/`keplersph5`/`deebot-client`.
- Notes on the fault history limit and the laser self-test in `docs/REVERSE-ENGINEERING.md`.
- `ecortc_login.py`: hint pointing to `DeebotUniverse/client.py#2053` when `use_login2` is unavailable and email verification is required.

### Fixed

- Voice assistant: fixed Silero v6 ONNX streaming input shapes (`[1, 576]` with 64-sample context, `h`/`c` `[1, 1, 128]`), enforced wall-clock & `no_speech_timeout` limits, handled `MediaStreamError` and missing incoming audio tracks, skipped Whisper on `no_speech_timeout`, moved `tts_to_wav()` off the event loop, fixed empty `beep_exclude_prefix` / uppercase & hyphenated rooms, and changed `light_off` to preserve `workMode: 1`.
- Voice assistant: tightened fuzzy word matching (guards short words `< 3` chars, raised `dock` cutoff to `0.78`, picks the best room match instead of first-`break`) to eliminate false commands (`"to"` → `stop`, `"do"`/`"mu"`/`"kdo"`/`"dvou"`/`"doma"` → `dock`, `"vysoko"`/`"konec"` → `faster`, `"the"` → `kitchen`).
- Voice assistant: says when it is listening, filters silence before transcription, ignores punctuation, no longer opens a video stream, and needs a closer match before cleaning the whole home.
- Session daemon: ignored own `onAudioCallState` echo (self-yield), added `wait_ice_gathering` and `iceCandidate` sending, prevented intentional `close_session()` from triggering `on_call_dropped()`, fixed `CONNECTING` hang on token reload, caught per-request playback errors, drained signaling queues between sessions, fixed dangling symlink handling (`os.path.lexists`), enforced `limit=MAX_IPC_LINE_BYTES`, honoured `req.lang`, and validated `req.wav`.
- Home Assistant YAML (`homeassistant/scripts.yaml`, `automations.yaml`, `dashboard.yaml`) verified against HA `2026.12.3` (`check_config` + `render_complex`): quoted `"on":` in child lock script, fixed `deebot_clean_room` tuple coercion of `"1,0"`, added `| default(...)` before `| int(...)`, updated `station_state` values to `washing_mop`/`drying_mop`/`emptying_dustbin`, ignored error code `'100'`, fixed `sensor.my_deebot_wi_fi_rssi`, and switched button cards to `perform-action`.
- Cancelled background ICE candidate task in `ecortc_client.py` (including in main `finally:` on timeout).
- A call that times out while connecting is retried once, so the phrase is not silently lost.
- `pip install .` builds again; `edge-tts` is found in the active virtual environment.
- Service example and README run the announcer with `--no-video`, so the camera stays off.

## [0.2.0] - 2026-12-27

### Added

- Initial release: EcoRTC Czech voice toolkit for the DEEBOT X9 Pro Omni (`ilt3k8`) —
  `ecortc_speak.py` (one-shot Czech TTS over WebRTC), `ecortc_status_announcer.py`
  (background status/error announcer), and `ecortc_voice_assistant.py` (bidirectional
  voice assistant prototype).
- `--style funny` rotating witty Czech announcement phrases in `ecortc_status_announcer.py`,
  with automatic fallback to serious wording for states/errors without a funny variant.
- GitHub Actions CI workflow (`.github/workflows/test.yml`) running `python -m py_compile`
  and `unittest discover` on every push/PR.
- X9-specific error codes (`127`–`138`, `210`, `320`–`323`) sourced from the `keplersph5`
  H5 bundle's embedded i18n strings.
- Strictly read-only diagnostic inspector `ecortc_diag.py` (`getModuleDetail`
  `r_his`/`r_check`/`r_debug`/`c_debug`, `alert_lds_error` subcode decoding, `--check-matter`)
  and [`docs/REVERSE-ENGINEERING.md`](docs/REVERSE-ENGINEERING.md) (hidden Maintenance Mode APIs, RPC payload schemas, X11 readiness checklist).
- `ecortc_login.py`: sign in to your own account, save the token, list robot IDs, renew without password.
- `--dump-map`/`--save-dict` Zstd map and dictionary decoder in `ecortc_diag.py`.
- Pure-stdlib SVG floorplan renderer `ecortc_map_svg.py` turning a dumped map into a clean
  dark-mode SVG (rooms, walls, carpets, furniture), plus a synthetic example map/SVG.
- Standalone EcoRTC video/audio probe `ecortc_client.py` and MJPEG teleoperation web UI
  `ecortc_teleop.py` (WASD/touch controls, deadman watchdog).
- Home Assistant integration guide and ready-to-use YAML
  (`homeassistant/scripts.yaml`, `automations.yaml`, `dashboard.yaml`) plus
  [`docs/ERROR-CODES.md`](docs/ERROR-CODES.md) (all 62 error codes) and `pyproject.toml`.
- `ecortc_token_watch.py` safe JWT expiry checker (never prints the token), a `systemd/`
  daily timer example, and [`docs/MATTER-AND-CN-UNITS.md`](docs/MATTER-AND-CN-UNITS.md)
  (local Matter pairing vs. `api-ngiot`, notes for China-region units).
- `getLifeSpan([])`, `getOta`, and `--clean-logs` support in `ecortc_diag.py`.
- LZMA `mapTrace` decoder plus driving-path/dock overlay rendering in `ecortc_map_svg.py`.

### Changed

- `ecortc_status_announcer.py` default transport switched from HTTP polling to live MQTT
  push (`mq-eu.ecouser.net:443`) with a 300s safety HTTP snapshot and automatic HTTP
  fallback on disconnect.
- The announcer now checks `getAudioCallState` before speaking so it never interrupts an
  active mobile-app live call (yield guard).

### Fixed

- `ecortc_token_watch.py` now closes the token file handle cleanly instead of leaving it
  open past the read.
