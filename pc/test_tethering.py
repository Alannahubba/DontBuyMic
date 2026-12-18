import unittest
from unittest.mock import patch
import ipaddress
import tethering


class TetheringDetectionTests(unittest.TestCase):
    """Test USB tethering adapter detection logic."""

    def test_find_tethering_adapter_with_rndis(self):
        """Detect adapter by RNDIS in description and return the PC's own IP."""
        lines = [
            "Ethernet 4|RNDIS Adapter|192.168.42.129,192.168.42.100|192.168.42.129|24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "Ethernet 4")
        # The gateway is whatever the adapter reports; the PC owns the other.
        self.assertEqual(local, "192.168.42.100")

    def test_find_tethering_adapter_non_standard_subnet(self):
        """A tethering link on a different subnet is detected dynamically."""
        lines = [
            "Ethernet 7|RNDIS Gadget|10.15.20.1,10.15.20.77|10.15.20.1|24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "Ethernet 7")
        self.assertEqual(local, "10.15.20.77")

    def test_find_tethering_adapter_with_usb(self):
        """Detect adapter by USB in name and return the PC's own IP."""
        lines = [
            "USB Ethernet|RNDIS Simple Network Adapter|192.168.42.100||24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "USB Ethernet")
        self.assertEqual(local, "192.168.42.100")

    def test_find_tethering_adapter_only_gateway(self):
        """Return None for the local address when only the gateway is present."""
        lines = [
            "Ethernet 5|RNDIS Adapter|192.168.42.129|192.168.42.129|24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "Ethernet 5")
        self.assertIsNone(local)

    def test_find_tethering_adapter_no_ipv4(self):
        """Return the adapter with no local address when IPv4 is not assigned yet."""
        lines = [
            "Ethernet 5|RNDIS Adapter|||",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "Ethernet 5")
        self.assertIsNone(local)

    def test_find_tethering_adapter_not_tethering(self):
        """Ignore non-tethering adapters."""
        lines = [
            "Ethernet|Intel I219-V|192.168.1.100|192.168.1.1|24",
            "Wi-Fi|Intel Wi-Fi 6|192.168.1.101|192.168.1.1|24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertIsNone(name)
        self.assertIsNone(local)

    def test_find_tethering_adapter_empty(self):
        """Return None when no adapters found."""
        name, local = tethering.find_tethering_adapter(lines=[])
        self.assertIsNone(name)
        self.assertIsNone(local)

    def test_find_tethering_adapter_skips_non_tethering_line(self):
        """Pick the tethering adapter even when other adapters come first."""
        lines = [
            "Ethernet|Intel I219-V|192.168.1.100|192.168.1.1|24",
            "Ethernet 4|RNDIS Gadget|192.168.42.100|192.168.42.129|24",
        ]
        name, local = tethering.find_tethering_adapter(lines=lines)
        self.assertEqual(name, "Ethernet 4")
        self.assertEqual(local, "192.168.42.100")

    def test_tethering_network_detected_from_prefix(self):
        """The tethering subnet comes from the adapter's own prefix length."""
        lines = [
            "Ethernet 4|RNDIS Adapter|192.168.42.100|192.168.42.129|24",
        ]
        name, network = tethering.tethering_network(lines=lines)
        self.assertEqual(name, "Ethernet 4")
        self.assertEqual(network, ipaddress.ip_network("192.168.42.0/24"))

    def test_tethering_network_non_standard_prefix(self):
        """A /30 or other prefix is honoured, not assumed to be /24."""
        lines = [
            "Ethernet 4|RNDIS Adapter|172.20.10.5|172.20.10.6|30",
        ]
        name, network = tethering.tethering_network(lines=lines)
        self.assertEqual(network, ipaddress.ip_network("172.20.10.4/30"))

    def test_tethering_network_missing_prefix(self):
        """Without a prefix the network is unknown, but the adapter is found."""
        lines = [
            "Ethernet 4|RNDIS Adapter|192.168.42.100|192.168.42.129|",
        ]
        name, network = tethering.tethering_network(lines=lines)
        self.assertEqual(name, "Ethernet 4")
        self.assertIsNone(network)

    def test_tethering_network_not_tethering(self):
        """No tethering adapter means no network."""
        lines = [
            "Ethernet|Intel I219-V|192.168.1.100|192.168.1.1|24",
        ]
        name, network = tethering.tethering_network(lines=lines)
        self.assertIsNone(name)
        self.assertIsNone(network)

    def test_is_tethering_adapter(self):
        """Test adapter identification logic."""
        self.assertTrue(tethering._is_tethering_adapter("Ethernet 4", "RNDIS Adapter"))
        self.assertTrue(tethering._is_tethering_adapter("USB Ethernet", "Remote NDIS"))
        self.assertTrue(tethering._is_tethering_adapter("USB GbE", "Realtek USB"))
        self.assertFalse(tethering._is_tethering_adapter("Ethernet", "Intel I219-V"))
        self.assertFalse(tethering._is_tethering_adapter("Wi-Fi", "Intel AX200"))

    def test_ipv4_values(self):
        """Test IPv4 address parsing."""
        self.assertEqual(tethering._ipv4_values("192.168.42.129,192.168.42.100"),
                         ["192.168.42.129", "192.168.42.100"])
        self.assertEqual(tethering._ipv4_values("127.0.0.1"), [])
        self.assertEqual(tethering._ipv4_values("169.254.1.1"), [])
        self.assertEqual(tethering._ipv4_values("invalid,192.168.1.1"), ["192.168.1.1"])
        self.assertEqual(tethering._ipv4_values(""), [])

    def test_prefix_length(self):
        """Prefix parsing accepts 0-32 and rejects anything else."""
        self.assertEqual(tethering._prefix_length("24"), 24)
        self.assertEqual(tethering._prefix_length(" 30 "), 30)
        self.assertIsNone(tethering._prefix_length(""))
        self.assertIsNone(tethering._prefix_length("abc"))
        self.assertIsNone(tethering._prefix_length("33"))
        self.assertIsNone(tethering._prefix_length("-1"))

    def test_pc_address(self):
        """The PC address excludes the adapter-reported gateway."""
        self.assertEqual(tethering._pc_address(["192.168.42.129", "192.168.42.100"],
                                               gateway="192.168.42.129"),
                         "192.168.42.100")
        self.assertEqual(tethering._pc_address(["192.168.42.100"], gateway=None),
                         "192.168.42.100")
        self.assertIsNone(tethering._pc_address(["192.168.42.129"], gateway="192.168.42.129"))
        self.assertIsNone(tethering._pc_address([], gateway="192.168.42.129"))

    def test_tethering_status_connected(self):
        """Test status when tethering is connected."""
        with patch.object(tethering, 'find_tethering_adapter', return_value=("Ethernet 4", "192.168.42.100")):
            status, detail = tethering.tethering_status()
            self.assertEqual(status, "connected")
            self.assertIn("Ethernet 4", detail)
            self.assertIn("192.168.42.100", detail)

    def test_tethering_status_no_adapter(self):
        """Test status when no adapter found."""
        with patch.object(tethering, 'find_tethering_adapter', return_value=(None, None)):
            status, detail = tethering.tethering_status()
            self.assertEqual(status, "no_adapter")

    def test_tethering_status_no_ipv4(self):
        """Test status when adapter has no IPv4."""
        with patch.object(tethering, 'find_tethering_adapter', return_value=("Ethernet 5", None)):
            status, detail = tethering.tethering_status()
            self.assertEqual(status, "no_ipv4")


if __name__ == "__main__":
    unittest.main()
