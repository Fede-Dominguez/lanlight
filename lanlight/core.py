"""Brand-agnostic control facade.

Delegates every operation to the driver selected in the user's config
(``brand``). The CLI and GUI only ever call this module, never a driver
directly, so they stay independent of any single brand's protocol.
"""
from . import config
from .drivers import get_driver


def driver(cfg=None):
    """Return the driver instance for the configured brand."""
    cfg = cfg or config.load_config()
    return get_driver(cfg.get("brand", "govee"))


def turn(ip, on):
    driver().turn(ip, on)


def set_brightness(ip, value):
    driver().set_brightness(ip, value)


def set_color(ip, r, g, b):
    driver().set_color(ip, r, g, b)


def set_temperature(ip, kelvin):
    driver().set_temperature(ip, kelvin)


def status(ip, timeout=2):
    """Query the device. Returns a normalized status dict, or None on timeout.

    Keys: on (bool), brightness (1-100|None), color ((r,g,b)|None),
    temperature (Kelvin|None).
    """
    return driver().status(ip, timeout)


def toggle(ip):
    """Flip power based on the current state. Returns the new state, or None."""
    d = status(ip)
    if d is None:
        return None
    new = not d.get("on")
    turn(ip, new)
    return new


def adjust_brightness(ip, delta):
    """Increment/decrement brightness relative to the current value.

    Returns the new brightness sent, or None if the device didn't respond.
    """
    d = status(ip)
    if d is None:
        return None
    new = max(1, min(100, int(d.get("brightness") or 50) + int(delta)))
    set_brightness(ip, new)
    return new


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
