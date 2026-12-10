"""clawd-link: BLE helper for Clawd. systemd user service entry point."""
import asyncio
import logging
import signal
import sys
import time

from dbus_fast.aio import MessageBus

from . import session_watch
from .link import Link
from .service import ClawdLinkService
from .transport_bleak import BleakTransport

log = logging.getLogger("clawd_link")


async def amain() -> int:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    bus = await MessageBus().connect()
    svc = ClawdLinkService(clock=time.time)
    link = Link(BleakTransport(), time.time, svc.on_change, svc.on_refresh,
                on_frame=svc.on_frame)
    svc.attach(link)
    await svc.start(bus)
    await session_watch.watch(bus, link.pause, link.resume)
    log.info("clawd-link running on %s", "org.clawd.Link")

    runner = asyncio.create_task(link.run())
    waiter = asyncio.create_task(stop.wait())
    await asyncio.wait({runner, waiter}, return_when=asyncio.FIRST_COMPLETED)
    rc = 0
    if runner.done() and not runner.cancelled():
        log.error("link loop ended: %r", runner.exception())
        rc = 1
    runner.cancel()
    await asyncio.gather(runner, return_exceptions=True)   # Link.run disconnects on cancel
    bus.disconnect()
    return rc


def main() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(name)s: %(message)s")
    sys.exit(asyncio.run(amain()))


if __name__ == "__main__":
    main()
