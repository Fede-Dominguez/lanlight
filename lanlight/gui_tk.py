"""Cross-platform control panel (CustomTkinter) — the Windows GUI.

Same controls as the GTK panel (power, brightness, fixed color + presets,
white temperature, ambilight), plus what a Windows app needs:

* the ambilight runs inside this process (no daemon / fork on Windows), so
  closing the window hides it to the tray and the sync keeps going;
* a tray icon to toggle the ambilight / power or quit;
* "start with Windows" and "turn the ambilight on at launch";
* a single instance: launching it again just shows the running window.

Every device call happens on a worker thread; results come back through a
queue polled by Tk, so the UI never freezes on a slow UDP reply.

Usage: lanlight-gui [--tray]    (--tray: start hidden in the tray)
"""
import os
import queue
import socket
import sys
import threading
from tkinter import colorchooser

import customtkinter as ctk

from . import ambilight, config, core

IS_WINDOWS = config.IS_WINDOWS

PRESETS = [
    ("Red", "ff0000"), ("Orange", "ff6a00"), ("Yellow", "ffd000"),
    ("Green", "00ff3c"), ("Cyan", "00e5ff"), ("Blue", "0066ff"),
    ("Purple", "8a2be2"), ("Magenta", "ff00aa"), ("Pink", "ff5fa2"),
    ("Warm white", "ffd6aa"),
]
DEBOUNCE_MS = 120
MODES = ("Ambilight", "Color", "White")
#: localhost port used to detect / wake an already-running panel
INSTANCE_PORT = 47613


def _rgb_hex(r, g, b):
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


class Panel(ctk.CTk):
    def __init__(self, start_hidden=False):
        super().__init__()
        self.title("LAN Light")
        self.resizable(False, False)
        self.cfg = config.load_config()
        self.ip = None
        self.engine = None           # running ambilight.Ambilight, if any
        self.tray = None
        self._q = queue.Queue()
        self._debounce = {}
        self._loading = True
        self._color = (255, 106, 0)
        self._set_icon()

        self._build()
        self._set_enabled(False)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(50, self._poll)
        self._start_tray()
        if start_hidden and self.tray:
            self.withdraw()
        self._connect()

    # ---------- layout ----------

    def _build(self):
        pad = {"padx": 18}
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, pady=14)

        head = ctk.CTkFrame(root, fg_color="transparent")
        head.pack(fill="x", **pad)
        ctk.CTkLabel(head, text="LAN Light", font=ctk.CTkFont(size=20, weight="bold")
                     ).pack(side="left")
        self.power = ctk.CTkSwitch(head, text="Power", command=self.on_power)
        self.power.pack(side="right")

        self.status = ctk.CTkLabel(root, text="Looking for the light…", anchor="w",
                                   text_color=("gray35", "gray65"))
        self.status.pack(fill="x", **pad)

        ctk.CTkLabel(root, text="Brightness", anchor="w",
                     font=ctk.CTkFont(weight="bold")).pack(fill="x", pady=(12, 0), **pad)
        row = ctk.CTkFrame(root, fg_color="transparent")
        row.pack(fill="x", **pad)
        self.bright = ctk.CTkSlider(row, from_=1, to=100, number_of_steps=99,
                                    command=self.on_brightness)
        self.bright.set(50)
        self.bright.pack(side="left", fill="x", expand=True)
        self.bright_lbl = ctk.CTkLabel(row, text="50%", width=44)
        self.bright_lbl.pack(side="right")

        self.mode = ctk.CTkSegmentedButton(root, values=list(MODES), command=self.on_mode)
        self.mode.pack(fill="x", pady=(14, 8), **pad)

        self.sections = ctk.CTkFrame(root, fg_color="transparent")
        self.sections.pack(fill="x", **pad)
        self.sec = {m: ctk.CTkFrame(self.sections, fg_color="transparent") for m in MODES}

        # ambilight
        a = self.sec["Ambilight"]
        ctk.CTkLabel(a, text="Screen", anchor="w").pack(fill="x")
        self.monitors = self._monitor_choices()
        self.monitor = ctk.CTkOptionMenu(a, values=[lbl for lbl, _ in self.monitors],
                                         command=self.on_monitor)
        self.monitor.set(self._monitor_label(self.cfg["monitor"]))
        self.monitor.pack(fill="x", pady=(2, 8))
        self.ambi_state = ctk.CTkLabel(a, text="", anchor="w",
                                       text_color=("gray35", "gray65"))
        self.ambi_state.pack(fill="x")
        self.ambi_boot = ctk.CTkCheckBox(a, text="Turn the ambilight on at launch",
                                         command=self.on_ambi_boot)
        if self.cfg.get("ambilight_on_start"):
            self.ambi_boot.select()
        self.ambi_boot.pack(fill="x", pady=(6, 0))

        # fixed color
        c = self.sec["Color"]
        crow = ctk.CTkFrame(c, fg_color="transparent")
        crow.pack(fill="x")
        ctk.CTkLabel(crow, text="Color", anchor="w").pack(side="left")
        self.swatch = ctk.CTkButton(crow, text="Pick…", width=110,
                                    fg_color=_rgb_hex(*self._color),
                                    hover_color=_rgb_hex(*self._color),
                                    text_color="black", command=self.pick_color)
        self.swatch.pack(side="right")
        grid = ctk.CTkFrame(c, fg_color="transparent")
        grid.pack(fill="x", pady=(8, 0))
        for i, (name, hexv) in enumerate(PRESETS):
            b = ctk.CTkButton(grid, text="", width=28, height=28, corner_radius=6,
                              fg_color="#" + hexv, hover_color="#" + hexv,
                              command=lambda hv=hexv: self.apply_color(core.hex_to_rgb(hv)))
            b.grid(row=0, column=i, padx=2)
            _tooltip(b, name)

        # white
        w = self.sec["White"]
        ctk.CTkLabel(w, text="Temperature", anchor="w").pack(fill="x")
        trow = ctk.CTkFrame(w, fg_color="transparent")
        trow.pack(fill="x")
        self.temp = ctk.CTkSlider(trow, from_=2000, to=9000, number_of_steps=70,
                                  command=self.on_temp)
        self.temp.set(4000)
        self.temp.pack(side="left", fill="x", expand=True)
        self.temp_lbl = ctk.CTkLabel(trow, text="4000K", width=54)
        self.temp_lbl.pack(side="right")

        # footer
        foot = ctk.CTkFrame(root, fg_color="transparent")
        foot.pack(fill="x", pady=(16, 0), **pad)
        if IS_WINDOWS:
            from . import winplat
            self.autostart = ctk.CTkCheckBox(foot, text="Start with Windows",
                                             command=self.on_autostart)
            if winplat.autostart_enabled():
                self.autostart.select()
            self.autostart.pack(side="left")
        self.retry = ctk.CTkButton(foot, text="Search again", width=110,
                                   command=lambda: self._connect(rescan=True))
        self.retry.pack(side="right")

        self._show_section("Color")

    def _show_section(self, mode):
        self.mode.set(mode)
        for m, f in self.sec.items():
            if m == mode:
                f.pack(fill="x")
            else:
                f.pack_forget()

    def _set_enabled(self, on):
        state = "normal" if on else "disabled"
        for w in (self.power, self.bright, self.mode, self.swatch, self.temp,
                  self.monitor):
            w.configure(state=state)

    def _set_icon(self):
        try:
            from .icon import make_icon, save_ico
            if IS_WINDOWS:
                ico = os.path.join(config.CACHE_DIR, "lanlight.ico")
                if not os.path.isfile(ico):
                    os.makedirs(config.CACHE_DIR, exist_ok=True)
                    save_ico(ico)
                # CustomTkinter swaps in its own icon unless iconbitmap was set
                self.iconbitmap(ico)
            else:
                from PIL import ImageTk
                self._icon_img = ImageTk.PhotoImage(make_icon(64))
                self.iconphoto(True, self._icon_img)
        except Exception:
            pass

    # ---------- monitors ----------

    def _monitor_choices(self):
        """[(label, config value)] for the screen dropdown."""
        if IS_WINDOWS:
            from . import winplat
            mons = winplat.list_monitors()
            return [("Primary screen", "primary")] + [
                (winplat.monitor_label(m), m["name"]) for m in mons]
        return [(self.cfg["monitor"], self.cfg["monitor"])]

    def _monitor_label(self, value):
        for lbl, v in self.monitors:
            if v.lower() == str(value).lower():
                return lbl
        return self.monitors[0][0]

    # ---------- threading plumbing ----------

    def _bg(self, func, then=None):
        """Run func on a worker; then(result_or_exception) back on the Tk thread."""
        def work():
            try:
                res = func()
            except Exception as e:   # noqa: BLE001 — reported in the UI
                res = e
            if then:
                self._q.put(lambda: then(res))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                self._q.get_nowait()()
        except queue.Empty:
            pass
        self.after(50, self._poll)

    def post(self, fn):
        """Schedule fn on the Tk thread (safe from any thread)."""
        self._q.put(fn)

    def _debounced(self, key, func):
        if key in self._debounce:
            self.after_cancel(self._debounce[key])

        def fire():
            self._debounce.pop(key, None)
            self._bg(func, self._report)

        self._debounce[key] = self.after(DEBOUNCE_MS, fire)

    def _report(self, res):
        if isinstance(res, Exception):
            self.status.configure(text=f"Error: {res}")

    # ---------- device ----------

    def _connect(self, rescan=False):
        self._set_enabled(False)
        self.status.configure(text="Looking for the light…")

        def find():
            cfg = config.load_config()
            if rescan:
                cfg["ip"] = None
            return config.resolve_ip(cfg)

        def done(res):
            if isinstance(res, Exception):
                msg = str(res)
                if isinstance(res, OSError):
                    msg = (f"Network error ({res}). If the Govee app is open, close "
                           "it (it holds UDP port 4002), and allow LAN Light "
                           "through the firewall on private networks.")
                self.status.configure(text=msg, wraplength=330, justify="left")
                return
            self.ip = res
            self.status.configure(text=f"Connected · {res}")
            self.sync_from_device(first=True)

        self._bg(find, done)

    def sync_from_device(self, first=False):
        def done(d):
            self._loading = True
            if isinstance(d, Exception) or d is None:
                self.status.configure(
                    text=f"{self.ip} didn't answer (is LAN Control on in the Govee app?)")
                d = None
            if d:
                self.power.select() if d.get("on") else self.power.deselect()
                if d.get("brightness"):
                    self.bright.set(d["brightness"])
                    self.bright_lbl.configure(text=f"{d['brightness']}%")
                if d.get("color") and any(d["color"]):
                    self._set_swatch(d["color"])
                if d.get("temperature"):
                    self.temp.set(d["temperature"])
                    self.temp_lbl.configure(text=f"{d['temperature']}K")
            self._set_enabled(True)
            if self.engine and self.engine.running:
                self._show_section("Ambilight")
            elif first and self.cfg.get("ambilight_on_start"):
                self._show_section("Ambilight")
                self.start_ambilight()
            elif d and d.get("temperature"):
                self._show_section("White")
            else:
                self._show_section("Color")
            self._loading = False
            self._refresh_ambi_state()

        self._bg(lambda: core.status(self.ip), done)

    # ---------- ambilight ----------

    def start_ambilight(self):
        if self.engine and self.engine.running:
            return
        cfg = config.load_config()
        self.cfg = cfg
        try:
            self.engine = ambilight.Ambilight(self.ip, cfg["monitor"], cfg)
            self.engine.start()
        except Exception as e:   # noqa: BLE001
            self.engine = None
            self.status.configure(text=f"Ambilight failed: {e}")
        self._refresh_ambi_state()
        self._watch_engine()

    def stop_ambilight(self, then=None):
        eng, self.engine = self.engine, None
        if not eng:
            if then:
                then()
            return

        def done(_):
            self._refresh_ambi_state()
            if then:
                then()

        # stop() joins threads and sends the "leave streaming" packets
        self._bg(eng.stop, done)

    def _watch_engine(self):
        """Notice when the sync dies on its own (capture failure)."""
        if not self.engine:
            return
        if not self.engine.running:
            self.engine = None
            self.status.configure(text=f"Ambilight stopped — see {ambilight.LOGFILE}",
                                  wraplength=330, justify="left")
            self._refresh_ambi_state()
            return
        self.after(1000, self._watch_engine)

    def _refresh_ambi_state(self):
        on = bool(self.engine and self.engine.running)
        if on:
            g = self.engine.grabber
            kind = type(g).__name__.replace("Grabber", "").lower() if g else "?"
            self.ambi_state.configure(text=f"● Running ({kind} capture, "
                                           f"{self.cfg['capture_fps']} fps)")
        else:
            self.ambi_state.configure(text="○ Off")
        if self.tray:
            self.tray.icon = self._tray_image(on)
            self.tray.update_menu()

    # ---------- callbacks ----------

    def on_power(self):
        if self._loading or not self.ip:
            return
        on = bool(self.power.get())
        if not on and self.engine:
            self.stop_ambilight(lambda: self._bg(lambda: core.turn(self.ip, False),
                                                 self._report))
            return
        self._bg(lambda: core.turn(self.ip, on), self._report)
        if on and self.mode.get() == "Ambilight":
            self.start_ambilight()

    def on_brightness(self, v):
        v = int(round(v))
        self.bright_lbl.configure(text=f"{v}%")
        if not self._loading and self.ip:
            self._debounced("brightness", lambda: core.set_brightness(self.ip, v))

    def on_temp(self, v):
        v = int(round(v / 100) * 100)
        self.temp_lbl.configure(text=f"{v}K")
        if not self._loading and self.ip:
            self._debounced("temp", lambda: core.set_temperature(self.ip, v))

    def _set_swatch(self, rgb):
        self._color = tuple(int(x) for x in rgb)
        r, g, b = self._color
        light = 0.299 * r + 0.587 * g + 0.114 * b > 140
        self.swatch.configure(fg_color=_rgb_hex(r, g, b), hover_color=_rgb_hex(r, g, b),
                              text_color="black" if light else "white")

    def pick_color(self):
        rgb, _ = colorchooser.askcolor(color=_rgb_hex(*self._color), parent=self,
                                       title="Light color")
        if rgb:
            self.apply_color(rgb)

    def apply_color(self, rgb):
        self._set_swatch(rgb)
        if self.ip:
            r, g, b = self._color
            self._debounced("color", lambda: core.set_color(self.ip, r, g, b))

    def on_mode(self, mode):
        self._show_section(mode)
        if self._loading or not self.ip:
            return
        if mode == "Ambilight":
            self.start_ambilight()
            return
        r, g, b = self._color
        k = int(round(self.temp.get() / 100) * 100)
        send = ((lambda: core.set_color(self.ip, r, g, b)) if mode == "Color"
                else (lambda: core.set_temperature(self.ip, k)))
        self.stop_ambilight(lambda: self._bg(send, self._report))

    def on_monitor(self, label):
        value = dict(self.monitors).get(label, "primary")
        cfg = config.load_config()
        cfg["monitor"] = value
        config.save_config(cfg)
        self.cfg = cfg
        if self.engine:   # restart on the new screen
            self.stop_ambilight(self.start_ambilight)

    def on_ambi_boot(self):
        cfg = config.load_config()
        cfg["ambilight_on_start"] = bool(self.ambi_boot.get())
        config.save_config(cfg)
        self.cfg = cfg

    def on_autostart(self):
        from . import winplat
        try:
            winplat.set_autostart(bool(self.autostart.get()))
        except OSError as e:
            self.status.configure(text=f"Couldn't change autostart: {e}")

    # ---------- window / tray ----------

    def show(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        if self.tray:
            self.withdraw()   # keep running (and syncing) in the tray
        else:
            self.quit_app()

    def quit_app(self):
        def bye():
            if self.tray:
                self.tray.stop()
            self.destroy()
        self.withdraw()
        self.stop_ambilight(bye)

    def _tray_image(self, active):
        from .icon import make_icon
        return make_icon(64, active=active)

    def _start_tray(self):
        if not IS_WINDOWS:
            # pystray's Linux backends are unreliable (no tray at all on most
            # Wayland setups), and hiding to a missing tray would lose the app
            return
        try:
            import pystray
        except ImportError:
            return
        M = pystray.MenuItem
        running = lambda _i: bool(self.engine and self.engine.running)  # noqa: E731

        def toggle_ambi(_icon, _item):
            def go():
                if self.engine:
                    self.on_mode("Color")
                elif self.ip:
                    self._show_section("Ambilight")
                    self.start_ambilight()
            self.post(go)

        def power(on):
            def go(_icon, _item):
                def ui():
                    if self.ip:
                        self.power.select() if on else self.power.deselect()
                        self.on_power()
                self.post(ui)
            return go

        menu = pystray.Menu(
            M("Show panel", lambda *_: self.post(self.show), default=True),
            M("Ambilight", toggle_ambi, checked=running),
            pystray.Menu.SEPARATOR,
            M("Turn on", power(True)),
            M("Turn off", power(False)),
            pystray.Menu.SEPARATOR,
            M("Quit", lambda *_: self.post(self.quit_app)),
        )
        try:
            self.tray = pystray.Icon("lanlight", self._tray_image(False), "LAN Light", menu)
            self.tray.run_detached()
        except Exception:   # noqa: BLE001 — no tray available: plain window
            self.tray = None


class _Tip:
    """Minimal hover tooltip."""

    def __init__(self, widget, text):
        self.widget, self.text, self.win = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")

    def show(self, _e=None):
        import tkinter as tk
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.win = tk.Toplevel(self.widget)
        self.win.wm_overrideredirect(True)
        self.win.wm_geometry(f"+{x}+{y}")
        tk.Label(self.win, text=self.text, bg="#222", fg="#eee", padx=6, pady=2).pack()

    def hide(self, _e=None):
        if self.win:
            self.win.destroy()
            self.win = None


def _tooltip(widget, text):
    _Tip(widget, text)


# ---------- single instance ----------

def _claim_instance(panel_ref):
    """Listen on localhost so a second launch can wake us. False if taken."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
    except OSError:
        s.close()
        try:
            with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return False
    s.listen(4)

    def serve():
        while True:
            try:
                conn, _ = s.accept()
            except OSError:
                return
            with conn:
                if conn.recv(16) == b"show" and panel_ref:
                    panel_ref[0].post(panel_ref[0].show)
    threading.Thread(target=serve, daemon=True).start()
    return True


def main(argv=None):
    args = argv if argv is not None else sys.argv[1:]
    if IS_WINDOWS:
        from . import winplat
        winplat.make_dpi_aware()
        # lets the installer / uninstaller see that the panel is running
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, "LANLightRunning")
    ref = []
    if not _claim_instance(ref):
        return 0   # the running panel was asked to show itself
    ctk.set_appearance_mode("system")
    panel = Panel(start_hidden="--tray" in args)
    ref.append(panel)
    panel.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
