[English](README.md) | Česky

# ecovacs-cs-voice

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Tests: unittest](https://img.shields.io/badge/tests-unittest-brightgreen)

Lokální hlasová oznámení, přehrávání vlastního TTS přes reproduktor a obousměrný hlasový asistent pro **Ecovacs DEEBOT X9 Pro Omni** (`ilt3k8`) přes **EcoRTC** (WebRTC + MQTT) — obsahuje jazykové balíčky pro češtinu (`cs`), angličtinu (`en`) a polštinu (`pl`).

## Rychlý start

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

Podrobnosti k `token.txt`, známým problémům s přihlášením a nastavení služby `systemd` najdeš níže v sekci [Instalace](#instalace).

## Funkce

Ecovacs nenabízí české (`cs-CZ`) hlasové balíčky v oficiální aplikaci ani v cloudovém katalogu TTS. Tahle sada nástrojů toto omezení obchází lokálně bez úpravy firmwaru robota:

1. **`ecortc_speak.py`** — přečte libovolný text přes reproduktor robota pomocí `edge-tts` + `ffmpeg` + `aiortc` přes EcoRTC WebRTC. Má lokální WAV cache (`tts_cache/`) a přepínač `--no-video` (audio-only SDP).
2. **`ecortc_status_announcer.py`** — lehký daemon (`--transport mqtt` výchozí: živý MQTT push z `mq-eu.ecouser.net:443` s bezpečnostním HTTP snapshotem každých 300 s a automatickým fallbackem na HTTP; `--transport http` pro čistý stdlib polling), který sleduje stav práce, baterii, chyby a nabíjení a hlásí důležité přechody přes neblokující FIFO frontu (`SpeechWorker`).
   - **62 chybových kódů** (`101–602`, včetně kódů pro X9 `127–138`, `210`, `320–323`), neškodné `{311, 314}` jsou ve výchozím stavu ignorované.
   - **11 hodnot `robotState`**, **8 kontextových přechodů do `idle`**, **13 hodnot `stationState`** a **`isCharging` (`0 → 1`)**.
   - **Ochrana aktivního hovoru:** před hláškou ověří `getAudioCallState`, aby nepřerušil živý hovor v mobilní aplikaci.
   - Automatický hot-reload JWT souboru při změně `mtime` a varování před expirací (hodnotu tokenu nikdy neloguje).
   - Deduplikované logování offline stavu s backoffem (`--offline-poll-seconds`, `--error-log-interval`).
   - Volitelný noční klid (`--quiet-hours 22:00-07:00`) a `--style funny` pro vtipné rotující hlášky.
3. **`ecortc_voice_assistant.py`** — obousměrný hlasový asistent (snímá mikrofon robota přes EcoRTC se streamovacím Silero VAD ukončením po konci řeči, vyprazdňuje staré bufferované rámce, přepisuje lokálně přes `faster-whisper`, provádí příkazy přes `api-ngiot` a přehraje potvrzení).
4. **`ecortc_session_daemon.py`** — volitelný (opt-in) prototyp daemonu (ve výchozím stavu vypnutý; vyžaduje `--enable-persistent-session`), který drží jedno trvalé WebRTC spojení s tichem mezi hláškami a frontou přes Unix socket s právy `0600`. Viz [`docs/PERSISTENT-SESSION.md`](docs/PERSISTENT-SESSION.md).
5. **`ecortc_diag.py`** — striktně read-only diagnostický inspektor (`getModuleDetail` `r_his`/`r_check`/`r_debug`/`c_debug`, automatické dekódování subkódů `alert_lds_error`, volitelné `--records-lang`, `--check-matter`, `--dump-map` a `--save-dict`).
6. **`ecortc_map_svg.py`** — čistě stdlib SVG vykreslovač půdorysu z výstupu `ecortc_diag.py --dump-map map.json` do tmavého SVG (místnosti, zdi, koberce, nábytek).
7. **`ecortc_client.py`** — minimální samostatná EcoRTC WebRTC video/audio sonda.
8. **`ecortc_teleop.py`** — MJPEG živé video + WASD/dotykové webové ovládání s deadman watchdogem (volitelné závislosti: `aiohttp`, `pillow`).
9. **`ecortc_token_watch.py`** — bezpečná kontrola expirace JWT (`0` OK, `2` expiruje `< 48h`, `3` expirován, volitelný `--webhook-url`, nikdy nevypisuje token) včetně příkladu denního `systemd/` timeru.
10. **`ecortc_common.py`** — sdílené konstanty, dekódování JWT, HTTP/ngiot pomocné funkce a ICE gathering.

![Ukázkový syntetický SVG půdorys](examples/map_example.svg)

## Dokumentace a Home Assistant

- [`docs/API.md`](docs/API.md) — mapa cloudových příkazů a endpointů pro `ilt3k8` s označením stavu ověření na robotovi, v aplikaci nebo staticky.
- [`docs/PERSISTENT-SESSION.md`](docs/PERSISTENT-SESSION.md) — návrh, rizika (baterie, zelená kontrolka kamery, ustupování aplikaci, konflikt jednoho MQTT spojení) a plán živého testu pro trvalé WebRTC spojení.
- [`docs/REVERSE-ENGINEERING.md`](docs/REVERSE-ENGINEERING.md) — read-only diagnostika Maintenance Mode, poznámky k EcoRTC audio-only, schémata RPC payloadů, Matter párování a **kontrolní seznam pro X11**.
- [`docs/ERROR-CODES.md`](docs/ERROR-CODES.md) — všech **62 chybových kódů robota/stanice** + subkódy `deebot_minitof_check_errcode` / `r_his`.
- [`docs/LANGUAGES.md`](docs/LANGUAGES.md) — jak přidat vlastní jazyk: zkopíruj `lang/cs.json`, přelož a spusť s `--lang`.
- [`docs/PHRASES.md`](docs/PHRASES.md) — všechny české hlášky hlásiče (vážné i `--style funny`) z `lang/cs.json`.
- [`docs/HOME-ASSISTANT.md`](docs/HOME-ASSISTANT.md) — návod pro Home Assistant + připravené YAML soubory v [`homeassistant/`](homeassistant/) (`scripts.yaml`, `automations.yaml`, `dashboard.yaml`).
- [`docs/MATTER-AND-CN-UNITS.md`](docs/MATTER-AND-CN-UNITS.md) — srovnání lokálního Matter párování vs. `api-ngiot` a poznámky pro čínské (`CN`) kusy.

> **Poznámka:** Při navázání hovoru EcoRTC robot stále přehraje svou vestavěnou hlášku před vloženým WebRTC zvukem. Hlásič drží hovory krátké a řadí hlášky čistě do fronty, aby se nepřekrývaly.

---

## Co potřebuješ

Robot Ecovacs s živým videem (vyvíjeno pro X9 Pro Omni; mluvení ověřeno i na [X11 OmniCyclone](docs/X11.md), ostatní neotestované), vlastní účet Ecovacs a počítač s Pythonem. Firmware robota se nijak nemění.

## Požadavky

- Python 3.10+
- `ffmpeg` a `ffprobe` v `PATH`
- Bearer JWT od Ecovacsu uložený v lokálním souboru (výchozí `./token.txt`, nebo `ECOROBOT_TOKEN_FILE`; **nikdy ho necommituj!**)
- Identifikátory robota: `--eid` (device DID), `--er` (endpoint resource), `--et` (třída zařízení, výchozí `ilt3k8`), volitelně `--pin` (pokud robot vyžaduje video PIN)

## Instalace

Vše spouštěj ze složky se staženým repozitářem.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### Získání tokenu a ID robota
```bash
.venv/bin/pip install -r requirements-login.txt   # optional, needs Python 3.14+
.venv/bin/python ecortc_login.py --country CZ     # your account's country
```
Skript se zeptá na e-mail a heslo k účtu Ecovacs (a kód z e-mailu, pokud ho server vyžádá), uloží token do `token.txt` a vypíše `--eid`, `--er` a `--et` pro každého robota. Heslo se nikam neukládá. Token expiruje zhruba po týdnu; obnovíš ho pomocí `ecortc_login.py --country CZ --refresh`. Soubory `token.txt` a `account.json` jsou tajné.

**Známý problém:** u některých účtů Ecovacs odmítá ověření zařízení (`sendEmailVerifyCode` vrací `0003`) a žádný kód nepřijde ([`DeebotUniverse/client.py` #2053](https://github.com/DeebotUniverse/client.py/issues/2053)). Oprava je v dosud nesloučeném [PR #2114](https://github.com/DeebotUniverse/client.py/pull/2114); `ecortc_login.py` použije novější přihlašovací flow automaticky, pokud ho nainstalovaná knihovna nabízí. Ověřeno na českém účtu na commitu `35173e7`. Jde o cizí kód pracující s heslem — před instalací si ho přečti.

Bez tohoto skriptu můžeš token dodat ručně do `token.txt` (`chmod 600 token.txt`).

## Použití

### Jednorázové přečtení české hlášky
```bash
.venv/bin/python ecortc_speak.py \
  --eid <ROBOT_EID> --er <ROBOT_ER> \
  --text "Ahoj, tady mluví český hlas přes vysavač." \
  --voice cs-CZ-VlastaNeural --audio-call-state
```
Přidej `--no-video`, pokud nechceš do WebRTC SDP nabídky přidávat transceiver `m=video`.

### Hlásič stavu na pozadí
```bash
.venv/bin/python -u ecortc_status_announcer.py \
  --eid <ROBOT_EID> --er <ROBOT_ER> \
  --poll-seconds 5 \
  --no-video \
  --style funny \
  --quiet-hours 22:00-07:00
```
Přepínač `--style funny` zapne vtipné rotující hlášky (např. *„Zase práce, tak já teda jdu.“*, *„Wellness v doku. Pere se mop.“*, *„Zaparkováno, piju elektřinu.“*) s automatickým návratem k vážnému znění u ostatních chybových kódů; výchozí je `--style serious`.

Nechávej `--no-video`: bez něj každá hláška otevře video hovor a zapne kameru robota. Všechny tři hlasové skripty přijímají `--lang <kód>` (viz [`docs/LANGUAGES.md`](docs/LANGUAGES.md)).

### Spuštění jako `systemd --user` služba
Zkopíruj `systemd/ecovacs-announcer.service.example` do `~/.config/systemd/user/ecovacs-announcer.service`, doplň cesty a ID robota a spusť:
```bash
systemctl --user daemon-reload
systemctl --user enable --now ecovacs-announcer.service
systemctl --user status ecovacs-announcer.service --no-pager
journalctl --user -u ecovacs-announcer.service -n 30 --no-pager
```
Aby služba běžela i po odhlášení: `loginctl enable-linger $USER`.

### Prototyp hlasového asistenta

> **Experimentální:** asistent nahrává spolehlivě, ale krátké povely často špatně rozpozná. Nespoléhejte na něj u ničeho důležitého.
Vyžaduje `faster-whisper` (`pip install faster-whisper`). Spusť skript, počkej na navázání hovoru a řekni povel. Rozpoznané povely skutečně ovládají robota (může spustit úklid nebo odjet na dok):
```bash
.venv/bin/python ecortc_voice_assistant.py --eid <ROBOT_EID> --er <ROBOT_ER> --listen-seconds 15
```
Robot při začátku poslechu řekne *Poslouchám* a nahrávání ukončí dříve, jakmile po řeči následuje ticho (streamovací Silero VAD; `--no-streaming-vad` přepne zpět na pevné okno). Přepis běží lokálně: pro češtinu (`--lang cs`) je výchozím modelem **`fayx/faster-whisper-small-cs`** (Apache-2.0, připnutá revize `dbe5f563183aab7cea1e88045f7d1489fea1c9dd`, CTranslate2 převod z `mikr/whisper-small-cs-cv11` postaveného na `openai/whisper-small` / Common Voice 11.0 `cs`, ~485 MB kvantizovaných na `int8` při načtení, ~4,1–4,9 s na CPU). Ostatní jazyky používají `medium` (`Systran/faster-whisper-medium`, MIT, ~1,5 GB). Model nebo revizi lze kdykoli přepsat přes `--whisper-model` / `--whisper-revision`. Poslouchá vždy aspoň 8 s (`--min-listen-seconds`), protože zvuk z mikrofonu chodí se zpožděním a začíná vlastním hlášením robota.

Úklid celého bytu potřebuje sloveso **i** slovo jako *byt* nebo *všechno*; samotné sloveso asistent odmítne, aby robota nerozjelo jedno špatně slyšené slovo.

Vlastní převod `mikr/whisper-small-cs-cv11` do CTranslate2 `int8` (váhy necommituj):
```bash
ct2-transformers-converter --model mikr/whisper-small-cs-cv11 \
  --revision b3a785117c8ab736a8d1f48afc6d09a028229f07 \
  --output_dir ./whisper-small-cs-ct2-int8 \
  --copy_files tokenizer.json preprocessor_config.json --quantization int8
```

ID místností upravíš přes `ECOROBOT_ROOMS_JSON='{"koupelna": 0, "kuchyne": 1}'`.

---

## Klíčové záludnosti protokolu EcoRTC / `api-ngiot`

- **`setAudioCallState` vyžaduje `clientId`:** předávej `{"state": 1, "clientId": session_id}` s aktivním ICE session ID. Bez `clientId` robot přepnutí tiše ignoruje a nesměruje WebRTC zvuk do reproduktoru.
- **`api-ngiot` vrací offline chybu jako HTTP 200 s prázdným tělem:** kontroluj hlavičky `X-Ngiot-Ret`, `X-Ngiot-Errno` (`4200` = `endpoint offline`) a `X-Ngiot-Error` místo slepého volání `json.loads()`.
- **`aiortc==1.18.0` `replaceTrack()` je synchronní:** nedávej před něj `await`. U `av.AudioFrame` nastavuj `frame.time_base = Fraction(1, 48000)` *před* `frame.pts`.
- **MQTT signalizace (`mq-eu.ecouser.net:443`):** používá privátní CA (`ECOVACS CA`) a odmítá wildcard `#`; odebírej přesné `iot/atr/+/{did}/{class}/{res}/j` s resource z podepsaného claimu `r` v JWT.
- **Tip k hlasitosti:** `setVolume` (`{"volume": 3}` z `10`) udrží řeč dobře slyšitelnou, aniž by byla zbytečně hlasitá.

**Máš jiný model?** Budeme rádi, když ho otestuješ a pošleš data: `ecortc_diag.py --share` vypíše anonymizovaný report, viz [CONTRIBUTING.md](CONTRIBUTING.md#test-another-model-and-share-the-data).

## Testy

```bash
.venv/bin/python -m unittest discover -s tests -v
```

## Soukromí a upozornění

Repozitář neobsahuje žádné tokeny, ID zařízení, IP adresy ani výpisy firmwaru. Neoficiální výzkumný projekt — použití na vlastní riziko na hardwaru, který vlastníš. Licence MIT.

## Související upstream odkazy

- `DeebotUniverse/client.py` PR #1749 (`clean_V2` / `freeClean` na `ilt3k8`)
- `DeebotUniverse/client.py` Issue #2132 (dokumentace obousměrného EcoRTC zvuku/videa)
- `DeebotUniverse/client.py` Issue #2134 (read-only diagnostické příkazy)
