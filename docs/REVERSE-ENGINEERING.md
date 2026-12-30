# Reverse-Engineering Notes — Ecovacs DEEBOT Kepler (`ilt3k8` / X9 Pro Omni & X11+)

Anonymized reference notes captured from stock Android APK (`base.apk`), app's web UI, and live read-only cloud/device probes. Contains no device IDs, serial numbers, MACs, IPs, tokens, or pairing codes.

---

## 1. Hidden Maintenance Mode (`debug_module` / `getModuleDetail`)

The H5 UI hides this screen behind `GET /api/pim/app/funcs?code=debug_module&mid=<et>&lang=en` (returns `[]` for normal accounts). The read-only `getModuleDetail` types below also answer over `api-ngiot` on your own robot.

### Read-only `getModuleDetail` types
| `type` | Meaning | Observed response |
|---|---|---|
| `r_his` | Fault history | JSON list in `content`, e.g. `[{"alert_lds_error":"YYYY-MM-DD HH:MM:SS_2"}]` (`[]` on healthy robot) |
| `r_check` | Self-check status | `{"deebot_running_check":0,"deebot_minitof_check":0}` |
| `r_debug` | Robot actuators & opto sensors | `content` flags + `detail` (`side_brush_err`, `main_brush_err`, `fan_speed_err`, `roller_motor_err`, `roller_install`, `drive_wheel_left_err`, `drive_wheel_right_err`, `*_opto`) |
| `c_debug` | OMNI station hardware | `clean_water_pump`, `dirt_water_pump`, `sewage_pump`, `solenoid_valve`, `throttle_valve`, `push_rod`, `dust_collector`, `heating_element`, `drying_fan`, `cleaning_solution_pump` |

Observed on a unit with a faulty laser turret:

- `r_his` keeps only the **last 10 entries**; older ones drop off. A count that stays at 10 does not mean nothing new happened, compare the timestamps.
- A new `alert_lds_error` entry appeared about a second before `getError` / `onError` reported `209`.
- `r_check` kept reporting `deebot_minitof_check: 0` while the fault was recurring, so it is not a health verdict.

### Active / Factory Mode RPCs

> **Warning:** these change the robot's state. `setFct` puts it into a factory maintenance mode, and `check`
> drives motors. A robot left in that mode may misbehave, and using them may affect your warranty. None of the
> scripts in this repository call them. Use at your own risk.

- `setFct`: `{"enable": 1}` enters Maintenance Mode (unlocks **1 Hz live telemetry** via `debugHeartbeat` + `onModuleDetail` push, including `hwVer`, battery voltage/current/temp, gyroscope, accelerometer, install switches, opto sensors). Always restore `{"enable": 0}` in a `finally` block.
- `debugHeartbeat`: `{"type": "r_time" | "c_time" | "r_debug" | "c_debug"}` (sent every 30 s while tab is open).
- `check`: `{"act": "start" | "stop", "model": "r" | "c", "bid": "<check_key>"}` (e.g. `deebot_running_check`, `deebot_minitof_check`).
- `uploadLog`: `{"evtId": "<timestamp>-xxxxxxxx-yxxx-xxxx"}`.

### Official Dictionary API
- `GET https://api-app.dc-eu.ww.ecouser.net/api/pim/app/maintenanceTesting/display?mid=<et>&lang=en|cs`
  Returns **178 definitions** including `valueMapping` for every sensor and fault key.
- **One test run on a healthy robot** (docked): `setFct {"enable":1}`, then `check {"act":"start","model":"r","bid":"deebot_minitof_check"}` both answered `code: 0`; `r_check` showed `deebot_minitof_check: 1` for about a minute (meaning unknown, no measured values in the HTTP reply). After `check` stop and `setFct {"enable":0}` the robot was idle without errors.
- **MQTT client ID:** a second connection with a suffix added to the resource was rejected with `Not authorized`; use the resource from the token.
- **`deebot_minitof_check_errcode`:**
  `0` No error · `1` No data · `2` Data format error / electronic circuit abnormal · `3` Frame rate too low · `4` Frame rate too high · `5` Motor speed too low · `6` Motor speed too high · `7` Motor speed unstable · `8` Packet loss · `9` Pose not matched · `10` Too few points · `11` Obstructed · `12` Startup abnormal · `13` Control abnormal · `14` OTA abnormal / upgrade power failure · `15` Undefined abnormal · `10001` Position wrong · `10002` Too Far · `10003–10005` Fail.

Use `ecortc_diag.py` for strictly read-only inspection.

---

## 2. EcoRTC WebRTC & Audio-Only Investigation

Verified across `EcoWebRTCClient.smali`, `EcoWebRTCAudio.smali`, `AudioCallState.smali`, and `keplersph5/js/`:
- **Only** `/api/appsvr/video/ice/{start,evt,stop}` endpoints exist in smali (no `/audio/ice`, `/voice/ice`, `/rtc`, or `/call`).
- `requestSuffix` is hardcoded to `"call"`; `appReq` carries only `{"pwd": "<md5_pin>"}`.
- `setAudioCallState` accepts only `{"state": 0 | 1, "clientId": "<ice_session_id>"}`. Without matching `clientId`, the robot silently drops incoming WebRTC audio.
- `setVideoCamera` only selects lens type (`FISHEYE = 0`, `PANORAMIC = 1`), not camera power.
- `onWebrtcData` / `webrtcData` appear only in the `RegisterMQTopics` list in H5 JS; there are no `RTCDataChannel` calls or JS handlers in `keplersph5`.
- Omitting the `m=video` transceiver (`--no-video`) still negotiates `m=audio ... a=sendrecv` and delivers audio cleanly, though `/video/ice/start` itself may still activate the camera firmware-side.
- **Implication for the built-in call-connected prompt:** because no audio-only call endpoint exists, keeping **one persistent WebRTC session** (sending silence between utterances) is the only protocol-level way to avoid re-triggering the robot's call-connected prompt on every sentence.

---

## 3. Additional Cloud & Matter APIs

- **`api-ngiot` offline quirk:** returns `HTTP 200` with `Content-Length: 0` and error headers `X-Ngiot-Ret: error`, `X-Ngiot-Errno: 4200`, `X-Ngiot-Error: endpoint offline`.
- **Spoken voice history (`getMyVoiceRecord`):**
  - `GET https://iot-api-nlp.dc-eu.ww.ecouser.net/api/v1/records?lang=<pl|en|...>&mid=<et>&did=<eid>&uid=<uid>&res=<er>&size=20` (Bearer JWT).
  - Returns exact text spoken by the robot (e.g. map calibration in progress, dock events, child lock toggles, error alerts). Delete via `POST /api/v1/records/delete`.
- **Voice catalog:** `POST https://iot-api-nlp.dc-eu.ww.ecouser.net/api/v1/langs` (no custom voice-pack upload API exists in JS).
- **Device properties & offline reason:** `GET /api/appsvr/device/prop/list?did=<eid>&res=<er>&mid=<et>&props=onBattery,onChargeState,onWorkState,onFWInfo,OfflineReason`.
- **Map subsets (base64-Zstd):** `GET /app/dln/api/device/map/all?did=<eid>&res=<er>&mid=<et>` returns all cached map artifacts in a single HTTP GET (no MQTT required): `onMapSet_V2` (`ar` rooms with IDs/names/centroids, `ct` carpet polygons, `ds`, `mw`, `na`, `vw`), `onMapInfo_V2` (`outlineVer`, Zstd-compressed wall/room outline polygons), and `onFurnitureInfo_V2` (furniture polygons). Exported via `ecortc_diag.py --dump-map map.json` (requires `zstd` binary).
- **Multi-robot team API (Collaborative Binding):** `/api/appsvr/device/team/{create,discover,member,quit}` pairs a main robot with a companion mini-robot (`logicId` starting with `"galileo_"`) and shares the main robot's map (`GET .../member?did=`, `GET .../discover?mid=&did=`, `POST .../create`, `POST .../quit`).
- **Cloud cleaning history:**
  - `GET /app/dln/api/log/clean_result/{latest,list}?did=&res=&mid=&size=` (`id`, `ts`, `area`, `last`, `mapName`, `type`, `stopReason`, `stopDetail`, `workMode`, `powerMopType`, `cornerDeep`).
  - `GET /app/dln/api/log/clean_result/data?id=<log_id>` returns full per-run `mapTrace`, `mopPos`, `mapSubSet`, `furniture`, and `stats`.
  - **`mapTrace.traceValue` binary format (verified):** base64 → 5-byte LZMA properties + 4-byte LE uncompressed size + LZMA stream (pad 4 zero bytes to form a standard 8-byte `LZMA_ALONE` header) → sequence of 5-byte `<hhB` records (`x_cm`, `y_cm`, `flags`; multiply `x, y` by `10` for millimeters). Decoded by `ecortc_map_svg.decode_map_trace()`.
  - `GET /app/dln/api/log/clean_result/charts/v2?did=&res=&mid=` returns daily aggregated `{date, times, area}`.
- **`getLifeSpan([])` quirk:** passing an empty JSON array `[]` returns all consumables (`brush`, `cleaningSolution`, `dustBag`, `handFilter`, `heap`, `mopWashingTray`, `roundMop`, `sewageBox`, `sideBrush`, `strainer`, `unitCare`, `waterSink`). Passing an unknown component name returns `20004`.
- **Firmware version fields:** `getOta.ver` (`fw0`) is the robot firmware version shown in the app UI/OTA flow; `getStationInfo.wkVer` is the base station firmware version; `getFWInfo` is used in H5 only for `mac` and `ai_ver` (`getFWInfo.ver` can differ from `getOta.ver`).
- **Matter local pairing:**
  - `getChipAgentNet` / `setChipAgentNet {"act":"start"|"stop"}` → returns `{startRsp, qrcode ("MT:..."), pairingCode, totalTime, leftTime}` (**never commit or log real pairing codes**).
  - `getChipAgentList` / `setChipAgentList {"act":"del","id":...}` (or `"clear"`).
- **Robot pose safety:** after reboot, `getMapState` may report `"built"` and `getRelocationState` `"ok"` (`isHasMap: 1`) while `getPos` still reports `invalid: 1, x: 0, y: 0`. Always guard automated `clean_V2` calls against `invalid: 1`.
- **`playSound` `sid` enum (from `keplersph5` `app.*.js`):**
  `1050` `HELLO_I_AM_YIKO` · `1051` `HELLO_I_AM_YIKO_GLOBAL` · `1052` `PLEASE_OPEN_YIKO` · `1053` `PLEASE_SAY_OK_YIKO` · `1054` `PLEASE_ENSURE_TIMEZONE` · `1055` `YIKO_XIAOKE_WAKEUP` · `1056` `YIKO_OKYIKO_WAKEUP` · `1057` `PLEASE_CHOICE_LAUNGUAGE` · `1058` `PLEASE_CHOICE_OTHER_LAUNGUAGE` · `1059` `GUIDE_COMPLETE` · `1060` `PLEASE_BUILD_MAP_FIRST` · `1061` `PLEASE_PREPARE` · `1062` `PLEASE_PUT_NOW` · `1063` `PLEASE_PUT_ME_IN_CHARGE` · `1064` `PLEASE_OPEN_DOOR` · `1065` `PLEASE_CLEAN_FLOOR` · `1066` `XIAOKE_WAKEUP` · `1067` `OK_YIKO_WAKEUP` · `1068` `PLEASE_FAST_BUILD` · `1069` `YIKO_FW_GUIDE` (+ `30` locate, `1030`, `1032`).
- **`getMopPos` / `onMopPos`:** `{mid, value: "x1,y1;x2,y2"}` → divided by `10` for 3D map coordinates (`{x: n/10, y: -e/10}`).

---

## 4. `keplersph5` RPC Command Payload Schemas

| Command | JSON Payload | Valid Values / Notes |
|---|---|---|
| `setCfState` | `{"enable": <int>}` | `0` off, `1` on |
| `setWashInfo` | `{"wiseMode": <int>, "interval": <int>}` / `{"dryMop": <int>}` / `{"mode": <int>}` | `wiseMode`: `0` time, `1` room, `2` smart; `interval`: `10`/`15`/`25` min; `dryMop`: `0`/`1`; `mode`: `0` Eco, `1` Standard, `2` Deep, `3` Intelligent Temp |
| `setWaterInfo` | `{"customAmount": <int>}` | `1–50` (`1` lowest, `50` highest) |
| `setDryingDuration` | `{"duration": <int>}` | `120` (2h), `180` (3h), `240` (4h) |
| `setMopExpandState` | `{"enable": <int>}` | `0` off, `1` on |
| `setCustomAreaMode` | `{"sweepMode": <int>}` | `0` Standard, `1` Deep, `2` Quick |
| `setWorkMode` | `{"mode": <int>}` | `0` Vac & Mop, `1` Vac Only, `2` Mop Only, `3` Mop after Vac |
| `setSwitchState` | `{"<key>": <int>}` | `BreakPoint`, `floorDirectionClean`, `sewage`, `autoMop`, `extremePassage`, `petObstruction`, `CarpetPressure`, `carpetCleaningFirst`, `carpetCleaningFine`, `carpetDefaultSetting` (`0–3`), `ultrasonicRecognizeLevel`, `aistain`, `yikoRoboGPT`, `yikoSpeakMode` |
| `stationAction` | `{"act": <int>, "type": <int>}` | `act`: `1` START, `2` PAUSE, `3` RESUME, `4` STOP; `type`: `1` AUTO_EMPTY, `2` DRY, `3` SELF_CLEAN, `4` WASH, `5` HAND_EMPTY, `6` DRAIN, `8` drain tray condensation |
| `robotAction` | `{"type": <int>}` | `1` extend/out mop pad (`roundMopAction`) |
| `waterTankEmpty` | `{"act": "start"}` | Drain robot tank (requires idle) |
| `uploadLog` | `{"evtId": "<guid>"}` | `<timestamp>-xxxxxxxx-yxxx-xxxx` |
| `check` | `{"act": "start"\|"stop", "model": "r"\|"c", "bid": "<key>"}` | e.g. `deebot_running_check`, `deebot_minitof_check` |

---

## 5. Checklist for a new model

Results for the X11 are in [X11.md](X11.md).

When a newer Kepler-based robot (e.g. **DEEBOT X11**) arrives, run through this checklist in order:

1. **Identify class (`et`/`mid`) and firmware:** run `ecortc_diag.py --eid <EID> --er <ER> --et <ET> --records-lang en --save-dict maintenance_<et>.json`.
2. **Check `r_his` baseline on day 1:** confirm `r_his` is `[]` and archive the healthy `r_debug` / `c_debug` snapshot for future warranty comparisons.
3. **Test EcoRTC differences:** verify `setAudioCallState(clientId=session_id)`, check whether X11 adds an audio-only endpoint or suppresses the call-connected prompt with `--no-video`, and log all MQTT events (`onVideoStatus`, `onLiveState`, `onAudioCallState`, `answer` SDP).
4. **Test Matter pairing (`getChipAgentNet`):** verify whether local Home Assistant Matter control removes the need for cloud polling (`getWorkState`/`getBattery`/`getError`).
5. **Upgrade toolkit:**
   - Persistent audio-only WebRTC speaker daemon (if utterance #2 suppresses the built-in call-connected prompt).
   - MQTT push listener / Home Assistant event bridge (replace 5 s HTTP polling).
   - Automated JWT renewal or HA expiry sensor + alert 48 h before `exp`.
   - `getPos.invalid == 1` guard before remote `clean_V2` triggers.
   - `getAudioCallState` check before initiating speech so the announcer politely yields when the mobile app is using the live call.
