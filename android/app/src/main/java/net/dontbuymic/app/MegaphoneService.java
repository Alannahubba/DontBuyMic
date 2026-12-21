package net.dontbuymic.app;

import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioDeviceCallback;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;

/** Owns capture while the UI is hidden. No automatic restart or audio persistence. */
public final class MegaphoneService extends Service {
    private static final String CHANNEL = "megaphone_running";
    private static final String START = "net.dontbuymic.app.MEGAPHONE_START";
    private static final String STOP = "net.dontbuymic.app.MEGAPHONE_STOP";
    private static final int ID = 71;
    // Service and activity access the projection only on the main thread.
    private static boolean active;
    private static String status = "";
    private static Runnable observer;

    static boolean isActive() { return active; }
    static String status() { return status; }
    static void observe(Runnable callback) { observer = callback; }
    static void unobserve(Runnable callback) {
        if (observer == callback) observer = null;
    }
    private static void publish(boolean running, String text) {
        active = running;
        status = text;
        if (observer != null) observer.run();
    }
    static void start(Context context, int target) {
        if (active) return;
        if (MicService.running || MicrophoneSession.heldBy(MicrophoneSession.Mode.PC)) {
            publish(false, "PC 마이크 전송을 먼저 정지해 주세요.");
            return;
        }
        publish(true, "폰 마이크와 블루투스 출력 확인 중…");
        try {
            context.startForegroundService(new Intent(context, MegaphoneService.class)
                    .setAction(START).putExtra("target", target));
        } catch (RuntimeException ex) {
            publish(false, "확성기를 시작하지 못했어요. 앱을 열어 둔 상태에서 다시 시도해 주세요.");
        }
    }
    static void requestStop(Context context) {
        if (active) context.startService(new Intent(context, MegaphoneService.class).setAction(STOP));
    }
    static boolean notificationsAllowed(Context context) {
        NotificationManager nm = context.getSystemService(NotificationManager.class);
        NotificationChannel channel = nm.getNotificationChannel(CHANNEL);
        return nm.areNotificationsEnabled()
                && (channel == null || channel.getImportance() != NotificationManager.IMPORTANCE_NONE);
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private AudioManager audio;
    private Megaphone current;
    private PowerManager.WakeLock wake;
    private boolean watching;
    private final AudioDeviceCallback devices = new AudioDeviceCallback() {
        @Override public void onAudioDevicesRemoved(AudioDeviceInfo[] removed) {
            Megaphone session = current;
            if (session == null) return;
            for (AudioDeviceInfo device : removed) {
                if (session.usesDevice(device.getId())) {
                    session.stop("블루투스 또는 마이크 연결이 바뀌어 중지했어요.");
                    return;
                }
            }
        }
    };

    @Override public IBinder onBind(Intent intent) { return null; }

    @SuppressLint("WakelockTimeout") // Explicitly held only for this user-started audio session.
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (STOP.equals(action)) {
            if (current != null) {
                current.stop("확성기를 중지했어요.");
                publish(true, "확성기 중지 중…");
            } else if (!active) {
                stopSelf();
            }
            return START_NOT_STICKY;
        }
        if (!START.equals(action)) { stopSelf(); return START_NOT_STICKY; }
        if (current != null) return START_NOT_STICKY;
        MicrophoneSession acquired = null;
        try {
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "확성기 실행 중", NotificationManager.IMPORTANCE_LOW));
            if (Build.VERSION.SDK_INT >= 30) {
                startForeground(ID, notification("블루투스 연결 확인 중"),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE | ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
            } else {
                startForeground(ID, notification("블루투스 연결 확인 중"));
            }
            audio = getSystemService(AudioManager.class);
            AudioDeviceInfo target = null;
            for (AudioDeviceInfo device : audio.getDevices(AudioManager.GET_DEVICES_OUTPUTS)) {
                if (Megaphone.isBluetoothMedia(device) && device.getId() == intent.getIntExtra("target", -1)) {
                    target = device;
                    break;
                }
            }
            if (target == null || !notificationsAllowed(this)) {
                finishSession(target == null ? "선택한 블루투스 스피커가 연결되어 있지 않아요."
                        : "정지 버튼을 표시하려면 확성기 알림을 허용해 주세요.");
                return START_NOT_STICKY;
            }
            acquired = MicrophoneSession.acquire(MicrophoneSession.Mode.MEGAPHONE);
            if (acquired == null) {
                finishSession("다른 마이크 기능을 정지한 뒤 다시 시작해 주세요.");
                return START_NOT_STICKY;
            }
            final MicrophoneSession owner = acquired;
            audio.registerAudioDeviceCallback(devices, main);
            watching = true;
            wake = getSystemService(PowerManager.class)
                    .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DontBuyMic:Megaphone");
            wake.setReferenceCounted(false);
            wake.acquire();
            current = new Megaphone(audio, main, target, new Megaphone.Callback() {
                @SuppressLint("MissingPermission") // Notification permission checked before audio starts.
                @Override public void live(Megaphone session, String name) {
                    if (current != session || session.stopping()) return;
                    publish(true, "출력 중 · " + name);
                    nm.notify(ID, notification("출력 중 · " + name));
                }
                @Override public void finished(Megaphone session, String why) {
                    owner.release();
                    if (current == session) finishSession(why);
                }
            });
            current.start();
        } catch (RuntimeException ex) {
            if (acquired != null) acquired.release();
            finishSession("마이크를 시작하지 못했어요. 권한을 확인하고 앱에서 다시 시작해 주세요.");
        }
        return START_NOT_STICKY;
    }

    private Notification notification(String text) {
        PendingIntent open = PendingIntent.getActivity(this, 1,
                new Intent(this, MegaphoneActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP),
                PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 2,
                new Intent(this, MegaphoneService.class).setAction(STOP), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now).setContentTitle("DontBuyMic 확성기")
                .setContentText(text).setContentIntent(open).setVisibility(Notification.VISIBILITY_PUBLIC)
                .setOngoing(true).setOnlyAlertOnce(true)
                .addAction(new Notification.Action.Builder(null, "정지", stop).build())
                .build();
    }

    private void releaseResources() {
        Megaphone session = current;
        current = null;
        if (session != null) session.stop("확성기를 중지했어요.");
        if (watching) {
            watching = false;
            audio.unregisterAudioDeviceCallback(devices);
        }
        if (wake != null) {
            if (wake.isHeld()) wake.release();
            wake = null;
        }
    }

    private void finishSession(String message) {
        releaseResources();
        stopForeground(STOP_FOREGROUND_REMOVE);
        stopSelf();
        publish(false, message);
    }

    @Override public void onDestroy() {
        boolean running = current != null;
        releaseResources();
        stopForeground(STOP_FOREGROUND_REMOVE);
        if (running) publish(false, "확성기를 중지했어요.");
        super.onDestroy();
    }
}
