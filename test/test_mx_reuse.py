"""Linux reconnect tests using real descriptors without Logitech hardware."""
import errno
import sys
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mxctl as mx  # noqa: E402


class Handle:
    def __init__(self, path, children=None):
        self.path = str(path)
        self.handle = os.open(path, os.O_RDWR)
        self._devices = children or {}

    def close(self):
        for child in self._devices.values():
            child.close()
        if self.handle is not None:
            os.close(self.handle)
            self.handle = None


class Reconnect(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir="/dev/shm")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.fds = set()
        self.addCleanup(self.cleanup_fds)

    def cleanup_fds(self):
        for fd in self.fds:
            try:
                os.close(fd)
            except OSError:
                pass

    def make(self, name, children=None):
        path = self.root / name
        path.touch()
        handle = Handle(path, children)
        self.fds.add(handle.handle)
        return handle

    def transfer(self, old):
        # Keep old inode allocated until replacement exists. Force exact
        # descriptor reuse, independent of the runner's open files.
        Path(old.path).unlink()
        fresh = self.make(Path(old.path).name)
        self.assertFalse(os.path.samestat(os.fstat(old.handle), os.fstat(fresh.handle)))
        os.dup2(fresh.handle, old.handle)
        os.close(fresh.handle)
        self.fds.remove(fresh.handle)
        fresh.handle = old.handle
        return fresh

    def test_same_path_and_fd(self):
        old = self.make("hidraw10")
        self.assertEqual(mx.prune_dead([old]), [old])
        fresh = self.transfer(old)
        kept = mx.prune_dead([old])
        os.fstat(fresh.handle)
        self.assertEqual(kept, [], "stale receiver blocks reopening its path")

    def test_dead_parent_must_spare_new_child_fd(self):
        child = self.make("hidraw11")
        parent = self.make("hidraw10", {1: child})
        mx.prune_dead([parent])
        fresh = self.transfer(child)
        Path(parent.path).unlink()
        self.assertEqual(mx.prune_dead([parent]), [])
        try:
            os.fstat(fresh.handle)
        except OSError as exc:
            self.fail(f"recursive close took the replacement descriptor: {exc}")

    def test_same_inode_new_open(self):
        old = self.make("hidraw10")
        mods = {"base": NS(receivers_and_devices=lambda: [NS(path=old.path)]),
                "receiver": NS(create_receiver=lambda base, info: old)}
        opened, _ = mx.open_devices(mods)
        if old._mx_owner.anchor is None:
            self.skipTest("kernel lacks F_DUPFD_QUERY")
        other = os.open(old.path, os.O_RDWR)
        try:
            os.dup2(other, old.handle)
        finally:
            os.close(other)
        replacement = old.handle
        self.assertEqual(mx.prune_dead(opened), [])
        os.fstat(replacement)

    def test_fallback_recognizes_replaced_node(self):
        old = self.make("hidraw10")
        with patch.object(mx.fcntl, "fcntl", side_effect=OSError(errno.EINVAL, "unsupported")):
            self.assertEqual(mx.prune_dead([old]), [old])
            fresh = self.transfer(old)
            self.assertEqual(mx.prune_dead([old]), [])
            os.fstat(fresh.handle)

    def test_late_child_cleanup_on_shutdown(self):
        child = self.make("hidraw11")

        class Receiver(Handle):
            def count(self):
                return 1

            def __iter__(self):
                self._devices[1] = child
                yield child

        path = self.root / "hidraw10"
        path.touch()
        parent = Receiver(path)
        self.fds.add(parent.handle)
        mx.remember_tree(parent)
        self.assertEqual(list(mx.iter_devices([parent])), [child])
        anchors = [item._mx_owner.anchor for item in (child, parent)]
        fresh = self.transfer(child)
        parent_fd = parent.handle
        mx.close_all({"device": NS(Device=NS(instances=[]))}, [parent])
        os.fstat(fresh.handle)
        for fd in [parent_fd, *anchors]:
            if fd is not None:
                with self.assertRaises(OSError) as caught:
                    os.fstat(fd)
                self.assertEqual(caught.exception.errno, errno.EBADF)

    def test_unchanged_topology_after_wakeup(self):
        old = self.make("hidraw10")
        opened = [old]
        def wake(*args, **kwargs):
            Path(old.path).unlink()
            Path(old.path).touch()  # old fd remains open, different inode
        def discover(mods, handles):
            if not handles:
                handles = [self.make("hidraw10")]
            opened[:] = handles
            return handles, ""
        with ExitStack() as stack:
            def stub(name, **kw):
                return stack.enter_context(patch.object(mx, name, **kw))
            for name in ("acquire_lock", "write_status", "close_all", "close_inotify",
                         "load_profiles", "load_pointer_prefs", "load_actions"):
                stub(name)
            stub("runtime_dir", return_value=self.root)
            stub("open_inotify", return_value=None)
            stub("scan_hidraw_with_battery", return_value=([], []))
            stub("hidraw_topology", return_value=("hidraw10:C539::Receiver",))
            stub("discover_payload", return_value={})
            stub("import_solaar", return_value=({"base": Mock()}, ""))
            stub("open_devices", return_value=([old], ""))
            stub("add_new_devices", side_effect=discover)
            stub("iter_devices", return_value=[])
            stub("collect_status", return_value={"devices": []})
            stub("refresh_batteries_sysfs", return_value=(False, set()))
            stub("_read_cmds", side_effect=[[], [], KeyboardInterrupt()])
            stub("wait_for_event", side_effect=wake)
            stack.enter_context(patch("mxactions.ActionRuntime"))
            stack.enter_context(patch("mxpointer.PointerRuntime"))
            mx.serve_command()
        self.assertIsNot(opened[0], old, "unchanged topology bypassed recovery")

    @unittest.skipUnless(hasattr(mx, "recover_empty_settings"), "requires PR 16")
    def test_mouse_first_then_keyboard(self):
        mouse = NS(serial="M", ping=lambda: True)
        keyboard = NS(serial="K", ping=Mock(side_effect=[False, True]))
        def row(dev, ready=False):
            return dict(id=dev.serial, name=dev.serial, path="/dev/hidraw"+dev.serial,
                        online=ready, readonly=False, settings=[{"name":"dpi"}] if ready else [])
        payload = {"devices": [row(mouse), row(keyboard)]}
        scan = [dict(row(keyboard), id="scan", readonly=True)]
        with patch.object(mx, "iter_devices", return_value=[mouse, keyboard]), \
             patch.object(mx, "describe_device", side_effect=lambda mods,d,**kw: row(d, True)), \
             patch.object(mx, "hosts_payload", return_value=[]):
            for expected in (["K"], []):
                payload, changed = mx.recover_empty_settings(None, [], payload, scan, [], "")
                self.assertTrue(changed)
                self.assertEqual(mx.settings_incomplete(payload), expected)
            self.assertCountEqual([d["id"] for d in payload["devices"]], ["M", "K"])


if __name__ == "__main__":
    unittest.main()
