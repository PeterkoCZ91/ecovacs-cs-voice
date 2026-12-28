# Use your own language

Everything language-specific lives in one file, `lang/<code>.json`. No code changes are needed.

1. Copy `lang/cs.json` to `lang/<code>.json`, for example `lang/sk.json`.
2. Set `voice` to an [edge-tts](https://github.com/rany2/edge-tts) voice (`edge-tts --list-voices`)
   and `whisper_language` to the two-letter language code.
3. Translate the `announcer` section. Keep `{code}` and `{percent}` as they are.
   The `funny` variants are lists, so you can add as many lines per event as you like.
4. Translate the `assistant` section:
   - `rooms`: the names you say, mapped to the room IDs of your own map.
   - `keywords`: the words that trigger each command.
   - `replies`: what the robot answers. Keep `{room}` and `{heard}`.
   - `lock_prefix`, `unlock_prefix`: the child lock only reacts to words starting with these.
   - `beep_exclude_prefix`: words starting with this never trigger the beep.
5. Run the tests. They check that your file has the same keys as `cs.json`:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

6. Run any script with `--lang <code>`, or set `ECOROBOT_LANG=<code>`:

```bash
.venv/bin/python ecortc_status_announcer.py --lang sk --eid <ROBOT_EID> --er <ROBOT_ER>
```

Try your keywords before relying on them. Matching is fuzzy, so similar words can collide:

```bash
ECOROBOT_LANG=sk .venv/bin/python -c "import ecortc_voice_assistant as m; print(m.match_command('...'))"
```

This changes only what these tools say and understand. The robot's built-in prompts and the
YIKO assistant keep the languages Ecovacs ships.
