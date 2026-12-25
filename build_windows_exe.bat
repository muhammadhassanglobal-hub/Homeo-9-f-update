@echo off
title Build Nexora POS Standalone Windows EXE
echo Installing dependencies and PyInstaller...
pip install -r requirements.txt pyinstaller
echo Building NexoraPOS_Homeopathic_Edition.exe with custom app icon...
pyinstaller --noconfirm --onefile --noconsole ^
  --name "NexoraPOS_Homeopathic_Edition" ^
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
echo Build complete! Output: dist\NexoraPOS_Homeopathic_Edition.exe
pause
