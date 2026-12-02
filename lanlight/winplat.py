"""Windows-only helpers: monitors, DPI awareness, start with Windows.

Only imported on Windows. Pure ctypes / winreg, no third-party packages.
"""
import ctypes
import os
import sys
from ctypes import wintypes

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "LAN Light"

_dpi_done = False


def make_dpi_aware():
    """Work in physical pixels, so monitor rects match the real resolution.

    Has to happen before any window exists; later calls are harmless no-ops.
    """
    global _dpi_done
    if _dpi_done:
        return
    _dpi_done = True
    user32 = ctypes.windll.user32
    try:
        # PER_MONITOR_AWARE_V2 (Windows 10 1703+)
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            user32.SetProcessDPIAware()
        except AttributeError:
            pass


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


def list_monitors():
    """Monitors in virtual-screen coordinates.

    Returns a list of {"name": r"\\\\.\\DISPLAY1", "rect": (left, top, w, h),
    "primary": bool}; the name is the same one the DXGI helper matches on.
    """
    make_dpi_aware()
    user32 = ctypes.windll.user32
    found = []
    proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _data):
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found.append({"name": info.szDevice,
                          "rect": (r.left, r.top, r.right - r.left, r.bottom - r.top),
                          "primary": bool(info.dwFlags & 1)})
        return True

    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.c_void_p, proc_t,
                                           wintypes.LPARAM]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    user32.EnumDisplayMonitors(None, None, proc_t(cb), 0)
    found.sort(key=lambda m: (not m["primary"], m["name"]))
    return found


def find_monitor(want):
    """Resolve a config value ("primary", an index, or a display name)."""
    mons = list_monitors()
    if not mons:
        return None
    want = str(want or "primary").strip()
    if want.lower() in ("primary", "auto", ""):
        return next((m for m in mons if m["primary"]), mons[0])
    if want.isdigit():
        i = int(want)
        return mons[i] if i < len(mons) else None
    for m in mons:
        if m["name"].lower() == want.lower():
            return m
    for m in mons:
        if want.upper() in m["name"].upper():
            return m
    return None


def monitor_label(m):
    short = m["name"].replace("\\\\.\\", "")
    return f"{short} ({m['rect'][2]}x{m['rect'][3]}{', primary' if m['primary'] else ''})"


# ---- start with Windows ---------------------------------------------------

def _launch_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    # from source: use pythonw so no console window opens at login
    exe = sys.executable
    w = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(w):
        exe = w
    return f'"{exe}" -m lanlight.gui_tk --tray'


def autostart_enabled():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(enabled):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, _launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass
