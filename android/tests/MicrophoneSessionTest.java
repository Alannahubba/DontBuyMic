package net.dontbuymic.app;

import java.util.concurrent.CountDownLatch;
import java.util.concurrent.atomic.AtomicReference;

public final class MicrophoneSessionTest {
    private static void check(boolean value) {
        if (!value) throw new AssertionError("Invalid microphone lease");
    }

    public static void main(String[] args) throws InterruptedException {
        MicrophoneSession pc = MicrophoneSession.acquire(MicrophoneSession.Mode.PC);
        check(pc != null && MicrophoneSession.heldBy(MicrophoneSession.Mode.PC));
        check(MicrophoneSession.acquire(MicrophoneSession.Mode.MEGAPHONE) == null);
        pc.release();
        MicrophoneSession megaphone = MicrophoneSession.acquire(MicrophoneSession.Mode.MEGAPHONE);
        check(megaphone != null && MicrophoneSession.heldBy(MicrophoneSession.Mode.MEGAPHONE));
        pc.release();
        check(MicrophoneSession.acquire(MicrophoneSession.Mode.PC) == null);
        megaphone.release();
        for (int i = 0; i < 100; i++) {
            CountDownLatch go = new CountDownLatch(1);
            AtomicReference<MicrophoneSession> a = new AtomicReference<>();
            AtomicReference<MicrophoneSession> b = new AtomicReference<>();
            Thread t1 = attempt(go, a, MicrophoneSession.Mode.PC);
            Thread t2 = attempt(go, b, MicrophoneSession.Mode.MEGAPHONE);
            t1.start();
            t2.start();
            go.countDown();
            t1.join();
            t2.join();
            check((a.get() == null) != (b.get() == null));
            if (a.get() != null) a.get().release();
            if (b.get() != null) b.get().release();
        }
        System.out.println("Microphone ownership: exclusive, reacquirable, stale-safe; 100 concurrent trials");
    }

    private static Thread attempt(CountDownLatch go, AtomicReference<MicrophoneSession> result,
                                  MicrophoneSession.Mode mode) {
        return new Thread(() -> {
            try { go.await(); }
            catch (InterruptedException e) { throw new AssertionError(e); }
            result.set(MicrophoneSession.acquire(mode));
        });
    }
}
