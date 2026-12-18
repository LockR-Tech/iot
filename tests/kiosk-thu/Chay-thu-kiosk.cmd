@echo off
rem Lock.R - Bang thu kiosk ao. Bam dup: mo TRAM THU tren VM (link chung, moi tu ao chay san, khong can cai gi).
rem   Chay-thu-kiosk.cmd cuc-bo [tuy chon]  = chay bang thu tren chinh may nay (khi tram thu chua cai / dang sua cong cu).
rem Huong dan: README.md cung thu muc. Chay cuc bo can Node.js (kiosk) + Python 3.10+ (uv, hoac Python cai san):
rem tu ao = bo dieu khien that (main.py) chay tren may nay, chi phan cung (khoa, cam bien cua) la gia.
chcp 65001 >nul
setlocal
title Lock.R - Thu kiosk ao
if /i not "%~1"=="cuc-bo" (
  start "" "https://api.locker-drone.tech/thu-kiosk/"
  echo Da mo tram thu kiosk ao: https://api.locker-drone.tech/thu-kiosk/
  echo Chay bang thu tren chinh may nay: Chay-thu-kiosk.cmd cuc-bo
  timeout /t 4 >nul
  exit /b 0
)
set "ARGS="
:gom
shift
if "%~1"=="" goto :batdau
set "ARGS=%ARGS% %1"
goto :gom
:batdau
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
cd /d "%~dp0..\.." || goto :loi
set "BANG=tests\kiosk-thu\bang_dieu_khien.py"

where node >nul 2>&1 || (
  echo [!] Chua cai Node.js - kiosk se khong chay. Tai ban LTS: https://nodejs.org
  echo.
)

rem 1) Moi truong Python cua repo iot (.venv do "uv sync" tao)
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import paho.mqtt, fastapi, uvicorn, dotenv, cryptography" >nul 2>&1 && goto :venv
)
where uv >nul 2>&1
if not errorlevel 1 (
  echo Lan dau: dang chuan bi moi truong Python bang uv sync...
  uv sync && goto :venv
)

rem 2) Python cai san tren may (py launcher hoac python)
where py >nul 2>&1
if not errorlevel 1 (
  py -3 -c "import paho.mqtt, fastapi, uvicorn, dotenv, cryptography" >nul 2>&1 || (
    echo Lan dau: dang cai thu vien cho bo dieu khien tu ao ^(paho-mqtt, fastapi, uvicorn...^)
    py -3 -m pip install --user --quiet "paho-mqtt>=2,<3" fastapi uvicorn python-dotenv cryptography pyserial || goto :loi
  )
  py -3 "%BANG%" %ARGS%
  goto :het
)
where python >nul 2>&1
if not errorlevel 1 (
  python -c "import paho.mqtt, fastapi, uvicorn, dotenv, cryptography" >nul 2>&1 || (
    echo Lan dau: dang cai thu vien cho bo dieu khien tu ao ^(paho-mqtt, fastapi, uvicorn...^)
    python -m pip install --user --quiet "paho-mqtt>=2,<3" fastapi uvicorn python-dotenv cryptography pyserial || goto :loi
  )
  python "%BANG%" %ARGS%
  goto :het
)
echo [!] Khong thay Python. Cai uv ^(https://docs.astral.sh/uv/^) hoac Python 3.10+ ^(https://python.org^) roi bam lai.
goto :loi

:venv
".venv\Scripts\python.exe" "%BANG%" %ARGS%
goto :het

:loi
echo.
echo Khong chay duoc bang thu kiosk. Xem thong bao o tren.
pause
exit /b 1

:het
if errorlevel 1 pause
