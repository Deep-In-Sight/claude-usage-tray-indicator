import asyncio
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from fake_transport import FakeClock, FakeSleep, FakeTransport  # noqa: E402

from clawd_link import protocol  # noqa: E402
from clawd_link.link import AuthError, Link, LinkError  # noqa: E402

U = protocol.Usage(42.0, 1000, True, 10.0, 2000, "ok", 0)
S = protocol.Status("1.2.3", "xiao-dev", "ble", "awake", 80, 3900, True, False, False, 5)

FRAME = bytes(range(66))
FRAME2 = bytes(reversed(range(66)))


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


class LinkTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t = FakeTransport()
        self.t.status_bytes = protocol.encode_status(S)
        self.clock = FakeClock(100.0)
        self.sleep = FakeSleep()
        self.changes = []
        self.refreshes = 0
        self.frames = []
        self.link = Link(self.t, self.clock, self.changes.append, self._refresh,
                         sleep=self.sleep, on_frame=self.frames.append)
        self.task = None

    def _refresh(self):
        self.refreshes += 1

    async def start(self):
        self.task = asyncio.create_task(self.link.run())
        await settle()

    async def asyncTearDown(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass

    def chars(self):
        return [c for c, _ in self.t.writes]

    async def test_connect_writes_time_then_cached_usage_with_age(self):
        await self.link.push_usage(U, 100.0)
        self.clock.t = 160.0
        await self.start()
        self.assertEqual(self.chars(), ["time", "usage"])
        self.assertEqual(self.t.writes[0][1], protocol.encode_time(160))
        self.assertEqual(protocol.decode_usage(self.t.writes[1][1]).age_s, 60)
        self.assertEqual(self.link.status["link"], "connected")
        self.assertEqual(self.link.status["battery_pct"], 80)
        self.assertEqual(self.link.status["last_seen"], 160.0)

    async def test_connect_without_cache_writes_only_time(self):
        await self.start()
        self.assertEqual(self.chars(), ["time"])

    async def test_push_while_connected_writes_immediately(self):
        await self.start()
        self.clock.t = 130.0
        await self.link.push_usage(U, 120.0)
        self.assertEqual(self.chars(), ["time", "usage"])
        self.assertEqual(protocol.decode_usage(self.t.writes[1][1]).age_s, 10)

    async def test_status_notify_updates_and_signals(self):
        await self.start()
        self.changes.clear()
        s2 = protocol.Status("1.2.3", "xiao-dev", "ble", "going_to_sleep", 70, 3800,
                             False, False, False, 9)
        self.t.notify("status", protocol.encode_status(s2))
        self.assertEqual(self.link.status["power"], "going_to_sleep")
        self.assertEqual(self.link.status["battery_pct"], 70)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.changes[0]["power"], "going_to_sleep")

    async def test_bad_status_notify_is_ignored(self):
        await self.start()
        self.changes.clear()
        self.t.notify("status", b"\x01\x02")
        self.assertEqual(self.changes, [])

    async def test_request_notify_calls_on_refresh(self):
        await self.start()
        self.t.notify("request", b"\x01")
        self.assertEqual(self.refreshes, 1)
        self.t.notify("request", b"\x00")
        self.assertEqual(self.refreshes, 1)

    async def test_pause_with_command_char_writes_and_stays_up(self):
        await self.start()
        self.t.has_command = True
        self.t.order.clear()
        await self.link.pause()
        self.assertEqual(self.t.order, ["write:command"])
        self.assertTrue(self.t.connected)       # Clawd's sleep closes the link
        self.assertEqual(self.t.writes[-1], ("command", b"\x01"))
        self.assertEqual(self.link.status["link"], "paused")
        self.assertEqual(self.link.status["away_reason"], "asleep")
        await self.link.resume()
        self.assertEqual(self.link.status["link"], "away")
        self.assertEqual(self.link.status["away_reason"], "asleep")

    async def test_lock_while_connecting_sends_command_and_stays_up(self):
        gate = asyncio.Event()
        orig = self.t.connect

        async def slow_connect(addr):
            await gate.wait()
            await orig(addr)
        self.t.connect = slow_connect
        self.t.has_command = True
        await self.start()
        self.assertEqual(self.link.status["link"], "connecting")
        await self.link.pause()
        gate.set()
        await settle()
        self.assertEqual(self.t.order, ["write:command"])
        self.assertEqual(self.link.status["link"], "paused")
        self.assertEqual(self.link.status["away_reason"], "asleep")

    async def test_pause_bye_reason_1_seen_marks_asleep(self):
        await self.start()
        self.link.status["bye_reason"] = 1     # no command characteristic
        await self.link.pause()
        self.assertEqual(self.link.status["away_reason"], "asleep")

    async def test_acked_sleep_no_reconnect_while_paused_then_cleanup_on_resume(self):
        await self.start()
        self.t.has_command = True
        calls = self.t.connect_calls
        await self.link.pause()
        self.sleep.tick()
        await settle()
        self.assertEqual(self.t.connect_calls, calls)
        self.assertEqual(self.t.disconnect_calls, 0)
        await self.link.resume()
        self.assertEqual(self.t.disconnect_calls, 1)    # stale transport cleaned up
        self.assertEqual(self.link.status["away_reason"], "asleep")

    async def test_pause_without_command_char_only_disconnects(self):
        await self.start()
        self.t.order.clear()
        await self.link.pause()
        self.assertEqual(self.t.order, ["disconnect"])

    async def test_pause_command_timeout_still_disconnects(self):
        from clawd_link import link as linkmod
        await self.start()
        self.t.has_command = True
        self.t.write_hang = True
        self.t.order.clear()
        old, linkmod.COMMAND_TIMEOUT_S = linkmod.COMMAND_TIMEOUT_S, 0.05
        try:
            await self.link.pause()
        finally:
            linkmod.COMMAND_TIMEOUT_S = old
        self.assertEqual(self.t.order, ["disconnect"])
        self.assertEqual(self.link.status["link"], "paused")
        self.assertEqual(self.link.status["away_reason"], "")

    async def test_pause_command_error_still_disconnects(self):
        await self.start()
        self.t.has_command = True
        self.t.write_error = LinkError("boom")
        await self.link.pause()
        self.assertFalse(self.t.connected)
        self.assertEqual(self.link.status["link"], "paused")

    async def test_pause_disconnects_and_stays_down(self):
        await self.start()
        await self.link.pause()
        self.assertFalse(self.t.connected)
        self.assertEqual(self.link.status["link"], "paused")
        calls = self.t.connect_calls
        self.sleep.tick()
        await settle()
        self.assertEqual(self.t.connect_calls, calls)
        await self.link.push_usage(U, 100.0)   # cache only, no write
        self.assertEqual(self.chars(), ["time"])
        await self.link.resume()
        await settle()
        self.assertTrue(self.t.connected)
        self.assertEqual(self.chars(), ["time", "time", "usage"])
        self.assertEqual(self.link.status["link"], "connected")

    async def test_auth_failure_removes_bond_and_reports_unpaired(self):
        self.t.connect_errors = [AuthError("bad bond")]
        await self.start()
        self.assertEqual(self.t.removed, ["AA:BB"])
        self.assertEqual(self.link.status["link"], "unpaired")
        self.assertEqual(self.changes[-1]["link"], "unpaired")
        self.assertFalse(self.t.connected)
        calls = self.t.connect_calls
        self.sleep.tick()
        await settle()
        self.assertEqual(self.t.connect_calls, calls)   # no bond, no retry

    async def test_write_failure_marks_away_and_reconnects(self):
        await self.link.push_usage(U, 100.0)
        await self.start()
        self.assertEqual(self.chars(), ["time", "usage"])
        self.t.write_error = LinkError("gone")
        await self.link.push_usage(U, 100.0)
        self.assertEqual(self.link.status["link"], "away")
        await settle()
        self.assertEqual(self.link.status["link"], "away")
        self.sleep.tick()
        await settle()
        self.assertEqual(self.link.status["link"], "connected")
        self.assertEqual(self.chars(), ["time", "usage", "time", "usage"])

    async def test_write_auth_failure_is_unpaired(self):
        await self.start()
        self.t.write_error = AuthError("enc")
        await self.link.push_usage(U, 100.0)
        self.assertEqual(self.t.removed, ["AA:BB"])
        self.assertEqual(self.link.status["link"], "unpaired")

    async def test_no_bond_is_unpaired(self):
        self.t.bonded = None
        await self.start()
        self.assertEqual(self.link.status["link"], "unpaired")
        self.assertEqual(self.t.connect_calls, 0)
        self.sleep.tick()
        await settle()
        self.assertEqual(self.t.connect_calls, 0)

    async def test_connect_failure_backs_off_5_10_20_30_then_resets(self):
        self.t.connect_errors = [LinkError("x")] * 5
        await self.start()
        for _ in range(5):
            self.assertEqual(self.link.status["link"], "away")
            self.sleep.tick()
            await settle()
        self.assertEqual(self.sleep.durations[:5], [5, 10, 20, 30, 30])
        self.assertEqual(self.link.status["link"], "connected")
        self.t.write_error = LinkError("gone")
        await self.link.push_usage(U, 0.0)
        await settle()
        self.assertEqual(self.sleep.durations[-1], 5)

    async def test_cached_usage_repushed_with_growing_age_on_each_reconnect(self):
        await self.link.push_usage(U, 100.0)
        self.clock.t = 110.0
        await self.start()
        self.t.write_error = LinkError("gone")
        await self.link.push_usage(U, 100.0)    # cache refreshed, write fails
        await settle()
        self.clock.t = 400.0
        self.sleep.tick()
        await settle()
        self.assertEqual(protocol.decode_usage(self.t.writes[-1][1]).age_s, 300)

    async def test_pair_ok_then_connects(self):
        self.t.bonded = None
        await self.start()
        self.assertEqual(self.link.status["link"], "unpaired")
        res = await self.link.pair()
        self.assertEqual(res, "ok")
        await settle()
        self.assertEqual(self.link.status["link"], "connected")

    async def test_pair_error_returns_text_and_stays_unpaired(self):
        self.t.bonded = None
        self.t.pair_error = LinkError("window closed")
        await self.start()
        res = await self.link.pair()
        self.assertIn("window closed", res)
        self.assertEqual(self.link.status["link"], "unpaired")

    # ---- away_reason ----------------------------------------------------
    def _bye(self, reason):
        s = protocol.Status("1.2.3", "xiao-dev", "ble", "awake", 80, 3900, True, False, False, 5,
                            bye_reason=reason)
        self.t.notify("status", protocol.encode_status(s))

    async def test_away_reason_empty_while_connected_and_unpaired(self):
        self.assertEqual(self.link.status["away_reason"], "")
        await self.start()
        self.assertEqual(self.link.status["link"], "connected")
        self.assertEqual(self.link.status["away_reason"], "")

    async def test_goodbye_reasons_show_at_once_and_clear_on_reconnect(self):
        for code, name in ((1, "asleep"), (2, "standalone"), (3, "setup"), (4, "restarting")):
            with self.subTest(name):
                self.t = FakeTransport()
                self.t.status_bytes = protocol.encode_status(S)
                self.link = Link(self.t, self.clock, self.changes.append, self._refresh,
                                 sleep=self.sleep)
                await self.asyncTearDown()
                await self.start()
                self._bye(code)
                await settle()
                self.assertEqual(self.link.status["link"], "away")
                self.assertEqual(self.link.status["away_reason"], name)
                self.assertFalse(self.t.connected)
                self.sleep.tick()          # retry nap ends, Clawd is back
                await settle()
                self.assertEqual(self.link.status["link"], "connected")
                self.assertEqual(self.link.status["away_reason"], "")

    async def test_link_lost_without_goodbye_is_out_of_reach(self):
        await self.start()
        self.t.connected = False
        async def bad():
            raise LinkError("timeout")
        self.t.read_status = bad
        self.sleep.tick()
        await settle()
        self.assertEqual(self.link.status["link"], "away")
        self.assertEqual(self.link.status["away_reason"], "out_of_reach")

    async def test_goodbye_then_failed_reconnects_keep_the_reason(self):
        await self.start()
        self._bye(2)
        await settle()
        self.t.connect_errors = [LinkError("x"), LinkError("x")]
        for _ in range(2):
            self.sleep.tick()
            await settle()
        self.assertEqual(self.link.status["away_reason"], "standalone")

    async def test_restarting_becomes_out_of_reach_after_60s(self):
        await self.start()
        self._bye(4)
        await settle()
        self.assertEqual(self.link.status["away_reason"], "restarting")
        self.assertIn(60.0, self.sleep.durations)
        n = len(self.changes)
        self.t.connect_errors = [LinkError("x")] * 5
        self.sleep.tick()      # releases the 60 s timer (and the retry naps)
        await settle()
        self.assertEqual(self.link.status["away_reason"], "out_of_reach")
        self.assertGreater(len(self.changes), n)
        self.assertEqual(self.changes[-1]["away_reason"], "out_of_reach")

    async def test_restart_reconnect_before_60s_cancels_the_timer(self):
        await self.start()
        self._bye(4)
        await settle()
        self.sleep.tick()          # reconnect succeeds; timer released too, but cancelled first
        await settle()
        self.assertEqual(self.link.status["link"], "connected")
        self.assertEqual(self.link.status["away_reason"], "")

    async def test_pause_clears_reason(self):
        await self.start()
        self._bye(1)
        await settle()
        await self.link.pause()
        self.assertEqual(self.link.status["away_reason"], "")

    async def test_keepalive_failure_marks_away(self):
        await self.start()
        self.t.connected = False   # device vanished silently
        async def bad():
            raise LinkError("timeout")
        self.t.read_status = bad
        self.sleep.tick()          # keepalive timer
        await settle()
        self.assertEqual(self.link.status["link"], "away")


    async def test_auth_failure_with_persistent_bond_is_bounded(self):
        # remove_bond leaves the address visible to find(): must not hot-loop
        self.t.keep_bond = True
        self.t.connect_errors = [AuthError("x")] * 1000
        await self.start()
        await settle()
        self.assertEqual(self.t.connect_calls, 1)       # no tick, no retry
        for _ in range(3):
            self.sleep.tick()
            await settle()
        self.assertEqual(self.t.connect_calls, 4)       # one attempt per 5 s tick
        self.assertEqual(set(self.sleep.durations), {5})
        self.assertEqual(self.link.status["link"], "unpaired")

    async def test_auth_failure_on_greet_write_is_bounded(self):
        self.t.keep_bond = True
        self.t.write_error = AuthError("enc")       # first greet write ("time")
        await self.start()
        self.assertEqual(self.link.status["link"], "unpaired")
        self.assertEqual(self.t.removed, ["AA:BB"])
        self.assertEqual(self.t.connect_calls, 1)
        await settle()
        self.assertEqual(self.t.connect_calls, 1)    # no hot loop without a tick
        self.assertEqual(self.sleep.durations, [5.0])
        self.sleep.tick()
        await settle()
        self.assertEqual(self.t.connect_calls, 2)    # exactly one retry per tick
        self.assertEqual(self.link.status["link"], "connected")

    async def test_unexpected_exception_does_not_kill_run(self):
        self.t.find_error = RuntimeError("dbus exploded")
        with self.assertLogs("clawd_link", level="ERROR"):
            await self.start()
        self.assertFalse(self.task.done())
        self.assertEqual(self.link.status["link"], "away")
        self.sleep.tick()
        await settle()
        self.assertEqual(self.link.status["link"], "connected")

    async def test_unexpected_exception_in_read_status_backs_off(self):
        async def boom():
            raise RuntimeError("boom")
        self.t.read_status = boom
        await self.start()
        self.assertFalse(self.task.done())
        self.assertEqual(self.link.status["link"], "away")
        self.assertEqual(self.sleep.durations[-1], 5)
        self.sleep.tick()
        await settle()
        self.assertEqual(self.sleep.durations[-1], 10)

    async def test_resume_without_pause_keeps_connected(self):
        await self.start()
        await self.link.resume()
        self.assertEqual(self.link.status["link"], "connected")
        await self.link.push_usage(U, 100.0)
        self.assertEqual(self.chars(), ["time", "usage"])

    async def test_cancel_disconnects(self):
        await self.start()
        self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass
        self.task = None
        self.assertFalse(self.t.connected)

    # ---- frame characteristic ---------------------------------------------
    async def test_frame_read_once_on_connect(self):
        self.t.frame_bytes = FRAME
        await self.start()
        self.assertEqual(self.link.frame, FRAME)
        self.assertEqual(self.frames, [FRAME])

    async def test_frame_notify_updates_and_signals_only_on_change(self):
        await self.start()
        self.assertEqual(self.link.frame, b"")
        self.t.notify("frame", FRAME)
        self.t.notify("frame", FRAME)
        self.t.notify("frame", FRAME2)
        self.assertEqual(self.frames, [FRAME, FRAME2])
        self.assertEqual(self.link.frame, FRAME2)

    async def test_bad_frame_notify_is_ignored(self):
        await self.start()
        self.t.notify("frame", FRAME)
        self.t.notify("frame", FRAME[:10])
        self.assertEqual(self.link.frame, FRAME)
        self.assertEqual(self.frames, [FRAME])

    async def test_missing_characteristic_keeps_frame_empty_and_status_normal(self):
        self.t.frame_bytes = None       # old firmware
        await self.start()
        self.assertEqual(self.link.status["link"], "connected")
        self.assertEqual(self.link.status["battery_pct"], 80)
        self.assertEqual(self.link.frame, b"")
        self.assertEqual(self.frames, [])

    async def test_frame_cleared_when_connection_drops(self):
        self.t.frame_bytes = FRAME
        await self.start()
        self.t.write_error = LinkError("gone")
        await self.link.push_usage(U, 100.0)
        self.assertEqual(self.link.status["link"], "away")
        self.assertEqual(self.link.frame, b"")
        self.assertEqual(self.frames, [FRAME, b""])

    async def test_frame_cleared_on_pause(self):
        self.t.frame_bytes = FRAME
        await self.start()
        await self.link.pause()
        self.assertEqual(self.link.frame, b"")
        self.assertEqual(self.frames[-1], b"")

    async def test_frame_notify_ignored_while_not_connected(self):
        await self.link.pause()
        self.t.notify("frame", FRAME)
        self.assertEqual(self.link.frame, b"")


if __name__ == "__main__":
    unittest.main()
