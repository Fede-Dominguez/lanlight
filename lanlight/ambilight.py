"""Screen-sync ambilight daemon.

The screen capture (wf-recorder) and per-zone color math are brand-agnostic;
the actual streaming to the device is delegated to the configured driver
(``ambilight_begin`` / ``ambilight_send`` / ``ambilight_end``). Brands that
don't support streaming set ``supports_ambilight = False``.

Captures the screen with wf-recorder (a persistent low-overhead stream) and
pushes per-zone colors: up the left edge, across the top, down the right edge.

Usage:
  lanlight-sync start [monitor]   default monitor comes from config
  lanlight-sync stop
  lanlight-sync toggle [monitor]

Diagnostic log: ~/.cache/lanlight-sync.log
"""
import colorsys
import os
import select
import signal
import subprocess
import sys
import time

from . import config
from .drivers import get_driver

PIDFILE = os.path.expanduser("~/.cache/lanlight-sync.pid")
LOGFILE = os.path.expanduser("~/.cache/lanlight-sync.log")
# sampling resolution (small = fast; plenty for per-zone averages)
W, H = 48, 27


def log(msg):
    with open(LOGFILE, "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} [{os.getpid()}] {msg}\n")


def avg_region(frame, x0, x1, y0, y1):
    r = g = b = n = 0
    for y in range(y0, y1):
        row = y * W * 3
        for x in range(x0, x1):
            i = row + x * 3
            r += frame[i]
            g += frame[i + 1]
            b += frame[i + 2]
            n += 1
    return r / n, g / n, b / n


def enhance(r, g, b, sat_boost):
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    s = min(1.0, s * sat_boost)
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return r * 255, g * 255, b * 255


def zone_colors(frame, cfg):
    """Screen edges -> zones, in the strip's physical order."""
    zl, zt, zr = cfg["zones_left"], cfg["zones_top"], cfg["zones_right"]
    edge_w = max(1, W // 4)
    edge_h = max(1, H // 4)
    zones = []
    # left edge, bottom to top
    for i in reversed(range(zl)):
        y0, y1 = H * i // zl, H * (i + 1) // zl
        zones.append(avg_region(frame, 0, edge_w, y0, y1))
    # top edge, left to right
    for i in range(zt):
        x0, x1 = W * i // zt, W * (i + 1) // zt
        zones.append(avg_region(frame, x0, x1, 0, edge_h))
    # right edge, top to bottom
    for i in range(zr):
        y0, y1 = H * i // zr, H * (i + 1) // zr
        zones.append(avg_region(frame, W - edge_w, W, y0, y1))
    zones = [enhance(*z, cfg["sat_boost"]) for z in zones]
    return list(reversed(zones)) if cfg["reverse"] else zones


def run(ip, monitor, cfg):
    fps, smooth = cfg["fps"], cfg["smooth"]
    drv = get_driver(cfg.get("brand", "govee"))
    if not drv.supports_ambilight:
        log(f"driver '{drv.name}' does not support ambilight; aborting")
        sys.exit(1)
    log(f"start: monitor={monitor} ip={ip} fps={fps} brand={drv.name}")
    rec = subprocess.Popen(
        ["wf-recorder", "-o", monitor, "-c", "rawvideo", "-m", "rawvideo",
         "-x", "rgb24", "-r", str(fps), "-F", f"scale={W}:{H}", "-f", "/dev/stdout"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
    )

    def cleanup(*_):
        log("stop: ambilight off and exit")
        rec.terminate()
        drv.ambilight_end(ip)
        sys.exit(0)

    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    drv.ambilight_begin(ip)
    log("ambilight activation sent")

    nzones = cfg["zones_left"] + cfg["zones_top"] + cfg["zones_right"]
    cur = [(128.0, 128.0, 128.0)] * nzones
    framesize = W * H * 3
    fd = rec.stdout.fileno()
    buf = b""
    nframes = nsends = 0
    last_stat = time.time()
    # wf-recorder only delivers frames when the screen changes (damage), so we
    # can't block waiting on it: keep pushing the last color at a high rate
    # (>=20/s) even with no new frames, or the strip reverts to static mode.
    while True:
        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            chunk = os.read(fd, framesize - len(buf))
            if not chunk:
                log("wf-recorder closed the pipe (EOF)")
                cleanup()
            buf += chunk
            if len(buf) == framesize:
                nframes += 1
                target = zone_colors(buf, cfg)
                buf = b""
                cur = [tuple(c * (1 - smooth) + t * smooth
                             for c, t in zip(cz, tz))
                       for cz, tz in zip(cur, target)]
        now = time.time()
        try:
            drv.ambilight_send(ip, [tuple(int(v) for v in z) for z in cur])
            nsends += 1
        except OSError as e:
            log(f"send failed: {e}")
            time.sleep(0.5)
        if now - last_stat >= 5.0:
            log(f"stats: frames={nframes} sends={nsends}")
            nframes = nsends = 0
            last_stat = now


def notify(msg):
    try:
        subprocess.Popen(["notify-send", "-a", "lanlight-sync", "-t", "2000",
                          "LAN Light ambilight", msg])
    except FileNotFoundError:
        pass


def running_pid():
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


def main(argv=None):
    args = (argv if argv is not None else sys.argv[1:])
    cmd = args[0] if args else "toggle"
    cfg = config.load_config()
    monitor = args[1] if len(args) > 1 else cfg["monitor"]
    if cmd == "stop":
        stop()
        return 0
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
