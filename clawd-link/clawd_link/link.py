"""Link state machine over an abstract transport. Stdlib only; no bleak here.

States: unpaired, pairing, away, connecting, connected, paused.
"""
import asyncio
import dataclasses
import logging
from typing import Awaitable, Callable, Optional

from . import protocol

RETRY_S = 5.0
BACKOFF_MAX_S = 30.0
COMMAND_TIMEOUT_S = 2.0
CMD_SLEEP = b"\x01"
KEEPALIVE_S = 30.0
PAIR_WINDOW_S = 120.0
RESTART_GRACE_S = 60.0
# status.bye_reason -> Status "away_reason" once the link is gone
BYE_REASONS = {1: "asleep", 2: "standalone", 3: "setup", 4: "restarting"}

log = logging.getLogger("clawd_link")


class AuthError(Exception):
    """Connect/write rejected because the bond is missing or stale."""


class LinkError(Exception):
    """Transport-level failure (out of range, dropped, timeout)."""


class Link:
    def __init__(self, transport, clock: Callable[[], float],
                 on_change: Callable[[dict], None], on_refresh: Callable[[], None],
                 sleep: Callable[[float], Awaitable] = asyncio.sleep,
                 on_frame: Optional[Callable[[bytes], None]] = None):
        self._t = transport
        self._clock = clock
        self._on_change = on_change
        self._on_refresh = on_refresh
        self._sleep = sleep
        self._on_frame = on_frame
        self.frame: bytes = b""                  # latest LED frame, empty when unknown
        self.status: dict = {"link": "unpaired", "last_seen": None, "away_reason": ""}
        self._restart_timer: Optional[asyncio.Task] = None
        self._cache: Optional[tuple] = None      # (Usage, measured_at)
        self._lock = asyncio.Lock()
        self._runnable = asyncio.Event()         # cleared while paused / pairing
        self._runnable.set()
        self._kick = asyncio.Event()             # wakes naps early
        self._down = asyncio.Event()             # connection lost / pause requested
        self._up = False                         # transport believed connected
        self._address: Optional[str] = None
        self._paused = False
        self._acked_sleep = False   # sleep command acked: Clawd closes the link itself
        self._backoff = RETRY_S
        self._pairing = False
        transport.on_notify(self._notify)

    # ---- status helpers -------------------------------------------------
    def _emit(self):
        self._on_change(dict(self.status))

    def _set_link(self, state: str):
        prev = self.status.get("link")
        if prev != state:
            self.status["link"] = state
            if state != "connected":
                self._set_frame(b"")
            self._set_away_reason(prev, state)
            self._emit()

    def _set_away_reason(self, prev: Optional[str], state: str):
        """Why Clawd is not connected: "" while connected / unpaired / pairing /
        paused; after losing a connection the last goodbye, else out_of_reach."""
        if state in ("connected", "unpaired", "pairing", "paused"):
            self._cancel_restart_timer()
            self.status["away_reason"] = ""
        elif prev == "connected":
            reason = BYE_REASONS.get(self.status.get("bye_reason") or 0, "out_of_reach")
            self.status["away_reason"] = reason
            if reason == "restarting":
                self._cancel_restart_timer()
                self._restart_timer = asyncio.ensure_future(self._restart_expiry())

    def _cancel_restart_timer(self):
        t, self._restart_timer = self._restart_timer, None
        if t is not None and t is not asyncio.current_task():
            t.cancel()

    async def _restart_expiry(self):
        """Restarting turns into out_of_reach after RESTART_GRACE_S without a reconnect."""
        await self._sleep(RESTART_GRACE_S)
        if self.status.get("away_reason") == "restarting":
            self.status["away_reason"] = "out_of_reach"
            self._emit()

    def _set_frame(self, frame: bytes):
        if frame != self.frame:
            self.frame = frame
            if self._on_frame is not None:
                self._on_frame(frame)

    def _apply_frame(self, raw: Optional[bytes]):
        """raw None = the firmware has no frame characteristic (old firmware)."""
        if raw is None:
            return
        try:
            self._set_frame(protocol.decode_frame(raw))
        except ValueError:
            pass

    def _seen(self):
        self.status["last_seen"] = self._clock()

    def _apply_status(self, raw: bytes) -> bool:
        try:
            st = protocol.decode_status(raw)
        except ValueError:
            return False
        self.status.update(dataclasses.asdict(st))
        self._seen()
        if st.bye_reason and self.status.get("link") == "connected" and not self._paused:
            # Clawd said goodbye and is about to drop BLE: show why now, not at
            # the next failed keepalive; _watch sees _down and drops the link
            self._down.set()
            self._set_link("away")
            return True
        self._emit()
        return True

    def _notify(self, char: str, data: bytes):
        if char == "status":
            self._apply_status(data)
        elif char == "frame":
            if self.status.get("link") == "connected":
                self._apply_frame(data)
        elif char == "request":
            if protocol.is_refresh_request(data):
                self._on_refresh()

    # ---- helpers --------------------------------------------------------
    async def _nap(self, seconds: float, extra: Optional[asyncio.Event] = None):
        """Sleep via the injected sleep, but wake early on kick (or extra)."""
        self._kick.clear()
        waiters = [asyncio.ensure_future(self._sleep(seconds)),
                   asyncio.ensure_future(self._kick.wait())]
        if extra is not None:
            waiters.append(asyncio.ensure_future(extra.wait()))
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for w in waiters:
                w.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)

    async def _drop(self):
        if self._up:
            self._up = False
            try:
                await self._t.disconnect()
            except Exception:
                pass

    async def _say_sleep(self) -> bool:
        """Tell Clawd the PC is locking (command 1) before we drop; best effort."""
        if not self._up or not getattr(self._t, "has_command", False):
            return False
        try:
            await asyncio.wait_for(self._t.write("command", CMD_SLEEP), COMMAND_TIMEOUT_S)
            return True
        except Exception as e:
            log.info("sleep command not delivered: %r", e)
            return False

    async def _drop_acked(self):
        """Clean up the stale transport after Clawd closed the link on its own."""
        if self._acked_sleep:
            self._acked_sleep = False
            await self._drop()

    async def _fail(self, exc: Exception):
        """A connect/write/read failed. Auth: forget the bond; else: away."""
        self._down.set()
        await self._drop()
        if isinstance(exc, AuthError):
            addr = self._address
            if addr is not None:
                try:
                    await self._t.remove_bond(addr)
                except Exception:
                    pass
            self._address = None
            self._set_link("unpaired")
        elif not self._paused:
            self._set_link("away")

    def _usage_with_age(self):
        u, measured_at = self._cache
        age = max(0, int(self._clock() - measured_at))
        return dataclasses.replace(u, age_s=age)

    # ---- public API -----------------------------------------------------
    async def push_usage(self, u: protocol.Usage, measured_at: float) -> None:
        self._cache = (u, measured_at)
        async with self._lock:
            if self.status["link"] != "connected" or not self._up:
                return
            try:
                await self._t.write("usage", protocol.encode_usage(self._usage_with_age()))
                self._seen()
            except Exception as e:
                await self._fail(e)

    async def pause(self) -> None:
        self._paused = True
        self._runnable.clear()
        self._down.set()
        self._kick.set()
        async with self._lock:
            acked = await self._say_sleep()
            slept = acked or (self.status.get("bye_reason") == 1
                              and self.status.get("link") == "connected")
            if acked:
                self._acked_sleep = True    # Clawd's sleep ends the link: no disconnect from here
            else:
                await self._drop()
        self._set_link("paused")
        if slept:
            # Clawd is asleep: keep saying so across the pause and the resume
            # until it reconnects (connected clears it)
            self.status["away_reason"] = "asleep"
            self._emit()

    async def resume(self) -> None:
        if not self._paused:
            return
        self._paused = False
        self._backoff = RETRY_S
        async with self._lock:
            await self._drop_acked()
        if self._pairing:
            return
        self._set_link("away")
        self._runnable.set()
        self._kick.set()

    async def pair(self) -> str:
        if self._pairing:
            return "pairing already in progress"
        self._pairing = True
        self._runnable.clear()
        self._down.set()
        self._kick.set()
        try:
            async with self._lock:
                await self._drop()
            self._set_link("pairing")
            try:
                self._address = await self._t.pair(PAIR_WINDOW_S)
            except Exception as e:
                self._set_link("unpaired" if not self._address else "away")
                return str(e) or e.__class__.__name__
            self._set_link("away")
            return "ok"
        finally:
            self._pairing = False
            if not self._paused:
                self._runnable.set()
            self._kick.set()

    async def run(self) -> None:
        self._backoff = RETRY_S
        try:
            while True:
                try:
                    await self._cycle()
                except Exception as e:      # transport bug / unmapped error
                    log.exception("link cycle failed: %r", e)
                    await self._fail(LinkError(repr(e)))
                    await self._nap_backoff()
        finally:
            # cancelled (or crashed): never leave the BLE link up
            self._cancel_restart_timer()
            async with self._lock:
                await self._drop()

    async def _nap_backoff(self):
        d = self._backoff
        self._backoff = min(BACKOFF_MAX_S, d * 2)
        await self._nap(d)

    async def _cycle(self):
        await self._runnable.wait()
        addr = await self._t.find()
        if self._paused or self._pairing:
            return
        if addr is None:
            self._address = None
            self._set_link("unpaired")
            await self._nap(RETRY_S)
            return
        self._address = addr
        self._set_link("connecting")
        self._down.clear()
        try:
            await self._t.connect(addr)
        except AuthError as e:
            await self._fail(e)
            await self._nap(RETRY_S)        # bounded even if remove_bond fails
            return
        except LinkError:
            if not self._paused:
                self._set_link("away")
            await self._nap_backoff()
            return
        self._up = True
        if self._paused or self._pairing:
            if self._paused and await self._say_sleep():
                # lock arrived while connecting: Clawd still has to sleep, and
                # its sleep ends the link
                self._acked_sleep = True
                self.status["away_reason"] = "asleep"
                self._emit()
                return
            await self._drop()
            return
        if not await self._greet():
            if self.status["link"] == "unpaired":
                await self._nap(RETRY_S)
            else:
                await self._nap_backoff()
            return
        self._backoff = RETRY_S
        await self._watch()
        async with self._lock:
            if not self._acked_sleep:
                await self._drop()
        if self._runnable.is_set() and self.status["link"] == "away":
            await self._nap(RETRY_S)

    async def _greet(self) -> bool:
        """time, cached usage (age grown), then status. Holds the lock so a
        concurrent push_usage lands after 'connected' is set. True only if
        the link ended up connected."""
        async with self._lock:
            try:
                await self._t.write("time", protocol.encode_time(int(self._clock())))
                if self._cache is not None:
                    await self._t.write("usage", protocol.encode_usage(self._usage_with_age()))
                raw = await self._t.read_status()
                frame = await self._t.read_frame()
            except Exception as e:
                await self._fail(e)
                return False
            self._seen()
            self.status["link"] = "connected"
            self._set_away_reason("away", "connected")
            self._apply_status(raw) or self._emit()
            self._apply_frame(frame)
            return True

    async def _watch(self):
        """Stay connected; periodically read status as a liveness probe."""
        while not self._down.is_set():
            await self._nap(KEEPALIVE_S, extra=self._down)
            if self._down.is_set():
                break
            if self._kick.is_set():
                continue
            async with self._lock:
                if self.status["link"] != "connected" or not self._up:
                    break
                try:
                    raw = await self._t.read_status()
                except Exception as e:
                    await self._fail(e)
                    break
                self._apply_status(raw)
