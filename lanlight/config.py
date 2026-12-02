"""User configuration and device discovery.

Config lives at ~/.config/lanlight/config.json (%APPDATA%\\lanlight\\config.json
on Windows). On first use, if no IP is set, the device is auto-discovered
(using the configured brand's driver) and the result is cached.
"""
import json
import os
import sys

from .drivers import get_driver

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    CONFIG_DIR = os.path.join(
        os.environ.get("APPDATA") or os.path.expanduser("~"), "lanlight")
    #: logs / pidfile
    CACHE_DIR = os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "lanlight")
else:
    CONFIG_DIR = os.path.expanduser("~/.config/lanlight")
    CACHE_DIR = os.path.expanduser("~/.cache")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULTS = {
    "brand": "govee",      # which driver to use (see lanlight.drivers)
    "ip": None,            # auto-discovered if null
    # output to capture for the ambilight. Linux: the Wayland output name.
    # Windows: "primary", an index (see `lanlight-sync monitors`) or a display
    # name such as "DISPLAY2"
    "monitor": "primary" if IS_WINDOWS else "DP-1",
    "zones_left": 3,
    "zones_top": 4,
    "zones_right": 3,
    "reverse": False,      # flip the gradient if it comes out mirrored
    "smooth": 0.6,         # 0..1 per 1/30s, higher = more reactive ambilight
    # how each zone's color is chosen: "dominant" (the biggest hue group in
    # that part of the screen, so small bright objects don't tint the whole
    # edge) or "mean" (linear-light average of everything in the zone)
    "color_mode": "dominant",
    # saturation around each color's own brightness. 1.0 = as on screen; a
    # little above keeps colors from washing out on the wall. Replaces the old
    # "sat_boost", which over-saturated pale scenes (pale blue -> deep blue)
    "saturation": 1.15,
    # how far into the screen each edge zone reaches (fraction of width/height)
    "edge_depth": 0.15,
    # per-channel LED gain (r, g, b). Calibrate with `lanlight-sync test`: if
    # white looks bluish on the wall compared to the screen, lower the blue
    "white_balance": [1.0, 1.0, 1.0],
    # >1 darkens mid-tones and deepens colors (LEDs look brighter than a
    # screen at the same value); 1.0 = send the screen's values as they are
    "led_gamma": 1.0,
    # how often the compositor is asked for a frame. Each grab costs a full
    # framebuffer readback and knocks a fullscreen game off its direct-scanout
    # path, so keep it low: 12/s already looks smooth (the strip itself is fed
    # at a much higher rate from an interpolated color). Raise for a snappier
    # ambilight, lower if a game still stutters.
    "capture_fps": 12,
    # "auto" uses the lanlight-capture helper when it is built (by far the
    # cheapest) and falls back to grim (Linux) / gdi (Windows). Force one with
    # "native", "grim", "wf-recorder" (legacy, Linux) or "gdi" (Windows).
    "capture_backend": "auto",
    "fps": 30,             # wf-recorder backend only: its output framerate
    # GUI only: turn the ambilight on as soon as the panel starts (handy with
    # "start with Windows")
    "ambilight_on_start": False,
}


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH) as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


def discover(cfg=None, timeout=3):
    """Scan the LAN for devices using the configured brand's driver."""
    cfg = cfg or load_config()
    return get_driver(cfg.get("brand", "govee")).discover(timeout)


def resolve_ip(cfg=None, save=True):
    """Return the device IP, discovering and caching it if not configured."""
    cfg = cfg or load_config()
    if cfg.get("ip"):
        return cfg["ip"]
    devices = discover(cfg)
    if not devices:
        raise RuntimeError(
            "No device found. Enable 'LAN Control' in your light's app "
            "and make sure you are on the same network.")
    ip = devices[0]["ip"]
    if save:
        cfg["ip"] = ip
        save_config(cfg)
    return ip
