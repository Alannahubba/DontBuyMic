package net.dontbuymic.app;

import android.annotation.SuppressLint;
import android.media.AudioAttributes;
import android.media.AudioDeviceInfo;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRouting;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Handler;
import android.os.Process;
import android.os.SystemClock;
import java.util.List;

final class Megaphone {
    interface Callback {
        void live(Megaphone session, String name);
        void finished(Megaphone session, String why);
    }

    private static final int RATE = 48000;
    private static final int ENCODING = AudioFormat.ENCODING_PCM_16BIT;
    private static final int CHUNK = RATE / 100;
    private static final float INITIAL_GAIN = 0.40f;
    private final AudioManager manager;
    private final Handler main;
    private final AudioDeviceInfo target;
    private final Callback callback;
    private final Object guard = new Object();
    private volatile String stopReason;
    private volatile int inputId = -1;
    private volatile boolean live;
    private AudioTrack playing;
    private AudioRecord recording;

    Megaphone(AudioManager manager, Handler main, AudioDeviceInfo target, Callback callback) {
        this.manager = manager;
        this.main = main;
        this.target = target;
        this.callback = callback;
    }

    static boolean isBluetoothMedia(AudioDeviceInfo d) {
        return d != null && d.isSink() && (d.getType() == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
            || (Build.VERSION.SDK_INT >= 31 && (d.getType() == AudioDeviceInfo.TYPE_BLE_SPEAKER
                                                || d.getType() == AudioDeviceInfo.TYPE_BLE_HEADSET)));
    }

    boolean usesDevice(int id) { return target.getId() == id || inputId == id; }

    boolean stopping() { return stopReason != null; }

    void start() { new Thread(this::pump, "BluetoothMegaphone").start(); }

    void stop(String reason) {
        synchronized (guard) {
            if (stopReason == null) stopReason = reason;
            if (playing != null) {
                try { playing.setVolume(0f); } catch (RuntimeException ignored) { }
            }
        }
    }

    private boolean rightRoutes(AudioRecord in, AudioTrack out) {
        AudioDeviceInfo mic = in.getRoutedDevice();
        if (mic == null || mic.getId() != inputId || mic.getType() != AudioDeviceInfo.TYPE_BUILTIN_MIC) return false;
        if (Build.VERSION.SDK_INT >= 36) {
            List<AudioDeviceInfo> routes = out.getRoutedDevices();
            return routes.size() == 1 && isBluetoothMedia(routes.get(0)) && routes.get(0).getId() == target.getId();
        }
        AudioDeviceInfo routed = out.getRoutedDevice();
        return isBluetoothMedia(routed) && routed.getId() == target.getId();
    }

    private final AudioRouting.OnRoutingChangedListener routing = ignored -> {
        synchronized (guard) {
            if (!live || playing == null || recording == null) return;
            try {
                if (!rightRoutes(recording, playing)) stop("오디오 경로가 바뀌어 중지했어요.");
            } catch (RuntimeException ex) {
                stop("오디오 경로를 확인할 수 없어 중지했어요.");
            }
        }
    };

    private AudioDeviceInfo builtInMic() {
        for (AudioDeviceInfo d : manager.getDevices(AudioManager.GET_DEVICES_INPUTS))
            if (d.isSource() && d.getType() == AudioDeviceInfo.TYPE_BUILTIN_MIC) return d;
        return null;
    }

    @SuppressLint("MissingPermission") // MegaphoneActivity grants RECORD_AUDIO before creating a session.
    private void pump() {
        AudioRecord in = null;
        AudioTrack out = null;
        AudioFocusRequest focus = null;
        boolean focusHeld = false;
        String fallback = "확성기를 중지했어요.";
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO);
            if (stopping()) return;
            AudioDeviceInfo mic = builtInMic();
            if (mic == null || !isBluetoothMedia(target)) {
                fallback = "폰의 내장 마이크 또는 블루투스 스피커가 없어요.";
                return;
            }
            inputId = mic.getId();
            AudioAttributes attrs = new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
            focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                    .setAudioAttributes(attrs).setWillPauseWhenDucked(true)
                    .setOnAudioFocusChangeListener(change -> {
                        if (change < 0) stop("다른 앱이 소리를 사용해 중지했어요.");
                    }, main).build();
            focusHeld = manager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
            if (!focusHeld) {
                fallback = "다른 앱이 오디오를 사용 중이에요. 재생을 멈춘 후 다시 시작해 주세요.";
                return;
            }

            int inBytes = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, ENCODING);
            int outBytes = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, ENCODING);
            if (inBytes <= 0 || outBytes <= 0) {
                fallback = "이 기기에서 확성기 오디오 형식을 열 수 없어요.";
                return;
            }
            in = new AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.MIC)
                    .setAudioFormat(new AudioFormat.Builder().setEncoding(ENCODING)
                        .setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_IN_MONO).build())
                    .setBufferSizeInBytes(Math.max(inBytes, CHUNK * 4)).build();
            out = new AudioTrack.Builder().setAudioAttributes(attrs)
                    .setAudioFormat(new AudioFormat.Builder().setEncoding(ENCODING)
                        .setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
                    .setBufferSizeInBytes(Math.max(outBytes, CHUNK * 4)).build();
            if (in.getState() != AudioRecord.STATE_INITIALIZED || out.getState() != AudioTrack.STATE_INITIALIZED
                    || !in.setPreferredDevice(mic) || !out.setPreferredDevice(target)) {
                fallback = "선택한 스피커나 폰 마이크를 열 수 없어요.";
                return;
            }
            synchronized (guard) {
                if (stopping()) return;
                recording = in;
                playing = out;
                out.setVolume(0f);
            }
            in.addOnRoutingChangedListener(routing, main);
            out.addOnRoutingChangedListener(routing, main);
            if (stopping()) return;
            in.startRecording();
            out.play();
            if (in.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                fallback = "마이크를 시작하지 못했어요.";
                return;
            }
            // Prime with silence. No microphone frames enter AudioTrack until routes are proven.
            short[] silence = new short[CHUNK];
            long deadline = SystemClock.elapsedRealtime() + 1800;
            while (!stopping() && !rightRoutes(in, out) && SystemClock.elapsedRealtime() < deadline) {
                if (out.write(silence, 0, silence.length, AudioTrack.WRITE_NON_BLOCKING) < 0) break;
                SystemClock.sleep(12);
            }
            synchronized (guard) {
                if (stopping()) return;
                if (!rightRoutes(in, out)) {
                    fallback = "선택한 블루투스 출력과 폰 마이크를 확인하지 못했어요. 시스템 미디어 출력을 확인해 주세요.";
                    return;
                }
                live = true;
                out.setVolume(INITIAL_GAIN);
            }
            main.post(() -> callback.live(this, target.getProductName().toString()));
            short[] samples = new short[CHUNK];
            while (!stopping()) {
                int n = in.read(samples, 0, samples.length, AudioRecord.READ_BLOCKING);
                if (n < 0) { fallback = "마이크 입력이 끊겨 중지했어요."; break; }
                int offset = 0;
                while (offset < n && !stopping()) {
                    int k;
                    synchronized (guard) {
                        if (stopping()) break;
                        if (!rightRoutes(in, out)) {
                            stop("블루투스 오디오 경로가 바뀌어 중지했어요.");
                            break;
                        }
                        k = out.write(samples, offset, n - offset, AudioTrack.WRITE_NON_BLOCKING);
                    }
                    if (k < 0) { stop("스피커 출력이 끊겨 중지했어요."); break; }
                    if (k == 0) SystemClock.sleep(3);
                    else offset += k;
                }
            }
        } catch (SecurityException ex) {
            fallback = "마이크 권한 또는 Android 오디오 설정을 확인해 주세요.";
        } catch (RuntimeException ex) {
            fallback = "오디오 장치를 열지 못했어요. 블루투스를 다시 연결해 주세요.";
        } finally {
            synchronized (guard) {
                live = false;
                if (out != null) {
                    try { out.setVolume(0f); } catch (RuntimeException ignored) { }
                }
                playing = null;
                recording = null;
            }
            if (out != null) {
                try { out.removeOnRoutingChangedListener(routing); } catch (RuntimeException ignored) { }
                try { out.pause(); out.flush(); } catch (RuntimeException ignored) { }
                try { out.release(); } catch (RuntimeException ignored) { }
            }
            if (in != null) {
                try { in.removeOnRoutingChangedListener(routing); } catch (RuntimeException ignored) { }
                try { in.stop(); } catch (RuntimeException ignored) { }
                try { in.release(); } catch (RuntimeException ignored) { }
            }
            if (focusHeld) {
                try { manager.abandonAudioFocusRequest(focus); } catch (RuntimeException ignored) { }
            }
            String reason = stopReason == null ? fallback : stopReason;
            main.post(() -> callback.finished(this, reason));
        }
    }
}
