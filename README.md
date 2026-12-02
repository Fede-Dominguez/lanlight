# 💡 LAN Light

**🇬🇧 English** · [🇪🇸 Español](README.es.md)

Local **LAN** control for RGB lights — no cloud, no account API key, no internet round-trip. A small CLI, a GTK4 control panel, and a screen-sync ambilight, talking **directly to the device over your network**.

Built around a **pluggable driver layer**: each brand's protocol lives behind a single interface, so the CLI / GUI / ambilight stay brand-agnostic. **Govee is the first supported brand** — adding more is a matter of writing one driver (see [Roadmap](#-roadmap--adding-a-brand)).

> 🐧 **Linux:** the GTK4 GUI and an ambilight for **wlroots Wayland** compositors (Hyprland, Sway…).
> 🪟 **Windows 10/11:** a ready-to-run app (panel + tray icon + ambilight) — see [Windows](#-windows).

## ✨ Features

- **CLI** (`lanlight`): on/off, brightness (absolute and relative `+/-`), color (RGB or hex), white temperature, status, device discovery.
- **GTK4 GUI** (`lanlight-gui`): power, live brightness slider, free color picker with presets, white-temperature slider, and a mode switch between *Ambilight*, *Fixed color* and *White*.
- **Ambilight** (`lanlight-sync`): low-overhead screen sync; captures the screen with `wf-recorder` and pushes per-zone colors around the strip.

## 🪟 Windows

Download from the [**latest release**](https://github.com/Fede-Dominguez/lanlight/releases/latest) either **`LANLight-Setup-<version>.exe`** (installer: Start menu entry, uninstaller, optional start with Windows — no admin rights needed) or the portable **`LANLight-<version>-portable.zip`** (unzip anywhere, run `LANLight.exe`). The exe is unsigned, so SmartScreen may ask: *More info → Run anyway*.

1. Enable **LAN Control** for the light in the Govee Home app, and close the Govee desktop app if it's open (both want UDP port 4002).
2. On first launch, allow LAN Light through the firewall on **private** networks — discovery doesn't work without it.
3. Pick **Ambilight** and a screen. Closing the window hides it to the tray and the sync keeps running; *Quit* in the tray menu exits. *Start with Windows* + *Turn the ambilight on at launch* make it fully hands-off.

**Gaming overhead.** The capture helper (`lanlight-capture.exe`) uses DXGI Desktop Duplication: it grabs only `capture_fps` (12) frames a second, downscales them **on the GPU** (mipmaps) so only ~50–130 KB per frame is read back instead of the full 8–33 MB image, and runs its GPU work at below-normal priority so the game wins any contention. Works with borderless games and, on Windows 10/11, most fullscreen ones; if a game shows black, switch it to borderless. Without the helper it falls back to GDI (slower, CPU readback).

Config: `%APPDATA%\lanlight\config.json` · log: `%LOCALAPPDATA%\lanlight\lanlight-sync.log` · CLI: `lanlight.exe` (same commands as `lanlight`; `lanlight.exe sync start|test|monitors` for the ambilight).

**Building it yourself:** on Windows with Python 3.11+ run `packaging\windows\build-windows.bat`; or push to GitHub and the [`Windows build`](.github/workflows/windows.yml) workflow builds the installer + zip (and publishes a release for `vX.Y.Z` tags). The helper alone cross-compiles from Linux: `pip install ziglang && python packaging/windows/build.py --helper-only`.

## 🔌 Supported devices

| Brand | Driver | Control | Ambilight | Notes |
|-------|--------|:------:|:---------:|-------|
| **Govee** | `govee` | ✅ | ✅ | Built & tested on a **Gaming Light Strip G1 (H6609)**. Shared LAN API across Govee's LAN-enabled devices. Enable **LAN Control** in the Govee Home app. |

## 📦 Requirements

- Python 3.9+
- **GUI:** PyGObject + GTK 4.10+
- **Ambilight:** [`wf-recorder`](https://github.com/ammen99/wf-recorder) (wlroots compositors — Hyprland, Sway, etc.)
- Optional: `notify-send` for ambilight start/stop notifications

On Arch:
```sh
sudo pacman -S python-gobject gtk4 wf-recorder libnotify
```
On Debian/Ubuntu:
```sh
sudo apt install python3-gi gir1.2-gtk-4.0 wf-recorder libnotify-bin
```

## 🚀 Install

```sh
git clone https://github.com/Fede-Dominguez/lanlight.git
cd lanlight
./install.sh
```

This drops `lanlight`, `lanlight-sync` and `lanlight-gui` into `~/.local/bin` (plus a desktop entry). The launchers run the repo in place, so it works even where the system Python is externally managed. Alternatively: `pipx install .`.

First run discovers and caches the device IP:
```sh
lanlight scan
lanlight-gui
```

## 🖥️ CLI usage

```sh
lanlight on
lanlight off
lanlight brightness 80          # absolute 1-100
lanlight brightness +10         # relative to current
lanlight color 255 0 170        # RGB
lanlight color ff00aa           # hex
lanlight temp 4000              # white, 2000-9000 K
lanlight status
lanlight scan                   # rediscover + cache IP
lanlight gui                    # open the control panel
```

## 🌈 Ambilight

```sh
lanlight-sync start [monitor]   # default monitor from config
lanlight-sync stop
lanlight-sync toggle [monitor]
```
Diagnostics log: `~/.cache/lanlight-sync.log`.

### Hyprland keybindings (example)
```ini
bind  = $mainMod, F1, exec, lanlight-sync stop; lanlight off
bind  = $mainMod, F2, exec, lanlight-sync toggle
binde = $mainMod, F3, exec, lanlight brightness +10
binde = $mainMod, F4, exec, lanlight brightness -10
bind  = $mainMod, F5, exec, lanlight-gui
```

## ⚙️ Configuration

`~/.config/lanlight/config.json` (created on first discovery):

| key | meaning |
|-----|---------|
| `brand` | which driver to use (default `govee`) |
| `ip` | device IP (auto-discovered if null) |
| `monitor` | output to capture for the ambilight (Windows: `primary`, an index or `DISPLAY2`) |
| `capture_fps` | screen grabs per second (default 12; lower = less impact on games) |
| `ambilight_on_start` | panel (Windows): turn the ambilight on at launch |
| `zones_left/top/right` | number of color zones per edge |
| `reverse` | flip the gradient if it comes out mirrored |
| `smooth` | 0..1, higher = more reactive |
| `color_mode` | `dominant` (biggest hue group per zone) or `mean` (linear-light average) |
| `saturation` | saturation around each color's brightness, 1.0 = as on screen (default 1.15) |
| `edge_depth` | how far into the screen each edge zone reaches (default 0.15) |
| `white_balance` | per-channel LED gain `[r, g, b]`; tune with `lanlight-sync test 255 255 255` |
| `led_gamma` | >1 deepens mid-tones on the strip (default 1.0) |
| `fps` | capture frame rate |

> **Tip:** the device usually gets a DHCP address. Reserve it in your router, or just re-run `lanlight scan` if it ever changes.

## 🧱 Architecture

```
lanlight/
├── drivers/
│   ├── base.py     # LightDriver interface (the contract)
│   ├── govee.py    # Govee LAN + razer/DreamView ambilight
│   └── __init__.py # driver registry
├── core.py         # brand-agnostic control facade
├── config.py       # config + driver-based discovery
├── ambilight.py    # screen capture + zones (streams via the driver)
├── cli.py          # `lanlight`
├── gui.py          # `lanlight-gui` (GTK4, Linux)
├── gui_tk.py       # `lanlight-gui` (CustomTkinter + tray, Windows)
├── winplat.py      # Windows: monitors, DPI, start with Windows
└── icon.py         # app icon, drawn in code
capture/
├── lanlight-capture.c      # Wayland helper (ext-image-copy-capture)
└── lanlight-capture-win.c  # Windows helper (DXGI duplication + GPU downscale)
packaging/windows/          # PyInstaller build → LANLight-windows.zip
```

The CLI/GUI/ambilight only ever call `core` and a driver's normalized status — they never touch a brand's wire protocol directly.

## 🗺️ Roadmap / adding a brand

The driver interface (`drivers/base.py`) is intentionally small: `discover`, `turn`, `set_brightness`, `set_color`, `set_temperature`, `status`, and optionally `ambilight_begin/send/end`. To add a brand:

1. Create `lanlight/drivers/<brand>.py` implementing `LightDriver`.
2. Register it in `lanlight/drivers/__init__.py`.
3. Set `"brand": "<brand>"` in the config.

Brands on the wishlist (PRs welcome): **LIFX**, **Yeelight**, **WLED**, **Tuya (local)**. Each speaks its own protocol, so they need their own driver and discovery — the abstraction is here to make that contained.

## 🔬 How the Govee driver works

Govee's LAN API is JSON-over-UDP. Commands go to port **4003**; `devStatus` replies come back on the fixed port **4002** (not the sender's port), so reading state means binding 4002. Discovery is a multicast `scan` to `239.255.255.250:4001`.

The ambilight uses Govee's **razer/DreamView** mode: a base64 activation packet puts the strip into streaming mode, then per-zone color packets (`0xBB … 0xB0 …` + XOR checksum) are pushed continuously. The strip reverts to static mode if the stream stops, so the daemon keeps sending the last frame at ≥20 Hz even when the screen is idle. Protocol reverse-engineering credit: [fu-raz/signalrgb-govee-direct-connect](https://github.com/fu-raz/signalrgb-govee-direct-connect).

## 🤝 Contributing

Issues and pull requests welcome — especially new brand drivers. This started as a personal tool and is shared so others can use and extend it.

## 📄 License

[MIT](LICENSE) — free to use, modify and share.
