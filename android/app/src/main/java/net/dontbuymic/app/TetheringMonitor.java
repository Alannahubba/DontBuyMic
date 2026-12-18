package net.dontbuymic.app;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

public final class TetheringMonitor {

    public interface Listener {
        void onTetheringChanged(boolean active);
    }

    private final ConnectivityManager manager;
    private final List<Listener> listeners = new CopyOnWriteArrayList<>();
    private final android.os.Handler handler = new android.os.Handler(android.os.Looper.getMainLooper());
    private static final long DEBOUNCE_MS = 1500;

    private NetworkCallback callback;
    private volatile boolean tetheringActive;
    private boolean monitoring;
    private Runnable pending;

    public TetheringMonitor(Context context) {
        manager = context.getSystemService(ConnectivityManager.class);
    }

    public void addListener(Listener listener) {
        if (listener != null && !listeners.contains(listener)) listeners.add(listener);
    }

    public void start() {
        if (monitoring || manager == null) return;
        monitoring = true;
        callback = new NetworkCallback();
        try {
            manager.registerNetworkCallback(new NetworkRequest.Builder().build(), callback);
        } catch (Exception ignored) {
            callback = null;
        }
        tetheringActive = Discovery.hasTetheringInterface();
    }

    public void stop() {
        if (!monitoring) return;
        monitoring = false;
        if (pending != null) {
            handler.removeCallbacks(pending);
            pending = null;
        }
        NetworkCallback active = callback;
        callback = null;
        if (active != null) {
            try { manager.unregisterNetworkCallback(active); } catch (Exception ignored) {}
        }
    }

    public boolean isMonitoring() { return monitoring; }

    public boolean isTetheringActive() {
        boolean now = Discovery.hasTetheringInterface();
        if (now != tetheringActive) tetheringActive = now;
        return tetheringActive;
    }

    public static List<String> tetheringInterfaceNames() {
        List<String> names = new ArrayList<>();
        try {
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            while (interfaces != null && interfaces.hasMoreElements()) {
                NetworkInterface iface = interfaces.nextElement();
                if (!iface.isUp() || iface.isLoopback()) continue;
                if (Discovery.isTetheringInterface(iface)) names.add(iface.getName());
            }
        } catch (Exception ignored) {}
        return names;
    }

    private void publish(boolean active) {
        if (active == tetheringActive) return;
        tetheringActive = active;
        for (Listener listener : listeners) {
            try { listener.onTetheringChanged(active); } catch (Exception ignored) {}
        }
    }

    private void scheduleRecheck() {
        handler.removeCallbacks(pending);
        pending = new Runnable() {
            @Override public void run() {
                pending = null;
                if (!monitoring) return;
                publish(Discovery.hasTetheringInterface());
            }
        };
        handler.postDelayed(pending, DEBOUNCE_MS);
    }

    private final class NetworkCallback extends ConnectivityManager.NetworkCallback {
        @Override public void onAvailable(Network network) { scheduleRecheck(); }
        @Override public void onLost(Network network) { scheduleRecheck(); }
        @Override public void onCapabilitiesChanged(Network network, NetworkCapabilities capabilities) {
            scheduleRecheck();
        }
    }
}
