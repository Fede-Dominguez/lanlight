"""Driver registry.

To add support for a new brand: implement ``LightDriver`` in a module here and
register it in ``_DRIVERS`` below. Nothing else in the app needs to change.
"""
from __future__ import annotations

from .base import LightDriver
from .govee import GoveeDriver

_DRIVERS: dict[str, type[LightDriver]] = {
    GoveeDriver.name: GoveeDriver,
    # "lifx": LifxDriver,
    # "yeelight": YeelightDriver,
    # "wled": WledDriver,
}


def available() -> list[str]:
    """Names of all registered drivers."""
    return list(_DRIVERS)


def get_driver(name: str) -> LightDriver:
    """Instantiate the driver for ``name`` (defaults handled by the caller)."""
    try:
        cls = _DRIVERS[name]
    except KeyError:
        raise ValueError(
            f"Unknown brand '{name}'. Available: {', '.join(available())}")
    return cls()


__all__ = ["LightDriver", "get_driver", "available"]
