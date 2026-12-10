"""Pause the BLE link while the screen is locked or the machine sleeps."""
import asyncio
import logging
from typing import Callable, Optional

log = logging.getLogger("clawd_link")

SCREENSAVER = "org.gnome.ScreenSaver"
LOGIND = "org.freedesktop.login1.Manager"


class SessionState:
    """Combines the two signals: 'locked' while either is active; fires
    on_lock / on_unlock only on transitions."""

    def __init__(self, on_lock: Callable, on_unlock: Callable):
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._locked = False
        self._sleeping = False
        self._active = False

    def screensaver(self, active: bool) -> None:
        self._locked = bool(active)
        self._update()

    def sleep(self, preparing: bool) -> None:
        self._sleeping = bool(preparing)
        self._update()

    def _update(self) -> None:
        now = self._locked or self._sleeping
        if now == self._active:
            return
        self._active = now
        res = (self._on_lock if now else self._on_unlock)()
        if asyncio.iscoroutine(res):
            task = asyncio.ensure_future(res)
            task.add_done_callback(_log_failure)


def _log_failure(task):
    if not task.cancelled() and task.exception() is not None:
        log.error("session callback failed", exc_info=task.exception())


async def _subscribe(bus, interface: str, member: str, handler: Callable):
    from dbus_fast import Message, MessageType

    rule = "type='signal',interface='%s',member='%s'" % (interface, member)

    def on_message(msg):
        if (msg.message_type == MessageType.SIGNAL and msg.interface == interface
                and msg.member == member and msg.body):
            try:
                handler(bool(msg.body[0]))
            except Exception:
                log.exception("%s handler failed", member)
        return False

    bus.add_message_handler(on_message)
    await bus.call(Message(destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                           interface="org.freedesktop.DBus", member="AddMatch",
                           signature="s", body=[rule]))


async def watch(bus, on_lock: Callable, on_unlock: Callable, system_bus=None):
    """bus = session bus (ScreenSaver.ActiveChanged). system_bus = logind bus;
    connected here when not given. Returns the SessionState."""
    state = SessionState(on_lock, on_unlock)
    await _subscribe(bus, SCREENSAVER, "ActiveChanged", state.screensaver)
    try:
        if system_bus is None:
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus
            system_bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        await _subscribe(system_bus, LOGIND, "PrepareForSleep", state.sleep)
    except Exception:
        log.exception("cannot watch logind PrepareForSleep")
    return state
