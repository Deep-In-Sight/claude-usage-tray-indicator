"""Clawd BLE GATT codec (helper side). Layouts come from clawd_gatt.json,
which is shared with the firmware. Stdlib only."""
import json
import os
import struct
from dataclasses import dataclass
from typing import Optional

_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "clawd_gatt.json")
with open(_JSON) as _f:
    _SPEC = json.load(_f)

UUIDS = {"service": _SPEC["service"]}
UUIDS.update({k: v["uuid"] for k, v in _SPEC["characteristics"].items()})

BOARDS = ["original", "lowcost", "oled", "xiao-dev"]
MODES = ["ble", "standalone"]
POWERS = ["awake", "going_to_sleep"]
ACCOUNTS = ["ok", "signed_out", "unreachable"]

VERSION = 1
_USAGE = struct.Struct("<BBHIHII")      # 18 bytes
_STATUS = struct.Struct("<B3BBBBBHBI")  # 15 bytes
_NEVER = 0xFFFFFFFF


@dataclass(frozen=True)
class Usage:
    weekly_pct: float
    weekly_resets: int
    fable_present: bool
    fable_pct: float
    fable_resets: int
    account: str  # "ok" | "signed_out" | "unreachable"
    age_s: int


@dataclass(frozen=True)
class Status:
    fw: str
    board: str
    mode: str
    power: str
    battery_pct: Optional[int]
    battery_mv: Optional[int]
    on_usb: bool
    charging: bool
    charged: bool
    last_usage_age_s: Optional[int]
    pairing_left_s: int = 0     # pairing window seconds left, 0 = closed
    bye_reason: int = 0         # 0 none, 1 sleep, 2 standalone, 3 setup hotspot, 4 restart


def pct_to_x10(pct: float) -> int:
    """int(x*10+0.5), clamped to u16 (never Python round()); NaN -> 0."""
    if pct != pct:
        return 0
    v = pct * 10 + 0.5
    if v <= 0:
        return 0
    if v >= 65535:
        return 65535
    return int(v)


def _u32(v: int) -> int:
    return max(0, min(_NEVER, int(v)))


def encode_usage(u: Usage) -> bytes:
    flags = (1 if u.fable_present else 0) | (ACCOUNTS.index(u.account) << 1)
    return _USAGE.pack(VERSION, flags, pct_to_x10(u.weekly_pct), _u32(u.weekly_resets),
                       pct_to_x10(u.fable_pct), _u32(u.fable_resets), _u32(u.age_s))


def decode_usage(b: bytes) -> Usage:
    if len(b) != _USAGE.size:
        raise ValueError("usage: bad length %d" % len(b))
    ver, flags, w, wr, f, fr, age = _USAGE.unpack(b)
    if ver != VERSION:
        raise ValueError("usage: bad version %d" % ver)
    acc = (flags >> 1) & 3
    if acc >= len(ACCOUNTS):
        raise ValueError("usage: bad account state %d" % acc)
    return Usage(w / 10.0, wr, bool(flags & 1), f / 10.0, fr, ACCOUNTS[acc], age)


def encode_time(unix_s: int) -> bytes:
    return struct.pack("<I", _u32(unix_s))


def decode_status(b: bytes) -> Status:
    if len(b) not in (_STATUS.size, _STATUS.size + 2, _STATUS.size + 3):   # 15, 17 or 18 bytes
        raise ValueError("status: bad length %d" % len(b))
    ver, ma, mi, pa, board, mode, power, bpct, bmv, flags, age = _STATUS.unpack(b[:_STATUS.size])
    pairing_left = struct.unpack("<H", b[15:17])[0] if len(b) >= 17 else 0
    bye = b[17] if len(b) == 18 else 0
    if ver != VERSION:
        raise ValueError("status: bad version %d" % ver)
    if board >= len(BOARDS) or mode >= len(MODES) or power >= len(POWERS):
        raise ValueError("status: unknown enum value")
    return Status(
        fw="%d.%d.%d" % (ma, mi, pa), board=BOARDS[board], mode=MODES[mode],
        power=POWERS[power],
        battery_pct=None if bpct == 255 else bpct,
        battery_mv=None if bmv == 0 else bmv,
        on_usb=bool(flags & 1), charging=bool(flags & 2), charged=bool(flags & 4),
        last_usage_age_s=None if age == _NEVER else age,
        pairing_left_s=pairing_left, bye_reason=bye)


def encode_status(s: Status) -> bytes:
    """Inverse of decode_status (used by tests / fake devices)."""
    ma, mi, pa = (int(x) for x in s.fw.split("."))
    flags = (1 if s.on_usb else 0) | (2 if s.charging else 0) | (4 if s.charged else 0)
    raw = _STATUS.pack(
        VERSION, ma, mi, pa, BOARDS.index(s.board), MODES.index(s.mode),
        POWERS.index(s.power),
        255 if s.battery_pct is None else s.battery_pct,
        0 if s.battery_mv is None else s.battery_mv, flags,
        _NEVER if s.last_usage_age_s is None else s.last_usage_age_s)
    # 18 bytes with a goodbye, 17 while a pairing window is open, else 15 (old layout, same meaning)
    tail = struct.pack("<H", min(s.pairing_left_s, 0xFFFF))
    if s.bye_reason:
        return raw + tail + bytes([s.bye_reason & 0xFF])
    return raw + tail if s.pairing_left_s else raw


FRAME_LEN = 66      # 22 x RGB: eye_l, eye_r, top 1-10, bottom 1-10


def decode_frame(b: bytes) -> bytes:
    """The live LED frame as received (full-scale colours, before Clawd's brightness step)."""
    if len(b) != FRAME_LEN:
        raise ValueError("frame: bad length %d" % len(b))
    return bytes(b)


def is_refresh_request(b: bytes) -> bool:
    return len(b) == 1 and b[0] == 1
