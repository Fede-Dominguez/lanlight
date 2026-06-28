"""User configuration and device discovery.

Config lives at ~/.config/lanlight/config.json. On first use, if no IP is
set, the device is auto-discovered (using the configured brand's driver) and
the result is cached.
"""
import json
import os

from .drivers import get_driver

CONFIG_DIR = os.path.expanduser("~/.config/lanlight")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULTS = {
    "brand": "govee",      # which driver to use (see lanlight.drivers)
    "ip": None,            # auto-discovered if null
    "monitor": "DP-1",     # output to capture for the ambilight
    "zones_left": 3,
    "zones_top": 4,
    "zones_right": 3,
    "reverse": False,      # flip the gradient if it comes out mirrored
    "smooth": 0.6,         # 0..1, higher = more reactive ambilight
    "sat_boost": 2.0,      # saturation multiplier for the ambilight
    "fps": 30,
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
