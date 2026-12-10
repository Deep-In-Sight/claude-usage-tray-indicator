"""org.clawd.Link1 on the session bus (dbus-fast).

The service owns the D-Bus surface only. The Link calls on_change/on_refresh
(handed to its constructor); the extension calls PushUsage/Pair.
"""
import logging
import time
from typing import Callable, Optional

from dbus_fast import DBusError, Variant
from dbus_fast.service import PropertyAccess, ServiceInterface, dbus_property, method, signal

from . import protocol

BUS_NAME = "org.clawd.Link"
OBJECT_PATH = "/org/clawd/Link"
INTERFACE = "org.clawd.Link1"
_I32_MAX = 2 ** 31 - 1

log = logging.getLogger("clawd_link")


def _i32(v) -> int:
    return -1 if v is None else max(-1, min(_I32_MAX, int(v)))


def status_to_variants(st: dict) -> dict:
    """Link.status (flat dict, None = unknown) -> a{sv} with the documented keys."""
    seen = st.get("last_seen")
    return {
        "link": Variant("s", str(st.get("link", "unpaired"))),
        "last_seen": Variant("x", 0 if seen is None else int(seen)),
        "fw": Variant("s", st.get("fw") or ""),
        "board": Variant("s", st.get("board") or ""),
        "mode": Variant("s", st.get("mode") or ""),
        "power": Variant("s", st.get("power") or ""),
        "battery_pct": Variant("i", _i32(st.get("battery_pct"))),
        "battery_mv": Variant("i", _i32(st.get("battery_mv"))),
        "on_usb": Variant("b", bool(st.get("on_usb", False))),
        "charging": Variant("b", bool(st.get("charging", False))),
        "charged": Variant("b", bool(st.get("charged", False))),
        "last_usage_age_s": Variant("i", _i32(st.get("last_usage_age_s"))),
        "pairing_left_s": Variant("i", _i32(st.get("pairing_left_s") or 0)),
        "away_reason": Variant("s", st.get("away_reason") or ""),
    }


class _Interface(ServiceInterface):
    def __init__(self, svc: "ClawdLinkService"):
        super().__init__(INTERFACE)
        self._svc = svc

    @method()
    async def PushUsage(self, weekly_pct: 'd', weekly_resets: 'x', fable_present: 'b',
                        fable_pct: 'd', fable_resets: 'x', account: 's', age_s: 'u') -> None:
        await self._svc.push_usage(weekly_pct, weekly_resets, fable_present,
                                   fable_pct, fable_resets, account, age_s)

    @method()
    async def Pair(self) -> 's':
        return await self._svc.pair()

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> 'a{sv}':
        return status_to_variants(self._svc.current_status())

    @dbus_property(access=PropertyAccess.READ)
    def Frame(self) -> 'ay':
        return self._svc.current_frame()

    @signal()
    def FrameChanged(self, frame: 'ay') -> 'ay':
        return frame

    @signal()
    def StatusChanged(self, status: 'a{sv}') -> 'a{sv}':
        return status

    @signal()
    def RefreshRequested(self) -> None:
        return None


class ClawdLinkService:
    def __init__(self, link=None, clock: Callable[[], float] = time.time):
        self._link = link
        self._clock = clock
        self._iface = _Interface(self)
        self._started = False

    def attach(self, link) -> None:
        self._link = link

    async def start(self, bus) -> None:
        bus.export(OBJECT_PATH, self._iface)
        await bus.request_name(BUS_NAME)
        self._started = True

    # ---- called by the Link (synchronously, on the loop) -------------------
    def on_change(self, status: dict) -> None:
        if not self._started:
            return
        try:
            v = status_to_variants(status)
            self._iface.StatusChanged(v)
            self._iface.emit_properties_changed({"Status": v})
        except Exception:
            log.exception("emitting StatusChanged failed")

    def on_frame(self, frame: bytes) -> None:
        if not self._started:
            return
        try:
            self._iface.FrameChanged(bytes(frame))
            self._iface.emit_properties_changed({"Frame": bytes(frame)})
        except Exception:
            log.exception("emitting FrameChanged failed")

    def on_refresh(self) -> None:
        if not self._started:
            return
        try:
            self._iface.RefreshRequested()
        except Exception:
            log.exception("emitting RefreshRequested failed")

    # ---- called from D-Bus --------------------------------------------------
    def current_status(self) -> dict:
        return self._link.status if self._link is not None else {"link": "unpaired"}

    def current_frame(self) -> bytes:
        """66 bytes while connected to firmware that sends frames, else empty."""
        return bytes(getattr(self._link, "frame", b"") or b"")

    async def push_usage(self, weekly_pct, weekly_resets, fable_present,
                         fable_pct, fable_resets, account, age_s) -> None:
        if account not in protocol.ACCOUNTS:
            raise DBusError("org.freedesktop.DBus.Error.InvalidArgs",
                            "account must be one of %s" % ", ".join(protocol.ACCOUNTS))
        u = protocol.Usage(float(weekly_pct), int(weekly_resets), bool(fable_present),
                           float(fable_pct), int(fable_resets), account, int(age_s))
        # the numbers were read age_s seconds ago
        await self._link.push_usage(u, self._clock() - age_s)

    async def pair(self) -> str:
        return await self._link.pair()
