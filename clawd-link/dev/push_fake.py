"""Manual check: call org.clawd.Link1 on the session bus like the extension does.

    ~/.local/share/clawd-link/venv/bin/python clawd-link/dev/push_fake.py [weekly_pct] [age_s]
"""
import asyncio
import sys

from dbus_fast.aio import MessageBus


async def main():
    pct = float(sys.argv[1]) if len(sys.argv) > 1 else 42.0
    age = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    bus = await MessageBus().connect()
    intro = await bus.introspect("org.clawd.Link", "/org/clawd/Link")
    iface = bus.get_proxy_object("org.clawd.Link", "/org/clawd/Link", intro).get_interface(
        "org.clawd.Link1")
    print("status before:", {k: v.value for k, v in (await iface.get_status()).items()})
    await iface.call_push_usage(pct, 1800000000, True, pct / 2, 1800000000, "ok", age)
    print("PushUsage(%.1f%%, age %d s) sent" % (pct, age))
    print("status after:", {k: v.value for k, v in (await iface.get_status()).items()})


asyncio.run(main())
