import unittest
from unittest.mock import patch
import connect

class ReverseTests(unittest.TestCase):
    def setUp(self):
        self.port = f"tcp:{connect.PORT}"
        self.rule = f"UsbFfs {self.port} {self.port}"
        self.addCleanup(connect._owned_reverse.clear)

    def add(self):
        connect.run_adb("adb", "-s", "USB", "reverse", self.port, self.port)

    @patch("connect._adb_command")
    def test_owned_mapping_removed_once(self, cmd):
        cmd.side_effect = ["", "", self.rule, ""]
        self.add()
        self.assertIn("--no-rebind", cmd.call_args.args)
        connect.release_reverse()
        connect.release_reverse()
        cmd.assert_called_with("adb", "-s", "USB", "reverse", "--remove", self.port)
        self.assertEqual(cmd.call_count, 4)

    @patch("connect._adb_command")
    def test_existing_mapping_preserved(self, cmd):
        cmd.return_value = self.rule
        self.add()
        connect.release_reverse()
        self.assertEqual(cmd.call_count, 1)

    @patch("connect._adb_command")
    def test_other_target_preserved(self, cmd):
        cmd.return_value = f"UsbFfs {self.port} tcp:1234"
        with self.assertRaises(RuntimeError):
            self.add()
        self.assertEqual(cmd.call_count, 1)

    @patch("connect.find_adb", return_value="adb")
    @patch("connect._adb_command")
    def test_wireless_mdns_not_usb(self, cmd, find):
        cmd.return_value = "List of devices attached\nadb-ID._adb-tls-connect._tcp device\n"
        with self.assertRaises(RuntimeError):
            connect.connect_usb("123456")
        self.assertEqual(cmd.call_count, 1)
