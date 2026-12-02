r"""Build the Windows release: dist/LANLight/ and dist/LANLight-<ver>-portable.zip.

The installer (dist/LANLight-Setup-<ver>.exe) is then made from dist/LANLight
by Inno Setup: iscc /DAppVersion=<ver> packaging\windows\installer.iss

  python packaging/windows/build.py               full build (on Windows)
  python packaging/windows/build.py --helper-only just lanlight-capture.exe
                                                  (also cross-compiles from Linux)

Needs: pyinstaller customtkinter pystray Pillow, plus a C compiler for the
capture helper: MinGW-w64 gcc on PATH, or the `ziglang` pip package (used
automatically when gcc is missing; cross-compiles from any OS).
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.join(ROOT, "packaging", "windows")
BUILD = os.path.join(ROOT, "build", "windows")
DIST = os.path.join(ROOT, "dist")
HELPER_SRC = os.path.join(ROOT, "capture", "lanlight-capture-win.c")
HELPER = os.path.join(BUILD, "lanlight-capture.exe")


def run(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def build_helper():
    os.makedirs(BUILD, exist_ok=True)
    flags = ["-O2", "-Wall", "-o", HELPER, HELPER_SRC, "-ld3d11", "-ldxgi"]
    if sys.platform == "win32" and shutil.which("gcc"):
        run(["gcc", "-s", "-static"] + flags)
    else:
        zig = [sys.executable, "-m", "ziglang"]
        if shutil.which("zig"):
            zig = ["zig"]
        run(zig + ["cc", "-target", "x86_64-windows-gnu", "-s"] + flags)
    print("built", HELPER)


def build_icon():
    sys.path.insert(0, ROOT)
    from lanlight.icon import save_ico
    path = os.path.join(BUILD, "lanlight.ico")
    save_ico(path)
    return path


def pyinstaller(entry, name, extra):
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", os.path.join(BUILD, "dist"),
         "--workpath", os.path.join(BUILD, "work"),
         "--specpath", BUILD,
         "--name", name, "--paths", ROOT,
         "--add-binary", f"{HELPER}{os.pathsep}."]
        + extra + [os.path.join(HERE, entry)])


def version():
    sys.path.insert(0, ROOT)
    from lanlight import __version__
    return __version__


def main():
    build_helper()
    if "--helper-only" in sys.argv:
        return
    if sys.platform != "win32":
        sys.exit("PyInstaller can't cross-compile: run the full build on Windows "
                 "(or let the GitHub Actions workflow do it).")
    ico = build_icon()
    # the panel: windowed, one folder (starts fast, fewer antivirus false alarms)
    pyinstaller("entry_gui.py", "LANLight",
                ["--windowed", "--onedir", "--icon", ico,
                 "--collect-data", "customtkinter",
                 "--hidden-import", "pystray._win32"])
    # the CLI: one small console exe without the GUI stack
    pyinstaller("entry_cli.py", "lanlight",
                ["--console", "--onefile", "--icon", ico,
                 "--exclude-module", "customtkinter", "--exclude-module", "tkinter",
                 "--exclude-module", "PIL", "--exclude-module", "pystray"])

    out = os.path.join(DIST, "LANLight")
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(os.path.join(BUILD, "dist", "LANLight"), out)
    shutil.copy2(os.path.join(BUILD, "dist", "lanlight.exe"), out)
    shutil.copy2(os.path.join(HERE, "LEEME.txt"), out)
    zip_base = os.path.join(DIST, f"LANLight-{version()}-portable")
    shutil.make_archive(zip_base, "zip", DIST, "LANLight")
    print(f"\nready: {out}\n       {zip_base}.zip")


if __name__ == "__main__":
    main()
