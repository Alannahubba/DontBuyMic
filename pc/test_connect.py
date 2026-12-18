import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch
import connect
from connect import DiscoveryServer, QUERY, connect_usb, find_adb, installation_id, terminate_adb
from core import PORT
from settings import settings_dir


class DiscoveryTests(unittest.TestCase):
    def test_discovery_echoes_nonce_and_connection_code(self):
        server = DiscoveryServer("001234", port=0, host="127.0.0.1", name="My PC")
        server.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                client.settimeout(1)
                nonce = "a" * 32
                client.sendto(QUERY + nonce.encode(), ("127.0.0.1", server.port))
                data, _ = client.recvfrom(1024)
                reply = json.loads(data)
                self.assertEqual(reply["nonce"], nonce)
                self.assertEqual(reply["code"], "001234")
                self.assertEqual(reply["name"], "My PC")
                self.assertEqual(reply["port"], PORT)
                client.sendto(QUERY + b"invalid", ("127.0.0.1", server.port))
                client.settimeout(.1)
                with self.assertRaises(socket.timeout):
                    client.recvfrom(1024)
        finally:
            server.stop()
        self.assertFalse(server.thread.is_alive())


class AdbLocationTests(unittest.TestCase):
    """adb must not run out of the PyInstaller one-file temporary directory.

    The adb server it starts keeps that directory open, which is what makes the
    bootloader report "Failed to remove temporary directory" on exit.
    """

    def test_frozen_build_copies_adb_out_of_the_temporary_directory(self):
        with tempfile.TemporaryDirectory() as meipass, tempfile.TemporaryDirectory() as localappdata:
            source = Path(meipass) / "tools" / "adb"
            source.mkdir(parents=True)
            for name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "NOTICE.txt"):
                (source / name).write_bytes(b"x" * 8)
            with patch.object(sys, "frozen", True, create=True), \
                    patch.object(sys, "_MEIPASS", meipass, create=True), \
                    patch.dict(os.environ, {"LOCALAPPDATA": localappdata}):
                found = find_adb()
                self.assertTrue(Path(found).is_file())
                self.assertNotIn(meipass, found)
                self.assertEqual(Path(found).parent, Path(localappdata) / "DontBuyMic" / "adb")
                # A second call reuses the stable copy instead of unpacking again.
                self.assertEqual(find_adb(), found)

    def test_terminate_adb_releases_tracked_processes(self):
        with patch("connect.find_adb", return_value="adb.exe"), \
                patch("connect.run_adb", side_effect=RuntimeError("no phone")):
            with self.assertRaises(RuntimeError):
                connect_usb("001234")
            terminate_adb()
            self.assertEqual(set(), connect._adb_processes)


class UsbTests(unittest.TestCase):
    @patch("connect.find_adb", return_value="adb.exe")
    @patch("connect.run_adb")
    def test_usb_configures_reverse_then_protected_activity(self, run, find):
        run.side_effect = ["List of devices attached\nUSB123 device model:SM_S916N\n",
                           "package:/data/app/base.apk", "", "Status: ok"]
        connect_usb("001234")
        self.assertEqual(run.call_args_list[2].args,
                         ("adb.exe", "-s", "USB123", "reverse", f"tcp:{PORT}", f"tcp:{PORT}"))
        args = run.call_args_list[3].args
        self.assertIn("net.dontbuymic.app/.UsbConnectActivity", args)
        self.assertIn("127.0.0.1", args)
        self.assertIn("001234", args)

    @patch("connect.find_adb", return_value="adb.exe")
    @patch("connect.run_adb")
    def test_does_not_pick_wireless_or_unauthorized_device(self, run, find):
        run.return_value = "List of devices attached\n192.168.1.2:5555 device\nUSB123 unauthorized\n"
        with self.assertRaisesRegex(RuntimeError, "허용"):
            connect_usb("001234")
        self.assertEqual(run.call_count, 1)


class InstallationIdTests(unittest.TestCase):
    """Test that the installation ID persists across restarts."""

    def test_installation_id_is_persistent(self):
        """The installation ID should be the same across multiple calls."""
        with tempfile.TemporaryDirectory() as localappdata:
            with patch.dict(os.environ, {"LOCALAPPDATA": localappdata}):
                id1 = installation_id()
                id2 = installation_id()
                self.assertEqual(id1, id2)
                self.assertRegex(id1, r"^[a-f0-9]{32}$")

    def test_installation_id_survives_file_deletion(self):
        """If the file is deleted, a new ID should be generated."""
        with tempfile.TemporaryDirectory() as localappdata:
            with patch.dict(os.environ, {"LOCALAPPDATA": localappdata}):
                id1 = installation_id()
                # Delete the file
                id_file = settings_dir() / "install_id"
                id_file.unlink()
                id2 = installation_id()
                # Should be different since the file was deleted
                self.assertNotEqual(id1, id2)
                self.assertRegex(id2, r"^[a-f0-9]{32}$")

    def test_installation_id_file_format(self):
        """The installation ID file should contain a 32-character hex string."""
        with tempfile.TemporaryDirectory() as localappdata:
            with patch.dict(os.environ, {"LOCALAPPDATA": localappdata}):
                id1 = installation_id()
                id_file = settings_dir() / "install_id"
                self.assertTrue(id_file.exists())
                content = id_file.read_text(encoding="ascii").strip()
                self.assertEqual(content, id1)
                self.assertRegex(content, r"^[a-f0-9]{32}$")

    @patch("connect.find_adb", return_value="adb.exe")
    @patch("connect.run_adb")
    def test_multiple_phones_require_selection(self, run, find):
        run.return_value = "List of devices attached\nUSB123 device\nUSB456 device\n"
        with self.assertRaisesRegex(RuntimeError, "한 대"):
            connect_usb("001234")


if __name__ == "__main__":
    unittest.main()
