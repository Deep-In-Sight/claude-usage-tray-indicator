"""Real transport: bleak (GATT) + BlueZ D-Bus (bond lookup, pairing agent).

Importable without bleak/dbus-fast (they are imported lazily) so that
map_error / is_clawd_device can be unit-tested anywhere.
"""
import asyncio
import logging
from typing import Callable, Iterable, Optional

from . import protocol
from .link import AuthError, LinkError

log = logging.getLogger("clawd_link")

NAME_PREFIX = "Clawd-"
SERVICE = protocol.UUIDS["service"]
AGENT_PATH = "/org/clawd/Agent"
CONNECT_TIMEOUT_S = 15.0
IO_TIMEOUT_S = 10.0
# ATT: insufficient authentication / authorization / encryption
_ATT_AUTH = {0x05, 0x08, 0x0F}
_AUTH_DBUS = ("org.bluez.Error.AuthenticationFailed", "org.bluez.Error.AuthenticationRejected")


def is_clawd_device(name: Optional[str], service_uuids: Optional[Iterable[str]]) -> bool:
    if name and name.startswith(NAME_PREFIX):
        return True
    return SERVICE in {u.lower() for u in (service_uuids or [])}


def map_error(exc: BaseException) -> Exception:
    """bleak / BlueZ / asyncio errors -> AuthError (stale or missing bond) or LinkError."""
    if isinstance(exc, (AuthError, LinkError)):
        return exc
    dbus_name = getattr(exc, "dbus_error", None)
    if isinstance(dbus_name, str):
        details = str(getattr(exc, "dbus_error_details", "") or "")
        if dbus_name in _AUTH_DBUS:
            return AuthError(dbus_name)
        for code in _ATT_AUTH:
            if "att error: 0x%02x" % code in details.lower():
                return AuthError("%s: %s" % (dbus_name, details))
    code = getattr(exc, "code", None)
    if isinstance(code, int) and not isinstance(code, bool) and code in _ATT_AUTH:
        return AuthError("ATT error 0x%02x" % code)
    return LinkError(str(exc) or exc.__class__.__name__)


class BleakTransport:
    """Implements the Transport interface used by Link."""

    def __init__(self):
        self._client = None
        self._cb: Optional[Callable[[str, bytes], None]] = None
        self._sysbus = None
        self._has_frame = False
        self.has_command = False

    # ---- BlueZ helpers -----------------------------------------------------
    async def _system_bus(self):
        if self._sysbus is None or not self._sysbus.connected:
            from dbus_fast import BusType
            from dbus_fast.aio import MessageBus
            self._sysbus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        return self._sysbus

    async def _managed_objects(self) -> dict:
        bus = await self._system_bus()
        intro = await bus.introspect("org.bluez", "/")
        om = bus.get_proxy_object("org.bluez", "/", intro).get_interface(
            "org.freedesktop.DBus.ObjectManager")
        return await om.call_get_managed_objects()

    @staticmethod
    def _prop(props: dict, key: str, default=None):
        v = props.get(key)
        return default if v is None else v.value

    async def find(self) -> Optional[str]:
        """Address of a bonded (Paired=true) Clawd, or None."""
        try:
            objs = await self._managed_objects()
        except Exception as e:
            raise map_error(e)
        for _path, ifaces in objs.items():
            dev = ifaces.get("org.bluez.Device1")
            if not dev or not self._prop(dev, "Paired", False):
                continue
            if is_clawd_device(self._prop(dev, "Name"), self._prop(dev, "UUIDs", [])):
                return self._prop(dev, "Address")
        return None

    # ---- connection --------------------------------------------------------
    def on_notify(self, cb: Callable[[str, bytes], None]) -> None:
        self._cb = cb

    def _handler(self, char: str):
        def h(_sender, data: bytearray):
            if self._cb is not None:
                try:
                    self._cb(char, bytes(data))
                except Exception:
                    log.exception("notify handler failed")
        return h

    async def connect(self, address: str) -> None:
        from bleak import BleakClient
        client = BleakClient(address, timeout=CONNECT_TIMEOUT_S)
        try:
            await client.connect()
            await client.start_notify(protocol.UUIDS["status"], self._handler("status"))
            await client.start_notify(protocol.UUIDS["request"], self._handler("request"))
            # Old firmware has no frame characteristic: skip it, nothing else changes.
            if client.services.get_characteristic(protocol.UUIDS["frame"]) is not None:
                await client.start_notify(protocol.UUIDS["frame"], self._handler("frame"))
                self._has_frame = True
            self.has_command = (client.services.get_characteristic(
                protocol.UUIDS["command"]) is not None)
        except BaseException as e:
            try:
                await client.disconnect()
            except Exception:
                pass
            if isinstance(e, (asyncio.CancelledError, KeyboardInterrupt)):
                raise
            raise map_error(e)
        self._client = client

    async def disconnect(self) -> None:
        c, self._client = self._client, None
        self._has_frame = False
        self.has_command = False
        if c is not None:
            await c.disconnect()

    async def write(self, char: str, data: bytes) -> None:
        if self._client is None or not self._client.is_connected:
            raise LinkError("not connected")
        try:
            await asyncio.wait_for(
                self._client.write_gatt_char(protocol.UUIDS[char], data, response=True),
                IO_TIMEOUT_S)
        except Exception as e:
            raise map_error(e)

    async def read_status(self) -> bytes:
        if self._client is None or not self._client.is_connected:
            raise LinkError("not connected")
        try:
            return bytes(await asyncio.wait_for(
                self._client.read_gatt_char(protocol.UUIDS["status"]), IO_TIMEOUT_S))
        except Exception as e:
            raise map_error(e)

    async def read_frame(self) -> Optional[bytes]:
        """The current LED frame, or None when the firmware has no frame
        characteristic."""
        if self._client is None or not self._client.is_connected:
            raise LinkError("not connected")
        if not self._has_frame:
            return None
        try:
            return bytes(await asyncio.wait_for(
                self._client.read_gatt_char(protocol.UUIDS["frame"]), IO_TIMEOUT_S))
        except Exception as e:
            raise map_error(e)

    # ---- pairing -----------------------------------------------------------
    async def pair(self, timeout_s: float) -> str:
        """Scan for Clawd (service UUID / name prefix), pair Just Works with
        our own NoInputNoOutput agent, trust it. Returns the address."""
        from bleak import BleakClient, BleakScanner

        def match(dev, adv):
            return is_clawd_device(adv.local_name or dev.name, adv.service_uuids)

        dev = await BleakScanner.find_device_by_filter(match, timeout=timeout_s)
        if dev is None:
            raise LinkError("no Clawd found; open its pairing window (hold the head 6 s)")
        bus = await self._system_bus()
        agent = await _register_agent(bus)
        client = BleakClient(dev, timeout=CONNECT_TIMEOUT_S)
        try:
            await client.connect()
            await client.pair()
            await self._trust(dev.address)
        except Exception as e:
            raise map_error(e)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
            await _unregister_agent(bus, agent)
        return dev.address

    async def _trust(self, address: str) -> None:
        from dbus_fast import Variant
        bus = await self._system_bus()
        for path, ifaces in (await self._managed_objects()).items():
            dev = ifaces.get("org.bluez.Device1")
            if dev and self._prop(dev, "Address") == address:
                intro = await bus.introspect("org.bluez", path)
                props = bus.get_proxy_object("org.bluez", path, intro).get_interface(
                    "org.freedesktop.DBus.Properties")
                await props.call_set("org.bluez.Device1", "Trusted", Variant("b", True))
                return

    async def remove_bond(self, address: str) -> None:
        """Forget the device in BlueZ (stale bond after Clawd re-paired)."""
        bus = await self._system_bus()
        for path, ifaces in (await self._managed_objects()).items():
            dev = ifaces.get("org.bluez.Device1")
            if dev and self._prop(dev, "Address") == address:
                adapter = self._prop(dev, "Adapter")
                intro = await bus.introspect("org.bluez", adapter)
                a = bus.get_proxy_object("org.bluez", adapter, intro).get_interface(
                    "org.bluez.Adapter1")
                await a.call_remove_device(path)
                return


# ---- NoInputNoOutput agent (own, not the default agent) -----------------------
def _make_agent():
    from dbus_fast import DBusError
    from dbus_fast.service import ServiceInterface, method

    class Agent(ServiceInterface):
        def __init__(self):
            super().__init__("org.bluez.Agent1")

        @method()
        def Release(self) -> None:
            pass

        @method()
        def Cancel(self) -> None:
            pass

        @method()
        def RequestAuthorization(self, device: 'o') -> None:
            pass                              # Just Works: accept

        @method()
        def AuthorizeService(self, device: 'o', uuid: 's') -> None:
            pass

        @method()
        def RequestConfirmation(self, device: 'o', passkey: 'u') -> None:
            pass                              # numeric comparison never shown

        @method()
        def RequestPinCode(self, device: 'o') -> 's':
            raise DBusError("org.bluez.Error.Rejected", "no PIN entry")

        @method()
        def RequestPasskey(self, device: 'o') -> 'u':
            raise DBusError("org.bluez.Error.Rejected", "no passkey entry")

    return Agent()


async def _register_agent(bus):
    agent = _make_agent()
    bus.export(AGENT_PATH, agent)
    intro = await bus.introspect("org.bluez", "/org/bluez")
    mgr = bus.get_proxy_object("org.bluez", "/org/bluez", intro).get_interface(
        "org.bluez.AgentManager1")
    await mgr.call_register_agent(AGENT_PATH, "NoInputNoOutput")
    return agent


async def _unregister_agent(bus, agent):
    try:
        intro = await bus.introspect("org.bluez", "/org/bluez")
        mgr = bus.get_proxy_object("org.bluez", "/org/bluez", intro).get_interface(
            "org.bluez.AgentManager1")
        await mgr.call_unregister_agent(AGENT_PATH)
    except Exception:
        pass
    bus.unexport(AGENT_PATH, agent)
