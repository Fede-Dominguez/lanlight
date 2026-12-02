## 🪟 LAN Light para Windows / for Windows

**ES** — Control local de tu tira Govee por LAN (sin nube) con **ambilight** sincronizado con la pantalla, pensado para no robarle FPS a los juegos.

**EN** — Local LAN control for your Govee strip (no cloud) with a screen-synced **ambilight**, built to stay out of your games' way.

### Descargas / Downloads

| Archivo / File | |
|---|---|
| `LANLight-Setup-<ver>.exe` | **Instalador** (recomendado): menú Inicio, acceso directo, desinstalador, opción de iniciar con Windows. Sin permisos de administrador. / **Installer** (recommended). No admin rights needed. |
| `LANLight-<ver>-portable.zip` | **Portable**: descomprimir y abrir `LANLight.exe`. / Unzip and run `LANLight.exe`. |

### Primeros pasos / Getting started

1. En la app **Govee Home**: activá **LAN Control** en la luz. / Enable **LAN Control** for the light in the Govee Home app.
2. Cerrá la app de escritorio de Govee (usa el mismo puerto UDP 4002). / Close the Govee desktop app (it uses the same UDP port 4002).
3. Al abrir LAN Light, **permití el acceso en el firewall para redes privadas**. / On first launch, **allow it through the firewall on private networks**.
4. Elegí **Ambilight** y la pantalla. Cerrar la ventana la deja en la bandeja. / Pick **Ambilight** and a screen. Closing the window keeps it in the tray.

> ⚠️ El `.exe` no está firmado, así que Windows SmartScreen puede avisar: *Más información → Ejecutar de todas formas*. / The exe is unsigned; SmartScreen may warn: *More info → Run anyway*.

### Rendimiento en juegos / Gaming overhead

Captura con DXGI Desktop Duplication a solo 12 cuadros/s, achicada **en la GPU** (se leen ~50–130 KB por cuadro en vez de la imagen entera) y con prioridad de GPU por debajo del juego. Si un juego en pantalla completa exclusiva queda en negro, usalo en *ventana sin bordes*.

DXGI Desktop Duplication at only 12 frames/s, downscaled **on the GPU** (~50–130 KB read back per frame instead of the full image), at below-normal GPU priority. If an exclusive-fullscreen game shows black, run it borderless.

Requiere Windows 10/11 64-bit. Probado con una Govee Gaming Light Strip G1 (H6609). / Requires Windows 10/11 64-bit.
