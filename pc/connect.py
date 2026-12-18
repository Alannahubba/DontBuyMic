"""Local PC discovery and USB connection setup."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import uuid

from core import PORT
from settings import settings_dir

DISCOVERY_PORT = 48766
QUERY = b"DBM_DISCOVER_1:"
INSTALL_ID_FILE_NAME = "install_id"


def installation_id():
    """Return this installation's stable identifier, creating it on first use.

    The identifier survives application and PC restarts so discovery clients
    can recognise the same PC after its IP address changes.  It is stored in
    the per-user directory the settings and adb helper already use, outside
    OneDrive and outside the PyInstaller temporary directory.  A missing or
    unreadable file is treated as a first run and a new identifier is written.
    """
    path = settings_dir() / INSTALL_ID_FILE_NAME
    try:
        existing = path.read_text(encoding="ascii").strip()
        if re.fullmatch(r"[a-f0-9]{32}", existing):
            return existing
    except OSError:
        pass
    value = uuid.uuid4().hex
    temporary = path.with_name(path.name + ".new")
    try:
        temporary.write_text(value, encoding="ascii")
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink()
        except OSError:
            pass
        # Without a writable file the identifier cannot persist; fall back to
        # a per-run value so discovery still works for this session.
        return uuid.uuid4().hex
    return value

# adb.exe starts a background adb server.  Started straight out of the PyInstaller
# one-file temporary directory (sys._MEIPASS), that server keeps the directory
# open after the app exits, so the bootloader cannot remove it and reports
# "Failed to remove temporary directory".  The bundled adb is therefore copied
# to a stable per-user directory before it is executed.
ADB_FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "NOTICE.txt")
_adb_lock = threading.Lock()
_adb_processes = set()
_reverse_lock = threading.RLock()
_owned_reverse = set()


class DiscoveryServer:
    def __init__(self, token, port=DISCOVERY_PORT, host="0.0.0.0", name=None):
        self.token = token
        self.port = port
        self.host = host
        self.name = (name or socket.gethostname())[:80]
        self.instance = installation_id()
        self.stopping = threading.Event()
        self.socket = None
        self.thread = None

    def start(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind((self.host, self.port))
            sock.settimeout(.3)
        except Exception:
            sock.close()
            raise
        self.socket = sock
        self.port = sock.getsockname()[1]
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stopping.is_set():
            try:
                data, address = self.socket.recvfrom(256)
                if not data.startswith(QUERY):
                    continue
                nonce = data[len(QUERY):].decode("ascii", errors="ignore")
                if not re.fullmatch(r"[a-f0-9]{32}", nonce):
                    continue
                reply = {"app": "DontBuyMic", "version": 1, "name": self.name, "instance": self.instance,
                         "port": PORT, "code": self.token, "nonce": nonce}
                self.socket.sendto(json.dumps(reply).encode("utf-8"), address)
            except socket.timeout:
                continue
            except OSError:
                break

    def stop(self):
        self.stopping.set()
        if self.socket:
            self.socket.close()
        if self.thread:
            self.thread.join(timeout=1)


def bundled_adb_dir():
    """Directory that holds the adb binaries shipped inside this build."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    candidate = root / "tools" / "adb"
    return candidate if (candidate / "adb.exe").is_file() else None


def stable_adb_dir():
    """Per-user adb directory, outside the one-file temporary directory."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "DontBuyMic" / "adb"
    base.mkdir(parents=True, exist_ok=True)
    return base


def install_bundled_adb(source):
    """Copy the bundled adb into the stable directory and return adb.exe there."""
    target_dir = stable_adb_dir()
    for name in ADB_FILES:
        source_file = source / name
        if not source_file.is_file():
            continue
        target_file = target_dir / name
        try:
            source_stat = source_file.stat()
            target_stat = target_file.stat()
            if (source_stat.st_size == target_stat.st_size
                    and int(source_stat.st_mtime) == int(target_stat.st_mtime)):
                continue
        except OSError:
            pass
        temporary = target_file.with_name(target_file.name + ".new")
        try:
            shutil.copy2(source_file, temporary)
            os.replace(temporary, target_file)
        except OSError:
            # A still running adb server may hold this file; the copy already
            # there is usable, so keep it instead of failing the USB attempt.
            try:
                temporary.unlink()
            except OSError:
                pass
    return str(target_dir / "adb.exe")


def find_adb():
    bundled = bundled_adb_dir()
    if bundled:
        if getattr(sys, "frozen", False):
            return install_bundled_adb(bundled)
        return str(bundled / "adb.exe")
    sdk_adb = Path.home() / "AppData/Local/Android/Sdk/platform-tools/adb.exe"
    if sdk_adb.is_file():
        return str(sdk_adb)
    found = shutil.which("adb")
    if found:
        return found
    raise RuntimeError("USB 연결 도구가 없습니다. DontBuyMic 배포 파일을 다시 받아주세요.")


def run_adb(adb, *args):
    # Never overwrite a reverse mapping installed by another program.
    port = f"tcp:{PORT}"
    if len(args) == 5 and args[0] == "-s" and args[2:] == ("reverse", port, port):
        serial = args[1]
        with _reverse_lock:
            existing = _adb_command(adb, "-s", serial, "reverse", "--list")
            for line in existing.splitlines():
                fields = line.split()
                if len(fields) >= 2 and fields[-2] == port:
                    if fields[-1] != port:
                        raise RuntimeError("다른 프로그램이 휴대폰의 ADB 포트를 사용 중입니다.")
                    return ""
            result = _adb_command(adb, "-s", serial, "reverse", "--no-rebind", port, port)
            _owned_reverse.add((adb, serial))
            return result
    return _adb_command(adb, *args)


def release_reverse():
    port = f"tcp:{PORT}"
    with _reverse_lock:
        for adb, serial in list(_owned_reverse):
            try:
                listing = _adb_command(adb, "-s", serial, "reverse", "--list")
                if any(line.split()[-2:] == [port, port] for line in listing.splitlines()):
                    _adb_command(adb, "-s", serial, "reverse", "--remove", port)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                # Disconnecting the USB transport also removes its reverse rules.
                pass
            finally:
                _owned_reverse.discard((adb, serial))


def _adb_command(adb, *args):
    """Run one adb command, tracking the child so shutdown can release it."""
    process = subprocess.Popen(
        [adb, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding="utf-8", errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    with _adb_lock:
        _adb_processes.add(process)
    try:
        try:
            stdout, stderr = process.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            raise RuntimeError((stderr or stdout or "").strip()[-500:])
        return stdout
    finally:
        with _adb_lock:
            _adb_processes.discard(process)


def terminate_adb():
    """Stop only our client processes. The server may belong to Android Studio."""
    with _adb_lock:
        processes = list(_adb_processes)
    for process in processes:
        try:
            process.terminate()
        except OSError:
            pass
    for process in processes:
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=1)
            except OSError:
                pass
    release_reverse()


def connect_usb(token):
    adb = find_adb()
    listing = run_adb(adb, "devices", "-l")
    # ADB lists USB devices with usb: on Unix and without an IP:port on Windows.
    devices = []
    unauthorized = False
    for line in listing.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or "._adb-tls-" in parts[0] or ":" in parts[0] or parts[0].startswith("emulator-"):
            continue
        if parts[1] == "unauthorized":
            unauthorized = True
        if parts[1] == "device":
            devices.append(parts[0])
    if not devices:
        if unauthorized:
            raise RuntimeError("휴대폰의 ‘USB 디버깅 허용’ 창에서 허용을 눌러주세요.")
        raise RuntimeError("USB 케이블과 휴대폰의 USB 디버깅을 확인하세요.")
    if len(devices) > 1:
        raise RuntimeError("USB 휴대폰을 한 대만 연결해주세요.")
    serial = devices[0]
    installed = run_adb(adb, "-s", serial, "shell", "pm", "path", "net.dontbuymic.app")
    if "package:" not in installed:
        raise RuntimeError("휴대폰에 DontBuyMic 앱을 먼저 설치해주세요.")
    run_adb(adb, "-s", serial, "reverse", f"tcp:{PORT}", f"tcp:{PORT}")
    try:
        output = run_adb(adb, "-s", serial, "shell", "am", "start", "-W",
                         "-n", "net.dontbuymic.app/.UsbConnectActivity", "--es", "host", "127.0.0.1",
                         "--es", "code", token, "--ez", "auto_connect", "true")
        if "Error:" in output or "Exception" in output:
            raise RuntimeError(output[-400:])
    except (OSError, RuntimeError, subprocess.TimeoutExpired):
        release_reverse()
        raise
    return "USB 연결 준비 완료 · 휴대폰에 권한 창이 뜨면 허용해주세요."
