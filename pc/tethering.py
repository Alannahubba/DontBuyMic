"""USB tethering detection for the PC receiver.

Windows names the USB tethering adapter "Ethernet N" and hides it from the
adapter description, so the interface is identified by its RNDIS/USB network
driver instead of its name.  When the phone shares its connection over USB the
phone becomes the adapter's gateway and this PC receives a DHCP address on the
same link.  Neither the gateway address nor the subnet prefix is fixed: the
gateway is read from the adapter's own IP configuration and the prefix comes
from the interface's own prefix length, so any Android tethering range works.

The audio always flows phone -> PC: the PC runs the TCP receiver and the phone
dials into it.  This module therefore only has to report the PC's own IPv4
address on the tethering link so the user can type it into the phone app (or
let the phone discover it).  It never opens a connection to the phone.

Detection is read-only: it never changes routes, interface metrics or the
internet connection.  The PowerShell command is injected into tests, so the
parsing logic can be exercised without real adapters.
"""
import ipaddress
import re
import subprocess
import sys

# Get-NetAdapter + Get-NetIPAddress + Get-NetRoute in one pass.
# InterfaceDescription is the reliable RNDIS marker; Name ("Ethernet 4") is
# only a fallback.  The gateway is the adapter's own NextHop (the phone), and
# the prefix length comes from the interface's own IPv4 address, so neither is
# hardcoded.  Output is forced to UTF-8 so Korean adapter names ("이더넷 4")
# decode safely.
DETECT_COMMAND = [
    "powershell.exe", "-NoProfile", "-Command",
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
    "Get-NetAdapter | Where-Object { $_.Status -eq 'Up' } | ForEach-Object { "
    "$ips = (Get-NetIPAddress -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue "
    "| Where-Object { $_.PrefixOrigin -ne 'WellKnown' }); "
    "$addr = ($ips | Where-Object { $_.PrefixOrigin -ne 'WellKnown' } | Select-Object -First 1); "
    "$gw = (Get-NetRoute -InterfaceIndex $_.ifIndex -AddressFamily IPv4 -DestinationPrefix '0.0.0.0/0' "
    "-ErrorAction SilentlyContinue | Select-Object -First 1).NextHop; "
    "$list = ($ips.IPAddress -join ','); "
    "$prefix = if ($addr) { $addr.PrefixLength } else { '' }; "
    "'{0}|{1}|{2}|{3}|{4}' -f $_.Name, $_.InterfaceDescription, $list, $gw, $prefix }",
]

_LINE = re.compile(r"^(?P<name>[^|]*)\|(?P<description>[^|]*)\|(?P<ips>[^|]*)"
                   r"\|(?P<gateway>[^|]*)\|(?P<prefix>[^|]*)$")


def _run_detection(command=None, timeout=10):
    """Run the adapter query and return its stdout lines."""
    if command is None:
        if sys.platform != "win32":
            return []
        command = DETECT_COMMAND
    try:
        result = subprocess.run(
            command, capture_output=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    except (OSError, subprocess.TimeoutExpired):
        return []
    stdout = result.stdout or b""
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError:
        text = stdout.decode("cp949", errors="replace")
    return text.splitlines()


def _is_tethering_adapter(name, description):
    text = f"{name} {description}".lower()
    return "rndis" in text or "remote ndis" in text or "usb" in text


def _ipv4_values(raw):
    values = []
    for value in raw.split(","):
        value = value.strip()
        if not value:
            continue
        try:
            ip = ipaddress.ip_address(value)
        except ValueError:
            continue
        if ip.version == 4 and not ip.is_loopback and not ip.is_link_local:
            values.append(str(ip))
    return values


def _prefix_length(raw):
    """Parse the interface's own prefix length, or None when absent/invalid."""
    raw = (raw or "").strip()
    if not raw.isdigit():
        return None
    length = int(raw)
    if 0 <= length <= 32:
        return length
    return None


def _network(address, prefix):
    """Return the network address for address/prefix, or None when invalid."""
    try:
        return ipaddress.ip_network(f"{address}/{prefix}", strict=False)
    except ValueError:
        return None


def _pc_address(addresses, gateway=None, prefix=None):
    """Pick the PC's own IPv4 on the tethering link.

    The phone is the adapter's gateway, so any address that is not the
    gateway belongs to this PC.  The gateway is whatever the adapter reports
    (never a fixed address), so this works on any tethering subnet.  Returns
    None when the adapter only carries the gateway address or has no IPv4 yet.
    """
    for address in addresses:
        if gateway is not None and address == gateway:
            continue
        return address
    return None


def tethering_network(lines=None, command=None):
    """Return (adapter_name, network) for the USB tethering adapter.

    ``network`` is the detected tethering subnet (ip_network) built from the
    adapter's own IPv4 address and prefix length, or None when the prefix is
    unknown.  Returns (None, None) when no tethering adapter is up.
    """
    if lines is None:
        lines = _run_detection(command)
    for line in lines:
        match = _LINE.match(line.strip())
        if not match:
            continue
        name = match.group("name").strip()
        description = match.group("description").strip()
        if not _is_tethering_adapter(name, description):
            continue
        addresses = _ipv4_values(match.group("ips"))
        prefix = _prefix_length(match.group("prefix"))
        network = None
        if addresses and prefix is not None:
            network = _network(addresses[0], prefix)
        return name, network
    return None, None


def find_tethering_adapter(lines=None, command=None):
    """Return (adapter_name, local_ipv4) for the USB tethering adapter.

    ``local_ipv4`` is this PC's own address on the tethering link - the address
    the phone dials to reach the PC's receiver.  It is None when the adapter is
    up but has no usable IPv4 yet.  Returns (None, None) when no tethering
    adapter is up.
    """
    if lines is None:
        lines = _run_detection(command)
    for line in lines:
        match = _LINE.match(line.strip())
        if not match:
            continue
        name = match.group("name").strip()
        description = match.group("description").strip()
        if not _is_tethering_adapter(name, description):
            continue
        addresses = _ipv4_values(match.group("ips"))
        gateway = match.group("gateway").strip() or None
        return name, _pc_address(addresses, gateway)
    return None, None


def tethering_status(command=None):
    """Human-readable status for the UI.

    Returns (status, detail) where status is one of
    "connected" | "no_adapter" | "no_ipv4".
    """
    name, local = find_tethering_adapter(command=command)
    if name is None:
        return "no_adapter", "USB tethering adapter not detected"
    if local is None:
        return "no_ipv4", f"{name} has no IPv4 address yet"
    return "connected", f"{name} · PC {local}"
