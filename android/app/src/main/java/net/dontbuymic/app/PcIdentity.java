package net.dontbuymic.app;

/** A saved IP or display name alone never authorizes automatic audio routing. */
final class PcIdentity {
    private PcIdentity() {}

    static boolean valid(String id) {
        return id != null && id.matches("[0-9a-fA-F]{32}");
    }

    static boolean matches(String saved, String discovered) {
        return valid(saved) && saved.equalsIgnoreCase(discovered);
    }
}
