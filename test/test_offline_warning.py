import unittest
from types import SimpleNamespace

from test_plain_hid_text import mxctl


class OfflineWarningTests(unittest.TestCase):
    def setUp(self):
        self.dev = SimpleNamespace(name="G915", serial="keys", online=False, ping=lambda: False)
        self.old = {"id": "keys", "name": "G915", "online": True}
        self.previous = {"devices": [self.old]}

    def test_command_identifies_offline_device(self):
        from unittest.mock import patch
        with patch.object(mxctl, "iter_devices", return_value=[self.dev]):
            with self.assertRaisesRegex(mxctl.DeviceOffline, "^G915 is offline$") as caught:
                mxctl.apply_cmd({}, [], {"op": "set", "device": "keys"})
        self.assertEqual(caught.exception.device_id, "keys")

    def test_fresh_online_read_clears_warning(self):
        current = {"devices": [dict(self.old)]}
        self.assertTrue(mxctl.offline_device_recovered("keys", self.previous, current))

    def test_keep_warning_without_fresh_online_read(self):
        for item in (self.old, dict(self.old, id="other"), dict(self.old, online=False),
                     dict(self.old, readonly=True)):
            with self.subTest(item=item):
                self.assertFalse(mxctl.offline_device_recovered("keys", self.previous, {"devices": [item]}))

    def test_unrelated_error_survives(self):
        self.assertFalse(mxctl.offline_device_recovered(None, self.previous, {"devices": [dict(self.old)]}))


if __name__ == "__main__":
    unittest.main()
