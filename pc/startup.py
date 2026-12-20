"""Current-user Windows sign-in startup registration; no admin rights needed."""
from pathlib import Path
import subprocess
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DontBuyMic"


TRAY_ARG = "--start-minimized"

def startup_command(minimized=False):
    if getattr(sys, "frozen", False):
        args = [str(Path(sys.executable).resolve())]
    else:
        executable = Path(sys.executable).resolve()
        pythonw = executable.with_name("pythonw.exe")
        args = [str(pythonw if pythonw.is_file() else executable),
                str(Path(__file__).resolve().with_name("dontbuymic.py"))]
    if minimized:
        args.append(TRAY_ARG)
    return subprocess.list2cmdline(args)


def _registered_command():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            command, kind = winreg.QueryValueEx(key, VALUE_NAME)
            return command if kind == winreg.REG_SZ else None
    except FileNotFoundError:
        return None

def is_enabled():
    return _registered_command() in (startup_command(), startup_command(True))

def is_minimized():
    return _registered_command() == startup_command(True)

def set_enabled(enabled, minimized=False):
    import winreg
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command(minimized))
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
