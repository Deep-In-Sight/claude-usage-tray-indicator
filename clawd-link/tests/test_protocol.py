import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from clawd_link import protocol as p  # noqa: E402

JSON_PATH = os.path.join(ROOT, "clawd_gatt.json")
FALLBACK_REPOS = ["/home/linh/clawd/.claude/worktrees/firmware", "/home/linh/clawd"]

with open(JSON_PATH) as f:
    SPEC = json.load(f)

ACCOUNTS = ["ok", "signed_out", "unreachable"]


def usage_from_vector(v):
    u = v["usage"]
    return p.Usage(
        weekly_pct=u["weekly_x10"] / 10.0,
        weekly_resets=u["weekly_resets"],
        fable_present=u["fable_present"],
        fable_pct=u["fable_x10"] / 10.0,
        fable_resets=u["fable_resets"],
        account=ACCOUNTS[u["account"]],
        age_s=u["age_s"],
    )


class ProtocolTests(unittest.TestCase):
    def test_uuids(self):
        self.assertEqual(set(p.UUIDS), {"service", "usage", "status", "request", "time", "frame", "command"})
        self.assertEqual(p.UUIDS["service"], SPEC["service"])
        for k, c in SPEC["characteristics"].items():
            self.assertEqual(p.UUIDS[k], c["uuid"])

    def test_vectors_roundtrip(self):
        for v in SPEC["vectors"]:
            with self.subTest(v["name"]):
                raw = bytes.fromhex(v["usage_hex"])
                self.assertEqual(len(raw), 18)
                # encode -> bytes
                if "weekly_pct_input" in v:
                    u = usage_from_vector(v)
                    u = p.Usage(**{**u.__dict__, "weekly_pct": v["weekly_pct_input"]})
                else:
                    u = usage_from_vector(v)
                self.assertEqual(p.encode_usage(u), raw)
                # bytes -> decode
                d = p.decode_usage(raw)
                expect = usage_from_vector(v)
                if "weekly_pct_input" in v:
                    self.assertEqual(round(d.weekly_pct * 10), 65535)
                else:
                    self.assertEqual(d, expect)
                self.assertEqual(p.encode_usage(d), raw)

    def test_status_vectors(self):
        for v in SPEC["status_vectors"]:
            with self.subTest(v["name"]):
                raw = bytes.fromhex(v["status_hex"])
                s = p.decode_status(raw)
                e = v["status"]
                self.assertEqual(s.fw, "%d.%d.%d" % tuple(e["fw"]))
                self.assertEqual(s.board, p.BOARDS[e["board"]])
                self.assertEqual(s.mode, p.MODES[e["mode"]])
                self.assertEqual(s.power, p.POWERS[e["power"]])
                self.assertEqual(s.on_usb, e["on_usb"])
                self.assertEqual(s.charging, e["charging"])
                self.assertEqual(s.charged, e["charged"])
                self.assertEqual(s.pairing_left_s, e.get("pairing_left_s", 0))
                self.assertEqual(s.bye_reason, e.get("bye_reason", 0))
                self.assertEqual(len(raw), 18 if e.get("bye_reason") else
                                 17 if e.get("pairing_left_s") else 15)
                self.assertEqual(p.encode_status(s), raw)

    def test_rounding_table(self):
        for r in SPEC["rounding"]:
            with self.subTest(r["pct"]):
                self.assertEqual(p.pct_to_x10(r["pct"]), r["x10"])

    def test_encode_percent_over_100(self):
        u = p.Usage(7000.0, 1, True, 104.26, 2, "ok", 0)
        b = p.encode_usage(u)
        self.assertEqual(int.from_bytes(b[2:4], "little"), 65535)
        self.assertEqual(int.from_bytes(b[8:10], "little"), 1043)

    def test_rounding_not_bankers(self):
        # Python round(0.25*10)=2 would differ for x.5 cases; spec is floor(x*10+0.5)
        self.assertEqual(p.pct_to_x10(0.25), 3)
        self.assertEqual(p.pct_to_x10(0.05), 1)
        self.assertEqual(p.pct_to_x10(float("nan")), 0)

    def test_status_accepts_15_17_18_bytes(self):
        base = bytes.fromhex("01010203000100500f0f0078000000")
        self.assertEqual(p.decode_status(base).bye_reason, 0)
        self.assertEqual(p.decode_status(base + b"\x78\x00").pairing_left_s, 120)
        s = p.decode_status(base + b"\x00\x00\x04")
        self.assertEqual((s.pairing_left_s, s.bye_reason), (0, 4))
        for bad in (base[:14], base + b"\0", base + bytes(4)):
            with self.assertRaises(ValueError):
                p.decode_status(bad)

    def test_status_unknown_battery(self):
        s = p.decode_status(bytes.fromhex("01010203000100ff000001ffffffff"))
        self.assertIsNone(s.battery_pct)
        self.assertIsNone(s.battery_mv)
        self.assertIsNone(s.last_usage_age_s)
        self.assertEqual(s.board, "original")
        self.assertEqual(s.mode, "standalone")
        self.assertTrue(s.on_usb)

    def test_status_known_values(self):
        raw = bytes([1, 1, 0, 0, 1, 0, 1, 80]) + (3900).to_bytes(2, "little") \
            + bytes([0b110]) + (42).to_bytes(4, "little")
        s = p.decode_status(raw)
        self.assertEqual((s.board, s.mode, s.power), ("lowcost", "ble", "going_to_sleep"))
        self.assertEqual((s.battery_pct, s.battery_mv, s.last_usage_age_s), (80, 3900, 42))
        self.assertEqual((s.on_usb, s.charging, s.charged), (False, True, True))

    def test_bad_status_raises(self):
        good = bytes.fromhex("01010203000100ff000001ffffffff")
        for bad in (b"", good[:14], good + b"\0", b"\x02" + good[1:]):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    p.decode_status(bad)

    def test_status_15_bytes_means_window_closed(self):
        raw = bytes.fromhex("01010203000000500f0f01ffffffff")
        self.assertEqual(p.decode_status(raw).pairing_left_s, 0)
        self.assertEqual(p.decode_status(raw + (300).to_bytes(2, "little")).pairing_left_s, 300)
        for bad in (raw + b"\0", raw + b"\0\0\0\0"):
            with self.assertRaises(ValueError):
                p.decode_status(bad)

    def test_encode_time(self):
        self.assertEqual(p.encode_time(0x01020304), bytes([4, 3, 2, 1]))

    def test_frame_characteristic(self):
        self.assertEqual(p.UUIDS["frame"], "c1a0d005-7c1e-4b8a-9f2d-3a6e5c4b2a10")
        self.assertEqual(SPEC["characteristics"]["frame"]["len"], p.FRAME_LEN)
        self.assertEqual(SPEC["characteristics"]["frame"]["dir"], "read+notify")

    def test_decode_frame(self):
        raw = bytes(range(66))
        self.assertEqual(p.decode_frame(raw), raw)
        for bad in (b"", raw[:65], raw + b"\0"):
            with self.subTest(n=len(bad)):
                with self.assertRaises(ValueError):
                    p.decode_frame(bad)

    def test_is_refresh_request(self):
        self.assertTrue(p.is_refresh_request(b"\x01"))
        self.assertFalse(p.is_refresh_request(b"\x00"))
        self.assertFalse(p.is_refresh_request(b""))
        self.assertFalse(p.is_refresh_request(b"\x01\x01"))

    def test_json_matches_firmware(self):
        cands = ([os.environ["CLAWD_REPO"]] if os.environ.get("CLAWD_REPO") else []) + FALLBACK_REPOS
        paths = [os.path.join(r, "firmware", "protocol", "clawd_gatt.json") for r in cands]
        path = next((x for x in paths if os.path.exists(x)), None)
        if path is None:
            self.skipTest("firmware JSON not found in %s (set CLAWD_REPO)" % paths)
        with open(path) as f:
            self.assertEqual(json.load(f), SPEC)
        with open(path, "rb") as a, open(JSON_PATH, "rb") as b:
            self.assertEqual(a.read(), b.read())


if __name__ == "__main__":
    unittest.main()
