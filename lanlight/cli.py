"""Command-line control for LAN-connected RGB lights.

Usage:
  lanlight on
  lanlight off
  lanlight toggle                   flip power based on current state
  lanlight brightness <1-100>
  lanlight brightness +<n> / -<n>   relative to the current brightness
  lanlight color <r> <g> <b>        e.g. lanlight color 255 0 0
  lanlight color <hex>              e.g. lanlight color ff00ff
  lanlight temp <2000-9000>         warm/cool white in Kelvin
  lanlight status
  lanlight scan                     discover devices and cache the IP
  lanlight gui                      open the control panel
                                    (GTK on Linux, CustomTkinter on Windows)
"""
import sys

from . import config, core


def gui_main(argv=None):
    """Open the panel: GTK where available (Linux), CustomTkinter otherwise."""
    if not config.IS_WINDOWS:
        try:
            from . import gui
        except (ImportError, ValueError):
            pass
        else:
            return gui.main()
    from . import gui_tk
    return gui_tk.main(argv)


def main(argv=None):
    args = (argv if argv is not None else sys.argv[1:])
    if not args:
        print(__doc__.strip())
        return 1

    cmd = args[0]

    if cmd == "scan":
        devices = config.discover()
        if not devices:
            print("No devices found.")
            return 1
        cfg = config.load_config()
        for d in devices:
            print(f"{d.get('sku')} at {d['ip']} (id {d.get('id')})")
        cfg["ip"] = devices[0]["ip"]
        config.save_config(cfg)
        return 0

    if cmd == "gui":
        return gui_main(args[1:])

    ip = config.resolve_ip()

    if cmd == "on":
        core.turn(ip, True)
    elif cmd == "off":
        core.turn(ip, False)
    elif cmd == "toggle":
        if core.toggle(ip) is None:
            print("No response from device.")
            return 1
    elif cmd == "brightness":
        a = args[1]
        if a[0] in "+-":
            new = core.adjust_brightness(ip, int(a))
            if new is None:
                print("No response from device.")
                return 1
        else:
            core.set_brightness(ip, int(a))
    elif cmd == "color":
        if len(args) == 2:
            r, g, b = core.hex_to_rgb(args[1])
        else:
            r, g, b = (int(x) for x in args[1:4])
        core.set_color(ip, r, g, b)
    elif cmd == "temp":
        core.set_temperature(ip, int(args[1]))
    elif cmd == "status":
        d = core.status(ip)
        if d:
            print(f"on: {'yes' if d.get('on') else 'no'}  "
                  f"brightness: {d.get('brightness')}%  color: {d.get('color')}  "
                  f"temp: {d.get('temperature')}K")
        else:
            print("No response from device.")
            return 1
    else:
        print(__doc__.strip())
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
