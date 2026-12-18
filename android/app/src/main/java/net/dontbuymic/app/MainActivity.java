package net.dontbuymic.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.*;
import java.io.DataInputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;

public class MainActivity extends Activity {
    private EditText host, code;
    private TextView status, pcNameLabel, pcAddressLabel;
    private Button primaryButton, mute;
    private LinearLayout advancedSection, manualSection, introSection, connectionCard;
    private Button advancedToggle;
    private boolean resumed, scanning, pendingUsb, autoConnecting;
    private boolean uiConnected, uiMuted;
    private int requestId;
    private boolean starting;
    /** Set when the user explicitly stops the service; auto-reconnect must not override this. */
    private volatile boolean manualDisconnect;
    private volatile boolean discoveryCancelled;
    private final AtomicBoolean discoveryRunning = new AtomicBoolean(false);
    private TetheringMonitor tetheringMonitor;
    private final Handler handler = new Handler();
    private final Runnable refresh = new Runnable() {
        @Override public void run() {
            String shown = MicService.status;
            if (!scanning) status.setText(shown);
            // Green while actually transmitting, gray otherwise.
            status.setTextColor(MicService.streaming && !scanning ? Color.rgb(21, 128, 61)
                                                   : Color.rgb(90, 100, 114));
            boolean connected = MicService.running;
            primaryButton.setText(connected ? "전송 중지" : "연결 시작");
            if (connected != uiConnected) {
                uiConnected = connected;
                roundButton(primaryButton, connected ? Color.rgb(220, 38, 38) : Color.rgb(37, 99, 235));
            }
            mute.setText(MicService.muted ? "음소거 해제" : "음소거");
            if (MicService.muted != uiMuted) {
                uiMuted = MicService.muted;
                roundButton(mute, MicService.muted ? Color.rgb(180, 83, 9) : Color.rgb(100, 116, 139));
            }
            String savedName = prefs().getString("pcName", "");
            boolean hasName = connected && savedName != null && !savedName.isEmpty();
            if (hasName) pcNameLabel.setText(savedName);
            String address = MicService.targetHost;
            pcNameLabel.setTextColor(MicService.streaming ? Color.rgb(21, 128, 61) : Color.rgb(90, 100, 114));
            if (MicService.streaming && !host.hasFocus() && !code.hasFocus()
                    && !address.equals(host.getText().toString()) && address.equals(prefs().getString("host", ""))) {
                host.setText(address);
                code.setText(prefs().getString("code", ""));
            }
            boolean hasAddress = connected && !address.isEmpty();
            if (hasAddress) pcAddressLabel.setText(address);
            connectionCard.setVisibility((hasName || hasAddress) ? View.VISIBLE : View.GONE);
            introSection.setVisibility(connected ? View.GONE : View.VISIBLE);
            handler.postDelayed(this, 500);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        migrateLegacyPreferences();
        final float density = getResources().getDisplayMetrics().density;
        final int bgColor = Color.rgb(247, 249, 252);

        ScrollView scroll = new ScrollView(this);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int)(20 * density);
        layout.setPadding(pad, pad, pad, pad);
        layout.setBackgroundColor(bgColor);
        // Unify the whole screen (including the area below short content)
        // with the app background instead of leaving a white strip.
        scroll.setBackgroundColor(bgColor);
        scroll.addView(layout);
        setContentView(scroll);

        // Light status bar with dark icons for contrast, plus safe-area insets.
        getWindow().setStatusBarColor(bgColor);
        if (Build.VERSION.SDK_INT >= 23) {
            getWindow().getDecorView().setSystemUiVisibility(
                    getWindow().getDecorView().getSystemUiVisibility()
                            | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }
        layout.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(pad, pad + insets.getSystemWindowInsetTop(),
                    pad, pad + insets.getSystemWindowInsetBottom());
            return insets;
        });

        // --- Header (compact logo / title) ---
        TextView title = new TextView(this);
        title.setText("DontBuyMic");
        title.setTextSize(24);
        title.setTypeface(null, Typeface.BOLD);
        title.setTextColor(Color.rgb(21, 32, 43));
        title.setPadding(0, (int)(4 * density), 0, 0);
        layout.addView(title);

        Button setup = button(layout, "Windows용 PC 프로그램 받기", v -> showPcDownload());
        ghostButton(setup);
        setup.setAllCaps(false);

        // --- Introduction: visible only while disconnected ---
        introSection = new LinearLayout(this);
        introSection.setOrientation(LinearLayout.VERTICAL);
        layout.addView(introSection);
        label(introSection, "주소 입력 없이 간편하게 연결하세요.", 15);

        // --- Connection card: real PC name + address, no fabricated state ---
        connectionCard = card(layout);
        pcNameLabel = new TextView(this);
        pcNameLabel.setTextSize(19);
        pcNameLabel.setTextColor(Color.rgb(21, 128, 61));
        pcNameLabel.setTypeface(null, Typeface.BOLD);
        connectionCard.addView(pcNameLabel);
        pcAddressLabel = new TextView(this);
        pcAddressLabel.setTextSize(14);
        pcAddressLabel.setTextColor(Color.rgb(90, 100, 114));
        pcAddressLabel.setPadding(0, (int)(4 * density), 0, 0);
        connectionCard.addView(pcAddressLabel);
        connectionCard.setVisibility(View.GONE);

        // --- Primary status + start/stop + mute, centered in a card ---
        LinearLayout primaryCard = card(layout);
        primaryCard.setGravity(Gravity.CENTER_HORIZONTAL);
        status = new TextView(this);
        status.setText(MicService.status);
        status.setTextSize(16);
        status.setTextColor(Color.rgb(90, 100, 114));
        status.setGravity(Gravity.CENTER);
        status.setPadding(0, 0, 0, (int)(16 * density));
        primaryCard.addView(status);

        primaryButton = new Button(this);
        primaryButton.setText("연결 시작");
        primaryButton.setOnClickListener(v -> {
            if (MicService.running) {
                manualDisconnect = true;
                requestId++;
                discoveryCancelled = true;
                starting = false;
                stopService(new Intent(this, MicService.class));
            } else {
                begin();
            }
        });
        roundButton(primaryButton, Color.rgb(37, 99, 235));
        LinearLayout.LayoutParams primaryLp = new LinearLayout.LayoutParams(-1, -2);
        primaryLp.bottomMargin = (int)(10 * density);
        primaryCard.addView(primaryButton, primaryLp);

        mute = new Button(this);
        mute.setText("음소거");
        mute.setOnClickListener(v -> MicService.muted = !MicService.muted);
        roundButton(mute, Color.rgb(100, 116, 139));
        primaryCard.addView(mute, new LinearLayout.LayoutParams(-1, -2));

        // Primary connection methods remain accessible without advanced settings.
        LinearLayout discoverCard = card(layout);
        label(discoverCard, "Wi-Fi · 기본 무선 연결", 16);
        label(discoverCard, "PC와 같은 공유기에 연결하세요.", 13);
        roundButton(button(discoverCard, "Wi-Fi PC 찾기", v -> discover()), Color.rgb(37, 99, 235));
        LinearLayout tetherCard = card(layout);
        label(tetherCard, "USB 테더링 · 권장 유선 연결", 16);
        label(tetherCard, "폰 설정에서 USB 테더링을 켜세요. USB 디버깅은 필요하지 않습니다.", 13);
        roundButton(button(tetherCard, "테더링 PC 찾기", v -> discoverTethering()), Color.rgb(37, 99, 235));

        // --- Collapsible advanced settings ---
        advancedToggle = new Button(this);
        advancedToggle.setText("고급 설정 보기");
        advancedToggle.setOnClickListener(v -> toggleAdvanced());
        ghostButton(advancedToggle);
        LinearLayout.LayoutParams advancedLp = new LinearLayout.LayoutParams(-1, -2);
        advancedLp.topMargin = (int)(12 * density);
        layout.addView(advancedToggle, advancedLp);

        advancedSection = new LinearLayout(this);
        advancedSection.setOrientation(LinearLayout.VERTICAL);
        advancedSection.setVisibility(View.GONE);
        layout.addView(advancedSection);

        // Manual connection details grouped in a card.
        LinearLayout manualCard = card(advancedSection);
        label(manualCard, "수동 연결", 16);
        manualSection = new LinearLayout(this);
        manualSection.setOrientation(LinearLayout.VERTICAL);
        manualSection.setVisibility(View.VISIBLE);
        manualCard.addView(manualSection);

        label(manualSection, "PC 주소", 15);
        host = new EditText(this);
        host.setSingleLine(true);
        host.setInputType(InputType.TYPE_CLASS_PHONE);
        host.setHint("예: 192.168.0.10");
        host.setText(prefs().getString("host", ""));
        manualSection.addView(host);

        label(manualSection, "PC에 표시된 연결 코드 (6자리)", 16);
        code = new EditText(this);
        code.setSingleLine(true);
        code.setInputType(InputType.TYPE_CLASS_NUMBER);
        code.setFilters(new android.text.InputFilter[]{new android.text.InputFilter.LengthFilter(6)});
        code.setText(prefs().getString("code", ""));
        manualSection.addView(code);

        button(manualSection, "수동 연결 시작", v -> begin());

        LinearLayout adbCard = card(advancedSection);
        label(adbCard, "ADB 연결 · 대체 연결 방식", 16);
        label(adbCard, "Wi-Fi와 USB 테더링이 어려울 때 사용하세요. USB 디버깅을 켜고 PC의 ADB 연결 버튼을 누르세요.", 13);
        label(adbCard, "PC에서 먼저 DontBuyMic을 실행하세요.", 13);

        // Start the USB-tethering monitor.
        tetheringMonitor = new TetheringMonitor(this);
        tetheringMonitor.addListener(new TetheringMonitor.Listener() {
            @Override public void onTetheringChanged(boolean active) {
                if (active) onTetheringActivated();
            }
        });
        acceptUsbIntent(getIntent());
    }

    /** Single preference store shared with MicService (previously two stores). */
    private android.content.SharedPreferences prefs() {
        return getSharedPreferences("net.dontbuymic.app_preferences", MODE_PRIVATE);
    }

    /** One-time copy of credentials saved by the old activity-only store. */
    private void migrateLegacyPreferences() {
        android.content.SharedPreferences legacy = getPreferences(0);
        android.content.SharedPreferences current = prefs();
        if (legacy.contains("host") && !current.contains("host")) {
            current.edit()
                .putString("host", legacy.getString("host", ""))
                .putString("code", legacy.getString("code", ""))
                .putString("pcName", legacy.getString("pcName", ""))
                .putString("pcInstance", legacy.getString("pcInstance", ""))
                .putBoolean("notificationAsked", legacy.getBoolean("notificationAsked", false))
                .apply();
        }
    }

    private static final String PC_RELEASES =
            "https://github.com/Alannahubba/DontBuyMic/releases/latest";

    private void showPcDownload() {
        new AlertDialog.Builder(this)
                .setTitle("Windows PC에 설치하기")
                .setMessage("PC에서 아래 주소를 열고 DontBuyMic_Setup.exe를 받으세요.\n\n"
                        + PC_RELEASES + "\n\n"
                        + "설치 후 PC에서 수신을 시작하세요. 두 기기가 같은 Wi-Fi에 연결돼 있는지 확인하세요.\n\n"
                        + "연결 코드와 음성은 암호화되지 않습니다. 신뢰할 수 있는 네트워크에서만 사용하세요.")
                .setPositiveButton("주소 복사", (dialog, which) -> {
                    android.content.ClipboardManager clipboard =
                            getSystemService(android.content.ClipboardManager.class);
                    clipboard.setPrimaryClip(android.content.ClipData.newPlainText("DontBuyMic", PC_RELEASES));
                    if (Build.VERSION.SDK_INT < 33)
                        Toast.makeText(this, "주소를 복사했습니다.", Toast.LENGTH_SHORT).show();
                })
                .setNeutralButton("GitHub 열기", (dialog, which) -> {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(PC_RELEASES)));
                    } catch (android.content.ActivityNotFoundException e) {
                        Toast.makeText(this, "브라우저가 없습니다. 주소 복사를 이용하세요.", Toast.LENGTH_LONG).show();
                    }
                })
                .setNegativeButton("닫기", null)
                .show();
    }

    private void toggleAdvanced() {
        if (advancedSection.getVisibility() == View.GONE) {
            advancedSection.setVisibility(View.VISIBLE);
            advancedToggle.setText("고급 설정 숨기기");
        } else {
            advancedSection.setVisibility(View.GONE);
            advancedToggle.setText("고급 설정 보기");
        }
    }

    private void acceptUsbIntent(Intent intent) {
        if (!(this instanceof UsbConnectActivity) || intent == null || !intent.getBooleanExtra("auto_connect", false)) return;
        String token = intent.getStringExtra("code");
        if (!"127.0.0.1".equals(intent.getStringExtra("host")) || token == null || !token.matches("[0-9]{6}")) return;
        host.setText("127.0.0.1");
        code.setText(token);
        pendingUsb = true;
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        acceptUsbIntent(intent);
        if (resumed) startPendingUsb();
    }

    private void startPendingUsb() {
        if (!pendingUsb) return;
        pendingUsb = false;
        connectSelected("127.0.0.1", code.getText().toString());
    }

    private void connectSelected(String address, String token) {
        connectSelected(address, token, null, null);
    }

    private void connectSelected(String address, String token, String name, String instance) {
        int id = ++requestId;
        starting = true;
        manualDisconnect = false;
        discoveryCancelled = true;
        scanning = false;
        host.setText(address);
        code.setText(token);
        if (MicService.running) stopService(new Intent(this, MicService.class));
        handler.postDelayed(() -> {
            if (id != requestId) return;
            starting = false;
            if (resumed && !isFinishing()) begin(name, instance);
        }, 300);
    }

    private void discover(boolean broadcast) {
        if (scanning || !discoveryRunning.compareAndSet(false, true)) return;
        requestId++;
        starting = false;
        scanning = true;
        discoveryCancelled = false;
        status.setText(broadcast ? "같은 네트워크의 PC를 찾는 중…" : "USB 테더링 네트워크에서 PC를 찾는 중…");
        new Thread(() -> {
            String failure = null;
            List<Discovery.FoundPc> pcs;
            try {
                pcs = Discovery.scan(this, broadcast);
                if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", (broadcast ? "Wi-Fi" : "USB") + " PCs found: " + pcs.size());
            } catch (Exception e) {
                failure = e.getMessage();
                pcs = java.util.Collections.emptyList();
            }
            final String scanError = failure;
            final List<Discovery.FoundPc> result = pcs;
            runOnUiThread(() -> {
                discoveryRunning.set(false);
                scanning = false;
                if (isDestroyed() || isFinishing()) return;
                if (!resumed || discoveryCancelled) return;
                for (Discovery.FoundPc pc : result) {
                    if (matchesSavedPc(pc)) {
                        connectSelected(pc.address, pc.code, pc.name, pc.instance);
                        return;
                    }
                }
                if (result.isEmpty()) {
                    String message = scanError != null ? scanError : broadcast
                            ? "PC를 찾지 못했습니다. 두 기기의 Wi-Fi 이름이 같은지 확인하고 PC에서 수신 시작을 눌러 주세요."
                            : "테더링 네트워크에서 PC를 찾지 못했습니다.";
                    if (!MicService.running) MicService.status = message;
                    status.setText(message);
                } else if (result.size() == 1) {
                    Discovery.FoundPc pc = result.get(0);
                    connectSelected(pc.address, pc.code, pc.name, pc.instance);
                } else {
                    String[] names = new String[result.size()];
                    for (int i = 0; i < result.size(); i++) names[i] = result.get(i).name + " (" + result.get(i).address + ")";
                    new AlertDialog.Builder(this).setTitle("연결할 PC 선택").setItems(names, (dialog, which) -> {
                        Discovery.FoundPc pc = result.get(which);
                        connectSelected(pc.address, pc.code, pc.name, pc.instance);
                    }).setNegativeButton("취소", (dialog, which) -> { discoveryCancelled = true; }).show();
                }
            });
        }, broadcast ? "DontBuyMic-discovery" : "DontBuyMic-tether").start();
    }

    private void discover() { discover(true); }

    private void discoverTethering() { discover(false); }

    private void trySavedPc() {
        if (manualDisconnect || MicService.rejected || starting || scanning || autoConnecting || MicService.running) return;
        int id = requestId;
        String savedHost = prefs().getString("host", "");
        String savedCode = prefs().getString("code", "");
        String savedInstance = prefs().getString("pcInstance", "");
        if (savedHost == null || !android.util.Patterns.IP_ADDRESS.matcher(savedHost).matches()
                || savedCode == null || !savedCode.matches("[0-9]{6}")) return;
        autoConnecting = true;
        status.setText("저장된 PC(" + savedHost + ")에 연결 중…");
        new Thread(() -> {
            boolean ok = false;
            try (Socket socket = new Socket()) {
                socket.connect(new InetSocketAddress(savedHost, 48765), 2500);
                socket.setSoTimeout(2500);
                OutputStream out = socket.getOutputStream();
                out.write(("SM01" + savedCode).getBytes(StandardCharsets.US_ASCII));
                out.flush();
                byte[] response = new byte[2];
                new DataInputStream(socket.getInputStream()).readFully(response);
                ok = response[0] == 'O' && response[1] == 'K';
            } catch (IOException ignored) {}
            final boolean accepted = ok;
            runOnUiThread(() -> {
                autoConnecting = false;
                if (isDestroyed() || isFinishing()) return;
                if (!resumed || id != requestId || MicService.running) return;
                if (accepted) {
                    connectSelected(savedHost, savedCode, prefs().getString("pcName", ""), savedInstance);
                } else {
                    discover();
                }
            });
        }, "DontBuyMic-saved-pc").start();
    }

    private void onTetheringActivated() {
        if (!resumed || isDestroyed() || isFinishing()) return;
        if (manualDisconnect || MicService.rejected) return;
        if (starting || MicService.running || autoConnecting || scanning) return;
        String savedHost = prefs().getString("host", "");
        String savedCode = prefs().getString("code", "");
        if (savedHost != null && android.util.Patterns.IP_ADDRESS.matcher(savedHost).matches()
                && savedCode != null && savedCode.matches("[0-9]{6}")) {
            trySavedPc();
        } else {
            discover(false);
        }
    }

    private boolean matchesSavedPc(Discovery.FoundPc pc) {
        String savedHost = prefs().getString("host", "");
        String savedInstance = prefs().getString("pcInstance", "");
        if (savedHost == null || savedHost.isEmpty()) return false;
        if (savedInstance != null && !savedInstance.isEmpty() && savedInstance.equals(pc.instance)) {
            return true;
        }
        return savedHost.equals(pc.address);
    }

    private TextView label(LinearLayout parent, String text, int size) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(Color.rgb(30, 41, 59));
        float density = getResources().getDisplayMetrics().density;
        view.setPadding(0, (int)(6 * density), 0, (int)(6 * density));
        parent.addView(view);
        return view;
    }

    private Button button(LinearLayout parent, String text, View.OnClickListener action) {
        Button view = new Button(this);
        view.setText(text);
        view.setOnClickListener(action);
        parent.addView(view, new LinearLayout.LayoutParams(-1, -2));
        return view;
    }

    /** A white, rounded card container with consistent padding. */
    private LinearLayout card(LinearLayout parent) {
        float density = getResources().getDisplayMetrics().density;
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setCornerRadius((int)(16 * density));
        card.setBackground(bg);
        int cp = (int)(16 * density);
        card.setPadding(cp, cp, cp, cp);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.topMargin = (int)(12 * density);
        parent.addView(card, lp);
        return card;
    }

    /** Gives a button a solid, rounded background and a white label. */
    private void roundButton(Button view, int color) {
        float density = getResources().getDisplayMetrics().density;
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius((int)(14 * density));
        view.setBackground(bg);
        view.setTextColor(Color.WHITE);
        int pp = (int)(14 * density);
        view.setPadding((int)(20 * density), pp, (int)(20 * density), pp);
    }

    /** Secondary button: same rounded silhouette as roundButton, neutral fill. */
    private void ghostButton(Button view) {
        float density = getResources().getDisplayMetrics().density;
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.rgb(228, 231, 236));
        bg.setCornerRadius((int)(14 * density));
        view.setBackground(bg);
        view.setTextColor(Color.rgb(55, 65, 81));
        int pp = (int)(14 * density);
        view.setPadding((int)(20 * density), pp, (int)(20 * density), pp);
    }

    private void begin() { begin(null, null); }

    private void begin(String name, String instance) {
        String address = host.getText().toString().trim();
        String token = code.getText().toString().trim();
        if (!android.util.Patterns.IP_ADDRESS.matcher(address).matches() || address.contains(":")) {
            host.setError("PC에 표시된 IPv4 주소를 입력하세요.");
            return;
        }
        if (!token.matches("[0-9]{6}")) {
            code.setError("숫자 6자리를 입력하세요.");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
                && !prefs().getBoolean("notificationAsked", false)) {
            prefs().edit().putBoolean("notificationAsked", true).apply();
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 2);
            return;
        }
        if (MicService.running) {
            connectSelected(address, token, name, instance);
            return;
        }
        requestId++;
        starting = false;
        manualDisconnect = false;
        discoveryCancelled = true;
        scanning = false;
        Intent intent = new Intent(this, MicService.class);
        intent.putExtra("host", address);
        intent.putExtra("code", token);
        if (name != null) intent.putExtra("pcName", name);
        if (instance != null) intent.putExtra("pcInstance", instance);
        startForegroundService(intent);
    }

    @Override public void onRequestPermissionsResult(int request, String[] names, int[] results) {
        super.onRequestPermissionsResult(request, names, results);
        if (request == 2 || (request == 1 && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED)) begin();
        else Toast.makeText(this, "마이크 권한을 허용해야 전송할 수 있습니다.", Toast.LENGTH_LONG).show();
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        handler.post(refresh);
        startPendingUsb();
        if (tetheringMonitor != null) tetheringMonitor.start();
        if (tetheringMonitor != null && tetheringMonitor.isTetheringActive()) {
            onTetheringActivated();
        }
        if (!pendingUsb && !autoConnecting) trySavedPc();
    }

    @Override protected void onPause() {
        resumed = false;
        requestId++;
        starting = false;
        discoveryCancelled = true;
        handler.removeCallbacks(refresh);
        if (tetheringMonitor != null) tetheringMonitor.stop();
        super.onPause();
    }

    @Override protected void onDestroy() {
        scanning = false;
        discoveryCancelled = true;
        if (tetheringMonitor != null) tetheringMonitor.stop();
        super.onDestroy();
    }
}
