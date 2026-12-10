"""Manual check (needs the helper venv + a BLE adapter): scan 8 s for Clawd and
print the bonded Clawd BlueZ knows. Never pairs.

    ~/.local/share/clawd-link/venv/bin/python clawd-link/dev/scan.py
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clawd_link.transport_bleak import BleakTransport, is_clawd_device  # noqa: E402


async def main():
    from bleak import BleakScanner
    print("bonded Clawd:", await BleakTransport().find())
    found = {}

    def cb(dev, adv):
        if is_clawd_device(adv.local_name or dev.name, adv.service_uuids):
            found[dev.address] = (adv.local_name or dev.name, adv.rssi)

    async with BleakScanner(cb):
        await asyncio.sleep(8)
    print("advertising Clawd:", found or "none")


asyncio.run(main())
