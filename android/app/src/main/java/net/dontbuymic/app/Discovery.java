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
        return broadcast ? scanWifi(context) : scanTethering();
    }

    private static final class WifiEndpoint {
        final String iface;
        final InterfaceAddress address;
        WifiEndpoint(String iface, InterfaceAddress address) { this.iface = iface; this.address = address; }
        String key() { return iface + "/" + address.getAddress().getHostAddress(); }
    }

    private static List<FoundPc> scanWifi(android.content.Context context) {
        Map<String, FoundPc> found = new LinkedHashMap<>();
        List<WifiEndpoint> endpoints;
        try { endpoints = wifiEndpoints(context); }
        catch (java.io.IOException error) { throw new IllegalStateException("Wi-Fi interface enumeration failed: " + error.getMessage(), error); }
        if (endpoints.isEmpty()) throw new IllegalStateException("No active Wi-Fi or hotspot IPv4 interface was found.");

        String nonce = UUID.randomUUID().toString().replace("-", "");
        byte[] query = ("DBM_DISCOVER_1:" + nonce).getBytes(StandardCharsets.US_ASCII);
        List<DatagramSocket> sockets = new ArrayList<>();
        List<WifiEndpoint> activeEndpoints = new ArrayList<>();
        try {
            for (WifiEndpoint endpoint : endpoints) {
                try {
                    DatagramSocket socket = new DatagramSocket(null);
                    socket.setReuseAddress(false);
                    socket.setBroadcast(true);
                    socket.bind(new InetSocketAddress(endpoint.address.getAddress(), 0));
                    socket.setSoTimeout(80);
                    sockets.add(socket);
                    activeEndpoints.add(endpoint);
                    if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "Wi-Fi discovery iface=" + endpoint.iface
                            + " local=" + endpoint.address.getAddress().getHostAddress()
                            + " prefix=" + endpoint.address.getNetworkPrefixLength()
                            + " broadcast=" + endpoint.address.getBroadcast().getHostAddress());
                } catch (java.io.IOException | SecurityException error) {
                    if (BuildConfig.DEBUG) android.util.Log.w("DBM-Diag", "Cannot bind discovery socket on " + endpoint.key(), error);
                }
            }
            if (sockets.isEmpty()) throw new IllegalStateException("Could not bind a UDP socket to any Wi-Fi interface.");

            long end = android.os.SystemClock.elapsedRealtime() + 3500;
            long nextSend = 0;
            while (!Thread.currentThread().isInterrupted() && android.os.SystemClock.elapsedRealtime() < end) {
                long now = android.os.SystemClock.elapsedRealtime();
                if (now >= nextSend) {
                    for (int i = 0; i < sockets.size(); i++) {
                        WifiEndpoint endpoint = activeEndpoints.get(i);
                        try {
                            sockets.get(i).send(new DatagramPacket(query, query.length, endpoint.address.getBroadcast(), DISCOVERY_PORT));
                        } catch (java.io.IOException | SecurityException error) {
                            if (BuildConfig.DEBUG) android.util.Log.w("DBM-Diag", "Discovery send failed on " + endpoint.key(), error);
                        }
                    }
                    nextSend = now + 800;
                }
                for (int i = 0; i < sockets.size(); i++) {
                    DatagramSocket socket = sockets.get(i);
                    WifiEndpoint endpoint = activeEndpoints.get(i);
                    try {
                        DatagramPacket reply = new DatagramPacket(new byte[1024], 1024);
                        socket.receive(reply);
                        if (!(reply.getAddress() instanceof Inet4Address) || !sameSubnet(endpoint.address, reply.getAddress())) continue;
                        acceptReply(reply, nonce, found);
                    } catch (SocketTimeoutException ignored) {
                    } catch (java.io.IOException error) {
                        if (BuildConfig.DEBUG) android.util.Log.w("DBM-Diag", "Discovery receive failed on " + endpoint.key(), error);
                    }
                }
            }
        } finally {
            for (DatagramSocket socket : sockets) socket.close();
        }
        if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "Wi-Fi discovery completed: interfaces=" + activeEndpoints.size() + " PCs=" + found.size());
        return new ArrayList<>(found.values());
    }

    private static List<WifiEndpoint> wifiEndpoints(android.content.Context context) throws java.io.IOException {
        Map<String, WifiEndpoint> result = new LinkedHashMap<>();
        android.net.ConnectivityManager cm = context.getSystemService(android.net.ConnectivityManager.class);
        if (cm != null) {
            for (android.net.Network network : cm.getAllNetworks()) {
                android.net.NetworkCapabilities caps = cm.getNetworkCapabilities(network);
                if (caps == null || !caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI)
                        || caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_VPN)) continue;
                android.net.LinkProperties link = cm.getLinkProperties(network);
                if (link != null && link.getInterfaceName() != null) addInterface(result, link.getInterfaceName());
            }
        }
        // SoftAP is not always exposed as a TRANSPORT_WIFI Network. Inspect
        // kernel interfaces as a fallback, restricted to Wi-Fi-like names.
        Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
        if (interfaces != null) while (interfaces.hasMoreElements()) {
            NetworkInterface iface = interfaces.nextElement();
            if (!iface.isUp() || iface.isLoopback() || isTetheringInterface(iface)) continue;
            String name = iface.getName() == null ? "" : iface.getName().toLowerCase(Locale.ROOT);
            String display = iface.getDisplayName() == null ? "" : iface.getDisplayName().toLowerCase(Locale.ROOT);
            String id = name + " " + display;
            boolean wifiLike = name.startsWith("wlan") || name.startsWith("wifi") || name.startsWith("softap")
                    || name.startsWith("ap") || id.contains("wireless") || id.contains("wi-fi") || id.contains("wifi");
            if (wifiLike) addInterface(result, iface.getName());
        }
        if (BuildConfig.DEBUG) for (WifiEndpoint endpoint : result.values()) {
            android.util.Log.i("DBM-Diag", "Wi-Fi candidate " + endpoint.iface + " "
                    + endpoint.address.getAddress().getHostAddress() + "/" + endpoint.address.getNetworkPrefixLength());
        }
        return new ArrayList<>(result.values());
    }

    private static void addInterface(Map<String, WifiEndpoint> result, String name) throws java.net.SocketException {
        NetworkInterface iface = NetworkInterface.getByName(name);
        if (iface == null || !iface.isUp() || iface.isLoopback() || isTetheringInterface(iface)) return;
        for (InterfaceAddress address : iface.getInterfaceAddresses()) {
            InetAddress local = address.getAddress();
            if (!(local instanceof Inet4Address) || local.isLoopbackAddress() || local.isLinkLocalAddress()
                    || address.getBroadcast() == null) continue;
            result.putIfAbsent(name + "/" + local.getHostAddress(), new WifiEndpoint(name, address));
        }
    }

    private static boolean sameSubnet(InterfaceAddress local, InetAddress remote) {
        int prefix = local.getNetworkPrefixLength();
        if (prefix < 0 || prefix > 32) return false;
        return (((toLong(local.getAddress().getAddress()) ^ toLong(remote.getAddress())) & mask(prefix)) == 0);
    }

    private static void acceptReply(DatagramPacket reply, String nonce, Map<String, FoundPc> found) {
        try {
            JSONObject json = new JSONObject(new String(reply.getData(), 0, reply.getLength(), StandardCharsets.UTF_8));
            if (!"DontBuyMic".equals(json.optString("app")) || !nonce.equals(json.optString("nonce"))
                    || json.optInt("port") != TCP_PORT || !json.optString("code").matches("[0-9]{6}")) return;
            String address = reply.getAddress().getHostAddress();
            String instance = json.optString("instance", "");
            found.putIfAbsent(PcIdentity.valid(instance) ? instance : "address:" + address,
                    new FoundPc(json.optString("name", "PC"), address, json.getString("code"), instance));
        } catch (org.json.JSONException ignored) {}
    }

    private static List<FoundPc> scanTethering() {
        Map<String, FoundPc> found = new LinkedHashMap<>();
        String nonce = UUID.randomUUID().toString().replace("-", "");
        byte[] query = ("DBM_DISCOVER_1:" + nonce).getBytes(StandardCharsets.US_ASCII);
        try (DatagramSocket socket = new DatagramSocket(null)) {
            Collection<InetAddress> targets = tetheringTargets();
            if (targets.isEmpty()) return Collections.emptyList();
            socket.bind(new InetSocketAddress(0));
            socket.setSoTimeout(250);
            long end = android.os.SystemClock.elapsedRealtime() + 3000;
            long nextSend = 0;
            while (!Thread.currentThread().isInterrupted() && android.os.SystemClock.elapsedRealtime() < end) {
                long now = android.os.SystemClock.elapsedRealtime();
                if (now >= nextSend) {
                    for (InetAddress target : targets) try {
                        socket.send(new DatagramPacket(query, query.length, target, DISCOVERY_PORT));
                    } catch (java.io.IOException ignored) {}
                    nextSend = now + 1000;
                }
                try {
                    DatagramPacket reply = new DatagramPacket(new byte[1024], 1024);
                    socket.receive(reply);
                    if (reply.getAddress() instanceof Inet4Address) acceptReply(reply, nonce, found);
                } catch (SocketTimeoutException ignored) {}
            }
        } catch (java.io.IOException | SecurityException error) {
            if (found.isEmpty()) throw new IllegalStateException("USB tethering UDP discovery failed: " + error.getMessage(), error);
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