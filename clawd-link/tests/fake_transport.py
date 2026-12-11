"""Fake BLE transport and fake clock/sleep for Link tests."""
import asyncio

from clawd_link.link import LinkError


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeSleep:
    """Sleeps block until the test calls tick(); durations are recorded."""

    def __init__(self):
        self.durations = []
        self._pending = []

    async def __call__(self, d):
        fut = asyncio.get_running_loop().create_future()
        self.durations.append(d)
        self._pending.append(fut)
        await fut

    def tick(self):
        pend, self._pending = self._pending, []
        for f in pend:
            if not f.done():
                f.set_result(None)


class FakeTransport:
    def __init__(self, address="AA:BB"):
        self.bonded = address          # None = no bond
        self.connected = False
        self.writes = []               # (char, bytes)
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.removed = []
        self.connect_errors = []       # popped one per connect attempt
        self.write_error = None        # raised by write() once, then cleared
        self.status_bytes = b""
        self.pair_result = "CC:DD"
        self.pair_error = None
        self.cb = None
        self.find_error = None         # raised by find() once
        self.frame_bytes = None        # None = firmware without a frame characteristic
        self.has_command = False       # firmware with the command characteristic
        self.order = []                # 'write:<char>' / 'disconnect'
        self.write_hang = False        # write() never returns
        self.keep_bond = False         # remove_bond does not clear (stale cache)

    async def find(self):
        if self.find_error is not None:
            e, self.find_error = self.find_error, None
            raise e
        return self.bonded

    async def connect(self, address):
        self.connect_calls += 1
        if self.connect_errors:
            e = self.connect_errors.pop(0)
            if e is not None:
                raise e
        self.connected = True

    async def disconnect(self):
        self.disconnect_calls += 1
        self.order.append("disconnect")
        self.connected = False

    async def write(self, char, data):
        if self.write_hang and char == "command":
            await asyncio.Event().wait()
        if self.write_error is not None:
            e, self.write_error = self.write_error, None
            raise e
        if not self.connected:
            raise LinkError("not connected")
        self.writes.append((char, data))
        self.order.append("write:" + char)

    async def read_status(self):
        return self.status_bytes

    async def read_frame(self):
        return self.frame_bytes

    def on_notify(self, cb):
        self.cb = cb

    def notify(self, char, data):
        self.cb(char, data)

    async def pair(self, timeout_s):
        if self.pair_error is not None:
            raise self.pair_error
        self.bonded = self.pair_result
        return self.pair_result

    async def remove_bond(self, address):
        self.removed.append(address)
        if not self.keep_bond:
            self.bonded = None
