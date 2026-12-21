package net.dontbuymic.app;

import java.util.concurrent.atomic.AtomicReference;

/** Holds exclusive microphone ownership until the owning audio worker has released its recorder. */
final class MicrophoneSession {
    enum Mode { PC, MEGAPHONE }
    private static final AtomicReference<MicrophoneSession> owner = new AtomicReference<>();
    final Mode mode;

    private MicrophoneSession(Mode mode) { this.mode = mode; }

    static MicrophoneSession acquire(Mode mode) {
        MicrophoneSession session = new MicrophoneSession(mode);
        return owner.compareAndSet(null, session) ? session : null;
    }

    static boolean heldBy(Mode mode) {
        MicrophoneSession current = owner.get();
        return current != null && current.mode == mode;
    }

    void release() { owner.compareAndSet(this, null); }
}
