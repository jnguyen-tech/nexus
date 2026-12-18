"""Offline tests for auto-start: a second hub must step aside, not crash.

Run from gipsy_hub/:   python -m unittest discover tests
"""

import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import gipsy_hub  # noqa: E402


class AlreadyRunningTests(unittest.TestCase):
    def test_sees_a_hub_on_the_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            self.assertTrue(gipsy_hub.hub_already_running(s.getsockname()[1]))

    def test_free_port_means_not_running(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertFalse(gipsy_hub.hub_already_running(port))


class RememberFolderTests(unittest.TestCase):
    def test_writes_folder_on_windows(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}), \
                mock.patch.object(gipsy_hub, "IS_WINDOWS", True), \
                mock.patch.object(gipsy_hub, "IN_DOCKER", False):
            gipsy_hub.remember_hub_folder()
            saved = (Path(tmp) / "Nexus" / "hub-folder.txt").read_text(encoding="utf-8")
        self.assertEqual(saved, str(gipsy_hub.HERE))

    def test_skipped_off_windows(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}), \
                mock.patch.object(gipsy_hub, "IS_WINDOWS", False):
            gipsy_hub.remember_hub_folder()
            self.assertFalse((Path(tmp) / "Nexus").exists())


if __name__ == "__main__":
    unittest.main()
