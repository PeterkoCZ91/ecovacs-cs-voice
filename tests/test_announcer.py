import base64
import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_status_announcer as m  # noqa: E402


def _make_jwt(exp_offset_s: float) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256"}').rstrip(b"=").decode()
    pl = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + exp_offset_s}).encode()).rstrip(b"=").decode()
    return f"{hdr}.{pl}.sig"


class _FakeResp:
    status = 200

    def __init__(self, headers: dict[str, str], raw: bytes) -> None:
        self.headers = headers
        self._raw = raw

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestAnnouncer(unittest.TestCase):
    def test_tables_populated(self) -> None:
        self.assertGreaterEqual(len(m.ERROR_TEXT), 60)
        self.assertIn(209, m.ERROR_TEXT)
        self.assertIn(322, m.ERROR_TEXT)
        self.assertIn(323, m.ERROR_TEXT)
        self.assertIn(127, m.ERROR_TEXT)
        self.assertIn("goCharging", m.STATION_STATE_TEXT)
        self.assertIn("goWashing", m.STATION_STATE_TEXT)
        self.assertEqual(m.ROBOT_IDLE_FROM_TEXT["mapping"], "Mapování dokončeno.")
        self.assertTrue(all(isinstance(v, str) and v.strip() for v in m.ERROR_TEXT.values()))

    def test_token_manager_reload_and_expiry(self) -> None:
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            fh.write(_make_jwt(48 * 3600))
            path = fh.name
        try:
            tm = m.TokenManager(path)
            _, rel1 = tm.load_if_changed()
            self.assertFalse(rel1)
            self.assertFalse(tm.check_warnings())
            _, rel2 = tm.load_if_changed()
            self.assertFalse(rel2)
            time.sleep(0.02)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(_make_jwt(-3600))
            _, rel3 = tm.load_if_changed()
            self.assertTrue(rel3)
            self.assertTrue(tm.check_warnings())
        finally:
            os.unlink(path)

    def test_ngiot_offline_header_empty_body(self) -> None:
        resp = _FakeResp(
            {"X-Ngiot-Ret": "error", "X-Ngiot-Errno": "4200", "X-Ngiot-Error": "endpoint offline"},
            b"",
        )
        with patch("urllib.request.urlopen", return_value=resp):
            with self.assertRaises(m.NgiotError) as ctx:
                m.ngiot_call_checked("tok", "e", "t", "r", "getWorkState", {})
        self.assertEqual(ctx.exception.kind, "offline")
        self.assertEqual(ctx.exception.errno, "4200")

    def test_ngiot_nonzero_body_code(self) -> None:
        resp = _FakeResp({}, b'{"body":{"code":20011,"msg":"format error"}}')
        with patch("urllib.request.urlopen", return_value=resp):
            with self.assertRaises(m.NgiotError) as ctx:
                m.ngiot_call_checked("tok", "e", "t", "r", "getWorkState", {})
        self.assertEqual(ctx.exception.kind, "api")
        self.assertEqual(ctx.exception.errno, "20011")

    def test_ngiot_ok(self) -> None:
        resp = _FakeResp({}, b'{"body":{"code":0,"data":{"value":99}}}')
        with patch("urllib.request.urlopen", return_value=resp):
            data = m.ngiot_call_checked("tok", "e", "t", "r", "getBattery", {})
        self.assertEqual(data, {"value": 99})

    def test_quiet_hours(self) -> None:
        overnight = m.parse_quiet_hours("22:00-07:00")
        self.assertTrue(m.is_in_quiet_hours(overnight, dt.datetime(2026, 12, 27, 22, 0)))
        self.assertTrue(m.is_in_quiet_hours(overnight, dt.datetime(2026, 12, 28, 6, 59)))
        self.assertFalse(m.is_in_quiet_hours(overnight, dt.datetime(2026, 12, 28, 7, 0)))
        self.assertFalse(m.is_in_quiet_hours(overnight, dt.datetime(2026, 12, 28, 12, 0)))
        daytime = m.parse_quiet_hours("09:00-17:00")
        self.assertTrue(m.is_in_quiet_hours(daytime, dt.datetime(2026, 12, 28, 10, 0)))
        self.assertFalse(m.is_in_quiet_hours(daytime, dt.datetime(2026, 12, 28, 20, 0)))

    def test_speech_worker_fifo_dedup_cap(self) -> None:
        spoken: list[str] = []
        gate = threading.Event()

        def fake_run_one(_self: m.SpeechWorker, text: str) -> None:
            spoken.append(text)
            if text == "first":
                gate.wait(timeout=2)

        with patch.object(m.SpeechWorker, "_run_one", fake_run_one):
            worker = m.SpeechWorker(".", "e", "r", "t", "", max_queue=2)
            worker.start()
            self.assertTrue(worker.enqueue("first"))
            time.sleep(0.05)
            self.assertFalse(worker.enqueue("first"))
            self.assertTrue(worker.enqueue("second"))
            self.assertFalse(worker.enqueue("second"))
            self.assertTrue(worker.enqueue("third"))
            self.assertTrue(worker.enqueue("fourth"))
            gate.set()
            time.sleep(0.15)
            worker.stop()
        self.assertEqual(spoken, ["first", "third", "fourth"])

    def test_phrase_picker_funny_and_serious(self) -> None:
        serious = m.PhrasePicker(style="serious")
        self.assertEqual(serious.robot_state("idle", "cleaning"), "Zahajuji úklid.")
        self.assertEqual(serious.error(301), m.ERROR_TEXT[301])

        funny = m.PhrasePicker(style="funny")
        first = funny.robot_state("idle", "cleaning")
        second = funny.robot_state("idle", "cleaning")
        self.assertIn(first, m.FUNNY_ROBOT_STATE_TEXT["cleaning"])
        self.assertIn(second, m.FUNNY_ROBOT_STATE_TEXT["cleaning"])
        self.assertNotEqual(first, second)
        self.assertIn("Zase práce, tak já teda jdu.", m.FUNNY_ROBOT_STATE_TEXT["cleaning"])
        self.assertIn(funny.charging_started(), m.FUNNY_CHARGING_STARTED_TEXT)
        # Error without funny override falls back to serious text
        self.assertEqual(funny.error(117), m.ERROR_TEXT[117])

    def test_speech_worker_yields_when_call_busy(self) -> None:
        with patch("subprocess.Popen") as popen_mock:
            worker = m.SpeechWorker(".", "e", "r", "t", "", is_call_busy=lambda: True)
            worker.start()
            self.assertTrue(worker.enqueue("test yield"))
            time.sleep(0.1)
            worker.stop()
            popen_mock.assert_not_called()

    def test_parse_mqtt_events(self) -> None:
        ws = m.parse_mqtt_event(
            "onWorkState",
            {"body": {"data": {"robotState": {"state": "cleaning"}, "stationState": {"state": "washing"}}}},
        )
        self.assertEqual(ws, {"robot_state": "cleaning", "station_state": "washing"})
        self.assertEqual(m.parse_mqtt_event("onBattery", {"body": {"data": {"value": 42}}}), {"battery": 42})
        self.assertEqual(m.parse_mqtt_event("onChargeState", {"body": {"data": {"isCharging": 1}}}), {"is_charging": 1})
        self.assertEqual(m.parse_mqtt_event("onError", {"body": {"data": {"code": [301, 314]}}}), {"errors": {301, 314}})
        self.assertIsNone(m.parse_mqtt_event("onBattery", {"body": {}}))

    def test_state_tracker_transitions(self) -> None:
        sent: list[tuple[str, bool]] = []
        tracker = m.StateTracker(
            picker=m.PhrasePicker(style="serious"),
            announce_fn=lambda text, critical=False: sent.append((text, critical)),
            low_battery=15,
        )
        # Initial snapshot must not announce
        tracker.apply({"robot_state": "idle", "station_state": "idle", "is_charging": 0, "errors": set(), "battery": 50})
        self.assertEqual(sent, [])
        # MQTT transitions announce immediately
        tracker.apply({"robot_state": "cleaning"}, source="mqtt:onRobotState")
        tracker.apply({"station_state": "washing"}, source="mqtt:onStationState")
        tracker.apply({"is_charging": 1}, source="mqtt:onChargeState")
        tracker.apply({"errors": {314, 302}}, source="mqtt:onError")  # 314 benign, 302 critical
        tracker.apply({"battery": 12}, source="mqtt:onBattery")
        tracker.apply({"battery": 11}, source="mqtt:onBattery")  # suppressed duplicate low battery
        self.assertEqual(len(sent), 5)
        self.assertEqual(sent[0], ("Zahajuji úklid.", False))
        self.assertEqual(sent[1], ("Pere se mop.", False))
        self.assertEqual(sent[2], ("Jsem v doku a nabíjím se.", False))
        self.assertEqual(sent[3][1], True)  # 302 is critical
        self.assertIn("12 procentech", sent[4][0])


if __name__ == "__main__":
    unittest.main()
