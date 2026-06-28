"""Driver interface that every brand backend must implement.

A driver speaks one brand's LAN protocol. The rest of the app (CLI, GUI,
ambilight) only talks to this interface, so adding a new brand means writing
one driver — nothing else changes.

Normalized status dict returned by ``status()``::

    {
        "on": bool,
        "brightness": int | None,   # 1..100
        "color": (r, g, b) | None,  # 0..255 each
        "temperature": int | None,  # white point in Kelvin
    }

Discovery returns a list of dicts with at least an ``"ip"`` key, plus optional
``"sku"`` (model) and ``"id"`` (device id).
"""
from __future__ import annotations

from abc import ABC, abstractmethod


class LightDriver(ABC):
    #: short identifier used in config (e.g. "govee")
    name: str = ""
    #: human-readable brand name
    label: str = ""
    #: whether the driver can stream colors for the screen-sync ambilight
    supports_ambilight: bool = False

    # ---- discovery -------------------------------------------------------

    @classmethod
    @abstractmethod
    def discover(cls, timeout: float = 3) -> list[dict]:
        """Scan the LAN for devices of this brand. Returns a list of dicts."""

    # ---- control ---------------------------------------------------------

    @abstractmethod
    def turn(self, ip: str, on: bool) -> None: ...

    @abstractmethod
    def set_brightness(self, ip: str, value: int) -> None:
        """Set brightness 1..100."""

    @abstractmethod
    def set_color(self, ip: str, r: int, g: int, b: int) -> None: ...

    @abstractmethod
    def set_temperature(self, ip: str, kelvin: int) -> None: ...

    @abstractmethod
    def status(self, ip: str, timeout: float = 2) -> dict | None:
        """Query the device. Returns a normalized status dict, or None."""

    # ---- ambilight (optional) -------------------------------------------
    # Only required when ``supports_ambilight`` is True.

    def ambilight_begin(self, ip: str) -> None:
        """Put the device into the streaming/ambilight mode."""
        raise NotImplementedError

    def ambilight_send(self, ip: str, colors: list) -> None:
        """Push one frame of per-zone (r, g, b) colors."""
        raise NotImplementedError

    def ambilight_end(self, ip: str) -> None:
        """Leave the streaming/ambilight mode."""
        raise NotImplementedError
