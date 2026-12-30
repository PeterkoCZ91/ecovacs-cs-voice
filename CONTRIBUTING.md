# Contributing

This is a small, unofficial reverse-engineering toolkit maintained as a personal research
project. Contributions (issues, PRs, phrase/error-code corrections) are welcome, but please
keep the scope and privacy posture below in mind.

## Test another model and share the data

Only the X9 Pro Omni and, partly, the [X11 OmniCyclone](docs/X11.md) have been tried. Results from any other
Ecovacs model are very welcome. Run the read-only diagnostic with `--share` and attach the output to an issue:

```bash
.venv/bin/python ecortc_diag.py --eid <ROBOT_EID> --er <ROBOT_ER> --et <CLASS> --share > report.json
```

`--share` drops voice history, clean logs, maps, positions and Matter data, and redacts serial numbers, MAC and IP
addresses and device IDs. It cannot know everything a new model may return, so **read `report.json` before you
post it**. Please also say what worked (speech, maps, room cleaning) and the firmware version. Do not post Ecovacs
files (firmware, voice packs, app bundles).

## Getting started

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Put your own Ecovacs Bearer JWT in ./token.txt (chmod 600 token.txt) — never commit it.
```

Run the test suite before opening a PR:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

If you installed [pre-commit](https://pre-commit.com/), also run:

```bash
pre-commit run --all-files
```

## Phrases, error codes and languages

All spoken text and command keywords live in `lang/<code>.json`, not in the Python files.
To add your own language, follow [`docs/LANGUAGES.md`](docs/LANGUAGES.md).

- **New or fixed error code:** edit `announcer.errors` (and optionally `announcer.funny.errors`)
  in every language file. Note where the meaning comes from, and update `docs/ERROR-CODES.md`
  and `docs/PHRASES.md`.
- **New robot or station state:** add the key to `announcer.robot_state`,
  `announcer.robot_idle_from` or `announcer.station_state`.
- **New voice command:** add its keywords and reply under `assistant` in every language file,
  then the matching branch in `match_command()` and a test.

## Style conventions

- Python 3.10+, type hints on new public functions/methods, `from __future__ import annotations`
  at the top of new modules (match the existing files).
- Keep CLI scripts dependency-light; anything beyond the stdlib + `requirements.txt` should be
  an optional extra (see `[project.optional-dependencies]` in `pyproject.toml`), gated behind a
  clear `ImportError` message, as `ecortc_voice_assistant.py` and `ecortc_teleop.py` already do.
- `ecortc_diag.py` must remain **strictly read-only** against the robot's API — don't add
  commands that change robot state to that script; put those in `ecortc_speak.py` /
  `ecortc_status_announcer.py` / `ecortc_teleop.py` instead.
- Never log, print, or commit a JWT, device EID/ER, IP address, or any other credential/PII.
  `TokenManager` and `ecortc_token_watch.py` print expiry status, never the token value —
  follow that pattern for anything else that touches the token.
- Keep `README.md` and `README.cs.md` in sync (same `##` heading count/order and identical command blocks); `tests/test_readme_parity.py` enforces this.
- Keep documentation and examples anonymized: placeholder IDs (`<ROBOT_EID>`, `xxxxxxxx`, the
  all-zero UUID), no real tokens, no real local IPs or hostnames.
- Before committing, double-check `git diff --staged` for anything matching a real token, IP,
  or device ID that slipped in from local testing.

## Opening a pull request

- One logical change per commit/PR where practical (e.g. "add error code 139" rather than a
  mixed drive-by refactor).
- Describe what you tested (`unittest discover`, plus a real robot run if you have the
  hardware) in the PR description.
- If you don't own an `ilt3k8` (DEEBOT X9 Pro Omni) but have a different Ecovacs model and
  want to add support, say so in the PR — error codes and state names likely differ between
  models and firmware (`et` device class), and that's useful context for review.
