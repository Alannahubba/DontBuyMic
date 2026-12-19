"""DontBuyMic v1: authenticated TCP, 48 kHz mono PCM16 little-endian.

Stage 10 additions:
  * AudioBuffer tracks monotonic packet count and last-receive timestamp so
    the app can distinguish connected-but-silent from no-data-at-all.
  * Receiver detects inactivity (no packets for INACTIVITY_SECONDS while a
    client is connected) and reports it through the report callback.
  * All counters reset on disconnect / new session.
"""
from collections import deque
import hmac
import socket
import threading
import time

RATE = 48000
FRAMES = 960
PACKET_BYTES = FRAMES * 2
PORT = 48765

# Seconds of silence (no packets at all) before inactivity is reported.
INACTIVITY_SECONDS = 5.0


def read_exact(sock, length):
    data = bytearray()
    while len(data) < length:
        block = sock.recv(length - len(data))
        if not block:
            raise EOFError("연결 종료")
        data.extend(block)
    return bytes(data)


class AudioBuffer:
    """Thread-safe PCM packet queue with monotonic receive tracking."""

    def __init__(self):
        self.lock = threading.Lock()
        self.tail = None
        self.partial = bytearray()
        self.wifi_stream = False
        self.short_reads = self.debt = 0
        self.started = False
        self.generation = 0
        self.fast = False
        self.missing = self.discarded = 0
        self.data = deque(maxlen=6)
        self.ready = False
        self.packets_received = 0
        self.last_packet_time = 0.0
        self.silent_count = 0

    def clear(self):
        with self.lock:
            self.generation += 1
            self.started = False
            self.debt = 0
            self.tail = None
            self.data.clear()
            self.ready = False
            self.packets_received = 0
            self.last_packet_time = 0.0
            self.silent_count = 0

    def put(self, packet):
        if len(packet) != PACKET_BYTES:
            raise ValueError("Invalid PCM frame")
        with self.lock:
            self._enqueue(packet)

    def set_fast(self, enabled):
        with self.lock:
            if self.fast != enabled:
                self.data.clear()
                self.tail = None
                self.ready = False
                self.started = False
                self.debt = 0
                self.generation += 1
                self.fast = enabled

    def feed_pcm(self, chunk):
        # Keep incomplete samples across TCP reads, including output restarts.
        with self.lock:
            # The Android Wi-Fi path writes 480 samples. Require a repeated
            # half-frame cadence; USB and ADB write full 960-sample blocks.
            if not self.wifi_stream:
                self.short_reads = self.short_reads + 1 if len(chunk) == PACKET_BYTES // 2 else 0
                self.wifi_stream = self.short_reads >= 3
            self.partial.extend(chunk)
            unit = PACKET_BYTES // 2 if self.fast else PACKET_BYTES
            while len(self.partial) >= unit:
                self._enqueue(bytes(self.partial[:unit]))
                del self.partial[:unit]

    def _enqueue(self, packet):
        self.data.append(packet)
        self.packets_received += 1
        self.last_packet_time = time.monotonic()
        self.silent_count = 0 if any(packet) else self.silent_count + 1
        if self.fast:
            while sum(map(len, self.data)) > 2 * PACKET_BYTES:
                self.data.popleft()
                self.discarded += 1
                self.debt = max(0, self.debt - 1)
        if self.fast or len(self.data) >= 2:
            self.ready = True

    def pop_half(self, conceal=False):
        """Consume 10 ms at a time without waiting for a full packet on underrun."""
        with self.lock:
            if self.tail is not None:
                block, self.tail = self.tail, None
                return block
            if not conceal:
                self.debt = 0
            # Only discard surplus audio. Never consume the sole live block
            # repeatedly when the sender and playback clocks drift apart.
            while self.debt and len(self.data) > 1:
                self.data.popleft()
                self.discarded += 1
                self.debt -= 1
            if not self.data:
                self.ready = False
                self.missing += 1
                if conceal and self.started:
                    self.debt = min(4, self.debt + 1)
                    return None
                return bytes(PACKET_BYTES // 2)
            self.started = True
            packet = self.data.popleft()
            if len(packet) == PACKET_BYTES // 2:
                return packet
            self.tail = packet[PACKET_BYTES // 2:]
            return packet[:PACKET_BYTES // 2]

    def pop(self):
        with self.lock:
            if not self.ready or not self.data:
                self.ready = False
                self.missing += 1
                return bytes(PACKET_BYTES)
            return self.data.popleft()

    def stats(self):
        """Return a snapshot of the tracking counters (thread-safe)."""
        with self.lock:
            return {
                "packets_received": self.packets_received,
                "last_packet_time": self.last_packet_time,
                "silent_count": self.silent_count,
                "queued": len(self.data),
            }


class Receiver:
    def __init__(self, token, buffer, report, port=PORT, host="0.0.0.0"):
        self.token, self.buffer, self.report = token, buffer, report
        self.port, self.host = port, host
        self.stopping = threading.Event()
        self.listener = None
        self.client = None
        self.thread = None
        self.connected = False
        self.client_address = None

    def start(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind((self.host, self.port))
            listener.listen(4)
            listener.settimeout(0.5)
        except Exception:
            listener.close()
            raise
        self.listener = listener
        self.port = listener.getsockname()[1]
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        try:
            while not self.stopping.is_set():
                try:
                    conn, address = self.listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                self.client = conn
                self.client_address = address
                try:
                    conn.settimeout(4)
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    header = read_exact(conn, 10)
                    expected = b"SM01" + self.token.encode("ascii")
                    if not hmac.compare_digest(header, expected):
                        conn.sendall(b"NO")
                        self.report("연결 코드가 다른 요청을 거절했습니다.")
                        continue
                    conn.sendall(b"OK")
                    self.buffer.clear()
                    self.buffer.partial.clear()
                    self.buffer.short_reads = 0
                    self.buffer.wifi_stream = False
                    self.connected = True
                    self.report(f"연결됨 · {address[0]}")
                    last_activity = time.monotonic()
                    inactivity_reported = False
                    while not self.stopping.is_set():
                        try:
                            packet = conn.recv(PACKET_BYTES)
                            if not packet:
                                raise EOFError
                        except socket.timeout:
                            now = time.monotonic()
                            if (not inactivity_reported
                                    and now - last_activity > INACTIVITY_SECONDS):
                                self.report("오디오 데이터가 끊어졌습니다. 휴대폰을 확인하세요.")
                                inactivity_reported = True
                            continue
                        except (OSError, EOFError):
                            raise
                        self.buffer.feed_pcm(packet)
                        last_activity = time.monotonic()
                        inactivity_reported = False
                except (OSError, EOFError):
                    if not self.stopping.is_set():
                        self.report("휴대폰 연결 대기 중 · 끊어지면 자동 재연결")
                finally:
                    conn.close()
                    self.client = None
                    self.client_address = None
                    self.connected = False
                    self.buffer.clear()
        finally:
            self.listener.close()

    def stop(self):
        self.stopping.set()
        for sock in (self.client, self.listener):
            if sock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        if self.thread:
            self.thread.join(timeout=2)
        self.buffer.clear()
