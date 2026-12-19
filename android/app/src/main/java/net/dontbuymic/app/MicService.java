package net.dontbuymic.app;

import android.app.*;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.*;
import android.os.*;
import java.io.*;
import java.net.*;
import java.nio.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

public class MicService extends Service {
    public static volatile boolean running = false, muted = false;
    /**
     * True when the PC refused the connection code.  Automatic reconnect must
     * stop on an authentication rejection, so the activity reads this flag and
     * refuses to reconnect on its own until the user starts a connection again.
     */
    public static volatile boolean rejected = false;
    public static volatile String status = "PC 자동 찾기 또는 PC의 USB 자동 연결을 눌러주세요.";
    public static volatile boolean streaming;
    public static volatile String targetHost = "";
    private volatile boolean active;
    private volatile Socket socket;
    private Thread worker;
    private PowerManager.WakeLock wakeLock;
    private ScheduledExecutorService watchdog;
    private volatile long lastWrite;
    // Check the connected socket, not the default route: Wi-Fi may stay on
    // while the stream itself goes over USB tethering or adb reverse.
    private boolean usesWifi(Socket connection) {
        InetAddress local = connection.getLocalAddress();
        if (local.isLoopbackAddress()) return false;
        try {
            android.net.ConnectivityManager cm = getSystemService(android.net.ConnectivityManager.class);
            for (android.net.Network network : cm.getAllNetworks()) {
                android.net.NetworkCapabilities caps = cm.getNetworkCapabilities(network);
                if (caps == null || !caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI)) continue;
                android.net.LinkProperties links = cm.getLinkProperties(network);
                if (links == null) continue;
                for (android.net.LinkAddress addr : links.getLinkAddresses()) {
                    if (local.equals(addr.getAddress())) return true;
                }
            }
        } catch (RuntimeException ignored) {
            // Keep the original block size when route information is unavailable.
        }
        return false;
    }

    private static final int RATE = 48000, SAMPLES = 960, PORT = 48765;
    // Retry backoff after a connection loss: 2, 5, 10, 30 seconds, then 30s
    // forever while the service stays in the foreground.
    private static final long[] BACKOFF_MS = {2000, 5000, 10000, 30000};

    @Override public int onStartCommand(Intent intent, int flags, int id) {
        if (intent != null && "stop".equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (active || intent == null) return START_NOT_STICKY;
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel("mic", "마이크 전송", NotificationManager.IMPORTANCE_LOW));
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 1, new Intent(this, MicService.class).setAction("stop"), PendingIntent.FLAG_IMMUTABLE);
        Notification notification = new Notification.Builder(this, "mic")
            .setContentTitle("DontBuyMic 마이크 전송")
            .setContentText("탭하여 열기 · 중지를 누르면 마이크 해제")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentIntent(open).setOngoing(true)
            .addAction(new Notification.Action.Builder(null, "중지", stop).build()).build();
        if (Build.VERSION.SDK_INT >= 30) startForeground(1, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        else startForeground(1, notification);
        active = running = true;
        muted = false;
        rejected = false;
        PowerManager power = getSystemService(PowerManager.class);
        wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "DontBuyMic:stream");
        wakeLock.acquire();
        // SO_TIMEOUT applies to reads only. Close a stalled write from another thread.
        watchdog = Executors.newSingleThreadScheduledExecutor();
        watchdog.scheduleWithFixedDelay(() -> {
            // A completed write resets lastWrite to zero. Never subtract a second
            // volatile read from the clock or close a replacement connection.
            Socket observed = socket;
            long started = lastWrite;
            if (observed == null || started == 0 || !active) return;
            long elapsed = SystemClock.elapsedRealtime() - started;
            if (elapsed > 4000 && socket == observed && lastWrite == started) {
                if (BuildConfig.DEBUG) android.util.Log.w("DBM-Diag", "Stalled PCM write " + elapsed + " ms");
                try { observed.close(); } catch (IOException ignored) {}
            }
        }, 1, 1, TimeUnit.SECONDS);
        String host = intent.getStringExtra("host"), code = intent.getStringExtra("code");
        String pcName = intent.getStringExtra("pcName");
        String pcInstance = intent.getStringExtra("pcInstance");
        worker = new Thread(() -> transmit(host, code, pcName, pcInstance), "DontBuyMic-audio");
        worker.start();
        return START_NOT_STICKY;
    }

    private void transmit(String host, String code, String pcName, String pcInstance) {
        android.os.Process.setThreadPriority(android.os.Process.THREAD_PRIORITY_AUDIO);
        boolean fatal = false;
        int attempt = 0;
        String phase = "";
        try {
            while (active) {
                AudioRecord recorder = null;
                try {
                    targetHost = host;
                    status = attempt == 0 ? "PC에 연결 중…"
                            : "재연결 중… (" + (attempt + 1) + "회)";
                    phase = "TCP 연결";
                    Socket connection = new Socket();
                    socket = connection;
                    connection.setTcpNoDelay(true);
                    connection.setSoTimeout(5000);
                    connection.setSendBufferSize(8192);
                    if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "TCP connecting");
                    connection.connect(new InetSocketAddress(host, PORT), 4000);
                    if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "TCP connected");
                    phase = "PC 인증";
                    OutputStream output = connection.getOutputStream();
                    output.write(("SM01" + code).getBytes(StandardCharsets.US_ASCII));
                    DataInputStream input = new DataInputStream(connection.getInputStream());
                    byte[] response = new byte[2];
                    input.readFully(response);
                    if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", response[0] == 'O' && response[1] == 'K' ? "Authentication OK" : "Authentication refused");
                    if (response[0] != 'O' || response[1] != 'K') {
                        // The PC rejected the saved code: retrying cannot help
                        // until the user enters a new one, so stop here.  The
                        // rejection is published so the activity's automatic
                        // reconnect (including a tethering-triggered one) does
                        // not keep dialling with a refused code.
                        status = "연결 코드가 다릅니다. 중지 후 코드를 확인하세요.";
                        rejected = true;
                        fatal = true;
                        break;
                    }
                    // Authentication succeeded: save credentials and PC identity.
                    // This is the only place where credentials are persisted,
                    // ensuring a wrong or stale code never overwrites saved identity.
                    android.content.SharedPreferences prefs = getSharedPreferences("net.dontbuymic.app_preferences", MODE_PRIVATE);
                    if (pcInstance == null && host.equals(prefs.getString("host", ""))
                            && code.equals(prefs.getString("code", ""))) {
                        pcInstance = prefs.getString("pcInstance", "");
                        pcName = prefs.getString("pcName", "");
                    }
                    prefs.edit()
                        .putString("host", host)
                        .putString("code", code)
                        .putString("pcName", pcName != null ? pcName : "")
                        .putString("pcInstance", pcInstance != null ? pcInstance : "")
                        .apply();
                    phase = "마이크 초기화";
                    int minimum = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
                    if (minimum <= 0) throw new IllegalStateException("48kHz 마이크를 지원하지 않습니다.");
                    recorder = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE,
                        AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, Math.max(minimum * 2, 7680));
                    if (recorder.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException("마이크 초기화 실패");
                    recorder.startRecording();
                    if (recorder.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) throw new IllegalStateException("마이크 시작 실패");
                    status = "전송 준비 중…";
                    attempt = 0;
                    final int blockSamples = usesWifi(connection) ? SAMPLES / 2 : SAMPLES;
                    if (BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "PCM block samples=" + blockSamples);
                    short[] samples = new short[blockSamples];
                    ByteBuffer packet = ByteBuffer.allocate(blockSamples * 2).order(ByteOrder.LITTLE_ENDIAN);
                    int sent = 0;
                    while (active) {
                        phase = "마이크 읽기";
                        int count = 0;
                        while (active && count < blockSamples) {
                            int read = recorder.read(samples, count, blockSamples - count, AudioRecord.READ_BLOCKING);
                            if (read <= 0) throw new IOException("마이크 읽기 실패: " + read);
                            count += read;
                        }
                        if (!active) break;
                        packet.clear();
                        boolean silence = muted;
                        for (short sample : samples) packet.putShort(silence ? (short)0 : sample);
                        phase = "음성 전송";
                        lastWrite = SystemClock.elapsedRealtime();
                        try {
                            output.write(packet.array());
                        } finally {
                            lastWrite = 0;
                        }
                        if (sent == 0 && active) {
                            streaming = true;
                            status = "전송 중 · 48kHz 모노";
                        }
                        if (++sent == RATE / blockSamples && BuildConfig.DEBUG) android.util.Log.i("DBM-Diag", "Sent one second of PCM (96000 bytes)");
                    }
                } catch (SecurityException | IllegalStateException error) {
                    if (!active) break;
                    streaming = false;
                    if (BuildConfig.DEBUG) android.util.Log.e("DBM-Diag", phase, error);
                    status = phase + " 오류: " + error.getMessage();
                    fatal = true;
                    break;
                } catch (IOException error) {
                    if (!active) break;
                    streaming = false;
                    if (BuildConfig.DEBUG) android.util.Log.e("DBM-Diag", phase, error);
                    // Temporary network loss or a PC that is restarting: retry
                    // with increasing delays.  The saved PC may have a new IP
                    // after a restart, so re-discover it by name when the
                    // direct address keeps failing.
                    closeSocket();
                    if (recorder != null) {
                        recorder.release();
                        recorder = null;
                    }
                    attempt++;
                    long delay = BACKOFF_MS[Math.min(attempt - 1, BACKOFF_MS.length - 1)];
                    String detail = String.valueOf(error.getMessage());
                    boolean unreachable = error instanceof NoRouteToHostException
                            || detail.contains("EHOSTUNREACH") || detail.contains("ENETUNREACH");
                    String reason = unreachable ? "PC에 도달할 수 없습니다. 같은 Wi-Fi인지, PC 주소가 바뀌었는지 확인하세요."
                            : detail.contains("ECONNREFUSED") ? "PC에서 수신 시작을 눌러 주세요."
                            : error instanceof SocketTimeoutException ? "응답 시간이 초과됐습니다. PC 수신 상태를 확인하세요."
                            : error instanceof EOFException ? "PC가 연결을 종료했습니다."
                            : phase + " 실패 · " + error.getClass().getSimpleName();
                    status = reason + "\n" + (delay / 1000) + "초 후 재시도 (" + attempt + "회)";
                    if (((unreachable && attempt == 1) || attempt % 3 == 0) && !"127.0.0.1".equals(host) && host.equals(getSharedPreferences("net.dontbuymic.app_preferences", MODE_PRIVATE).getString("host", ""))) {
                        String found = rediscoverSavedPc();
                        if (active && found != null && !found.equals(host + " " + code)) {
                            String[] parts = found.split(" ", 2);
                            host = parts[0];
                            code = parts[1];
                            attempt = 0;
                            delay = 0;
                        }
                    }
                    if (!sleepInterruptibly(delay)) break;
                } finally {
                    lastWrite = 0;
                    closeSocket();
                    if (recorder != null) {
                        try { recorder.stop(); } catch (IllegalStateException ignored) {}
                        recorder.release();
                    }
                }
            }
        } finally {
            if (active) {
                if (!fatal) status = "전송 중지됨";
                running = false;
            }
            // Do not let a finishing old worker stop a newly started service.
            if (active) new Handler(Looper.getMainLooper()).post(() -> stopSelf());
        }
    }

    /** Sleeps for the given time; returns false when interrupted (service stopping). */
    private boolean sleepInterruptibly(long millis) {
        if (millis <= 0) return active;
        try { Thread.sleep(millis); }
        catch (InterruptedException e) { return false; }
        return active;
    }

    /**
     * Re-finds the previously authenticated PC on the local network after its
     * IP address changed (for example following a PC restart).  The PC is
     * recognised by its persistent instance identifier or by the saved host
     * address.  Name-only matching is removed: names can collide or change.
     *
     * @return "address code" of the matching PC, or null when not found.
     */
    private String rediscoverSavedPc() {
        android.content.SharedPreferences prefs = getSharedPreferences("net.dontbuymic.app_preferences", MODE_PRIVATE);
        String savedHost = prefs.getString("host", "");
        String savedInstance = prefs.getString("pcInstance", "");
        if (savedHost == null || savedHost.isEmpty()) return null;
        try {
            for (Discovery.FoundPc pc : Discovery.scan(this, true)) {
                // Match by persistent instance identifier (preferred) or by address.
                boolean same = savedInstance != null && !savedInstance.isEmpty()
                        ? savedInstance.equals(pc.instance) : savedHost.equals(pc.address);
                if (same) return pc.address + " " + pc.code;
            }
        } catch (Exception ignored) {}
        return null;
    }

    private void closeSocket() {
        Socket connection = socket;
        if (connection != null) try { connection.close(); } catch (IOException ignored) {}
    }

    @Override public void onDestroy() {
        active = false;
        streaming = false;
        targetHost = "";
        if (running) status = "전송 중지됨";
        closeSocket();
        if (watchdog != null) watchdog.shutdownNow();
        if (worker != null) {
            worker.interrupt();
            try { worker.join(1200); } catch (InterruptedException ignored) {}
        }
        running = false;
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}