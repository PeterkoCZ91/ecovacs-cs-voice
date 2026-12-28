---
name: Bug report
about: Something in the toolkit doesn't work as expected
title: "[bug] "
labels: bug
---

## Describe the bug

A clear, concise description of what's broken.

## Which script

- [ ] `ecortc_speak.py`
- [ ] `ecortc_status_announcer.py`
- [ ] `ecortc_voice_assistant.py`
- [ ] `ecortc_diag.py`
- [ ] `ecortc_map_svg.py`
- [ ] `ecortc_client.py`
- [ ] `ecortc_teleop.py`
- [ ] `ecortc_token_watch.py`
- [ ] Home Assistant YAML (`homeassistant/`)
- [ ] Other / not sure

## Steps to reproduce

```bash
# the exact command you ran (redact --eid/--er/--pin and any token!)
```

1. ...
2. ...
3. ...

## Expected behavior

What you expected to happen.

## Actual behavior

What actually happened. Paste the relevant log lines (`[announcer] ...` / `[speak] ...` /
traceback). **Before pasting, remove or replace:**

- the JWT / `token.txt` contents
- your robot's `--eid` (device DID) and `--er` (endpoint resource)
- any local IP address or hostname

## Environment

- OS / distro:
- Python version (`python3 --version`):
- Robot model and `--et` device class (default `ilt3k8`):
- Firmware version, if known:
- `ffmpeg -version` (first line):
- Relevant package versions (`aiortc`, `edge-tts`, `paho-mqtt`, ...), if suspected:

## Additional context

Anything else that might help — e.g. whether this started after a firmware/app update,
whether it's a China-region (`CN`) unit, whether a mobile-app live call was active at the
same time, etc.
