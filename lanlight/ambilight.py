"""Screen-sync ambilight daemon.

The screen capture and per-zone color math are brand-agnostic; the actual
streaming to the device is delegated to the configured driver
(``ambilight_begin`` / ``ambilight_send`` / ``ambilight_end``). Brands that
don't support streaming set ``supports_ambilight = False``.

Colors are pushed up the left edge, across the top, then down the right edge.

Capture and streaming run at independent rates, which is what keeps this cheap
while gaming: the compositor is only asked for a frame ``capture_fps`` times a
second, while the strip is fed at SEND_HZ from an interpolated color (it drops
out of streaming mode below ~20/s). See ``capture/lanlight-capture.c`` for why
a general-purpose recorder is the expensive way to do this.

Usage:
  lanlight-sync start [monitor]   default monitor comes from config
  lanlight-sync stop
  lanlight-sync toggle [monitor]
  lanlight-sync test <r> <g> <b> [seconds]
      stream one color through the LED white balance / gamma (default 20s),
      e.g. `test 255 255 255` next to a white screen to tune white_balance
  lanlight-sync monitors          list capturable monitors (Windows)

On Windows there is no background daemon: `start` runs in the foreground
(Ctrl+C stops it). The control panel runs the ambilight in-process instead.

Diagnostic log: ~/.cache/lanlight-sync.log (%LOCALAPPDATA%\\lanlight on Windows)
"""
import os
import signal
import subprocess
import sys
import threading
import time

from . import config
from .drivers import get_driver

IS_WINDOWS = config.IS_WINDOWS
PIDFILE = os.path.join(config.CACHE_DIR, "lanlight-sync.pid")
LOGFILE = os.path.join(config.CACHE_DIR, "lanlight-sync.log")
#: the strip reverts to static mode if the color stream drops below ~20/s
SEND_HZ = 22
#: sample points per axis inside each zone (8x8 = 64 pixels sampled per zone)
SAMPLES = 8
#: grid the native helper downscales to before we sample zones from it
NATIVE_W, NATIVE_H = 64, 36
#: wf-recorder backend only: resolution it downscales to before we sample it
WF_W, WF_H = 48, 27


def log(msg):
    try:
        os.makedirs(config.CACHE_DIR, exist_ok=True)
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} [{os.getpid()}] {msg}\n")
    except OSError:
        pass


# ---- color pipeline -------------------------------------------------------
#
# Screen pixels are sRGB-encoded: the numbers are not proportional to light.
# Averaging them directly (what we used to do) skews mixes, and a plain HSV
# saturation multiply turns a pale, almost-white sky into deep blue. So, like
# Hyperion and Govee's own DreamView sync, each zone goes through:
#
#   sample -> linear light -> pick the zone's color (dominant or mean)
#          -> gentle luminance-preserving saturation -> LED white balance
#          -> back to sRGB -> LED gamma
#
# "dominant" groups the zone's samples by hue (plus one bucket for neutral /
# pale pixels and one for dark ones) and keeps the biggest group, so a small
# bright object (a flame in the middle of a pale scene) no longer tints the
# whole edge: the light follows what covers most of that part of the screen.

#: sRGB byte -> linear light 0..1
_LIN = [(i / 255 / 12.92) if i <= 10 else ((i / 255 + 0.055) / 1.055) ** 2.4
        for i in range(256)]
#: hue buckets for the dominant color (30 degrees each)
HUE_BINS = 12
DARK_BIN = HUE_BINS
NEUTRAL_BIN = HUE_BINS + 1
#: a channel max below this (0..255) counts as dark
DARK_LEVEL = 24
#: chroma / max below this counts as neutral (white, grey, pale tints)
NEUTRAL_SAT = 0.22
#: the winning bucket only changes if the new one is this much bigger, which
#: keeps a zone from flickering between two similar-sized areas
HYSTERESIS = 1.25


def to_srgb(v):
    """Linear 0..1 -> sRGB 0..1."""
    if v <= 0.0031308:
        return 12.92 * max(0.0, v)
    return 1.055 * min(1.0, v) ** (1 / 2.4) - 0.055


def color_bin(r, g, b):
    mx = max(r, g, b)
    if mx < DARK_LEVEL:
        return DARK_BIN
    mn = min(r, g, b)
    c = mx - mn
    if c < NEUTRAL_SAT * mx:
        return NEUTRAL_BIN
    if mx == r:
        h = ((g - b) / c) % 6
    elif mx == g:
        h = (b - r) / c + 2
    else:
        h = (r - g) / c + 4
    return int(h * HUE_BINS / 6) % HUE_BINS


class ColorProcessor:
    """Turns captured frames into per-zone LED colors (see the notes above).

    Keeps a little state per zone (the last dominant bucket) for hysteresis,
    so each grabber owns one.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.mode = cfg.get("color_mode", "dominant")
        self.sat = float(cfg.get("saturation", 1.15))
        self.depth = min(0.5, max(0.03, float(cfg.get("edge_depth", 0.15))))
        wb = cfg.get("white_balance") or [1.0, 1.0, 1.0]
        self.wb = [float(x) for x in wb]
        self.gamma = float(cfg.get("led_gamma", 1.0))
        self.prev_bin = {}

    def zone_regions(self, w, h):
        """Pixel rectangles of each zone, in the strip's physical order."""
        cfg = self.cfg
        zl, zt, zr = cfg["zones_left"], cfg["zones_top"], cfg["zones_right"]
        ew = max(1, round(w * self.depth))
        eh = max(1, round(h * self.depth))
        regions = []
        # left edge, bottom to top
        for i in reversed(range(zl)):
            regions.append((0, ew, h * i // zl, h * (i + 1) // zl))
        # top edge, left to right
        for i in range(zt):
            regions.append((w * i // zt, w * (i + 1) // zt, 0, eh))
        # right edge, top to bottom
        for i in range(zr):
            regions.append((w - ew, w, h * i // zr, h * (i + 1) // zr))
        return regions

    def zone_colors(self, frame, off, w, h):
        out = []
        for zi, (x0, x1, y0, y1) in enumerate(self.zone_regions(w, h)):
            lin = self.pick(zi, frame, off, w, x0, x1, y0, y1)
            out.append(self.finish(*lin))
        return list(reversed(out)) if self.cfg["reverse"] else out

    def pick(self, zi, frame, off, w, x0, x1, y0, y1):
        """Linear-light color for one zone, sampling a sparse grid of it.

        At full screen resolution a zone is ~600k pixels; SAMPLES x SAMPLES
        points across it are plenty and keep this cheap in pure Python.
        """
        sx = max(1, (x1 - x0) // SAMPLES)
        sy = max(1, (y1 - y0) // SAMPLES)
        lin = _LIN
        dominant = self.mode == "dominant"
        sums = {}   # bin -> [r, g, b, n] in linear light
        tr = tg = tb = 0.0
        n = 0
        for y in range(y0, y1, sy):
            row = off + y * w * 3
            for x in range(x0, x1, sx):
                i = row + x * 3
                r, g, b = frame[i], frame[i + 1], frame[i + 2]
                lr, lg, lb = lin[r], lin[g], lin[b]
                tr += lr
                tg += lg
                tb += lb
                n += 1
                if dominant:
                    k = color_bin(r, g, b)
                    acc = sums.get(k)
                    if acc is None:
                        sums[k] = [lr, lg, lb, 1]
                    else:
                        acc[0] += lr
                        acc[1] += lg
                        acc[2] += lb
                        acc[3] += 1
        if not dominant or not sums:
            return tr / n, tg / n, tb / n
        best = max(sums, key=lambda k: sums[k][3])
        prev = self.prev_bin.get(zi)
        if prev in sums and sums[best][3] < sums[prev][3] * HYSTERESIS:
            best = prev
        self.prev_bin[zi] = best
        r, g, b, c = sums[best]
        return r / c, g / c, b / c

    def finish(self, r, g, b):
        """Linear color -> what we send to the strip (0..255 floats)."""
        # saturation around the color's own luminance, so it never changes
        # brightness and only nudges pale colors a little
        if self.sat != 1.0:
            y = 0.2126 * r + 0.7152 * g + 0.0722 * b
            r = max(0.0, y + (r - y) * self.sat)
            g = max(0.0, y + (g - y) * self.sat)
            b = max(0.0, y + (b - y) * self.sat)
        r *= self.wb[0]
        g *= self.wb[1]
        b *= self.wb[2]
        m = max(r, g, b)
        if m > 1.0:   # keep the hue when a channel clips
            r, g, b = r / m, g / m, b / m
        return tuple(255.0 * to_srgb(c) ** self.gamma for c in (r, g, b))


def ppm_header(buf):
    """Parse ``P6\\n<w> <h>\\n255\\n``; returns (offset, width, height)."""
    i = 0
    for _ in range(3):
        # mmap has find() but not index(); bytes has both
        j = buf.find(b"\n", i)
        if j < 0:
            raise ValueError("truncated PPM header")
        i = j + 1
    magic, w, h = buf[:i].split()[:3]
    if magic != b"P6":
        raise ValueError(f"not a binary PPM: {magic!r}")
    return i, int(w), int(h)


class Grabber(threading.Thread):
    """Captures the screen and publishes the latest zone colors."""

    daemon = True

    def __init__(self, monitor, cfg):
        super().__init__()
        self.monitor = monitor
        self.cfg = cfg
        self.latest = None      # list of (r, g, b) floats, or None until first frame
        self.colors = ColorProcessor(cfg)
        self.frames = 0
        self._proc = None
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()
        # the capture loop is usually blocked reading from the helper, so kill
        # it here too: at interpreter exit daemon threads never reach their
        # `finally` and the child would be orphaned
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError:
                pass

    def run(self):
        try:
            self.capture_loop()
        except Exception:
            import traceback
            log("grabber CRASH:\n" + traceback.format_exc())


HELPER_NAME = "lanlight-capture.exe" if IS_WINDOWS else "lanlight-capture"
#: keeps helper processes from flashing a console window on Windows
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_capture_helper():
    """Locate the lanlight-capture binary, if it was built."""
    from shutil import which
    candidates = []
    if getattr(sys, "frozen", False):
        # packaged with PyInstaller: shipped next to the exe / in its bundle
        candidates += [getattr(sys, "_MEIPASS", ""), os.path.dirname(sys.executable)]
    found = which(HELPER_NAME)
    if found:
        return found
    # running from a source checkout with capture/build.sh already run
    candidates.append(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "capture"))
    for d in candidates:
        path = os.path.join(d, HELPER_NAME)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


class NativeGrabber(Grabber):
    """Frames from the lanlight-capture helper (the cheap path).

    The helper asks the compositor for exactly capture_fps frames a second and
    samples them in place, so this costs a fraction of a percent of a core and
    leaves a fullscreen game on its direct-scanout path between grabs.
    """

    def __init__(self, monitor, cfg, helper):
        super().__init__(monitor, cfg)
        self.helper = helper

    def capture_loop(self):
        proc = subprocess.Popen(
            [self.helper, "--output", self.monitor,
             "--fps", str(self.cfg["capture_fps"]),
             "--width", str(NATIVE_W), "--height", str(NATIVE_H)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, bufsize=0, creationflags=_NO_WINDOW)
        self._proc = proc
        framesize = NATIVE_W * NATIVE_H * 3
        buf = b""
        try:
            while not self._stop.is_set():
                chunk = proc.stdout.read(framesize - len(buf))
                if not chunk:
                    err = proc.stderr.read().decode(errors="replace").strip()
                    log(f"lanlight-capture exited: {err or 'no output'}")
                    return
                buf += chunk
                if len(buf) == framesize:
                    self.latest = self.colors.zone_colors(buf, 0, NATIVE_W, NATIVE_H)
                    self.frames += 1
                    buf = b""
        finally:
            proc.terminate()


class GrimGrabber(Grabber):
    """One full-screen grab per tick, via grim: the portable fallback.

    Like the native helper this only interrupts the compositor capture_fps
    times a second, but grim writes the whole frame out as a PPM (~11 MB at
    1440p) just for us to sample a few hundred bytes of it, which costs ~20 ms
    of CPU per frame. Reading it back through mmap keeps our own side free.
    Used when lanlight-capture has not been built.
    """

    def __init__(self, monitor, cfg):
        super().__init__(monitor, cfg)
        self.path = f"/dev/shm/lanlight-frame-{os.getpid()}.ppm"

    def capture_loop(self):
        import mmap
        interval = 1.0 / max(1, self.cfg["capture_fps"])
        while not self._stop.is_set():
            t0 = time.time()
            try:
                subprocess.run(
                    ["grim", "-o", self.monitor, "-l", "0", "-t", "ppm", self.path],
                    check=True, stderr=subprocess.DEVNULL)
                with open(self.path, "rb") as f:
                    mm = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)
                    try:
                        off, w, h = ppm_header(mm)
                        self.latest = self.colors.zone_colors(mm, off, w, h)
                        self.frames += 1
                    finally:
                        mm.close()
            except (subprocess.CalledProcessError, OSError, ValueError) as e:
                log(f"capture failed: {e}")
                time.sleep(0.5)
            self._stop.wait(max(0.0, interval - (time.time() - t0)))
        try:
            os.remove(self.path)
        except OSError:
            pass


class WfRecorderGrabber(Grabber):
    """Legacy backend: a persistent wf-recorder stream.

    Kept as a fallback. Note that wf-recorder requests a new frame on every
    compositor frame regardless of ``-r`` (which only sets the *output* rate),
    so this costs a full framebuffer readback at the monitor's refresh rate and
    measurably hurts fullscreen games. Prefer the grim backend.
    """

    def capture_loop(self):
        rec = subprocess.Popen(
            ["wf-recorder", "-o", self.monitor, "-c", "rawvideo", "-m", "rawvideo",
             "-x", "rgb24", "-r", str(self.cfg["fps"]),
             "-F", f"scale={WF_W}:{WF_H}", "-f", "/dev/stdout"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self._rec = rec
        framesize = WF_W * WF_H * 3
        buf = b""
        try:
            while not self._stop.is_set():
                chunk = rec.stdout.read(framesize - len(buf))
                if not chunk:
                    log("wf-recorder closed the pipe (EOF)")
                    return
                buf += chunk
                if len(buf) == framesize:
                    self.latest = self.colors.zone_colors(buf, 0, WF_W, WF_H)
                    self.frames += 1
                    buf = b""
        finally:
            rec.terminate()


class GdiGrabber(Grabber):
    """Windows fallback when lanlight-capture.exe is missing: GDI StretchBlt.

    Lets GDI scale the monitor straight down to NATIVE_W x NATIVE_H, so Python
    only ever sees ~9 KB per frame, but GDI still has to read the whole screen
    back from the compositor on the CPU (several ms at 1440p) and it shows
    black for exclusive-fullscreen games. The native helper avoids both.
    """

    def capture_loop(self):
        import ctypes
        from ctypes import wintypes

        from . import winplat

        winplat.make_dpi_aware()
        mon = winplat.find_monitor(self.monitor)
        if mon is None:
            log(f"gdi: monitor '{self.monitor}' not found")
            return
        left, top, w, h = mon["rect"]
        W, H = NATIVE_W, NATIVE_H
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        HANDLE = ctypes.c_void_p
        user32.GetDC.restype = HANDLE
        user32.GetDC.argtypes = [HANDLE]
        user32.ReleaseDC.argtypes = [HANDLE, HANDLE]
        gdi32.CreateCompatibleDC.restype = HANDLE
        gdi32.CreateCompatibleDC.argtypes = [HANDLE]
        gdi32.CreateDIBSection.restype = HANDLE
        gdi32.CreateDIBSection.argtypes = [HANDLE, ctypes.c_void_p, wintypes.UINT,
                                           ctypes.POINTER(ctypes.c_void_p),
                                           HANDLE, wintypes.DWORD]
        gdi32.SelectObject.restype = HANDLE
        gdi32.SelectObject.argtypes = [HANDLE, HANDLE]
        gdi32.SetStretchBltMode.argtypes = [HANDLE, ctypes.c_int]
        gdi32.SetBrushOrgEx.argtypes = [HANDLE, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        gdi32.StretchBlt.argtypes = [HANDLE, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, HANDLE, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.DeleteObject.argtypes = [HANDLE]
        gdi32.DeleteDC.argtypes = [HANDLE]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth, bmi.biHeight = W, -H        # negative: top-down rows
        bmi.biPlanes, bmi.biBitCount = 1, 32      # BGRA, BI_RGB (0)
        bits = ctypes.c_void_p()
        screen = user32.GetDC(None)
        mem = gdi32.CreateCompatibleDC(screen)
        hbmp = gdi32.CreateDIBSection(mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old = gdi32.SelectObject(mem, hbmp)
        gdi32.SetStretchBltMode(mem, 4)           # HALFTONE: averages, no aliasing
        gdi32.SetBrushOrgEx(mem, 0, 0, None)
        log(f"gdi: capturing {mon['name']} at {left},{top} {w}x{h}")
        interval = 1.0 / max(1, self.cfg["capture_fps"])
        rgb = bytearray(W * H * 3)
        try:
            while not self._stop.is_set():
                t0 = time.time()
                if gdi32.StretchBlt(mem, 0, 0, W, H, screen, left, top, w, h,
                                    0x00CC0020):  # SRCCOPY
                    gdi32.GdiFlush()
                    raw = ctypes.string_at(bits, W * H * 4)
                    rgb[0::3] = raw[2::4]
                    rgb[1::3] = raw[1::4]
                    rgb[2::3] = raw[0::4]
                    self.latest = self.colors.zone_colors(rgb, 0, W, H)
                    self.frames += 1
                self._stop.wait(max(0.0, interval - (time.time() - t0)))
        finally:
            gdi32.SelectObject(mem, old)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(mem)
            user32.ReleaseDC(None, screen)


def make_grabber(monitor, cfg):
    """Pick a capture backend. 'auto' prefers native, falls back to grim/gdi."""
    backend = cfg.get("capture_backend", "auto")
    if IS_WINDOWS:
        helper = find_capture_helper() if backend != "gdi" else None
        if helper:
            return NativeGrabber(monitor, cfg, helper)
        if backend not in ("gdi", "auto"):
            log(f"capture_backend '{backend}' unavailable on Windows; using gdi")
        elif backend == "auto":
            log("lanlight-capture.exe not found (much lower overhead); using gdi")
        return GdiGrabber(monitor, cfg)
    if backend == "wf-recorder":
        return WfRecorderGrabber(monitor, cfg)
    if backend == "grim":
        return GrimGrabber(monitor, cfg)
    if backend not in ("auto", "native"):
        log(f"unknown capture_backend '{backend}', treating it as 'auto'")
        backend = "auto"
    helper = find_capture_helper()
    if helper:
        return NativeGrabber(monitor, cfg, helper)
    if backend == "native":
        log("capture_backend=native but lanlight-capture is not built "
            "(run capture/build.sh); falling back to grim")
    else:
        log("lanlight-capture not built (run capture/build.sh for much lower "
            "overhead); using grim")
    return GrimGrabber(monitor, cfg)


class Ambilight:
    """The running sync: a capture thread plus a sender thread.

    Used by the Linux daemon (``run``) and in-process by the control panel on
    Windows, where there is no fork(). ``stop()`` always takes the strip back
    out of streaming mode.
    """

    def __init__(self, ip, monitor, cfg):
        self.ip = ip
        self.monitor = monitor
        self.cfg = cfg
        self.drv = get_driver(cfg.get("brand", "govee"))
        if not self.drv.supports_ambilight:
            raise RuntimeError(f"driver '{self.drv.name}' does not support ambilight")
        self.grabber = None
        self._thread = None
        self._stop = threading.Event()
        self._ended = False
        self._lock = threading.Lock()

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def start(self):
        cfg = self.cfg
        log(f"start: monitor={self.monitor} ip={self.ip} brand={self.drv.name} "
            f"backend={cfg.get('capture_backend', 'auto')} "
            f"capture_fps={cfg['capture_fps']} send_hz={SEND_HZ}")
        self.grabber = make_grabber(self.monitor, cfg)
        self.grabber.start()
        self.drv.ambilight_begin(self.ip)
        log("ambilight activation sent")
        self._thread = threading.Thread(target=self._send_loop, daemon=True,
                                        name="ambilight-send")
        self._thread.start()

    def wait(self, timeout=None):
        """Block until the sync stops on its own (e.g. capture died)."""
        if self._thread:
            self._thread.join(timeout)

    def stop(self):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(2)
        self._end()

    def _end(self):
        with self._lock:
            if self._ended:
                return
            self._ended = True
        log("stop: ambilight off")
        if self.grabber:
            self.grabber.stop()
        try:
            self.drv.ambilight_end(self.ip)
        except OSError as e:
            log(f"ambilight_end failed: {e}")

    def _send_loop(self):
        cfg, drv, ip, grabber = self.cfg, self.drv, self.ip, self.grabber
        nzones = cfg["zones_left"] + cfg["zones_top"] + cfg["zones_right"]
        cur = [(128.0, 128.0, 128.0)] * nzones
        interval = 1.0 / SEND_HZ
        # `smooth` is defined per 1/30s of wall time, so its feel stays the
        # same whatever the capture and send rates are
        alpha = 1.0 - (1.0 - cfg["smooth"]) ** (interval * 30.0)
        nsends = 0
        last_stat = time.time()
        try:
            while not self._stop.is_set():
                t0 = time.time()
                if not grabber.is_alive():
                    log("grabber thread died")
                    return
                target = grabber.latest
                if target:
                    cur = [tuple(c * (1 - alpha) + t * alpha for c, t in zip(cz, tz))
                           for cz, tz in zip(cur, target)]
                try:
                    drv.ambilight_send(ip, [tuple(int(v) for v in z) for z in cur])
                    nsends += 1
                except OSError as e:
                    log(f"send failed: {e}")
                    self._stop.wait(0.5)
                if t0 - last_stat >= 5.0:
                    log(f"stats: frames={grabber.frames} sends={nsends}")
                    grabber.frames = nsends = 0
                    last_stat = t0
                self._stop.wait(max(0.0, interval - (time.time() - t0)))
        except Exception:
            import traceback
            log("sender CRASH:\n" + traceback.format_exc())
        finally:
            if not self._stop.is_set():
                self._end()   # died on its own: leave the strip usable


def run(ip, monitor, cfg):
    """Run the sync in the foreground until a signal (or the capture dies)."""
    try:
        engine = Ambilight(ip, monitor, cfg)
    except RuntimeError as e:
        log(f"{e}; aborting")
        sys.exit(1)

    def cleanup(*_):
        engine.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)
    engine.start()
    # join in slices so signals are handled promptly (matters on Windows)
    while engine.running:
        engine.wait(0.5)
    cleanup()


def notify(msg):
    try:
        subprocess.Popen(["notify-send", "-a", "lanlight-sync", "-t", "2000",
                          "LAN Light ambilight", msg])
    except FileNotFoundError:
        pass


def running_pid():
    if IS_WINDOWS:
        return None   # no daemon on Windows (see the module docstring)
    try:
        with open(PIDFILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def is_running():
    return running_pid() is not None


def stop():
    pid = running_pid()
    if not pid:
        return False
    os.kill(pid, signal.SIGTERM)
    # wait for it to die: its cleanup turns the ambilight off, and if a new
    # start overlaps, that "off" arrives after the new activation and the strip
    # ends up ignoring the color stream
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.05)
    try:
        os.remove(PIDFILE)
    except OSError:
        pass
    notify("stopped")
    return True


def start(ip, monitor, cfg):
    if IS_WINDOWS:
        print(f"ambilight running on {monitor} (Ctrl+C to stop); "
              f"log: {LOGFILE}")
        run(ip, monitor, cfg)
        return
    if running_pid():
        print("lanlight-sync is already running")
        return
    pid = os.fork()
    if pid > 0:
        os.makedirs(os.path.dirname(PIDFILE), exist_ok=True)
        with open(PIDFILE, "w") as f:
            f.write(str(pid))
        notify(f"started ({monitor})")
        return
    os.setsid()
    # the daemon has no terminal: every unhandled error goes to the log
    devnull = os.open(os.devnull, os.O_RDONLY)
    logfd = os.open(LOGFILE, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    os.dup2(devnull, 0)
    os.dup2(logfd, 1)
    os.dup2(logfd, 2)
    try:
        run(ip, monitor, cfg)
    except SystemExit:
        raise
    except BaseException:
        import traceback
        log("CRASH:\n" + traceback.format_exc())
        raise


def test_color(ip, cfg, rgb, seconds):
    """Hold one color on every zone through the same output stage as the sync."""
    if running_pid():
        print("stop lanlight-sync first")
        return 1
    drv = get_driver(cfg.get("brand", "govee"))
    if not drv.supports_ambilight:
        print(f"driver '{drv.name}' does not support ambilight")
        return 1
    proc = ColorProcessor(dict(cfg, saturation=1.0))
    out = tuple(int(round(v)) for v in proc.finish(*(_LIN[c] for c in rgb)))
    nzones = cfg["zones_left"] + cfg["zones_top"] + cfg["zones_right"]
    print(f"screen {rgb} -> strip {out}, white_balance={proc.wb} "
          f"led_gamma={proc.gamma}  ({seconds}s, Ctrl+C to stop)")
    drv.ambilight_begin(ip)
    try:
        end = time.time() + seconds
        while time.time() < end:
            drv.ambilight_send(ip, [out] * nzones)
            time.sleep(1.0 / SEND_HZ)
    except KeyboardInterrupt:
        pass
    finally:
        drv.ambilight_end(ip)
    return 0


def main(argv=None):
    args = (argv if argv is not None else sys.argv[1:])
    cmd = args[0] if args else "toggle"
    cfg = config.load_config()
    monitor = args[1] if len(args) > 1 and cmd != "test" else cfg["monitor"]
    if cmd == "stop":
        if IS_WINDOWS:
            print("on Windows, stop it from the panel or with Ctrl+C where it runs")
            return 1
        stop()
        return 0
    if cmd == "monitors":
        if not IS_WINDOWS:
            print("use your compositor's output names, e.g. `hyprctl monitors`")
            return 1
        from . import winplat
        for m in winplat.list_monitors():
            print(f"{m['name']}  {m['rect'][2]}x{m['rect'][3]}"
                  f"{'  (primary)' if m['primary'] else ''}")
        return 0
    if cmd == "test":
        try:
            rgb = tuple(max(0, min(255, int(v))) for v in args[1:4])
            seconds = float(args[4]) if len(args) > 4 else 20.0
        except ValueError:
            rgb = ()
        if len(rgb) != 3:
            print("usage: lanlight-sync test <r> <g> <b> [seconds]")
            return 1
        return test_color(config.resolve_ip(cfg), cfg, rgb, seconds)
    if cmd in ("start", "toggle"):
        if cmd == "toggle" and stop():
            return 0
        ip = config.resolve_ip(cfg)
        start(ip, monitor, cfg)
        return 0
    print(__doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
