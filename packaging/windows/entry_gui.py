"""PyInstaller entry point for LANLight.exe (the panel + tray)."""
import sys

from lanlight.gui_tk import main

if __name__ == "__main__":
    sys.exit(main())
