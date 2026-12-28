import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mxctl  # noqa: E402


class Handle:
    """What prune_dead uses of Solaar's Receiver and Device."""

    def __init__(self, path, children=None):
        self.path = str(path)
        self.handle = os.open(path, os.O_RDWR)
        self._devices = children or {}

    def close(self):
        handle, self.handle = self.handle, None
        for child in self._devices.values():
            if child:
                child.close()
        self._devices.clear()
        if handle:
            os.close(handle)


class ReplugTests(unittest.TestCase):
    def setUp(self):
        # Stands in for the hidraw nodes; prune_dead only looks at paths in /dev.
        folder = tempfile.TemporaryDirectory(dir="/dev/shm")
        self.addCleanup(folder.cleanup)
        self.dev = Path(folder.name)

    def node(self, name):
        path = self.dev / name
        path.unlink(missing_ok=True)
        path.touch()
        return path

    def test_keeps_connected_devices(self):
        child = Handle(self.node("hidraw11"))
        receiver = Handle(self.node("hidraw10"), {1: child, 2: None})
        self.assertEqual(mxctl.prune_dead([receiver]), [receiver])
        self.assertEqual(receiver._devices, {1: child, 2: None})

    def test_drops_an_unplugged_receiver_and_closes_it(self):
        receiver = Handle(self.node("hidraw10"), {1: Handle(self.node("hidraw11"))})
        fds = [receiver.handle, receiver._devices[1].handle]
        for name in ("hidraw10", "hidraw11"):
            (self.dev / name).unlink()
        self.assertEqual(mxctl.prune_dead([receiver]), [])
        for fd in fds:
            self.assertRaises(OSError, os.fstat, fd)

    def test_drops_a_receiver_whose_number_was_reused(self):
        receiver = Handle(self.node("hidraw10"))
        self.node("hidraw10")
        self.assertEqual(mxctl.prune_dead([receiver]), [])

    def test_leaves_a_file_that_reused_the_descriptor_open(self):
        child = Handle(self.node("hidraw11"))
        receiver = Handle(self.node("hidraw10"), {1: child})
        # Solaar closed both after a failed write and kept the numbers.
        numbers = {receiver.handle, child.handle}
        for fd in numbers:
            os.close(fd)
        others = [os.open(self.node(name), os.O_RDWR) for name in ("hidraw14", "hidraw15")]
        self.assertEqual(set(others), numbers)
        self.node("hidraw10")
        self.assertEqual(mxctl.prune_dead([receiver]), [])
        for fd in others:
            os.fstat(fd)
            os.close(fd)

    def test_drops_only_the_replaced_child(self):
        gone, stays = Handle(self.node("hidraw11")), Handle(self.node("hidraw12"))
        receiver = Handle(self.node("hidraw10"), {1: gone, 2: stays})
        self.node("hidraw11")
        self.assertEqual(mxctl.prune_dead([receiver]), [receiver])
        self.assertEqual(receiver._devices, {2: stays})

    def test_keeps_a_child_without_a_node_of_its_own(self):
        child = Handle(self.node("hidraw11"))
        os.close(child.handle)
        child.path = child.handle = None
        receiver = Handle(self.node("hidraw10"), {1: child})
        mxctl.prune_dead([receiver])
        self.assertEqual(receiver._devices, {1: child})



class RefreshOneDeviceTests(unittest.TestCase):
    def test_keeps_another_device_that_has_no_settings_yet(self):
        # After a replug the mouse answers first, while the keyboard still sleeps.
        mouse = {"id": "mouse", "name": "PRO X Wireless", "path": "/dev/hidraw8", "online": True,
                 "readonly": False, "settings": [{"name": "dpi"}], "hosts": []}
        keyboard = {"id": "keyboard", "name": "G915 TKL LIGHTSPEED", "path": "/dev/hidraw7",
                    "online": False, "readonly": False, "settings": []}
        scan = [{"id": "scan", "name": "G915 TKL", "path": "/dev/hidraw7", "readonly": True, "settings": []}]
        before = {"devices": [dict(mouse, online=False, settings=[]), keyboard]}
        with (
            mock.patch.object(mxctl, "iter_devices", return_value=[object()]),
            mock.patch.object(mxctl, "find_device", return_value=object()),
            mock.patch.object(mxctl, "describe_device", return_value=mouse),
            mock.patch.object(mxctl, "hosts_payload", return_value=[]),
        ):
            after = mxctl.refresh_one_device(None, [], scan, [], "", "mouse", before)
        self.assertEqual([d["id"] for d in after["devices"]], ["keyboard", "mouse"])
        self.assertFalse(after["devices"][0]["readonly"])


if __name__ == "__main__":
    unittest.main()
