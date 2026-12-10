"""Error mapping of the bleak transport; needs no bleak (duck-typed)."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clawd_link.link import AuthError, LinkError  # noqa: E402
from clawd_link.transport_bleak import map_error, is_clawd_device  # noqa: E402
from clawd_link import protocol  # noqa: E402


class DBusErr(Exception):
    def __init__(self, name, details=None):
        super().__init__(name, *([details] if details else []))
        self.dbus_error = name
        self.dbus_error_details = details


class ProtoErr(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class MapErrorTest(unittest.TestCase):
    def test_authentication_failed_is_auth(self):
        self.assertIsInstance(map_error(DBusErr("org.bluez.Error.AuthenticationFailed")), AuthError)

    def test_att_insufficient_auth_in_details(self):
        e = DBusErr("org.bluez.Error.Failed", "ATT error: 0x05 (Insufficient Authentication)")
        self.assertIsInstance(map_error(e), AuthError)

    def test_att_insufficient_encryption_code(self):
        self.assertIsInstance(map_error(ProtoErr(0x0F)), AuthError)
        self.assertIsInstance(map_error(ProtoErr(0x05)), AuthError)

    def test_other_att_error_is_link_error(self):
        self.assertNotIsInstance(map_error(ProtoErr(0x0E)), AuthError)
        self.assertIsInstance(map_error(ProtoErr(0x0E)), LinkError)

    def test_timeout_and_os_errors_are_link_errors(self):
        self.assertIsInstance(map_error(asyncio.TimeoutError()), LinkError)
        self.assertIsInstance(map_error(OSError("x")), LinkError)
        self.assertIsInstance(map_error(DBusErr("org.bluez.Error.NotReady")), LinkError)

    def test_already_mapped_passes_through(self):
        e = AuthError("x")
        self.assertIs(map_error(e), e)


class IsClawdTest(unittest.TestCase):
    def test_by_service_uuid(self):
        self.assertTrue(is_clawd_device(None, [protocol.UUIDS["service"]]))

    def test_by_name_prefix(self):
        self.assertTrue(is_clawd_device("Clawd-DBC8", []))

    def test_other(self):
        self.assertFalse(is_clawd_device("Mouse", ["0000180f-0000-1000-8000-00805f9b34fb"]))
        self.assertFalse(is_clawd_device(None, []))


if __name__ == "__main__":
    unittest.main()
