import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from clawd_link.session_watch import SessionState  # noqa: E402


class SessionStateTest(unittest.TestCase):
    def setUp(self):
        self.ev = []
        self.s = SessionState(lambda: self.ev.append("lock"), lambda: self.ev.append("unlock"))

    def test_lock_then_unlock(self):
        self.s.screensaver(True)
        self.s.screensaver(False)
        self.assertEqual(self.ev, ["lock", "unlock"])

    def test_duplicate_signals_fire_once(self):
        self.s.screensaver(True)
        self.s.screensaver(True)
        self.s.screensaver(False)
        self.s.screensaver(False)
        self.assertEqual(self.ev, ["lock", "unlock"])

    def test_sleep_while_locked_unlocks_only_when_both_clear(self):
        self.s.screensaver(True)
        self.s.sleep(True)
        self.s.sleep(False)          # still locked
        self.assertEqual(self.ev, ["lock"])
        self.s.screensaver(False)
        self.assertEqual(self.ev, ["lock", "unlock"])

    def test_sleep_alone(self):
        self.s.sleep(True)
        self.s.sleep(False)
        self.assertEqual(self.ev, ["lock", "unlock"])


if __name__ == "__main__":
    unittest.main()
