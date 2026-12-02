@echo off
rem Builds dist\LANLight-windows.zip on a Windows machine with Python 3.11+.
rem   build-windows.bat
cd /d "%~dp0\..\.."
python -m pip install --upgrade pip || goto :err
python -m pip install pyinstaller customtkinter pystray Pillow ziglang || goto :err
python packaging\windows\build.py || goto :err
echo.
echo Done: dist\LANLight\LANLight.exe and the portable zip in dist\
echo Installer (optional, needs Inno Setup 6): iscc packaging\windows\installer.iss
pause
exit /b 0
:err
echo Build failed.
pause
exit /b 1
