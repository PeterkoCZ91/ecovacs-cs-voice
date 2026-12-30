#!/usr/bin/env python3
"""Read-only diagnostic & Maintenance Mode inspector for Ecovacs DEEBOT (Kepler/X9+).

Reads api-ngiot state, hidden getModuleDetail diagnostics (r_his, r_check, r_debug,
c_debug), and optional iot-api-nlp spoken voice records. Never calls setFct, check,
movement, or mutating commands, and never prints tokens or Matter pairing codes.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from typing import Any

from ecortc_common import (
    API_APP,
    API_NGIOT,
    DEFAULT_TOKEN_FILE,
    decode_jwt_claims,
    rand_id as _rand_id,
)

API_NLP = "https://iot-api-nlp.dc-eu.ww.ecouser.net"

# Official mapping from /api/pim/app/maintenanceTesting/display (deebot_minitof_check_errcode)
MINITOF_ERRCODE: dict[str, str] = {
    "0": "No error",
    "1": "No data (no data received within unit time)",
    "2": "Data format error, electronic circuit abnormal",
    "3": "Frame rate too low",
    "4": "Frame rate too high",
    "5": "Motor speed too low",
    "6": "Motor speed too high",
    "7": "Motor speed unstable",
    "8": "Packet loss",
    "9": "Pose not matched",
    "10": "Too few points",
    "11": "Obstructed",
    "12": "Startup abnormal",
    "13": "Control abnormal",
    "14": "OTA abnormal / upgrade power failure",
    "15": "Undefined abnormal",
}


def decode_jwt_uid(token: str) -> str | None:
    try:
        claims = decode_jwt_claims(token)
        return claims.get("u")
    except Exception:
        return None


# --share: what leaves the machine when someone posts a report in an issue.
SHARE_SECTIONS = ("et", "commands", "lifespan", "module_detail", "fault_history")
SHARE_DROP_COMMANDS = {"getPos"}  # coordinates inside the owner's home
SHARE_REDACT_KEYS = {
    "sn", "mac", "did", "eid", "er", "resource", "ssid", "bssid", "ip", "wifi", "uid", "userid",
    "token", "mid", "cid", "name", "nick", "qrcode", "pairingcode", "homeid",
}
SHARE_REDACT_PATTERNS = (
    r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}",  # MAC
    r"(?:\d{1,3}\.){3}\d{1,3}",  # IPv4
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",  # UUID
    r"E0[0-9A-Z]{18}",  # robot serial number
)
REDACTED = "<redacted>"


def _scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    if isinstance(value, dict):
        return {
            k: REDACTED if str(k).lower() in SHARE_REDACT_KEYS else _scrub(v, secrets)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub(v, secrets) for v in value]
    if not isinstance(value, str):
        return value
    if value[:1] in "{[":  # getModuleDetail nests JSON inside strings
        try:
            return json.dumps(_scrub(json.loads(value), secrets), ensure_ascii=False)
        except ValueError:
            pass
    for secret in secrets:
        if secret:
            value = value.replace(secret, REDACTED)
    for pattern in SHARE_REDACT_PATTERNS:
        value = re.sub(pattern, REDACTED, value)
    return value


def anonymize_report(report: dict[str, Any], secrets: tuple[str, ...] = ()) -> dict[str, Any]:
    """Keep only shareable sections and redact identifiers in them."""
    out = {k: report[k] for k in SHARE_SECTIONS if k in report}
    if "commands" in out:
        out["commands"] = {k: v for k, v in out["commands"].items() if k not in SHARE_DROP_COMMANDS}
    return _scrub(out, secrets)


def ngiot_get(token: str, eid: str, et: str, er: str, apn: str, data: dict[str, Any]) -> dict[str, Any]:
    si = _rand_id(16)
    url = f"{API_NGIOT}/api/iot/endpoint/control?si={si}&ct=q&eid={eid}&et={et}&er={er}&apn={apn}&fmt=j"
    body = {
        "body": {"data": data},
        "header": {
            "channel": "Android",
            "m": "request",
            "pri": 2,
            "reqid": _rand_id(6),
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
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=12) as resp:
        ng_ret = resp.headers.get("X-Ngiot-Ret")
        ng_errno = resp.headers.get("X-Ngiot-Errno")
        ng_err = resp.headers.get("X-Ngiot-Error")
        raw = resp.read()
        if ng_ret == "error" or ng_errno or ng_err:
            return {"_error": True, "errno": ng_errno, "error": ng_err}
        if not raw.strip():
            return {"_error": True, "errno": None, "error": "empty body"}
        return json.loads(raw.decode("utf-8", "replace")).get("body") or {}


def decode_fault_history(raw_content: str) -> list[dict[str, str]]:
    """Parse getModuleDetail('r_his').data.content and annotate alert_lds_error subcodes."""
    out: list[dict[str, str]] = []
    try:
        items = json.loads(raw_content) if raw_content else []
    except Exception:
        return [{"key": "parse_error", "value": str(raw_content)}]
    if not isinstance(items, list):
        return out
    for entry in items:
        if not isinstance(entry, dict):
            continue
        for key, val in entry.items():
            row = {"key": key, "value": str(val)}
            if key == "alert_lds_error" and "_" in str(val):
                ts_part, sub = str(val).rsplit("_", 1)
                row["timestamp"] = ts_part
                row["subcode"] = sub
                row["meaning"] = MINITOF_ERRCODE.get(sub, "Unknown subcode")
            out.append(row)
    return out


def fetch_voice_records(token: str, eid: str, et: str, er: str, lang: str, size: int = 20) -> dict[str, Any]:
    uid = decode_jwt_uid(token)
    if not uid:
        return {"_error": True, "error": "cannot read uid claim from JWT"}
    url = f"{API_NLP}/api/v1/records?lang={lang}&mid={et}&did={eid}&uid={uid}&res={er}&size={size}"
    req = urllib.request.Request(url, headers={"authorization": f"Bearer {token}", "user-agent": "okhttp/4.9.1"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_maintenance_dict(token: str, et: str, lang: str = "en") -> dict[str, Any]:
    url = f"{API_APP}/api/pim/app/maintenanceTesting/display?mid={et}&lang={lang}"
    headers = {
        "authorization": f"Bearer {token}",
        "token": token,
        "appid": "ecovacs",
        "plat": "android",
        "country": "CZ",
        "lang": lang.upper(),
        "v": "3.18.0",
        "ts": str(int(time.time() * 1000)),
        "x-eco-v": "3.18.0",
        "x-eco-request-id": str(uuid.uuid4()),
        "accept": "application/json",
        "user-agent": "okhttp/4.9.1",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def decode_b64_zstd(val: str) -> Any:
    """Decode base64-encoded Zstd JSON blob (used by onMapSet_V2 / onMapInfo_V2)."""
    raw = base64.b64decode(val)
    proc = subprocess.run(["zstd", "-d", "-c"], input=raw, capture_output=True, timeout=5)
    if proc.returncode != 0:
        raise ValueError(f"zstd decode failed rc={proc.returncode}")
    text = proc.stdout.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def fetch_and_decode_map_all(token: str, eid: str, et: str, er: str) -> dict[str, Any]:
    """Fetch /app/dln/api/device/map/all and decode base64-Zstd rooms, carpets, and outline."""
    url = f"{API_APP}/app/dln/api/device/map/all?did={eid}&res={er}&mid={et}"
    headers = {
        "authorization": f"Bearer {token}",
        "token": token,
        "appid": "ecovacs",
        "plat": "android",
        "country": "CZ",
        "lang": "EN",
        "v": "3.18.0",
        "ts": str(int(time.time() * 1000)),
        "x-eco-v": "3.18.0",
        "x-eco-request-id": str(uuid.uuid4()),
        "accept": "application/json",
        "user-agent": "okhttp/4.9.1",
    }
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12) as resp:
        envelope = json.loads(resp.read().decode("utf-8", "replace"))
    entries = ((envelope.get("data") or {}).get("data")) or []
    decoded: dict[str, Any] = {"code": envelope.get("code"), "map_sets": {}, "outline": None, "furniture": None}
    for item in entries:
        rn = item.get("rn")
        inner = json.loads(item.get("data") or "{}")
        bdata = ((inner.get("body") or {}).get("data")) or {}
        if rn == "onMapSet_V2":
            mtype = str(item.get("type") or bdata.get("type") or "unknown")
            raw_val = bdata.get("subsets")
            if isinstance(raw_val, str) and raw_val:
                try:
                    decoded["map_sets"][mtype] = decode_b64_zstd(raw_val)
                except Exception as exc:
                    decoded["map_sets"][mtype] = {"_decode_error": repr(exc)}
        elif rn == "onMapInfo_V2":
            raw_info = bdata.get("info")
            decoded["outline"] = {
                "mid": bdata.get("mid"),
                "outlineVer": bdata.get("outlineVer"),
                "outlineComplete": bdata.get("outlineComplete"),
                "data": decode_b64_zstd(raw_info) if isinstance(raw_info, str) and raw_info else raw_info,
            }
        elif rn == "onFurnitureInfo_V2":
            decoded["furniture"] = {"mid": bdata.get("mid"), "info": bdata.get("info")}
    return decoded


def fetch_clean_logs(token: str, eid: str, et: str, er: str, size: int = 10) -> dict[str, Any]:
    url = f"{API_APP}/app/dln/api/log/clean_result/list?did={eid}&res={er}&mid={et}&size={size}"
    headers = {
        "authorization": f"Bearer {token}",
        "token": token,
        "appid": "ecovacs",
        "plat": "android",
        "country": "CZ",
        "lang": "EN",
        "v": "3.18.0",
        "ts": str(int(time.time() * 1000)),
        "x-eco-v": "3.18.0",
        "x-eco-request-id": str(uuid.uuid4()),
        "accept": "application/json",
        "user-agent": "okhttp/4.9.1",
    }
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only Ecovacs DEEBOT diagnostic inspector")
    ap.add_argument("--eid", required=True)
    ap.add_argument("--er", required=True)
    ap.add_argument("--et", default="ilt3k8")
    ap.add_argument("--token-file", default=DEFAULT_TOKEN_FILE)
    ap.add_argument("--records-lang", default="", help="also fetch recent spoken voice records (e.g. pl, en)")
    ap.add_argument("--clean-logs", type=int, default=0, help="also fetch N recent cloud clean_result entries")
    ap.add_argument("--check-matter", action="store_true", help="include paired Matter controller count (no pairing codes)")
    ap.add_argument("--dump-map", default="", help="optional path to save Zstd-decoded /app/dln/api/device/map/all JSON")
    ap.add_argument("--save-dict", default="", help="optional path to save maintenanceTesting dictionary JSON")
    ap.add_argument("--json", action="store_true", help="output full JSON report")
    ap.add_argument("--share", action="store_true", help="output an anonymized JSON report that can be attached to an issue")
    args = ap.parse_args()

    token = open(args.token_file, "r", encoding="utf-8").read().strip()
    report: dict[str, Any] = {"et": args.et, "commands": {}, "module_detail": {}, "fault_history": []}

    for apn in (
        "getWorkState",
        "getBattery",
        "getError",
        "getChargeState",
        "getVolume",
        "getAudioCallState",
        "getMapState",
        "getRelocationState",
        "getPos",
        "getFWInfo",
        "getOta",
        "getStationInfo",
        "getStationState",
        "getTotalStats",
    ):
        res = ngiot_get(token, args.eid, args.et, args.er, apn, {})
        report["commands"][apn] = res
        if res.get("_error") and res.get("errno") == "4200":
            print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else "Robot offline (X-Ngiot-Errno=4200)")
            return 2

    # getLifeSpan requires an empty JSON list [] to return all consumables
    report["lifespan"] = ngiot_get(token, args.eid, args.et, args.er, "getLifeSpan", [])  # type: ignore[arg-type]

    for mod_type in ("r_his", "r_check", "r_debug", "c_debug"):
        res = ngiot_get(token, args.eid, args.et, args.er, "getModuleDetail", {"type": mod_type})
        report["module_detail"][mod_type] = res
        if mod_type == "r_his":
            content = ((res.get("data") or {}).get("content")) or "[]"
            report["fault_history"] = decode_fault_history(content)

    if args.check_matter:
        res = ngiot_get(token, args.eid, args.et, args.er, "getChipAgentList", {})
        agents = res.get("data") if isinstance(res.get("data"), list) else []
        report["matter"] = {"code": res.get("code"), "paired_count": len(agents)}

    if args.clean_logs > 0:
        try:
            report["clean_logs"] = fetch_clean_logs(token, args.eid, args.et, args.er, size=args.clean_logs)
        except Exception as exc:
            report["clean_logs"] = {"_error": True, "error": repr(exc)}

    if args.records_lang:
        try:
            report["voice_records"] = fetch_voice_records(token, args.eid, args.et, args.er, args.records_lang)
        except Exception as exc:
            report["voice_records"] = {"_error": True, "error": repr(exc)}

    if args.dump_map:
        decoded_map = fetch_and_decode_map_all(token, args.eid, args.et, args.er)
        with open(args.dump_map, "w", encoding="utf-8") as fh:
            json.dump(decoded_map, fh, ensure_ascii=False, indent=2)
        report["map_summary"] = {
            "saved_to": args.dump_map,
            "map_sets": sorted(decoded_map["map_sets"].keys()),
            "has_outline": decoded_map["outline"] is not None,
            "outlineVer": (decoded_map["outline"] or {}).get("outlineVer"),
            "furniture_count": len(((decoded_map["furniture"] or {}).get("info")) or []),
        }

    if args.save_dict:
        mt = fetch_maintenance_dict(token, args.et, lang="en")
        with open(args.save_dict, "w", encoding="utf-8") as fh:
            json.dump(mt, fh, ensure_ascii=False, indent=2)
        report["saved_dict"] = args.save_dict

    if args.share:
        shared = anonymize_report(report, (token, args.eid, args.er, decode_jwt_uid(token) or ""))
        print(json.dumps(shared, ensure_ascii=False, indent=2))
        return 0

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print("=== Summary ===")
    for apn in ("getWorkState", "getBattery", "getError", "getChargeState", "getVolume", "getRelocationState", "getPos"):
        print(f"  {apn}: {json.dumps(report['commands'].get(apn, {}).get('data'), ensure_ascii=False)}")
    print(f"=== Fault History (r_his): {len(report['fault_history'])} entries ===")
    for row in report["fault_history"]:
        if "meaning" in row:
            print(f"  [{row['timestamp']}] {row['key']} subcode={row['subcode']} -> {row['meaning']}")
        else:
            print(f"  {row}")
    for mod_type in ("r_check", "r_debug", "c_debug"):
        data = (report["module_detail"].get(mod_type) or {}).get("data") or {}
        print(f"=== {mod_type} ===")
        print(f"  {data.get('content')}")
        if data.get("detail"):
            print(f"  detail: {data.get('detail')}")
    ls_items = ((report.get("lifespan") or {}).get("data")) or []
    if isinstance(ls_items, list) and ls_items:
        print(f"=== Consumables (getLifeSpan []): {len(ls_items)} ===")
        for item in ls_items:
            if not isinstance(item, dict):
                continue
            tp, left, total = item.get("type", "?"), item.get("left", 0), item.get("total", 0)
            pct = (left / total * 100.0) if total else 0.0
            print(f"  {tp:20s} {left:6}/{total:6} ({pct:5.1f}%)")
    if "clean_logs" in report and not report["clean_logs"].get("_error"):
        citems = report["clean_logs"].get("data") or []
        print(f"=== Clean Logs: {len(citems)} ===")
        for it in citems:
            ts = dt.datetime.fromtimestamp(it["ts"]).strftime("%Y-%m-%d %H:%M:%S")
            print(f"  [{ts}] type={it.get('type')} area={it.get('area')}m2 last={it.get('last')}s stop={it.get('stopReason')}/{it.get('stopDetail')} map={it.get('mapName')}")
    if "map_summary" in report:
        print(f"=== Map ===\n  {json.dumps(report['map_summary'], ensure_ascii=False)}")
    if "matter" in report:
        print(f"=== Matter ===\n  paired_controllers={report['matter']['paired_count']} (code={report['matter']['code']})")
    if "voice_records" in report and not report["voice_records"].get("_error"):
        items = report["voice_records"].get("data") or []
        print(f"=== Voice Records ({args.records_lang}): {len(items)} ===")
        for it in items[:15]:
            ts = dt.datetime.fromtimestamp(it["ts"] / 1000).strftime("%Y-%m-%d %H:%M:%S")
            print(f"  [{ts}] {it.get('from')}: {it.get('content')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
