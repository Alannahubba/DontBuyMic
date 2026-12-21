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
import android.view.WindowInsets;
import android.widget.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.JSONObject;

public class MainActivity extends Activity {
    private EditText host, code;
    private TextView status, pcNameLabel, pcAddressLabel;
    private MicControlButton primaryButton;
    private Button mute, speakerMode;
    private LinearLayout advancedSection, manualSection, connectionCard;
    private Button advancedToggle;
    private boolean resumed, scanning, pendingUsb, choosing;
    private String pendingName, pendingInstance;
    private boolean uiMuted;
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
            if (!scanning && !android.text.TextUtils.equals(status.getText(), shown)) status.setText(shown);
            // Green while actually transmitting, gray otherwise.
            status.setTextColor(MicService.streaming && !scanning ? Color.rgb(21, 128, 61)
                                                   : Color.rgb(90, 100, 114));
            boolean connected = MicService.running;
            boolean busy = scanning || starting || choosing;
            primaryButton.setPresentation(connected ? "전송 중지" : busy ? "찾는 중" : "연결 시작", connected);
            primaryButton.setEnabled(connected || !busy);
            mute.setVisibility(connected ? View.VISIBLE : View.GONE);
            String speakerLabel = MegaphoneService.isActive() ? "블루투스 확성기 · 작동 중" : "블루투스 확성기";
            if (!android.text.TextUtils.equals(speakerMode.getText(), speakerLabel)) speakerMode.setText(speakerLabel);
            mute.setText(MicService.muted ? "음소거 해제" : "음소거");
            if (MicService.muted != uiMuted) {
                uiMuted = MicService.muted;
                mute.setTextColor(MicService.muted ? 0xff9a451a : MicControlButton.INK);
            }
            String savedName = prefs().getString("pcName", "");
            boolean hasName = connected && savedName != null && !savedName.isEmpty();
            if (hasName && !android.text.TextUtils.equals(pcNameLabel.getText(), savedName)) pcNameLabel.setText(savedName);
            pcNameLabel.setVisibility(hasName ? View.VISIBLE : View.GONE);
            String address = MicService.targetHost;
            pcNameLabel.setTextColor(MicService.streaming ? Color.rgb(21, 128, 61) : Color.rgb(90, 100, 114));
            if (MicService.streaming && !host.hasFocus() && !code.hasFocus()
                    && !address.equals(host.getText().toString()) && address.equals(prefs().getString("host", ""))) {
                host.setText(address);
                code.setText(prefs().getString("code", ""));
            }
            boolean hasAddress = connected && !address.isEmpty();
            if (hasAddress && !android.text.TextUtils.equals(pcAddressLabel.getText(), address)) pcAddressLabel.setText(address);
            pcAddressLabel.setVisibility(hasAddress ? View.VISIBLE : View.GONE);
            connectionCard.setVisibility((hasName || hasAddress) ? View.VISIBLE : View.GONE);

            handler.postDelayed(this, 500);
        }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        migrateLegacyPreferences();
        int pad = dp(20);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(MicControlButton.BACKGROUND);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(pad, pad, pad, pad);
        layout.setFocusableInTouchMode(true);
        scroll.addView(layout);
        setContentView(scroll);
        layout.requestFocus();

        getWindow().setStatusBarColor(MicControlButton.BACKGROUND);
        getWindow().setNavigationBarColor(MicControlButton.BACKGROUND);
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        layout.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(pad + safe.left, pad + safe.top, pad + safe.right, pad + safe.bottom);
            } else {
                v.setPadding(pad + insets.getSystemWindowInsetLeft(), pad + insets.getSystemWindowInsetTop(),
                        pad + insets.getSystemWindowInsetRight(), pad + insets.getSystemWindowInsetBottom());
            }
            return insets;
        });

        TextView brand = label(layout, "DontBuyMic", 26);
        brand.setTextColor(MicControlButton.INK);
        brand.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        brand.setPadding(0, 0, 0, 0);
        TextView subtitle = label(layout, "폰을 PC 마이크로", 14);
        subtitle.setTextColor(MicControlButton.MUTED);
        subtitle.setPadding(0, dp(4), 0, dp(6));

        LinearLayout primaryCard = card(layout);
        primaryCard.setGravity(Gravity.CENTER_HORIZONTAL);
        TextView cardTitle = label(primaryCard, "PC 연결", 18);
        cardTitle.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        cardTitle.setTextColor(MicControlButton.INK);
        cardTitle.setPadding(0, 0, 0, 0);

        primaryButton = new MicControlButton(this);
        primaryButton.setPresentation("연결 시작", false);
        primaryButton.setOnClickListener(v -> {
            if (MicService.running) {
                manualDisconnect = true;
                requestId++;
                discoveryCancelled = true;
                starting = false;
                stopService(new Intent(this, MicService.class));
            } else {
                discover(tetheringMonitor == null || !tetheringMonitor.isTetheringActive(), true);
            }
        });
        LinearLayout.LayoutParams primaryLp = new LinearLayout.LayoutParams(dp(144), dp(144));
        primaryLp.topMargin = dp(14);
        primaryLp.bottomMargin = dp(12);
        primaryCard.addView(primaryButton, primaryLp);

        status = label(primaryCard, MicService.status, 14);
        status.setGravity(Gravity.CENTER);
        status.setTextColor(MicControlButton.MUTED);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        status.setPadding(dp(2), 0, dp(2), 0);

        connectionCard = new LinearLayout(this);
        connectionCard.setOrientation(LinearLayout.VERTICAL);
        connectionCard.setGravity(Gravity.CENTER_HORIZONTAL);
        LinearLayout.LayoutParams connectionLp = new LinearLayout.LayoutParams(-1, -2);
        connectionLp.topMargin = dp(8);
        primaryCard.addView(connectionCard, connectionLp);
        pcNameLabel = label(connectionCard, "", 15);
        pcNameLabel.setGravity(Gravity.CENTER);
        pcNameLabel.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        pcNameLabel.setPadding(0, 0, 0, 0);
        pcAddressLabel = label(connectionCard, "", 12);
        pcAddressLabel.setGravity(Gravity.CENTER);
        pcAddressLabel.setTextColor(MicControlButton.MUTED);
        pcAddressLabel.setPadding(0, 0, 0, 0);
        connectionCard.setVisibility(View.GONE);

        mute = new Button(this);
        mute.setText("음소거");
        mute.setOnClickListener(v -> MicService.muted = !MicService.muted);
        ghostButton(mute);
        mute.setVisibility(View.GONE);
        LinearLayout.LayoutParams muteLp = new LinearLayout.LayoutParams(-2, -2);
        muteLp.topMargin = dp(6);
        primaryCard.addView(mute, muteLp);

        speakerMode = button(layout, "블루투스 확성기", v -> openMegaphone());
        ghostButton(speakerMode);
        ((LinearLayout.LayoutParams)speakerMode.getLayoutParams()).topMargin = dp(10);

        advancedToggle = button(layout, "연결 옵션 보기", v -> toggleAdvanced());
        ghostButton(advancedToggle);
        advancedToggle.setBackgroundColor(android.graphics.Color.TRANSPARENT);
        ((LinearLayout.LayoutParams)advancedToggle.getLayoutParams()).topMargin = dp(4);

        advancedSection = new LinearLayout(this);
        advancedSection.setOrientation(LinearLayout.VERTICAL);
        advancedSection.setVisibility(View.GONE);
        layout.addView(advancedSection);

        LinearLayout findCard = card(advancedSection);
        TextView findTitle = label(findCard, "PC 찾기", 16);
        findTitle.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        label(findCard, "Wi-Fi는 PC와 같은 네트워크에 연결하세요. 유선은 폰 설정에서 USB 테더링을 켜세요.", 13);
        ghostButton(button(findCard, "Wi-Fi로 PC 찾기", v -> discover()));
        ghostButton(button(findCard, "USB 테더링으로 PC 찾기", v -> discoverTethering()));
        Button setup = button(advancedSection, "Windows용 PC 프로그램 받기", v -> showPcDownload());
        ghostButton(setup);
        ((LinearLayout.LayoutParams)setup.getLayoutParams()).topMargin = dp(9);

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

        ghostButton(button(manualSection, "수동으로 연결", v -> begin()));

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
            advancedToggle.setText("연결 옵션 접기");
        } else {
            advancedSection.setVisibility(View.GONE);
            advancedToggle.setText("연결 옵션 보기");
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

    private boolean megaphoneBusy() {
        return MegaphoneService.isActive() || MicrophoneSession.heldBy(MicrophoneSession.Mode.MEGAPHONE);
    }

    private void openMegaphone() {
        // Leaving the PC screen must not trigger a new automatic PC connection.
        manualDisconnect = true;
        discoveryCancelled = true;
        scanning = false;
        startActivity(new Intent(this, MegaphoneActivity.class));
    }

    private boolean blockPcWhileMegaphoneRuns() {
        if (!megaphoneBusy()) return false;
        Toast.makeText(this, "블루투스 확성기를 정지한 뒤 PC에 연결해 주세요.", Toast.LENGTH_SHORT).show();
        return true;
    }

    private void connectSelected(String address, String token) {
        connectSelected(address, token, null, null);
    }

    private void connectSelected(String address, String token, String name, String instance) {
        if (blockPcWhileMegaphoneRuns()) return;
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

    private void discover(boolean broadcast) { discover(broadcast, false); }

    private void discover(boolean broadcast, boolean preferSaved) {
        if (blockPcWhileMegaphoneRuns()) return;
        if (choosing || starting) return;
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
                if (!resumed || discoveryCancelled || megaphoneBusy()) return;
                String saved = prefs().getString("pcInstance", "");
                if (preferSaved && !MicService.running) {
                    for (Discovery.FoundPc pc : result) {
                        if (PcIdentity.matches(saved, pc.instance)) {
                            connectSelected(pc.address, pc.code, pc.name, pc.instance);
                            return;
                        }
                    }
                }
                if (result.isEmpty()) {
                    String message = scanError != null ? scanError : broadcast
                            ? "PC를 찾지 못했습니다. 두 기기의 Wi-Fi 이름이 같은지 확인하고 PC에서 수신 시작을 눌러 주세요."
                            : "테더링 네트워크에서 PC를 찾지 못했습니다.";
                    if (!MicService.running) MicService.status = message;
                    status.setText(message);
                } else {
                    choosing = true;
                    String[] names = new String[result.size()];
                    for (int i = 0; i < result.size(); i++) names[i] = result.get(i).name + " (" + result.get(i).address + ")";
                    new AlertDialog.Builder(this).setTitle("연결할 PC 선택").setItems(names, (dialog, which) -> {
                        Discovery.FoundPc pc = result.get(which);
                        connectSelected(pc.address, pc.code, pc.name, pc.instance);
                    }).setNegativeButton("취소", null)
                      .setOnDismissListener(dialog -> choosing = false).show();
                }
            });
        }, broadcast ? "DontBuyMic-discovery" : "DontBuyMic-tether").start();
    }

    private void discover() { discover(true); }

    private void discoverTethering() { discover(false); }

    private void trySavedPc() {
        if (manualDisconnect || MicService.rejected || starting || scanning || choosing || MicService.running || megaphoneBusy()) return;
        if (prefs().getString("host", "").isEmpty()) return;
        discover(true, true);
    }

    private void onTetheringActivated() {
        if (!resumed || isDestroyed() || isFinishing() || manualDisconnect || MicService.rejected || megaphoneBusy()) return;
        if (!starting && !scanning && !choosing && !MicService.running) discover(false, true);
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

    private int dp(float n) {
        return Math.round(n * getResources().getDisplayMetrics().density);
    }

    /** Compact secondary touch target, with an accessible minimum hit area. */
    private void ghostButton(Button view) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.WHITE);
        bg.setStroke(dp(1), 0xffd5dfef);
        bg.setCornerRadius(dp(14));
        view.setBackground(new android.graphics.drawable.RippleDrawable(
                android.content.res.ColorStateList.valueOf(0x20245ee8), bg, null));
        view.setMinHeight(dp(48));
        view.setMinimumHeight(dp(48));
        view.setPadding(dp(13), dp(8), dp(13), dp(8));
        view.setAllCaps(false);
        view.setTextSize(14);
        view.setTextColor(MicControlButton.INK);
    }

    private void begin() { begin(null, null); }

    private void begin(String name, String instance) {
        if (blockPcWhileMegaphoneRuns()) return;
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
        pendingName = name;
        pendingInstance = instance;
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
        if (request == 2 || (request == 1 && results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED)) begin(pendingName, pendingInstance);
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
        else if (!pendingUsb) trySavedPc();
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
