# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
This project does not yet follow strict Semantic Versioning tags/releases; versions below
correspond to the `version` field in `pyproject.toml` at each point in history.

## [Unreleased]

### Changed
- Phrases, voice and command keywords moved to `lang/cs.json`; new `--lang` option and `ECOROBOT_LANG` variable (see `docs/LANGUAGES.md`).

### Added

- `docs/API.md`: cloud command and endpoint map with verification status.
- Notes on the fault history limit and the laser self-test in `docs/REVERSE-ENGINEERING.md`.
- `ecortc_login.py`: sign in to your own account, save the token and list robot IDs (optional `requirements-login.txt`).

### Fixed

- Voice assistant: says when it is listening, filters silence before transcription, ignores punctuation, no longer opens a video stream, and needs a closer match before cleaning the whole home.
- Home Assistant child lock script: `on` was read as a boolean key by YAML.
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
