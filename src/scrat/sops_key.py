"""SOPS_AGE_KEY_CMD for the owner's own terminals. Standard library only.

`scrat creds key-setup` sets the user variable SOPS_AGE_KEY_CMD to `scrat --home HOME creds key-cmd`. Then
sops in the owner's terminals gets the age key from the OS credential store; no key file is needed.
`scrat creds key-cmd` refuses in agent sessions (CLAUDECODE is set) and when its output is a screen, so it gives the
key only to a program that reads it through a pipe, such as sops.
"""
import os
from pathlib import Path
import shlex
import shutil
import sys

VARIABLE = "SOPS_AGE_KEY_CMD"
AGENT_MARK = "CLAUDECODE"          # Claude Code sets it in the shells of an agent session


def quote(path):
    """sops splits the value like a POSIX shell: use forward slashes, and quotes only around spaces."""
    return shlex.quote(Path(path).as_posix())


def command_value(home):
    scrat = shutil.which("scrat") or "scrat"
    return " ".join([quote(scrat), "--home", quote(home), "creds", "key-cmd"])


def refuse_reason():
    if os.environ.get(AGENT_MARK):
        return "this is an agent session; agents use scrat creds run"
    if sys.stdout.isatty():
        return "the output is a screen; only sops calls key-cmd"
    return None


def user_variable():
    """The value in the user environment (Windows registry), else in this process, else None."""
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                return winreg.QueryValueEx(key, VARIABLE)[0]
        except FileNotFoundError:
            return None
    return os.environ.get(VARIABLE)


def set_user_variable(value):
    """Set (or with None, remove) the user variable. Returns where it went, or the line to add by hand."""
    if os.name != "nt":
        line = f"export {VARIABLE}={shlex.quote(value)}" if value else f"unset {VARIABLE}"
        return f"nothing here: add this line to your shell profile (such as ~/.zshrc): {line}"
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, VARIABLE)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, VARIABLE, 0, winreg.REG_SZ, value)
    result = ctypes.c_ulong()           # tell running programs that the environment changed (WM_SETTINGCHANGE)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, ctypes.c_wchar_p("Environment"), 0x0002, 5000,
                                             ctypes.byref(result))
    return "the user environment (HKCU\\Environment); new terminals see it"
