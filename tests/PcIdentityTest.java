package net.dontbuymic.app;

// Run with javac -d out android/app/src/main/java/net/dontbuymic/app/PcIdentity.java tests/PcIdentityTest.java
// then java -cp out net.dontbuymic.app.PcIdentityTest
public class PcIdentityTest {
    static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }
    public static void main(String[] args) {
        String saved = "0123456789abcdef0123456789abcdef";
        String other = "1123456789abcdef0123456789abcdef";
        check(PcIdentity.matches(saved, saved));
        check(!PcIdentity.matches(saved, other));
        check(!PcIdentity.matches("", other));
        check(!PcIdentity.matches("", ""));
        check(!PcIdentity.matches(null, other));
        check(!PcIdentity.matches(saved, null));
        check(!PcIdentity.matches("192.168.0.3", "192.168.0.3"));
        check(!PcIdentity.matches("desktop", "desktop"));
        check(!PcIdentity.matches(saved, ""));
        System.out.println("9 identity checks passed");
    }
}
