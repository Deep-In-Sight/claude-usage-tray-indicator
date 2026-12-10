"""ClawdLinkService on a private session bus. Needs dbus_fast and dbus-daemon;
skipped otherwise (run it with the helper venv's python to include it)."""
import asyncio
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

try:
    from dbus_fast import DBusError
    from dbus_fast.aio import MessageBus
    HAVE_DBUS_FAST = True
except ImportError:           # default python3 has no dbus-fast
    HAVE_DBUS_FAST = False

DAEMON = shutil.which("dbus-daemon", path="/usr/bin:/bin")

from clawd_link import protocol  # noqa: E402


class FakeLink:
    def __init__(self):
        self.status = {"link": "away", "last_seen": None}
        self.pushed = []
        self.pair_result = "ok"
        self.frame = b""

    async def push_usage(self, u, measured_at):
        self.pushed.append((u, measured_at))

    async def pair(self):
        return self.pair_result


@unittest.skipUnless(HAVE_DBUS_FAST and DAEMON, "needs dbus-fast and dbus-daemon")
class ServiceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from clawd_link.service import ClawdLinkService
        self.daemon = subprocess.Popen(
            [DAEMON, "--session", "--nofork", "--print-address"],
            stdout=subprocess.PIPE, text=True)
        self.addr = self.daemon.stdout.readline().strip()
        self.link = FakeLink()
        self.now = 2_000_000.0
        self.svc = ClawdLinkService(clock=lambda: self.now)
        self.svc.attach(self.link)
        self.bus = await MessageBus(bus_address=self.addr).connect()
        await self.svc.start(self.bus)
        self.client = await MessageBus(bus_address=self.addr).connect()
        intro = await self.client.introspect("org.clawd.Link", "/org/clawd/Link")
        proxy = self.client.get_proxy_object("org.clawd.Link", "/org/clawd/Link", intro)
        self.iface = proxy.get_interface("org.clawd.Link1")

    async def asyncTearDown(self):
        self.client.disconnect()
        self.bus.disconnect()
        self.daemon.terminate()
        self.daemon.wait(5)
        self.daemon.stdout.close()

    async def test_push_usage_reaches_link_with_measured_at(self):
        await self.iface.call_push_usage(72.0, 1765800000, True, 41.0, 1765800000, "ok", 120)
        self.assertEqual(len(self.link.pushed), 1)
        u, measured_at = self.link.pushed[0]
        self.assertEqual(u, protocol.Usage(72.0, 1765800000, True, 41.0, 1765800000, "ok", 120))
        self.assertEqual(measured_at, self.now - 120)

    async def test_push_usage_rejects_unknown_account(self):
        with self.assertRaises(DBusError):
            await self.iface.call_push_usage(1.0, 0, False, 0.0, 0, "bogus", 0)
        self.assertEqual(self.link.pushed, [])

    async def test_status_changed_signal(self):
        got = asyncio.get_running_loop().create_future()
        self.iface.on_status_changed(lambda d: got.done() or got.set_result(d))
        await asyncio.sleep(0.05)
        self.svc.on_change({"link": "connected", "last_seen": 1234.7, "fw": "1.2.3",
                            "battery_pct": 80, "on_usb": True})
        d = await asyncio.wait_for(got, 5)
        self.assertEqual(d["link"].value, "connected")
        self.assertEqual(d["last_seen"].value, 1234)
        self.assertEqual(d["battery_pct"].value, 80)
        self.assertTrue(d["on_usb"].value)

    async def test_status_property_unknown_values(self):
        st = await self.iface.get_status()
        self.assertEqual(st["link"].value, "away")
        self.assertEqual(st["last_seen"].value, 0)
        self.assertEqual(st["battery_pct"].value, -1)
        self.assertEqual(st["battery_mv"].value, -1)
        self.assertEqual(st["last_usage_age_s"].value, -1)
        self.assertEqual(st["fw"].value, "")
        self.assertFalse(st["charging"].value)
        self.assertEqual(st["pairing_left_s"].value, 0)
        self.assertEqual(st["away_reason"].value, "")

    async def test_status_property_away_reason(self):
        self.link.status.update({"link": "away", "away_reason": "standalone"})
        st = await self.iface.get_status()
        self.assertEqual(st["away_reason"].value, "standalone")

    async def test_status_property_pairing_left(self):
        self.link.status.update({"link": "connected", "pairing_left_s": 102})
        st = await self.iface.get_status()
        self.assertEqual(st["pairing_left_s"].value, 102)

    async def test_status_property_none_values_from_link(self):
        self.link.status.update({"link": "connected", "battery_pct": None,
                                 "last_usage_age_s": None, "battery_mv": None})
        st = await self.iface.get_status()
        self.assertEqual(st["link"].value, "connected")
        self.assertEqual(st["battery_pct"].value, -1)
        self.assertEqual(st["last_usage_age_s"].value, -1)

    async def test_refresh_requested_signal(self):
        got = asyncio.get_running_loop().create_future()
        self.iface.on_refresh_requested(lambda: got.done() or got.set_result(True))
        await asyncio.sleep(0.05)
        self.svc.on_refresh()
        self.assertTrue(await asyncio.wait_for(got, 5))

    async def test_frame_property_empty_when_unknown(self):
        self.assertEqual(bytes(await self.iface.get_frame()), b"")
        del self.link.frame             # a link without the attribute (old helper object)
        self.assertEqual(bytes(await self.iface.get_frame()), b"")

    async def test_frame_property_and_signal(self):
        got = asyncio.get_running_loop().create_future()
        self.iface.on_frame_changed(lambda f: got.done() or got.set_result(f))
        await asyncio.sleep(0.05)
        frame = bytes(range(66))
        self.link.frame = frame
        self.svc.on_frame(frame)
        self.assertEqual(bytes(await asyncio.wait_for(got, 5)), frame)
        self.assertEqual(bytes(await self.iface.get_frame()), frame)
        self.assertEqual(len(await self.iface.get_frame()), 66)

    async def test_frame_empty_signal_on_disconnect(self):
        got = asyncio.get_running_loop().create_future()
        self.iface.on_frame_changed(lambda f: got.done() or got.set_result(f))
        await asyncio.sleep(0.05)
        self.svc.on_frame(b"")
        self.assertEqual(bytes(await asyncio.wait_for(got, 5)), b"")

    async def test_pair_returns_text(self):
        self.assertEqual(await self.iface.call_pair(), "ok")
        self.link.pair_result = "no Clawd found"
        self.assertEqual(await self.iface.call_pair(), "no Clawd found")


if __name__ == "__main__":
    unittest.main()
