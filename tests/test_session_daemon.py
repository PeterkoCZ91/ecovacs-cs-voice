import asyncio
import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_session_daemon as sd  # noqa: E402


class TestDefaultDisabledSafety(unittest.TestCase):
    def test_policy_and_controller_disabled_by_default(self) -> None:
        policy = sd.SessionPolicy()
        self.assertFalse(policy.enabled)
        ctrl = sd.SessionController(policy)
        self.assertEqual(ctrl.state, sd.SessionState.DISABLED)
        self.assertFalse(ctrl.request_speak("Ahoj"))
        self.assertEqual(ctrl.pending_count, 0)
        self.assertEqual(ctrl.tick(now=100.0), [])
        self.assertFalse(ctrl.on_call_connected(now=100.0))
        self.assertIsNone(ctrl.on_call_dropped(now=100.0))
        self.assertEqual(ctrl.on_token_reloaded(now=100.0), "disabled")
        self.assertFalse(ctrl.should_yield(audio_call_state=1, external_call=True))
        self.assertEqual(ctrl.state, sd.SessionState.DISABLED)

    def test_cli_refuses_to_start_without_opt_in_flag(self) -> None:
        for argv in ([], ["--eid", "robot-1", "--er", "res-1"]):
            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc = sd.main(argv)
            self.assertEqual(rc, 2)
            output = err_buf.getvalue()
            self.assertIn("--enable-persistent-session", output)
            self.assertIn("DISABLED", output)

    def test_live_session_guard_requires_enabled_policy(self) -> None:
        policy = sd.SessionPolicy(enabled=False)
        ctrl = sd.SessionController(policy)
        runner = sd.LiveEcoRTCSession(
            policy=policy,
            controller=ctrl,
            eid="eid",
            er="er",
            socket_path=os.path.join(tempfile.gettempdir(), "ecortc-guard-test.sock"),
        )
        with self.assertRaises(RuntimeError):
            asyncio.run(runner.open_session())
        with self.assertRaises(RuntimeError):
            asyncio.run(runner.run())


class TestSessionControllerStateMachine(unittest.TestCase):
    def _make_ctrl(self, **policy_kwargs: object) -> sd.SessionController:
        kwargs = {
            "enabled": True,
            "max_session_seconds": 1800.0,
            "yield_cooldown_seconds": 45.0,
            "idle_close_seconds": 300.0,
            "dock_only": True,
            "backoff_initial": 5.0,
            "backoff_max": 20.0,
            "max_queue": 16,
        }
        kwargs.update(policy_kwargs)
        return sd.SessionController(sd.SessionPolicy(**kwargs))  # type: ignore[arg-type]

    def test_yield_on_audio_call_state_and_cooldown(self) -> None:
        ctrl = self._make_ctrl()
        self.assertTrue(ctrl.should_yield(audio_call_state=1, external_call=False))
        self.assertTrue(ctrl.should_yield(audio_call_state=0, external_call=True))
        self.assertFalse(ctrl.should_yield(audio_call_state=0, external_call=False))

        ctrl.request_speak("První hláška", now=10.0)
        self.assertEqual(ctrl.tick(now=10.0), ["connect"])
        self.assertTrue(ctrl.on_call_connected(now=12.0))
        self.assertEqual(ctrl.state, sd.SessionState.ACTIVE)

        # App opens live call -> immediate yield
        actions = ctrl.tick(now=20.0, audio_call_state=1)
        self.assertEqual(actions, ["close_yield"])
        self.assertEqual(ctrl.state, sd.SessionState.YIELDED)

        # App call still open at t=30 -> cooldown extends to 30 + 45 = 75
        self.assertEqual(ctrl.tick(now=30.0, external_call=True), [])
        self.assertEqual(ctrl.state, sd.SessionState.YIELDED)

        # App closed, queue utterance during yield -> waits until t=75
        self.assertTrue(ctrl.request_speak("Po hovoru", now=40.0))
        self.assertEqual(ctrl.tick(now=74.9, audio_call_state=0), [])
        self.assertEqual(ctrl.state, sd.SessionState.YIELDED)

        # Cooldown expired -> reconnects to deliver queued speech
        self.assertEqual(ctrl.tick(now=75.0, audio_call_state=0), ["connect"])
        self.assertEqual(ctrl.state, sd.SessionState.CONNECTING)
        self.assertEqual(ctrl.pending_count, 2)

    def test_reconnect_backoff_capping_and_reset(self) -> None:
        ctrl = self._make_ctrl(backoff_initial=5.0, backoff_max=20.0)
        ctrl.request_speak("Test", now=0.0)
        self.assertEqual(ctrl.tick(now=0.0), ["connect"])

        self.assertEqual(ctrl.on_call_dropped(now=1.0), 5.0)
        self.assertEqual(ctrl.state, sd.SessionState.BACKOFF)
        self.assertEqual(ctrl.tick(now=5.9), [])
        self.assertEqual(ctrl.tick(now=6.0), ["connect"])

        self.assertEqual(ctrl.on_call_dropped(now=6.0), 10.0)
        self.assertEqual(ctrl.on_call_dropped(now=16.0), 20.0)
        self.assertEqual(ctrl.on_call_dropped(now=36.0), 20.0)  # capped at backoff_max

        self.assertEqual(ctrl.tick(now=56.0), ["connect"])
        self.assertTrue(ctrl.on_call_connected(now=57.0))
        self.assertEqual(ctrl.reconnect_attempts, 0)

        # Next drop resets to backoff_initial
        self.assertEqual(ctrl.on_call_dropped(now=60.0), 5.0)

    def test_max_session_lifetime_rollover(self) -> None:
        ctrl = self._make_ctrl(max_session_seconds=100.0, idle_close_seconds=300.0)
        ctrl.request_speak("Hláška 1", now=0.0)
        ctrl.tick(now=0.0)
        ctrl.on_call_connected(now=5.0)
        ctrl.pop_next_speech()

        self.assertEqual(ctrl.tick(now=104.9), [])
        self.assertEqual(ctrl.state, sd.SessionState.ACTIVE)

        ctrl.request_speak("Hláška 2", now=104.9)
        actions = ctrl.tick(now=105.0)
        self.assertEqual(actions, ["rollover"])
        self.assertEqual(ctrl.state, sd.SessionState.CONNECTING)
        self.assertEqual(ctrl.pending_count, 1)

    def test_idle_close_and_dock_only(self) -> None:
        ctrl = self._make_ctrl(idle_close_seconds=60.0, dock_only=True)
        ctrl.request_speak("Start", now=0.0)
        ctrl.tick(now=0.0)
        ctrl.on_call_connected(now=1.0)
        ctrl.pop_next_speech()

        # Playing keeps session alive past idle_close_seconds
        self.assertEqual(ctrl.tick(now=70.0, is_docked=True, playing=True), [])
        self.assertEqual(ctrl.state, sd.SessionState.ACTIVE)

        # Undocked while idle closes immediately to preserve battery
        self.assertEqual(ctrl.tick(now=71.0, is_docked=False, playing=False), ["close_undocked"])
        self.assertEqual(ctrl.state, sd.SessionState.IDLE)

        # Re-open while docked and test idle timeout
        ctrl.request_speak("Dok", now=80.0)
        ctrl.tick(now=80.0, is_docked=True)
        ctrl.on_call_connected(now=81.0)
        ctrl.pop_next_speech()
        self.assertEqual(ctrl.tick(now=140.9, is_docked=True), [])
        self.assertEqual(ctrl.tick(now=141.0, is_docked=True), ["close_idle"])
        self.assertEqual(ctrl.state, sd.SessionState.IDLE)

    def test_queueing_multiple_utterances_across_states(self) -> None:
        # 1. IDLE state queueing
        ctrl = self._make_ctrl(max_queue=3)
        self.assertTrue(ctrl.request_speak("První"))
        self.assertTrue(ctrl.request_speak("Druhá"))
        self.assertEqual(ctrl.state, sd.SessionState.IDLE)
        self.assertEqual(ctrl.pending_count, 2)

        # 2. CONNECTING / ACTIVE state queueing
        self.assertEqual(ctrl.tick(now=1.0), ["connect"])
        ctrl.on_call_connected(now=2.0)
        self.assertTrue(ctrl.request_speak("Třetí"))
        self.assertEqual(ctrl.pending_count, 3)

        # Queue cap drops oldest
        self.assertTrue(ctrl.request_speak("Čtvrtá"))
        self.assertEqual(ctrl.pending_count, 3)
        popped = [ctrl.pop_next_speech(), ctrl.pop_next_speech(), ctrl.pop_next_speech()]
        self.assertEqual([r.text for r in popped if r], ["Druhá", "Třetí", "Čtvrtá"])

        # 3. YIELDED state queueing
        ctrl.tick(now=5.0, audio_call_state=1)
        self.assertEqual(ctrl.state, sd.SessionState.YIELDED)
        self.assertTrue(ctrl.request_speak("Po uvolnění 1", now=6.0))
        self.assertTrue(ctrl.request_speak("Po uvolnění 2", now=7.0))
        self.assertEqual(ctrl.pending_count, 2)
        self.assertEqual(ctrl.tick(now=50.0, audio_call_state=0), ["connect"])
        self.assertEqual(ctrl.pending_count, 2)

    def test_token_reload_actions(self) -> None:
        ctrl = self._make_ctrl()
        ctrl.request_speak("A", now=0.0)
        ctrl.tick(now=0.0)
        ctrl.on_call_connected(now=1.0)
        self.assertEqual(ctrl.on_token_reloaded(now=2.0), "rollover")
        # After token reload, controller must return "rollover" or "connect" on tick (never hang in CONNECTING)
        self.assertIn(ctrl.state, (sd.SessionState.IDLE, sd.SessionState.CONNECTING))
        self.assertTrue(set(ctrl.tick(now=2.1)) & {"rollover", "connect"})

        ctrl.on_call_dropped(now=3.0)
        self.assertEqual(ctrl.state, sd.SessionState.BACKOFF)
        self.assertEqual(ctrl.on_token_reloaded(now=4.0), "retry")
        self.assertEqual(ctrl.reconnect_attempts, 0)
        self.assertEqual(ctrl.tick(now=4.0), ["connect"])

    def test_is_own_audio_call_state_event_ignored(self) -> None:
        policy = sd.SessionPolicy(enabled=True)
        sess = sd.LiveEcoRTCSession(
            policy=policy,
            controller=sd.SessionController(policy),
            eid="E",
            er="R",
        )
        sess._session_id = "own-sess-123"
        sess._self_call_active = True
        self.assertFalse(sess._is_external_call_event("onAudioCallState", {"state": 1, "clientId": "own-sess-123"}))
        self.assertTrue(sess._is_external_call_event("onAudioCallState", {"state": 1, "clientId": "phone-999"}))
        self.assertFalse(sess._is_external_call_event("onAudioCallState", {"state": 1}))
        sess._self_call_active = False
        self.assertTrue(sess._is_external_call_event("onAudioCallState", {"state": 1}))
        self.assertTrue(sess._is_external_call_event("onVideoStatus", {"state": 1}))

    def test_dangling_symlink_replaced_by_ipc_server(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "dangling.sock")
            ctrl = sd.SessionController(sd.SessionPolicy(enabled=True))
            server = sd.UnixIpcServer(sock_path, ctrl.request_speak)
            os.symlink(os.path.join(tmp, "missing-target"), sock_path)

            async def _run() -> None:
                with self.assertRaises(ValueError):
                    sd.validate_socket_path(sock_path)
                # Pre-existing broken symlink created before start() must not crash with EADDRINUSE
                await server.start()
                await server.close()

            asyncio.run(_run())

    def test_ipc_prepare_wav_rejects_missing_file_and_respects_lang(self) -> None:
        policy = sd.SessionPolicy(enabled=True)
        sess = sd.LiveEcoRTCSession(policy=policy, controller=sd.SessionController(policy), eid="E", er="R")
        with self.assertRaises((ValueError, FileNotFoundError)):
            sess._prepare_wav(sd.SpeechRequest(wav="/tmp/definitely-missing-ecortc-12345.wav"))
        self.assertEqual(sess._resolve_voice(sd.SpeechRequest(text="Hello", lang="en")), "en-US-JennyNeural")
        self.assertEqual(sess._resolve_voice(sd.SpeechRequest(text="Cześć", lang="pl")), "pl-PL-ZofiaNeural")

    def test_intentional_close_does_not_trigger_backoff(self) -> None:
        policy = sd.SessionPolicy(enabled=True)
        sess = sd.LiveEcoRTCSession(policy=policy, controller=sd.SessionController(policy), eid="E", er="R")
        sess.controller.on_call_connected(now=1.0)
        fired = False

        class _FakePc:
            connectionState = "connected"

            async def close(self) -> None:
                nonlocal fired
                self.connectionState = "closed"
                fired = True
                sess._handle_pc_state_change(self, "closed")

        sess._pc = _FakePc()
        sess.controller.tick(now=1000.0, is_docked=False)  # -> close_undocked -> IDLE
        asyncio.run(sess.close_session())
        self.assertTrue(fired)
        self.assertEqual(sess.controller.state, sd.SessionState.IDLE)
        self.assertEqual(sess.controller.reconnect_attempts, 0)


class TestSilenceQueueAudioTrack(unittest.TestCase):
    def test_queued_frames_and_silence_fallback(self) -> None:
        async def _noop_sleep(_secs: float) -> None:
            return None

        track = sd.SilenceQueueAudioTrack(
            silence_factory=lambda ts: ("silence", ts),
            sleep_fn=_noop_sleep,
        )

        async def _run() -> list[object]:
            out = []
            out.append(await track.recv())
            track.enqueue_frames([("speech", 1), ("speech", 2)])
            track.enqueue_frames([("speech", 3)])
            out.append(await track.recv())
            out.append(await track.recv())
            out.append(await track.recv())
            out.append(await track.recv())
            return out

        frames = asyncio.run(_run())
        self.assertEqual(
            frames,
            [
                ("silence", 0),
                ("speech", 1),
                ("speech", 2),
                ("speech", 3),
                ("silence", 4 * sd.SAMPLES_PER_20MS),
            ],
        )
        self.assertEqual(track.sent_speech_frames, 3)
        self.assertEqual(track.sent_silence_frames, 2)

        track.enqueue_frames([("speech", 4)])
        self.assertTrue(track.is_playing)
        self.assertEqual(track.clear_queue(), 1)
        self.assertFalse(track.is_playing)

    def test_make_silence_frame_if_av_available(self) -> None:
        try:
            import av  # noqa: F401
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("av/numpy not installed")
        frame = sd.make_silence_frame(1920)
        self.assertEqual(frame.sample_rate, 48000)
        self.assertEqual(frame.pts, 1920)
        self.assertEqual(frame.samples, 960)


class TestIpcValidationAndSocket(unittest.TestCase):
    def test_validate_socket_path(self) -> None:
        with self.assertRaises(ValueError):
            sd.validate_socket_path("")
        with self.assertRaises(ValueError):
            sd.validate_socket_path("relative.sock")
        with self.assertRaises(ValueError):
            sd.validate_socket_path("/tmp/bad\x00.sock")
        with self.assertRaises(ValueError):
            sd.validate_socket_path("/tmp/" + ("a" * 110) + ".sock")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                sd.validate_socket_path(tmp)
            valid = sd.validate_socket_path(os.path.join(tmp, "ok.sock"))
            self.assertEqual(valid, os.path.join(tmp, "ok.sock"))

    def test_parse_ipc_request_validation(self) -> None:
        req = sd.parse_ipc_request('{"text": "Úklid hotov", "voice": "cs-CZ-VlastaNeural"}')
        self.assertEqual(req.text, "Úklid hotov")
        self.assertEqual(req.voice, "cs-CZ-VlastaNeural")

        wav_req = sd.parse_ipc_request(b'{"wav": "/tmp/sample.wav"}\n')
        self.assertEqual(wav_req.wav, "/tmp/sample.wav")

        for bad in (
            "",
            "[]",
            "{}",
            '{"text": "   "}',
            '{"text": 123}',
            '{"text": "ok", "extra": 1}',
            "x" * (sd.MAX_IPC_LINE_BYTES + 1),
        ):
            with self.assertRaises((ValueError, Exception)):
                sd.parse_ipc_request(bad)

    def test_unix_ipc_socket_permissions_and_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sock_path = os.path.join(tmp, "session.sock")
            ctrl = sd.SessionController(sd.SessionPolicy(enabled=True))
            server = sd.UnixIpcServer(sock_path, ctrl.request_speak)

            async def _exercise() -> tuple[int, dict[str, object], dict[str, object]]:
                await server.start()
                try:
                    mode = stat.S_IMODE(os.stat(sock_path).st_mode)
                    ok_resp = await asyncio.to_thread(
                        sd.enqueue_request,
                        sock_path,
                        text="Testovací hláška",
                        voice="cs-CZ-VlastaNeural",
                    )

                    def _send_bad() -> dict[str, object]:
                        import json
                        import socket

                        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                            s.connect(sock_path)
                            s.sendall(b'{"unknown": 1}\n')
                            s.shutdown(socket.SHUT_WR)
                            raw = s.recv(4096).decode("utf-8")
                            return json.loads(raw)

                    bad_resp = await asyncio.to_thread(_send_bad)
                    return mode, ok_resp, bad_resp
                finally:
                    await server.close()

            mode, ok_resp, bad_resp = asyncio.run(_exercise())
            self.assertEqual(mode, 0o600)
            self.assertEqual(ok_resp, {"ok": True, "queued": True})
            self.assertFalse(bad_resp["ok"])
            self.assertEqual(ctrl.pending_count, 1)
            item = ctrl.pop_next_speech()
            self.assertIsNotNone(item)
            assert item is not None
            self.assertEqual(item.text, "Testovací hláška")
            self.assertEqual(item.voice, "cs-CZ-VlastaNeural")
            self.assertFalse(os.path.exists(sock_path))


if __name__ == "__main__":
    unittest.main()
