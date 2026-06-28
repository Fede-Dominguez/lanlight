"""GTK4 control panel for LAN-connected RGB lights.

Live controls for power, brightness, fixed color (free picker + presets),
white temperature, and the screen-sync ambilight mode.
"""
import subprocess
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import GLib, Gdk, Gtk  # noqa: E402

from . import ambilight, config, core  # noqa: E402

# Preset swatches for the fixed-color mode: (label, hex)
PRESETS = [
    ("Red", "ff0000"), ("Orange", "ff6a00"), ("Yellow", "ffd000"),
    ("Green", "00ff3c"), ("Cyan", "00e5ff"), ("Blue", "0066ff"),
    ("Purple", "8a2be2"), ("Magenta", "ff00aa"), ("Pink", "ff5fa2"),
    ("Warm white", "ffd6aa"),
]

# How long to coalesce slider drags before sending a UDP command (ms).
DEBOUNCE_MS = 120


class GoveeWindow(Gtk.ApplicationWindow):
    def __init__(self, app, ip, cfg):
        super().__init__(application=app, title="LAN Light")
        self.ip = ip
        self.cfg = cfg
        self._debounce = {}        # widget-key -> GLib source id
        self._loading = True       # suppress callbacks while syncing UI to device

        self.set_default_size(360, 0)
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.set_margin_top(18)
        root.set_margin_bottom(18)
        root.set_margin_start(18)
        root.set_margin_end(18)
        self.set_child(root)

        # --- power row ---
        power_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.power_label = Gtk.Label(label="Power", xalign=0)
        self.power_label.set_hexpand(True)
        self.power_switch = Gtk.Switch(halign=Gtk.Align.END)
        self.power_switch.connect("state-set", self.on_power)
        power_row.append(self.power_label)
        power_row.append(self.power_switch)
        root.append(power_row)

        root.append(Gtk.Separator())

        # --- brightness ---
        root.append(self._label("Brightness"))
        self.bright = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        self.bright.set_value(50)
        self.bright.set_draw_value(True)
        self.bright.set_value_pos(Gtk.PositionType.RIGHT)
        self.bright.connect("value-changed", self.on_brightness)
        root.append(self.bright)

        root.append(Gtk.Separator())

        # --- mode ---
        root.append(self._label("Mode"))
        self.mode_ambi = Gtk.CheckButton(label="Ambilight (screen sync)")
        self.mode_color = Gtk.CheckButton(label="Fixed color")
        self.mode_temp = Gtk.CheckButton(label="White (temperature)")
        self.mode_color.set_group(self.mode_ambi)
        self.mode_temp.set_group(self.mode_ambi)
        for btn in (self.mode_ambi, self.mode_color, self.mode_temp):
            btn.connect("toggled", self.on_mode)
            root.append(btn)

        # --- color picker + presets ---
        self.color_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        picker_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        picker_row.append(Gtk.Label(label="Color", xalign=0, hexpand=True))
        self.color_btn = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog())
        self.color_btn.connect("notify::rgba", self.on_color)
        picker_row.append(self.color_btn)
        self.color_box.append(picker_row)

        presets = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                              max_children_per_line=10, column_spacing=6,
                              row_spacing=6, homogeneous=True)
        for name, hexv in PRESETS:
            presets.append(self._preset_button(name, hexv))
        self.color_box.append(presets)
        root.append(self.color_box)

        # --- temperature ---
        self.temp_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.temp_box.append(self._label("Temperature (K)"))
        self.temp = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 2000, 9000, 100)
        self.temp.set_value(4000)
        self.temp.set_draw_value(True)
        self.temp.set_value_pos(Gtk.PositionType.RIGHT)
        self.temp.connect("value-changed", self.on_temp)
        self.temp_box.append(self.temp)
        root.append(self.temp_box)

        self.sync_from_device()

    # ---------- helpers ----------

    def _label(self, text):
        lbl = Gtk.Label(label=text, xalign=0)
        lbl.add_css_class("heading")
        return lbl

    def _preset_button(self, name, hexv):
        btn = Gtk.Button(tooltip_text=name)
        btn.set_size_request(28, 28)
        r, g, b = core.hex_to_rgb(hexv)
        css = Gtk.CssProvider()
        css.load_from_data(
            f"button {{ background: rgb({r},{g},{b}); border-radius: 6px; "
            f"min-width: 28px; min-height: 28px; }}".encode())
        btn.get_style_context().add_provider(
            css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        btn.connect("clicked", lambda _b, hv=hexv: self.apply_preset(hv))
        return btn

    def _debounced(self, key, func):
        """Coalesce rapid slider changes into one UDP send per DEBOUNCE_MS."""
        if key in self._debounce:
            GLib.source_remove(self._debounce[key])

        def fire():
            self._debounce.pop(key, None)
            func()
            return False

        self._debounce[key] = GLib.timeout_add(DEBOUNCE_MS, fire)

    def _toast(self, text):
        dlg = Gtk.AlertDialog()
        dlg.set_message(text)
        dlg.show(self)

    # ---------- device sync ----------

    def sync_from_device(self):
        """Read current state and reflect it in the widgets."""
        self._loading = True
        d = core.status(self.ip)
        running = ambilight.is_running()
        if d:
            self.power_switch.set_active(bool(d.get("on")))
            if d.get("brightness"):
                self.bright.set_value(d["brightness"])
            c = d.get("color")
            if c:
                r, g, b = c
                rgba = Gdk.RGBA()
                rgba.red, rgba.green, rgba.blue, rgba.alpha = (
                    r / 255, g / 255, b / 255, 1.0)
                self.color_btn.set_rgba(rgba)
            if d.get("temperature"):
                self.temp.set_value(d["temperature"])
        if running:
            self.mode_ambi.set_active(True)
        elif d and d.get("temperature"):
            self.mode_temp.set_active(True)
        else:
            self.mode_color.set_active(True)
        self._loading = False
        self._update_mode_sensitivity()

    def _update_mode_sensitivity(self):
        self.color_box.set_sensitive(self.mode_color.get_active())
        self.temp_box.set_sensitive(self.mode_temp.get_active())

    # ---------- callbacks ----------

    def on_power(self, _switch, state):
        if not self._loading:
            core.turn(self.ip, state)
        return False

    def on_brightness(self, scale):
        if self._loading:
            return
        val = int(scale.get_value())
        self._debounced("brightness", lambda: core.set_brightness(self.ip, val))

    def on_color(self, btn, _pspec):
        if self._loading:
            return
        rgba = btn.get_rgba()
        self._debounced(
            "color",
            lambda: core.set_color(self.ip, rgba.red * 255,
                                   rgba.green * 255, rgba.blue * 255))

    def apply_preset(self, hexv):
        # setting the rgba fires notify::rgba, which sends the color via on_color
        r, g, b = core.hex_to_rgb(hexv)
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue, rgba.alpha = r / 255, g / 255, b / 255, 1.0
        self.color_btn.set_rgba(rgba)

    def on_temp(self, scale):
        if self._loading:
            return
        val = int(scale.get_value())
        self._debounced("temp", lambda: core.set_temperature(self.ip, val))

    def on_mode(self, btn):
        if self._loading or not btn.get_active():
            return
        self._update_mode_sensitivity()
        monitor = self.cfg["monitor"]
        if btn is self.mode_ambi:
            subprocess.run(["lanlight-sync", "start", monitor],
                           check=False)
        else:
            subprocess.run(["lanlight-sync", "stop"], check=False)
            if btn is self.mode_color:
                rgba = self.color_btn.get_rgba()
                core.set_color(self.ip, rgba.red * 255, rgba.green * 255,
                               rgba.blue * 255)
            else:
                core.set_temperature(self.ip, int(self.temp.get_value()))


class GoveeApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="io.github.lanlight.gui")

    def do_activate(self):
        try:
            ip = config.resolve_ip()
        except RuntimeError as e:
            dlg = Gtk.AlertDialog()
            dlg.set_message(str(e))
            dlg.show()
            return
        win = GoveeWindow(self, ip, config.load_config())
        win.present()


def main():
    return GoveeApp().run(sys.argv[:1])


if __name__ == "__main__":
    sys.exit(main())
