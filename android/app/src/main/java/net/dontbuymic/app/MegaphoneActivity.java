package net.dontbuymic.app;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.content.res.ColorStateList;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.view.Gravity;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import java.util.ArrayList;

public final class MegaphoneActivity extends Activity {
    private static final int ASK_MIC = 8;
    private static final int ASK_NOTIFICATION = 9;
    private static final String NOTIFICATION_ASKED = "notificationAsked";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ArrayList<AudioDeviceInfo> speakers = new ArrayList<>();
    private AudioManager audio;
    private Spinner picker;
    private TextView status;
    private MicControlButton toggle;
    private static final int BACKGROUND = 0xFFF2F5FA;
    private static final int INK = 0xFF14243B;
    private static final int MUTED = 0xFF53657D;
    private static final int ACCENT = 0xFF245EE8;
    private static final int BORDER = 0xFFDCE4F0;
    private boolean foreground;
    private final Runnable stateChanged = this::renderState;
    private final AudioDeviceCallback deviceEvents = new AudioDeviceCallback() {
        @Override public void onAudioDevicesAdded(AudioDeviceInfo[] devices) { renderState(); }
        @Override public void onAudioDevicesRemoved(AudioDeviceInfo[] devices) { renderState(); }
    };

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        audio = getSystemService(AudioManager.class);
        setVolumeControlStream(AudioManager.STREAM_MUSIC);
        getWindow().setStatusBarColor(BACKGROUND);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(BACKGROUND);
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        int p = dp(20);
        column.setPadding(p, p, p, p);
        column.setOnApplyWindowInsetsListener((v, i) -> {
            v.setPadding(p + i.getSystemWindowInsetLeft(), p + i.getSystemWindowInsetTop(),
                    p + i.getSystemWindowInsetRight(), p + i.getSystemWindowInsetBottom());
            return i;
        });
        scroll.addView(column);
        setContentView(scroll);

        action(column, "‹  PC 연결", false, this::finish);
        TextView title = label(column, "블루투스 확성기", 25, INK, true);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        margin(title, 9, 3);
        TextView subtitle = label(column, "PC 없이 스마트폰 마이크를 스피커로 출력해요.", 14, MUTED, false);
        margin(subtitle, 0, 17);

        LinearLayout micCard = card(column);
        micCard.setGravity(Gravity.CENTER_HORIZONTAL);
        TextView heading = label(micCard, "마이크", 15, INK, true);
        if (Build.VERSION.SDK_INT >= 28) heading.setAccessibilityHeading(true);
        heading.setGravity(Gravity.CENTER);
        margin(heading, 0, 10);

        toggle = new MicControlButton(this);
        toggle.setPresentation("시작", false);
        toggle.setEnabled(false);
        toggle.setOnClickListener(v -> toggle());
        LinearLayout.LayoutParams micSize = new LinearLayout.LayoutParams(dp(144), dp(144));
        micSize.gravity = Gravity.CENTER_HORIZONTAL;
        micCard.addView(toggle, micSize);

        status = label(micCard, "", 14, MUTED, false);
        status.setGravity(Gravity.CENTER);
        margin(status, 12, 0);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);

        LinearLayout outputCard = card(column);
        TextView outputLabel = label(outputCard, "출력 스피커", 16, INK, true);
        if (Build.VERSION.SDK_INT >= 28) outputLabel.setAccessibilityHeading(true);
        picker = new Spinner(this, Spinner.MODE_DROPDOWN);
        picker.setContentDescription("블루투스 출력 스피커 선택");
        picker.setMinimumHeight(dp(48));
        outputCard.addView(picker, new LinearLayout.LayoutParams(-1, -2));
        Button settings = action(outputCard, "블루투스 설정", true,
                () -> startActivity(new Intent(Settings.ACTION_BLUETOOTH_SETTINGS)));
        margin(settings, 3, 0);

        TextView tip = label(column, "화면을 꺼도 계속 출력돼요. 알림에서 정지할 수 있어요. 처음에는 스피커 볼륨을 낮춰 주세요.", 13, MUTED, false);
        margin(tip, 1, 0);
    }

    private int dp(int n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    private GradientDrawable rounded(int color, int radius, boolean border) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(dp(radius));
        if (border) shape.setStroke(dp(1), BORDER);
        return shape;
    }

    private LinearLayout card(LinearLayout parent) {
        LinearLayout result = new LinearLayout(this);
        result.setOrientation(LinearLayout.VERTICAL);
        result.setPadding(dp(16), dp(14), dp(16), dp(14));
        result.setBackground(rounded(Color.WHITE, 19, true));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(12);
        parent.addView(result, lp);
        return result;
    }

    private TextView label(LinearLayout parent, String text, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(null, Typeface.BOLD);
        parent.addView(view, new LinearLayout.LayoutParams(-1, -2));
        return view;
    }

    private void margin(View view, int top, int bottom) {
        LinearLayout.LayoutParams lp = (LinearLayout.LayoutParams) view.getLayoutParams();
        lp.topMargin = dp(top);
        lp.bottomMargin = dp(bottom);
        view.setLayoutParams(lp);
    }

    private Button action(LinearLayout parent, String text, boolean outlined, Runnable run) {
        Button button = new Button(this);
        button.setText(text);
        button.setTextColor(ACCENT);
        button.setTextSize(14);
        button.setTypeface(null, Typeface.BOLD);
        button.setAllCaps(false);
        button.setMinWidth(0);
        button.setMinimumWidth(0);
        button.setMinHeight(dp(48));
        button.setPadding(dp(10), dp(6), dp(10), dp(6));
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(0x19245EE8),
                outlined ? rounded(0xFFF2F6FF, 10, true) : null, rounded(Color.WHITE, 10, false)));
        button.setOnClickListener(v -> run.run());
        parent.addView(button, new LinearLayout.LayoutParams(-2, -2));
        return button;
    }

    @Override protected void onResume() {
        super.onResume();
        foreground = true;
        audio.registerAudioDeviceCallback(deviceEvents, main);
        MegaphoneService.observe(stateChanged);
        renderState();
    }

    @Override protected void onPause() {
        foreground = false;
        audio.unregisterAudioDeviceCallback(deviceEvents);
        MegaphoneService.unobserve(stateChanged);
        super.onPause();
    }

    private void renderState() {
        if (!foreground) return;
        if (MegaphoneService.isActive()) {
            picker.setEnabled(false);
            toggle.setPresentation("정지", true);
            toggle.setEnabled(true);
            String state = MegaphoneService.status();
            status.setTextColor(state.startsWith("출력 중") ? ACCENT : MUTED);
            status.setText(state);
        } else {
            refresh();
            if (!MegaphoneService.status().isEmpty()) status.setText(MegaphoneService.status());
        }
    }

    private void refresh() {
        int index = picker.getSelectedItemPosition();
        int previous = index >= 0 && index < speakers.size() ? speakers.get(index).getId() : -1;
        speakers.clear();
        ArrayList<String> names = new ArrayList<>();
        int next = 0;
        for (AudioDeviceInfo d : audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
            if (!Megaphone.isBluetoothMedia(d)) continue;
            if (d.getId() == previous) next = speakers.size();
            speakers.add(d);
            names.add(d.getProductName().toString());
        }
        if (names.isEmpty()) names.add("연결된 블루투스 미디어 스피커 없음");
        ArrayAdapter<String> adapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, names);
        adapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        picker.setAdapter(adapter);
        picker.setSelection(next);
        picker.setEnabled(!speakers.isEmpty());
        toggle.setPresentation("시작", false);
        toggle.setEnabled(!speakers.isEmpty());
        status.setTextColor(MUTED);
        status.setText(speakers.isEmpty() ? "블루투스 설정에서 스피커를 연결해 주세요." : "스피커를 고르고 시작하세요.");
    }

    private void toggle() {
        if (MegaphoneService.isActive()) {
            MegaphoneService.requestStop(this);
            return;
        }
        if (MicService.running || MicrophoneSession.heldBy(MicrophoneSession.Mode.PC)) {
            status.setText("PC 마이크 전송을 먼저 정지해 주세요.");
            return;
        }
        int index = picker.getSelectedItemPosition();
        if (!foreground || index < 0 || index >= speakers.size()) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, ASK_MIC);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            if (getPreferences(MODE_PRIVATE).getBoolean(NOTIFICATION_ASKED, false)
                    && !shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) {
                openNotificationSettings();
            } else {
                getPreferences(MODE_PRIVATE).edit().putBoolean(NOTIFICATION_ASKED, true).apply();
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, ASK_NOTIFICATION);
            }
            return;
        }
        if (!MegaphoneService.notificationsAllowed(this)) {
            status.setText("정지 버튼을 표시하려면 앱 알림을 허용해 주세요.");
            openNotificationSettings();
            return;
        }
        MegaphoneService.start(this, speakers.get(index).getId());
    }

    private void openNotificationSettings() {
        startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(request, permissions, grants);
        if (request == ASK_NOTIFICATION) {
            if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED) {
                status.setText("알림 권한이 허용됐어요. 시작을 눌러주세요.");
            } else {
                status.setText("정지 버튼을 표시하려면 앱 설정에서 알림을 허용해 주세요.");
            }
            return;
        }
        if (request != ASK_MIC) return;
        if (grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED && foreground && !MegaphoneService.isActive()) {
            status.setText("마이크 권한이 허용됐어요. 시작을 눌러주세요.");
        } else {
            status.setText("확성기에는 마이크 권한이 필요해요.");
        }
    }
}
