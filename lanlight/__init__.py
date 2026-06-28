"""LAN Light — local control for LAN-connected RGB lights.

Brand-agnostic: each brand's protocol lives behind a driver in ``drivers/``
(Govee is the first one). The rest of the app talks only to the ``core`` facade.

Modules:
  drivers    — per-brand protocol backends + registry (govee, ...)
  core       — brand-agnostic control facade (on/off/brightness/color/temp/status)
  config     — load/save user config, driver-based device discovery
  ambilight  — screen-sync daemon (capture + zones, streams via the driver)
  cli        — command line entry point
  gui        — GTK4 control panel
"""

__version__ = "1.0.0"
