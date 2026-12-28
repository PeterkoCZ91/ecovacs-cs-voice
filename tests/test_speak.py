import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_speak  # noqa: E402


class CallRetryTest(unittest.TestCase):
    def _main(self, outcomes: list) -> tuple[int, int]:
        calls = []

        async def fake_run(_args: object) -> int:
            calls.append(1)
            outcome = outcomes[len(calls) - 1]
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        argv = ["ecortc_speak.py", "--eid", "e", "--er", "r", "--text", "x"]
        with mock.patch.object(ecortc_speak, "run", fake_run), mock.patch.object(sys, "argv", argv), \
                mock.patch.object(ecortc_speak.time, "sleep"):
            return ecortc_speak.main(), len(calls)

    def test_failed_connect_is_retried_once(self) -> None:
        self.assertEqual(self._main([asyncio.TimeoutError(), 0]), (0, 2))

    def test_gives_up_after_second_timeout(self) -> None:
        self.assertEqual(self._main([asyncio.TimeoutError(), asyncio.TimeoutError()]), (1, 2))

    def test_success_is_not_repeated(self) -> None:
        self.assertEqual(self._main([0]), (0, 1))


if __name__ == "__main__":
    unittest.main()
