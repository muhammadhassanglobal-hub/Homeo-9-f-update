@echo off
title Build Nexora Homeopathic POS v3.6 (EXE + Proper Windows Setup Installer)
echo Installing dependencies and PyInstaller...
pip install -r requirements.txt pyinstaller

echo.
echo [1/3] Building fast --onedir app for Windows Setup Installer...
pyinstaller --noconfirm --onedir --noconsole ^
  --name "Nexora_Hemopathic_v3.6" ^
  --icon "assets\app-icon.ico" ^
  --add-data "frontend;frontend" ^
  --add-data "assets;assets" ^
  --hidden-import "uvicorn.logging" ^
  --hidden-import "uvicorn.loops" ^
  --hidden-import "uvicorn.loops.auto" ^
  --hidden-import "uvicorn.protocols" ^
  --hidden-import "uvicorn.protocols.http" ^
  --hidden-import "uvicorn.protocols.http.auto" ^
  --hidden-import "uvicorn.protocols.websockets" ^
  --hidden-import "uvicorn.protocols.websockets.auto" ^
  --hidden-import "uvicorn.lifespan" ^
  --hidden-import "uvicorn.lifespan.on" ^
  --hidden-import "pymysql" ^
  desktop_launcher.py

echo.
echo [2/3] Building Windows Setup Installer (if Inno Setup 6 is installed)...
if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" (
  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer_nexora.iss
  echo Setup Installer created: dist_installer\Nexora_Hemopathic_v3.6_Setup.exe
) else (
  echo Inno Setup 6 not found at C:\Program Files ^(x86^)\Inno Setup 6\ISCC.exe
  echo Install Inno Setup 6 from https://jrsoftware.org/isinfo.php or use GitHub Actions to build Setup.exe
)

echo.
echo [3/3] Build complete!
echo Installed App Folder: dist\Nexora_Hemopathic_v3.6\Nexora_Hemopathic_v3.6.exe
pause
