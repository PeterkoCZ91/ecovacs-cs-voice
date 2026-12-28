import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_lang  # noqa: E402
import ecortc_status_announcer as announcer  # noqa: E402
import ecortc_voice_assistant as va  # noqa: E402


class EnglishCommandsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(va.apply_language, "cs")
        va.apply_language("en")

    def test_room_clean(self) -> None:
        cases = {
            "clean the bathroom": "1,0",
            "clean the lounge": "1,1",
            "vacuum the living room": "1,1",
            "clean bedroom": "1,2",
            "vacuum the kitchen": "1,3",
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                res = va.match_command(text)
                self.assertIsNotNone(res)
                apn, payload, _ = res
                self.assertEqual(apn, "clean_V2")
                self.assertEqual(payload, {"act": "start", "content": {"type": "freeClean", "value": value}})

    def test_whole_home_clean(self) -> None:
        for text in ("clean the whole apartment", "clean the whole house", "vacuum everything"):
            with self.subTest(text=text):
                self.assertEqual(
                    va.match_command(text),
                    ("clean_V2", {"act": "start", "content": {"type": "auto"}}, "Okay, cleaning the whole home."),
                )

    def test_dock(self) -> None:
        for text in ("go to dock", "recharge"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("charge", {"act": "go"}, "Okay, going to the dock."))

    def test_stop(self) -> None:
        self.assertEqual(va.match_command("stop"), ("clean_V2", {"act": "stop"}, "Okay, stopping."))

    def test_light_on_off(self) -> None:
        self.assertEqual(
            va.match_command("turn on the light"),
            ("setFillLight", {"level": 1, "videoMode": 1, "workMode": 1}, "Okay, turning on the light."),
        )
        self.assertEqual(
            va.match_command("turn off the light"),
            ("setFillLight", {"level": 1, "videoMode": 0, "workMode": 1}, "Okay, turning off the light."),
        )

    def test_child_lock_on_off(self) -> None:
        self.assertEqual(
            va.match_command("lock"),
            ("setChildLock", {"on": 1}, "Okay, enabling child lock."),
        )
        self.assertEqual(
            va.match_command("unlock"),
            ("setChildLock", {"on": 0}, "Okay, disabling child lock."),
        )

    def test_station_actions(self) -> None:
        self.assertEqual(
            va.match_command("empty the dustbin"),
            ("stationAction", {"act": 1, "type": 1}, "Okay, emptying the dust bag."),
        )
        self.assertEqual(
            va.match_command("dry the mop"),
            ("stationAction", {"act": 1, "type": 2}, "Okay, drying the mop."),
        )
        self.assertEqual(
            va.match_command("wash the mop"),
            ("stationAction", {"act": 1, "type": 4}, "Okay, washing the mop."),
        )
        self.assertEqual(
            va.match_command("clean the base station"),
            ("stationAction", {"act": 1, "type": 3}, "Okay, cleaning the base station."),
        )

    def test_beep_and_speed(self) -> None:
        for text in ("beep", "ping"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("playSound", {"sid": 30, "count": 1}, "I am here!"))
        for text in ("faster", "go fast"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("setSpeed", {"speed": 2}, "Okay, speeding up."))
        for text in ("slower", "go slow"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("setSpeed", {"speed": 0}, "Okay, slowing down."))

    def test_unrecognized_and_false_positives(self) -> None:
        false_positives = (
            "",
            "hello how are you today",
            "turn on",
            "turn off",
            "look at that clock",
            "sleep well",
            "bean soup",
            "mean time",
            "watch out",
            "try again",
            "good morning",
        )
        for text in false_positives:
            with self.subTest(text=text):
                self.assertIsNone(va.match_command(text))


class PolishCommandsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(va.apply_language, "cs")
        va.apply_language("pl")

    def test_room_clean(self) -> None:
        cases = {
            "posprzątaj łazienkę": "1,0",
            "odkurz salon": "1,1",
            "odkurz w salonie": "1,1",
            "posprzątaj sypialnię": "1,2",
            "odkurz kuchnię": "1,3",
        }
        for text, value in cases.items():
            with self.subTest(text=text):
                res = va.match_command(text)
                self.assertIsNotNone(res)
                apn, payload, _ = res
                self.assertEqual(apn, "clean_V2")
                self.assertEqual(payload, {"act": "start", "content": {"type": "freeClean", "value": value}})

    def test_whole_home_clean(self) -> None:
        for text in ("posprzątaj całe mieszkanie", "odkurz wszystko"):
            with self.subTest(text=text):
                self.assertEqual(
                    va.match_command(text),
                    ("clean_V2", {"act": "start", "content": {"type": "auto"}}, "Dobrze, sprzątam całe mieszkanie."),
                )

    def test_dock(self) -> None:
        for text in ("jedź do doku", "do ładowania", "wróć do domu"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("charge", {"act": "go"}, "Dobrze, jadę do doku."))

    def test_stop(self) -> None:
        self.assertEqual(va.match_command("zatrzymaj"), ("clean_V2", {"act": "stop"}, "Dobrze, zatrzymuję się."))

    def test_light_on_off(self) -> None:
        for text in ("włącz światło", "zapal światło"):
            with self.subTest(text=text):
                self.assertEqual(
                    va.match_command(text),
                    ("setFillLight", {"level": 1, "videoMode": 1, "workMode": 1}, "Dobrze, włączam światło."),
                )
        for text in ("wyłącz światło", "zgaś światło"):
            with self.subTest(text=text):
                self.assertEqual(
                    va.match_command(text),
                    ("setFillLight", {"level": 1, "videoMode": 0, "workMode": 1}, "Dobrze, wyłączam światło."),
                )

    def test_child_lock_on_off(self) -> None:
        self.assertEqual(
            va.match_command("zablokuj"),
            ("setChildLock", {"on": 1}, "Dobrze, włączam blokadę rodzicielską."),
        )
        self.assertEqual(
            va.match_command("odblokuj"),
            ("setChildLock", {"on": 0}, "Dobrze, wyłączam blokadę rodzicielską."),
        )

    def test_station_actions(self) -> None:
        self.assertEqual(
            va.match_command("opróżnij worek"),
            ("stationAction", {"act": 1, "type": 1}, "Dobrze, opróżniam worek."),
        )
        self.assertEqual(
            va.match_command("wysusz mopa"),
            ("stationAction", {"act": 1, "type": 2}, "Dobrze, suszę mopa."),
        )
        self.assertEqual(
            va.match_command("umyj mopa"),
            ("stationAction", {"act": 1, "type": 4}, "Dobrze, myję mopa."),
        )
        self.assertEqual(
            va.match_command("wyczyść bazę"),
            ("stationAction", {"act": 1, "type": 3}, "Dobrze, czyszczę bazę."),
        )

    def test_beep_and_speed(self) -> None:
        for text in ("odezwij się", "pipnij"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("playSound", {"sid": 30, "count": 1}, "Jestem tutaj!"))
        for text in ("przyspiesz", "szybciej"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("setSpeed", {"speed": 2}, "Dobrze, przyspieszam."))
        for text in ("zwolnij", "wolniej"):
            with self.subTest(text=text):
                self.assertEqual(va.match_command(text), ("setSpeed", {"speed": 0}, "Dobrze, zwalniam."))

    def test_unrecognized_and_false_positives(self) -> None:
        false_positives = (
            "",
            "dzień dobry jak się masz",
            "do widzenia",
            "zapal",
            "zgaś",
            "włącz",
            "wyłącz",
            "dobranoc śpij dobrze",
        )
        for text in false_positives:
            with self.subTest(text=text):
                self.assertIsNone(va.match_command(text))


class LanguagePlaceholdersAndAnnouncerTest(unittest.TestCase):
    def test_placeholders_and_announcer_loading(self) -> None:
        self.addCleanup(announcer.apply_language, "cs")
        for code in ("en", "pl"):
            with self.subTest(lang=code):
                data = ecortc_lang.load(code)
                self.assertIn("{code}", data["announcer"]["unknown_error"])
                self.assertIn("{percent}", data["announcer"]["low_battery"])
                self.assertIn("{room}", data["assistant"]["replies"]["clean_room"])
                self.assertNotIn("{heard}", data["assistant"]["replies"]["not_understood"])

                announcer.apply_language(code)
                self.assertEqual(announcer.VOICE, data["voice"])
                self.assertEqual(len(announcer.ERROR_TEXT), 62)
                picker = announcer.PhrasePicker(style="funny")
                self.assertTrue(picker.error(105))
                self.assertTrue(picker.charging_started())


if __name__ == "__main__":
    unittest.main()
