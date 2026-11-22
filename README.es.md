# 💡 LAN Light

[🇬🇧 English](README.md) · **🇪🇸 Español**

Control **LAN** local de luces RGB — sin nube, sin API key de cuenta, sin ida y vuelta por internet. Un CLI chico, un panel GTK4 y un ambilight sincronizado con la pantalla, hablando **directo con el dispositivo en tu red**.

Construido sobre una **capa de drivers enchufable**: el protocolo de cada marca vive detrás de una única interfaz, así el CLI / GUI / ambilight quedan agnósticos de marca. **Govee es la primera marca soportada** — sumar más es cuestión de escribir un driver (ver [Roadmap](#-roadmap--agregar-una-marca)).

> ⚠️ **Solo Linux.** La GUI necesita GTK4 y el ambilight necesita un compositor **Wayland wlroots** (Hyprland, Sway…). El control básico (CLI/GUI prender/apagar/color/brillo) corre en cualquier Linux con GTK4.

## ✨ Funcionalidades

- **CLI** (`lanlight`): on/off, brillo (absoluto y relativo `+/-`), color (RGB o hex), temperatura de blanco, estado, descubrimiento de dispositivos.
- **GUI GTK4** (`lanlight-gui`): power, slider de brillo en vivo, selector de color libre con presets, slider de temperatura, y un switch de modo entre *Ambilight*, *Color fijo* y *Blanco*.
- **Ambilight** (`lanlight-sync`): sincronización con la pantalla de bajo overhead; captura con `wf-recorder` y empuja colores por zona alrededor de la tira.

## 🔌 Dispositivos soportados

| Marca | Driver | Control | Ambilight | Notas |
|-------|--------|:------:|:---------:|-------|
| **Govee** | `govee` | ✅ | ✅ | Hecho y probado en una **Gaming Light Strip G1 (H6609)**. La LAN API es compartida entre los dispositivos Govee con LAN. Activá **LAN Control** en la app Govee Home. |

## 📦 Requisitos

- Python 3.9+
- **GUI:** PyGObject + GTK 4.10+
- **Ambilight:** [`wf-recorder`](https://github.com/ammen99/wf-recorder) (compositores wlroots — Hyprland, Sway, etc.)
- Opcional: `notify-send` para las notificaciones de inicio/parada del ambilight

En Arch:
```sh
sudo pacman -S python-gobject gtk4 wf-recorder libnotify
```
En Debian/Ubuntu:
```sh
sudo apt install python3-gi gir1.2-gtk-4.0 wf-recorder libnotify-bin
```

## 🚀 Instalación

```sh
git clone https://github.com/Fede-Dominguez/lanlight.git
cd lanlight
./install.sh
```

Esto deja `lanlight`, `lanlight-sync` y `lanlight-gui` en `~/.local/bin` (más una entrada de escritorio). Los launchers corren el repo en su lugar, así que funciona incluso donde el Python del sistema está "externally managed". Alternativa: `pipx install .`.

El primer arranque descubre y cachea la IP del dispositivo:
```sh
lanlight scan
lanlight-gui
```

## 🖥️ Uso del CLI

```sh
lanlight on
lanlight off
lanlight brightness 80          # absoluto 1-100
lanlight brightness +10         # relativo al actual
lanlight color 255 0 170        # RGB
lanlight color ff00aa           # hex
lanlight temp 4000              # blanco, 2000-9000 K
lanlight status
lanlight scan                   # redescubrir + cachear IP
lanlight gui                    # abrir el panel
```

## 🌈 Ambilight

```sh
lanlight-sync start [monitor]   # monitor por defecto desde la config
lanlight-sync stop
lanlight-sync toggle [monitor]
```
Log de diagnóstico: `~/.cache/lanlight-sync.log`.

### Atajos de Hyprland (ejemplo)
```ini
bind  = $mainMod, F1, exec, lanlight-sync stop; lanlight off
bind  = $mainMod, F2, exec, lanlight-sync toggle
binde = $mainMod, F3, exec, lanlight brightness +10
binde = $mainMod, F4, exec, lanlight brightness -10
bind  = $mainMod, F5, exec, lanlight-gui
```

## ⚙️ Configuración

`~/.config/lanlight/config.json` (se crea en el primer descubrimiento):

| clave | significado |
|-------|-------------|
| `brand` | qué driver usar (default `govee`) |
| `ip` | IP del dispositivo (auto-descubierta si es null) |
| `monitor` | salida a capturar para el ambilight |
| `zones_left/top/right` | cantidad de zonas de color por borde |
| `reverse` | invertir el gradiente si sale espejado |
| `smooth` | 0..1, más alto = más reactivo |
| `color_mode` | `dominant` (el grupo de tono más grande por zona) o `mean` (promedio en luz lineal) |
| `saturation` | saturación alrededor del brillo de cada color, 1.0 = como en pantalla (default 1.15) |
| `edge_depth` | cuánto se mete cada zona del borde hacia el centro (default 0.15) |
| `white_balance` | ganancia por canal del LED `[r, g, b]`; calibrar con `lanlight-sync test 255 255 255` |
| `led_gamma` | >1 profundiza los tonos medios en la tira (default 1.0) |
| `fps` | frame rate de captura |

> **Tip:** el dispositivo suele tomar una IP por DHCP. Reservala en tu router, o volvé a correr `lanlight scan` si cambia.

## 🧱 Arquitectura

```
lanlight/
├── drivers/
│   ├── base.py     # interfaz LightDriver (el contrato)
│   ├── govee.py    # Govee LAN + ambilight razer/DreamView
│   └── __init__.py # registro de drivers
├── core.py         # fachada de control agnóstica de marca
├── config.py       # config + descubrimiento vía driver
├── ambilight.py    # captura + zonas (transmite vía el driver)
├── cli.py          # `lanlight`
└── gui.py          # `lanlight-gui` (GTK4)
```

El CLI/GUI/ambilight solo llaman a `core` y al status normalizado del driver — nunca tocan el protocolo de una marca directamente.

## 🗺️ Roadmap / agregar una marca

La interfaz de driver (`drivers/base.py`) es chica a propósito: `discover`, `turn`, `set_brightness`, `set_color`, `set_temperature`, `status`, y opcionalmente `ambilight_begin/send/end`. Para sumar una marca:

1. Creá `lanlight/drivers/<marca>.py` implementando `LightDriver`.
2. Registralo en `lanlight/drivers/__init__.py`.
3. Poné `"brand": "<marca>"` en la config.

Marcas en la lista de deseos (PRs bienvenidos): **LIFX**, **Yeelight**, **WLED**, **Tuya (local)**. Cada una habla su propio protocolo, así que necesitan su driver y su discovery — la abstracción está justamente para que eso quede contenido.

## 🔬 Cómo funciona el driver Govee

La LAN API de Govee es JSON sobre UDP. Los comandos van al puerto **4003**; las respuestas de `devStatus` vuelven al puerto fijo **4002** (no al del emisor), así que leer estado implica bindear el 4002. El descubrimiento es un `scan` multicast a `239.255.255.250:4001`.

El ambilight usa el modo **razer/DreamView** de Govee: un paquete de activación en base64 pone la tira en modo streaming, y después se empujan paquetes de color por zona (`0xBB … 0xB0 …` + checksum XOR) de forma continua. La tira vuelve a modo estático si el stream se corta, así que el daemon sigue mandando el último frame a ≥20 Hz aunque la pantalla esté quieta. Crédito del reverse-engineering del protocolo: [fu-raz/signalrgb-govee-direct-connect](https://github.com/fu-raz/signalrgb-govee-direct-connect).

## 🤝 Contribuir

Issues y pull requests bienvenidos — especialmente drivers de marcas nuevas. Esto arrancó como una herramienta personal y se comparte para que otros la usen y la extiendan.

## 📄 Licencia

[MIT](LICENSE) — libre para usar, modificar y compartir.
