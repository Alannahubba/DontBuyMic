package net.dontbuymic.app;

import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.JSONObject;

/**
 * Shared UDP discovery for DontBuyMic PCs on the local network.
 *
 * The PC side (pc/connect.py) answers "DBM_DISCOVER_1:<nonce>" broadcasts on
 * port 48766 with a JSON reply carrying its name, instance id, TCP port and
 * the current 6-digit connection code.  This helper is used both by the
 * activity (manual "find PC" button) and by the foreground service when it
 * needs to re-find a saved PC whose IP address changed after a restart.
 */
public final class Discovery {
    public static final int DISCOVERY_PORT = 48766;
    public static final int TCP_PORT = 48765;

    public static final class FoundPc {
        public final String name, address, code, instance;
        public FoundPc(String name, String address, String code, String instance) {
            this.name = name; this.address = address; this.code = code; this.instance = instance;
        }
    }

    private Discovery() {}

    /**
     * Scan the local network for DontBuyMic PCs.
     *
     * @param broadcast true for a normal Wi-Fi/LAN broadcast sweep, false for
     *                  the USB-tethering sweep (unicast over the tethering
     *                  interface's own subnet, broadcast is not routed there).
     * @return PCs found, in discovery order; empty when nothing answered.
     */
    public static List<FoundPc> scan(android.content.Context context, boolean broadcast) {
        Map<String, FoundPc> found = new LinkedHashMap<>();
        String nonce = UUID.randomUUID().toString().replace("-", "");
        byte[] query = ("DBM_DISCOVER_1:" + nonce).getBytes(StandardCharsets.US_ASCII);
        try (DatagramSocket socket = new DatagramSocket(null)) {
            InterfaceAddress wifi = broadcast ? wifiAddress(context) : null;
            if (broadcast && wifi == null) throw new IllegalStateException("Wi-Fi에 연결한 뒤 다시 검색하세요.");
            socket.bind(new InetSocketAddress(wifi == null ? null : wifi.getAddress(), 0));
            socket.setBroadcast(broadcast);
            socket.setSoTimeout(250);
            Collection<InetAddress> targets = broadcast
                    ? Collections.singleton(wifi.getBroadcast())
                    : tetheringTargets();
            if (targets.isEmpty()) return Collections.emptyList();
            long end = android.os.SystemClock.elapsedRealtime() + (broadcast ? 3500 : 3000);
            long nextSend = 0;
            while (!Thread.currentThread().isInterrupted() && android.os.SystemClock.elapsedRealtime() < end) {
                long now = android.os.SystemClock.elapsedRealtime();
                if (now >= nextSend) {
                    for (InetAddress target : targets) {
                        try { socket.send(new DatagramPacket(query, query.length, target, DISCOVERY_PORT)); }
                        catch (java.io.IOException ignored) {}
                    }
                    nextSend = now + (broadcast ? 800 : 1000);
                }
                try {
                    DatagramPacket reply = new DatagramPacket(new byte[1024], 1024);
                    socket.receive(reply);
                    if (wifi != null) {
                        if (!(reply.getAddress() instanceof Inet4Address)) continue;
                        long subnetMask = mask(wifi.getNetworkPrefixLength());
                        long delta = toLong(wifi.getAddress().getAddress()) ^ toLong(reply.getAddress().getAddress());
                        if ((delta & subnetMask) != 0) continue;
                    }
                    JSONObject json = new JSONObject(new String(reply.getData(), 0, reply.getLength(), StandardCharsets.UTF_8));
                    if (!"DontBuyMic".equals(json.optString("app")) || !nonce.equals(json.optString("nonce"))
                            || json.optInt("port") != TCP_PORT || !json.optString("code").matches("[0-9]{6}")) continue;
                    String address = reply.getAddress().getHostAddress();
                    String instance = json.optString("instance", "");
                    found.putIfAbsent(PcIdentity.valid(instance) ? instance : "address:" + address, new FoundPc(json.optString("name", "PC"), address, json.getString("code"), instance));
                } catch (SocketTimeoutException ignored) {
                } catch (org.json.JSONException ignored) {}
            }
        } catch (java.io.IOException | SecurityException error) {
            if (BuildConfig.DEBUG) android.util.Log.w("DBM-Diag", "UDP discovery failed", error);
            if (found.isEmpty()) throw new IllegalStateException("UDP 검색 실패 · " + error.getMessage(), error);
        }
        return new ArrayList<>(found.values());
    }

    // Restrict Wi-Fi discovery to its local address and directed broadcast.
    // A global broadcast also reaches the USB adapter on a tethered PC.
    private static InterfaceAddress wifiAddress(android.content.Context context) throws SocketException {
        android.net.ConnectivityManager cm = context.getSystemService(android.net.ConnectivityManager.class);
        for (android.net.Network network : cm.getAllNetworks()) {
            android.net.NetworkCapabilities caps = cm.getNetworkCapabilities(network);
            if (caps == null || !caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI)
                    || caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_VPN)) continue;
            android.net.LinkProperties link = cm.getLinkProperties(network);
            if (link == null || link.getInterfaceName() == null) continue;
            NetworkInterface iface = NetworkInterface.getByName(link.getInterfaceName());
            if (iface == null || !iface.isUp() || isTetheringInterface(iface)) continue;
            for (InterfaceAddress a : iface.getInterfaceAddresses()) {
                if (a.getAddress() instanceof Inet4Address && a.getBroadcast() != null) return a;
            }
        }
        return null;
    }

    // USB tethering: the phone gets a link-local address and the PC a DHCP
    // address on the same link.  The subnet is not fixed, so the tethering
    // interface is found by name/driver and the sweep is bounded to that
    // interface's own subnet (from its prefix length).
    private static Collection<InetAddress> tetheringTargets() throws java.io.IOException {
        List<InetAddress> targets = new ArrayList<>();
        Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
        while (interfaces.hasMoreElements()) {
            NetworkInterface iface = interfaces.nextElement();
            if (!iface.isUp() || iface.isLoopback()) continue;
            if (!isTetheringInterface(iface)) continue;
            for (InterfaceAddress address : iface.getInterfaceAddresses()) {
                InetAddress addr = address.getAddress();
                if (!(addr instanceof Inet4Address)) continue;
                int prefix = address.getNetworkPrefixLength();
                if (prefix < 0 || prefix > 32) prefix = 24;
                byte[] base = addr.getAddress();
                // Sweep only the addresses inside this interface's subnet,
                // capped so a large prefix cannot cause excessive scanning.
                int size = 1 << (32 - prefix);
                if (size > 512) size = 512;
                long network = toLong(base) & mask(prefix);
                for (long offset = 1; offset < size; offset++) {
                    long value = network + offset;
                    if (value == toLong(addr.getAddress())) continue;
                    byte[] target = new byte[4];
                    target[0] = (byte) (value >> 24);
                    target[1] = (byte) (value >> 16);
                    target[2] = (byte) (value >> 8);
                    target[3] = (byte) value;
                    targets.add(InetAddress.getByAddress(target));
                }
                break;
            }
            if (!targets.isEmpty()) break;
        }
        return targets;
    }

    // True when a USB tethering interface is currently up.  Used to decide
    // whether an automatic tethering discovery is worth attempting; the app
    // never enables tethering itself (that would need system settings).
    public static boolean hasTetheringInterface() {
        try {
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            while (interfaces.hasMoreElements()) {
                NetworkInterface iface = interfaces.nextElement();
                if (!iface.isUp() || iface.isLoopback()) continue;
                if (isTetheringInterface(iface)) return true;
            }
        } catch (java.io.IOException ignored) {}
        return false;
    }

    // A tethering interface is recognised by its name or driver, not by a
    // fixed IP range.  Android names it rndis0/usb0 or reports a description
    // containing RNDIS/Remote NDIS/USB; the PC side uses the same markers.
    public static boolean isTetheringInterface(NetworkInterface iface) {
        String name = iface.getName() == null ? "" : iface.getName().toLowerCase(Locale.ROOT);
        String display = iface.getDisplayName() == null ? "" : iface.getDisplayName().toLowerCase(Locale.ROOT);
        String combined = name + " " + display;
        return combined.contains("rndis") || combined.contains("remote ndis") || combined.contains("usb");
    }

    private static long toLong(byte[] bytes) {
        long value = 0;
        for (byte b : bytes) value = (value << 8) | (b & 0xFFL);
        return value;
    }

    private static long mask(int prefix) {
        if (prefix <= 0) return 0L;
        if (prefix >= 32) return 0xFFFFFFFFL;
        return (0xFFFFFFFFL << (32 - prefix)) & 0xFFFFFFFFL;
    }
}