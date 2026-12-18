"""Current-user Windows sign-in startup registration; no admin rights needed."""
from pathlib import Path
import subprocess
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "DontBuyMic"


def startup_command():
    if getattr(sys, "frozen", False):
        args = [str(Path(sys.executable).resolve())]
    else:
        executable = Path(sys.executable).resolve()
        pythonw = executable.with_name("pythonw.exe")
        args = [str(pythonw if pythonw.is_file() else executable),
                str(Path(__file__).resolve().with_name("dontbuymic.py"))]
    return subprocess.list2cmdline(args)


def is_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            command, kind = winreg.QueryValueEx(key, VALUE_NAME)
            return kind == winreg.REG_SZ and command == startup_command()
    except FileNotFoundError:
        return False


def set_enabled(enabled):
    import winreg
    if enabled:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, startup_command())
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
