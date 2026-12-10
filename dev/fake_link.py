"""Preview only: a stand-in clawd-link helper with a fixed Status.

Owns org.clawd.Link on the session bus (the preview shell's private one when
started through PREVIEW_HELPER) so dev/preview_shell.sh can render the Clawd
block in each state without Bluetooth or a Clawd:

    PREVIEW_HELPER="$HOME/.local/share/clawd-link/venv/bin/python dev/fake_link.py connected" \
        dev/preview_shell.sh dev/out/clawd-connected.png

States: connected | pairing (connected, pairing window open) | away (no reason) | asleep |
standalone | setup | restarting | out_of_reach | unpaired | pairing_first | connecting. PushUsage calls are printed.
The connected state serves a sample LED frame (45 % / 9 % used, white eyes, dim
desk brightness) through the Frame property; set FAKE_NO_FRAME=1 to behave like
old firmware without the characteristic (Frame stays empty).
"""
import asyncio
import os
import sys
import time

from dbus_fast import Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method, signal

STATES = {
    "connected": dict(link="connected", battery_pct=82, on_usb=False, last_usage_age_s=120),
    "away": dict(link="away", battery_pct=78, on_usb=False, last_usage_age_s=-1,
                 last_seen=int(time.time()) - 25 * 60),
    "asleep": dict(link="away", away_reason="asleep", battery_pct=78, on_usb=False,
                   last_usage_age_s=-1, last_seen=int(time.time()) - 25 * 60),
    "standalone": dict(link="away", away_reason="standalone", battery_pct=78, on_usb=False,
                       last_usage_age_s=-1, last_seen=int(time.time()) - 5 * 60),
    "setup": dict(link="away", away_reason="setup", battery_pct=78, on_usb=False,
                  last_usage_age_s=-1, last_seen=int(time.time()) - 2 * 60),
    "restarting": dict(link="away", away_reason="restarting", battery_pct=78, on_usb=False,
                       last_usage_age_s=-1, last_seen=int(time.time()) - 20),
    "out_of_reach": dict(link="away", away_reason="out_of_reach", battery_pct=78, on_usb=False,
                         last_usage_age_s=-1, last_seen=int(time.time()) - 3 * 3600),
    "pairing": dict(link="connected", battery_pct=82, on_usb=False, last_usage_age_s=180,
                    pairing_left_s=102),
    "pairing_first": dict(link="pairing", battery_pct=-1, on_usb=False, last_usage_age_s=-1, last_seen=0),
    "connecting": dict(link="connecting", battery_pct=-1, on_usb=False, last_usage_age_s=-1, last_seen=0),
    "unpaired": dict(link="unpaired", battery_pct=-1, on_usb=False, last_usage_age_s=-1),
}


def sample_frame(eyes=(255, 255, 255)):
    """66 bytes, full-scale colours as the firmware sends them: top bar 45 %
    (4 full + 5th at 50 %), bottom bar 9 % (1st segment at 90 %)."""
    green = (87, 227, 137)
    leds = [eyes, eyes]
    for level in [1, 1, 1, 1, 0.5] + [0] * 5:
        leds.append(tuple(c * level for c in green))
    for level in [0.9] + [0] * 9:
        leds.append(tuple(c * level for c in green))
    return bytes(int(c + 0.5) for led in leds for c in led)


def status(name):
    st = STATES[name]
    return {
        "link": Variant("s", st["link"]),
        "last_seen": Variant("x", st.get("last_seen", int(time.time()))),
        "fw": Variant("s", "1.0.0"), "board": Variant("s", "lowcost"),
        "mode": Variant("s", "ble"), "power": Variant("s", "awake"),
        "battery_pct": Variant("i", st["battery_pct"]), "battery_mv": Variant("i", -1),
        "on_usb": Variant("b", st["on_usb"]), "charging": Variant("b", False),
        "charged": Variant("b", False), "last_usage_age_s": Variant("i", st["last_usage_age_s"]),
        "pairing_left_s": Variant("i", st.get("pairing_left_s", 0)),
        "away_reason": Variant("s", st.get("away_reason", "")),
    }


class Fake(ServiceInterface):
    def __init__(self, name):
        super().__init__("org.clawd.Link1")
        self._name = name

    @method()
    def PushUsage(self, weekly_pct: 'd', weekly_resets: 'x', fable_present: 'b',
                  fable_pct: 'd', fable_resets: 'x', account: 's', age_s: 'u') -> None:
        print("PushUsage", weekly_pct, weekly_resets, fable_present, fable_pct, fable_resets,
              account, age_s, flush=True)

    @method()
    def Pair(self) -> 's':
        return "fake helper: no pairing"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> 'a{sv}':
        return status(self._name)

    @dbus_property(access=PropertyAccess.READ)
    def Frame(self) -> 'ay':
        if self._name not in ("connected", "pairing") or os.environ.get("FAKE_NO_FRAME"):
            return b""
        return sample_frame((192, 97, 203) if self._name == "pairing" else (255, 255, 255))

    @signal()
    def FrameChanged(self, frame: 'ay') -> 'ay':
        return frame

    @signal()
    def StatusChanged(self, st: 'a{sv}') -> 'a{sv}':
        return st

    @signal()
    def RefreshRequested(self) -> None:
        return None


async def main():
    bus = await MessageBus().connect()
    bus.export("/org/clawd/Link", Fake(sys.argv[1] if len(sys.argv) > 1 else "connected"))
    await bus.request_name("org.clawd.Link")
    await asyncio.Event().wait()


asyncio.run(main())
